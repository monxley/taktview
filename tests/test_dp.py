from __future__ import annotations

import numpy as np
import pytest

from taktview.dp import (
    DifferentialPrivacy,
    PrivacyAccountant,
    PrivacyBudgetExceeded,
    wrap_private_export,
)


def test_laplace_scale_matches_sensitivity_over_epsilon() -> None:
    engine = DifferentialPrivacy(epsilon=2.0, delta=0.0, mechanism="laplace", seed=1)
    assert engine.laplace_scale(4.0) == 2.0


def test_gaussian_sigma_matches_analytic_formula() -> None:
    engine = DifferentialPrivacy(epsilon=1.0, delta=1e-5, mechanism="gaussian", seed=1)
    sigma = engine.gaussian_sigma(1.0)
    classical = 1.0 * np.sqrt(2.0 * np.log(1.25 / 1e-5)) / 1.0
    assert sigma > 0
    # Analytic calibration is valid for all epsilon > 0 and stays near the classical
    # bound at epsilon = 1.
    assert abs(sigma - classical) / classical < 0.35


def test_privacy_budget_is_enforced() -> None:
    accountant = PrivacyAccountant(epsilon=2.0, delta=1e-4)
    engine = DifferentialPrivacy(
        epsilon=1.0,
        delta=1e-5,
        mechanism="gaussian",
        seed=0,
        accountant=accountant,
    )
    wrap_private_export({"visits": 4, "total_dwell_s": 12.0}, engine, enabled=True)
    wrap_private_export({"visits": 4, "total_dwell_s": 12.0}, engine, enabled=True)
    with pytest.raises(PrivacyBudgetExceeded):
        wrap_private_export({"visits": 4, "total_dwell_s": 12.0}, engine, enabled=True)
    assert accountant.remaining_epsilon() == pytest.approx(0.0)


def test_utility_improves_with_larger_epsilon() -> None:
    truth = 40.0
    trials = 400
    errors: dict[float, float] = {}
    for epsilon in (0.4, 2.0, 8.0):
        engine = DifferentialPrivacy(epsilon=epsilon, delta=0.0, mechanism="laplace", seed=7)
        samples = [engine.privatize(truth, sensitivity=1.0, clip_min=None) for _ in range(trials)]
        errors[epsilon] = float(np.mean(np.abs(np.asarray(samples) - truth)))
    assert errors[8.0] < errors[2.0] < errors[0.4]
    # Laplace MAE is scale = Δ/ε. Allow a generous statistical band.
    assert errors[8.0] < 0.4
    assert errors[0.4] > 1.0


def test_gaussian_utility_and_non_negative_counts() -> None:
    engine = DifferentialPrivacy(epsilon=4.0, delta=1e-5, mechanism="gaussian", seed=3)
    samples = [engine.privatize(25.0, sensitivity=1.0) for _ in range(300)]
    mae = float(np.mean(np.abs(np.asarray(samples) - 25.0)))
    assert mae < 4.0
    assert all(value >= 0.0 for value in samples)


def test_aggregate_export_keeps_station_ids_and_noises_counts() -> None:
    engine = DifferentialPrivacy(epsilon=0.5, delta=0.0, mechanism="laplace", seed=11)
    payload = {
        "stations": [
            {
                "station_id": "station-a",
                "visits": 10,
                "total_dwell_s": 30.0,
                "utilization_pct": 55.0,
            }
        ],
        "totals": {"visits": 10, "total_dwell_s": 30.0},
    }
    private = wrap_private_export(payload, engine, enabled=True)
    assert private["stations"][0]["station_id"] == "station-a"
    assert private["differential_privacy"]["enabled"] is True
    assert private["differential_privacy"]["mechanism"] == "laplace"
    # With ε=0.5 the released count is unlikely to stay exactly 10 across fields,
    # but the export must remain numeric and non-negative.
    assert private["stations"][0]["visits"] >= 0
    assert private["totals"]["total_dwell_s"] >= 0


def test_disabled_dp_leaves_aggregates_unchanged() -> None:
    payload = {"visits": 3, "total_dwell_s": 9.5}
    body = wrap_private_export(payload, None, enabled=False)
    assert body["visits"] == 3
    assert body["total_dwell_s"] == 9.5
    assert body["differential_privacy"]["enabled"] is False
