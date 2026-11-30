"""Unit tests for B-07 / B-08 baseline thermal and mechanical helpers."""

import pytest

from pistonsense.baselines import (
    compute_crest_factor,
    compute_rms,
    evaluate_causal_thermal_baseline,
    gearbox_order_ratios,
)
from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
)


def _m(
    sig: str,
    val: float | None,
    unit: str,
    t_s: float = 1.0,
    q: QualityStatus = QualityStatus.VALID,
    session_id: str = "s1",
) -> CanonicalMeasurement:
    return CanonicalMeasurement(
        signal_id=sig,
        value=val if q == QualityStatus.VALID else None,
        unit=unit,
        provenance=ProvenanceCategory.EMULATED,
        quality=q,
        timestamps=TimestampBundle(source_time_s=t_s, available_time_s=t_s),
        source_id="emu",
        session_id=session_id,
    )


def test_thermal_baseline_causal_and_no_target_leakage() -> None:
    pt = evaluate_causal_thermal_baseline(
        time_s=1.0,
        cht_obs=_m("cht_deg_c", 195.0, "deg_C", t_s=1.0),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C", t_s=1.0),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", t_s=1.0),
        rpm_obs=_m("engine_rpm", 2400.0, "rpm", t_s=1.0),
        prior_cht_obs=[
            _m("cht_deg_c", 185.0, "deg_C", t_s=0.5),
            _m("cht_deg_c", 187.0, "deg_C", t_s=0.75),
        ],
    )
    assert pt.prediction_quality == QualityStatus.VALID
    assert pt.observed_quality == QualityStatus.VALID
    assert pt.residual_quality == QualityStatus.VALID
    assert pt.expected_cht_deg_c is not None
    assert pt.residual_deg_c is not None

    # Missing observed CHT keeps prediction VALID while suppressing residual
    pt_missing_cht = evaluate_causal_thermal_baseline(
        time_s=2.0,
        cht_obs=_m("cht_deg_c", None, "deg_C", t_s=2.0, q=QualityStatus.MISSING),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C", t_s=2.0),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", t_s=2.0),
        rpm_obs=_m("engine_rpm", 2400.0, "rpm", t_s=2.0),
    )
    assert pt_missing_cht.prediction_quality == QualityStatus.VALID
    assert pt_missing_cht.observed_quality == QualityStatus.MISSING
    assert pt_missing_cht.residual_quality == QualityStatus.MISSING
    assert pt_missing_cht.residual_deg_c is None


def test_mechanical_helpers_and_shaft_reference_gate() -> None:
    rms = compute_rms([1.0, -1.0, 1.0, -1.0])
    assert rms is not None and abs(rms - 1.0) < 1e-9
    cf = compute_crest_factor([2.0, 0.0, 0.0, 0.0])
    assert cf is not None and cf > 1.0
    assert compute_crest_factor([0.0, 0.0]) is None

    assert (
        gearbox_order_ratios(
            gear_ratio_crank_to_prop=2.43,
            blade_count=2,
            input_shaft_reference=ShaftReference.UNSPECIFIED,
        )
        is None
    )
    orders_crank = gearbox_order_ratios(
        gear_ratio_crank_to_prop=2.43,
        blade_count=2,
        input_shaft_reference=ShaftReference.CRANKSHAFT,
    )
    assert orders_crank is not None
    assert abs(orders_crank["prop_shaft_order_wrt_crank"] - (1.0 / 2.43)) < 1e-9

    orders_prop = gearbox_order_ratios(
        gear_ratio_crank_to_prop=2.43,
        blade_count=2,
        input_shaft_reference=ShaftReference.PROPELLER,
    )
    assert orders_prop is not None
    assert abs(orders_prop["crank_order_wrt_input_shaft"] - 2.43) < 1e-9