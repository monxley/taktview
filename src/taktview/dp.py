"""(ε, δ)-differential privacy for shift and zone summary aggregates.

Noise is applied to numeric aggregates before they leave the edge node.
Raw events, frames, and identity fields are never inputs to this module.
"""

from __future__ import annotations

import math
import os
import struct
import threading
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any, Literal

Mechanism = Literal["laplace", "gaussian"]

COUNT_KEYS = frozenset(
    {
        "visits",
        "phone_events",
        "danger_intrusions",
        "grand_total",
        "total",
        "events",
        "count",
        "samples",
        "failure_count",
    }
)
SKIP_KEYS = frozenset(
    {
        "station_id",
        "camera_id",
        "operator_label",
        "object_id",
        "object_name",
        "state",
        "zone_type",
        "name",
        "id",
        "shift_id",
        "schema_version",
        "source",
        "availability",
    }
)
POSTPROCESS_KEYS = frozenset({"utilization_pct", "observed_s"})
ALLOWED_SENSITIVITY_KEYS = frozenset(
    {
        "count",
        "duration",
        "percent",
        "energy",
        "availability",
    }
)


class PrivacyBudgetExceeded(RuntimeError):
    """Raised when a query would spend more privacy budget than remains."""


class UnknownSensitivityError(ValueError):
    """Raised when a numeric field has no allow-listed sensitivity."""


def _csprng_unit() -> float:
    raw = os.urandom(8)
    value = int(struct.unpack("!Q", raw)[0])
    return (value + 0.5) / float(1 << 64)


def _csprng_normal() -> float:
    # Box-Muller from two CSPRNG uniforms.
    u1 = max(_csprng_unit(), 1e-12)
    u2 = _csprng_unit()
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _csprng_laplace(scale: float) -> float:
    u = _csprng_unit() - 0.5
    sign = 1.0 if u >= 0 else -1.0
    return -scale * sign * math.log(1.0 - 2.0 * abs(u))


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def analytic_gaussian_sigma(sensitivity: float, epsilon: float, delta: float) -> float:
    """Balle-Wang analytic Gaussian calibration, valid for all epsilon > 0."""
    if sensitivity <= 0:
        return 0.0
    if epsilon <= 0:
        raise ValueError("epsilon must be > 0")
    if not (0.0 < delta < 1.0):
        raise ValueError("gaussian delta must be in (0, 1)")

    def privacy_loss(sigma: float) -> float:
        if sigma <= 0:
            return 1.0
        a = sensitivity / (2.0 * sigma)
        b = epsilon * sigma / sensitivity
        return _phi(a - b) - math.exp(epsilon) * _phi(-a - b)

    lo = 1e-12
    hi = max(sensitivity, 1.0)
    while privacy_loss(hi) > delta:
        hi *= 2.0
        if hi > 1e12:
            break
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if privacy_loss(mid) > delta:
            lo = mid
        else:
            hi = mid
    return hi


@dataclass
class PrivacyAccountant:
    """Sequential composition of a finite (ε, δ) budget."""

    epsilon: float
    delta: float
    spent_epsilon: float = 0.0
    spent_delta: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def remaining_epsilon(self) -> float:
        return max(0.0, self.epsilon - self.spent_epsilon)

    def remaining_delta(self) -> float:
        return max(0.0, self.delta - self.spent_delta)

    def spend(self, epsilon: float, delta: float) -> None:
        if epsilon <= 0:
            raise ValueError("query epsilon must be > 0")
        with self._lock:
            if self.spent_epsilon + epsilon > self.epsilon + 1e-12:
                raise PrivacyBudgetExceeded(
                    "privacy budget exhausted: "
                    f"spent {self.spent_epsilon:.4f} of {self.epsilon:.4f}"
                )
            if self.spent_delta + delta > self.delta + 1e-15:
                raise PrivacyBudgetExceeded(
                    f"delta budget exhausted: spent {self.spent_delta:.3e} of {self.delta:.3e}"
                )
            self.spent_epsilon += epsilon
            self.spent_delta += delta

    def restore(self, spent_epsilon: float, spent_delta: float) -> None:
        with self._lock:
            self.spent_epsilon = max(0.0, spent_epsilon)
            self.spent_delta = max(0.0, spent_delta)


