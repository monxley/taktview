"""(ε, δ)-differential privacy for shift and zone summary aggregates.

Noise is applied to numeric aggregates before they leave the edge node.
Raw events, frames, and identity fields are never inputs to this module.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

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
    }
)


class PrivacyBudgetExceeded(RuntimeError):
    """Raised when a query would spend more privacy budget than remains."""


@dataclass
class PrivacyAccountant:
    """Sequential composition of a finite (ε, δ) budget."""

    epsilon: float
    delta: float
    spent_epsilon: float = 0.0
    spent_delta: float = 0.0

    def remaining_epsilon(self) -> float:
        return max(0.0, self.epsilon - self.spent_epsilon)

    def remaining_delta(self) -> float:
        return max(0.0, self.delta - self.spent_delta)

    def spend(self, epsilon: float, delta: float) -> None:
        if epsilon <= 0:
            raise ValueError("query epsilon must be > 0")
        if self.spent_epsilon + epsilon > self.epsilon + 1e-12:
            raise PrivacyBudgetExceeded(
                f"privacy budget exhausted: spent {self.spent_epsilon:.4f} of {self.epsilon:.4f}"
            )
        if self.spent_delta + delta > self.delta + 1e-15:
            raise PrivacyBudgetExceeded(
                f"delta budget exhausted: spent {self.spent_delta:.3e} of {self.delta:.3e}"
            )
        self.spent_epsilon += epsilon
        self.spent_delta += delta


class DifferentialPrivacy:
    """Laplace (pure DP) or Gaussian (approximate DP) mechanism."""

    def __init__(
        self,
        *,
        epsilon: float = 1.0,
        delta: float = 1e-5,
        mechanism: Mechanism = "gaussian",
        duration_sensitivity: float = 3600.0,
        seed: int | None = None,
        accountant: PrivacyAccountant | None = None,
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
        self._rng = np.random.default_rng(seed)
        self.accountant = accountant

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
        if delt <= 0 or delt >= 1:
            raise ValueError("gaussian delta must be in (0, 1)")
        return float(sensitivity) * math.sqrt(2.0 * math.log(1.25 / delt)) / eps

    def noise(self, sensitivity: float, epsilon: float | None = None) -> float:
        if sensitivity < 0:
            raise ValueError("sensitivity must be >= 0")
        if sensitivity == 0:
            return 0.0
        if self.mechanism == "laplace":
            scale = self.laplace_scale(sensitivity, epsilon)
            return float(self._rng.laplace(0.0, scale))
        sigma = self.gaussian_sigma(sensitivity, epsilon)
        return float(self._rng.normal(0.0, sigma))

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

    def privatize_mapping(
        self,
        payload: Mapping[str, Any],
        *,
        count_sensitivity: float = 1.0,
    ) -> dict[str, Any]:
        """Return a copy of ``payload`` with numeric aggregates noised."""
        result: dict[str, Any] = {}
        for key, value in payload.items():
            result[key] = self._privatize_value(key, value, count_sensitivity)
        return result

    def _privatize_value(self, key: str, value: Any, count_sensitivity: float) -> Any:
        if key in SKIP_KEYS:
            return value
        if isinstance(value, Mapping):
            return self.privatize_mapping(value, count_sensitivity=count_sensitivity)
        if isinstance(value, list):
            return [
                self.privatize_mapping(item, count_sensitivity=count_sensitivity)
                if isinstance(item, Mapping)
                else item
                for item in value
            ]
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return self._privatize_number(key, float(value), count_sensitivity)
        return value

    def _privatize_number(self, key: str, value: float, count_sensitivity: float) -> float:
        lowered = key.lower()
        if lowered in COUNT_KEYS or lowered.endswith("_events") or lowered.endswith("_count"):
            noised = self.privatize(value, count_sensitivity, clip_min=0.0)
            return float(round(noised))
        if lowered.endswith("_pct") or "utilization" in lowered:
            noised = self.privatize(value, 100.0, clip_min=0.0)
            return float(min(100.0, round(noised, 2)))
        if lowered.endswith("_s") or "dwell" in lowered or "duration" in lowered:
            noised = self.privatize(value, self.duration_sensitivity, clip_min=0.0)
            return float(round(noised, 3))
        noised = self.privatize(value, max(1.0, abs(value) + 1.0), clip_min=None)
        return float(noised)


def wrap_private_export(
    payload: Mapping[str, Any],
    engine: DifferentialPrivacy | None,
    *,
    enabled: bool,
) -> dict[str, Any]:
    """Apply DP to an aggregate export and attach a public budget stamp."""
    body: dict[str, Any]
    if not enabled or engine is None:
        body = dict(payload)
        body["differential_privacy"] = {"enabled": False}
        return body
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
    return body