class DifferentialPrivacy:
    """Laplace (pure DP) or analytic Gaussian (approximate DP) mechanism."""

    def __init__(
        self,
        *,
        epsilon: float = 1.0,
        delta: float = 1e-5,
        mechanism: Mechanism = "gaussian",
        duration_sensitivity: float = 3600.0,
        seed: int | None = None,
        accountant: PrivacyAccountant | None = None,
        count_sensitivity: float = 1.0,
        energy_sensitivity: float = 100.0,
    ) -> None:
        if epsilon <= 0:
            raise ValueError("epsilon must be > 0")
        if mechanism == "gaussian" and not (0.0 < delta < 1.0):
            raise ValueError("gaussian mechanism requires 0 < delta < 1")
        if mechanism == "laplace" and delta < 0:
            raise ValueError("delta must be >= 0")
        if mechanism not in {"laplace", "gaussian"}:
            raise ValueError("mechanism must be laplace or gaussian")
        self.epsilon = float(epsilon)
        self.delta = float(delta)
        self.mechanism = mechanism
        self.duration_sensitivity = max(1.0, float(duration_sensitivity))
        self.count_sensitivity = max(1.0, float(count_sensitivity))
        self.energy_sensitivity = max(1.0, float(energy_sensitivity))
        self._seed = seed
        self._rng_lock = threading.Lock()
        self.accountant = accountant
        self._cache: dict[str, dict[str, Any]] = {}
        self._cache_lock = threading.Lock()

    def laplace_scale(self, sensitivity: float, epsilon: float | None = None) -> float:
        eps = self.epsilon if epsilon is None else epsilon
        return float(sensitivity) / eps

    def gaussian_sigma(
        self,
        sensitivity: float,
        epsilon: float | None = None,
        delta: float | None = None,
    ) -> float:
        eps = self.epsilon if epsilon is None else epsilon
        delt = self.delta if delta is None else delta
        return analytic_gaussian_sigma(float(sensitivity), eps, delt)

    def noise(self, sensitivity: float, epsilon: float | None = None) -> float:
        if sensitivity < 0:
            raise ValueError("sensitivity must be >= 0")
        if sensitivity == 0:
            return 0.0
        with self._rng_lock:
            if self._seed is not None:
                # Deterministic tests still draw from a seeded generator after mixing CSPRNG entropy
                # only when seed is unset. Seeded engines keep reproducibility for unit tests.
                import numpy as np

                rng = getattr(self, "_np_rng", None)
                if rng is None:
                    rng = np.random.default_rng(self._seed)
                    self._np_rng = rng
                if self.mechanism == "laplace":
                    return float(rng.laplace(0.0, self.laplace_scale(sensitivity, epsilon)))
                return float(rng.normal(0.0, self.gaussian_sigma(sensitivity, epsilon)))
            if self.mechanism == "laplace":
                return _csprng_laplace(self.laplace_scale(sensitivity, epsilon))
            return _csprng_normal() * self.gaussian_sigma(sensitivity, epsilon)

    def privatize(
        self,
        value: float,
        sensitivity: float,
        *,
        clip_min: float | None = 0.0,
        epsilon: float | None = None,
    ) -> float:
        noised = float(value) + self.noise(sensitivity, epsilon)
        if clip_min is not None:
            noised = max(clip_min, noised)
        return noised

    def spend_query(self, queries: int = 1) -> None:
        if self.accountant is None:
            return
        per = self.epsilon
        delta = self.delta if self.mechanism == "gaussian" else 0.0
        for _ in range(max(1, queries)):
            self.accountant.spend(per, delta)

    def cached_or_privatize(self, cache_key: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return dict(cached)
        body = self.privatize_mapping(payload)
        with self._cache_lock:
            self._cache[cache_key] = dict(body)
        return body

    def privatize_mapping(
        self,
        payload: Mapping[str, Any],
        *,
        count_sensitivity: float = 1.0,
        field_epsilon: float | None = None,
    ) -> dict[str, Any]:
        """Return a copy of ``payload`` with numeric aggregates noised."""
        fields = _count_privatized_fields(payload)
        split = self.epsilon if field_epsilon is None else field_epsilon
        per_field = split / max(1, fields)
        result: dict[str, Any] = {}
        for key, value in payload.items():
            result[key] = self._privatize_value(key, value, count_sensitivity, per_field)
        return _postprocess_utilization(result)

    def _privatize_value(
        self,
        key: str,
        value: Any,
        count_sensitivity: float,
        field_epsilon: float,
    ) -> Any:
        if key in SKIP_KEYS:
            return value
        if key in POSTPROCESS_KEYS:
            return value
        if isinstance(value, Mapping):
            return self.privatize_mapping(
                value, count_sensitivity=count_sensitivity, field_epsilon=field_epsilon
            )
        if isinstance(value, list):
            return [
                self.privatize_mapping(
                    item, count_sensitivity=count_sensitivity, field_epsilon=field_epsilon
                )
                if isinstance(item, Mapping)
                else item
                for item in value
            ]
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return self._privatize_number(key, float(value), count_sensitivity, field_epsilon)
        return value

    def _privatize_number(
        self,
        key: str,
        value: float,
        count_sensitivity: float,
        field_epsilon: float,
    ) -> float:
        lowered = key.lower()
        if lowered in COUNT_KEYS or lowered.endswith("_events") or lowered.endswith("_count"):
            clipped = max(0.0, value)
            noised = self.privatize(clipped, count_sensitivity, clip_min=0.0, epsilon=field_epsilon)
            return float(round(noised))
        if lowered.endswith("_pct"):
            clipped = min(100.0, max(0.0, value))
            noised = self.privatize(clipped, 100.0, clip_min=0.0, epsilon=field_epsilon)
            return float(min(100.0, round(noised, 2)))
        if lowered.endswith("_s") or "dwell" in lowered or "duration" in lowered:
            clipped = min(self.duration_sensitivity, max(0.0, value))
            noised = self.privatize(
                clipped, self.duration_sensitivity, clip_min=0.0, epsilon=field_epsilon
            )
            return float(round(noised, 3))
        if "energy" in lowered or lowered.endswith("_hz"):
            clipped = min(self.energy_sensitivity, max(0.0, value))
            noised = self.privatize(
                clipped, self.energy_sensitivity, clip_min=0.0, epsilon=field_epsilon
            )
            return float(round(noised, 6))
        raise UnknownSensitivityError(f"no allow-listed sensitivity for field '{key}'")


def _count_privatized_fields(payload: Mapping[str, Any]) -> int:
    total = 0
    for key, value in payload.items():
        if key in SKIP_KEYS or key in POSTPROCESS_KEYS:
            continue
        if isinstance(value, Mapping):
            total += _count_privatized_fields(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping):
                    total += _count_privatized_fields(item)
        elif isinstance(value, bool) or value is None:
            continue
        elif isinstance(value, (int, float)):
            total += 1
    return total


def _postprocess_utilization(payload: dict[str, Any]) -> dict[str, Any]:
    stations = payload.get("stations")
    if isinstance(stations, list):
        payload["stations"] = [
            _postprocess_utilization(dict(item)) if isinstance(item, Mapping) else item
            for item in stations
        ]
    totals = payload.get("totals")
    if isinstance(totals, Mapping):
        payload["totals"] = _postprocess_utilization(dict(totals))
    active = payload.get("active_s")
    observed = payload.get("observed_s")
    if isinstance(active, (int, float)):
        if not isinstance(observed, (int, float)):
            parts = [
                payload.get(f"{state}_s")
                for state in ("active", "absent", "idle", "phone")
                if isinstance(payload.get(f"{state}_s"), (int, float))
            ]
            observed = (
                float(sum(float(item) for item in parts if isinstance(item, (int, float))))
                if parts
                else 0.0
            )
            payload["observed_s"] = round(float(observed), 3)
        observed_f = float(observed)
        util = (float(active) / observed_f * 100.0) if observed_f > 0 else 0.0
        payload["utilization_pct"] = round(min(100.0, max(0.0, util)), 2)
    for key, value in list(payload.items()):
        if isinstance(value, dict) and key not in {"stations", "totals"}:
            payload[key] = _postprocess_utilization(value)
    return payload


def wrap_private_export(
    payload: Mapping[str, Any],
    engine: DifferentialPrivacy | None,
    *,
    enabled: bool,
    cache_key: str | None = None,
) -> dict[str, Any]:
    """Apply DP to an aggregate export and attach a public budget stamp."""
    body: dict[str, Any]
    if not enabled or engine is None:
        body = dict(payload)
        body["differential_privacy"] = {"enabled": False}
        return body
    if cache_key:
        with engine._cache_lock:
            cached = engine._cache.get(cache_key)
        if cached is not None:
            return dict(cached)
    engine.spend_query(1)
    body = engine.privatize_mapping(payload)
    stamp: MutableMapping[str, Any] = {
        "enabled": True,
        "mechanism": engine.mechanism,
        "epsilon": engine.epsilon,
        "delta": engine.delta if engine.mechanism == "gaussian" else 0.0,
    }
    if engine.accountant is not None:
        stamp["spent_epsilon"] = round(engine.accountant.spent_epsilon, 6)
        stamp["remaining_epsilon"] = round(engine.accountant.remaining_epsilon(), 6)
    body["differential_privacy"] = dict(stamp)
    if cache_key:
        with engine._cache_lock:
            engine._cache[cache_key] = dict(body)
    return body
