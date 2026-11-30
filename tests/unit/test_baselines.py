"""Unit tests for B-07 / B-08 baseline thermal and mechanical helpers."""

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


def _m(sig: str, val: float | None, unit: str, q: QualityStatus = QualityStatus.VALID) -> CanonicalMeasurement:
    return CanonicalMeasurement(
        signal_id=sig,
        value=val if q == QualityStatus.VALID else None,
        unit=unit,
        provenance=ProvenanceCategory.EMULATED,
        quality=q,
        timestamps=TimestampBundle(source_time_s=1.0),
        source_id="emu",
        session_id="s1",
    )


def test_thermal_baseline_causal_and_no_target_leakage() -> None:
    pt = evaluate_causal_thermal_baseline(
        time_s=1.0,
        cht_obs=_m("cht_deg_c", 195.0, "deg_C"),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C"),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa"),
        rpm_obs=_m("engine_rpm", 2400.0, "rpm"),
        prior_cht_vals=[185.0, 187.0],
    )
    assert pt.quality == QualityStatus.VALID
    assert pt.expected_cht_deg_c is not None
    assert pt.residual_deg_c is not None

    # Missing observed CHT must not fabricate residual
    pt_missing_cht = evaluate_causal_thermal_baseline(
        time_s=2.0,
        cht_obs=_m("cht_deg_c", None, "deg_C", QualityStatus.MISSING),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C"),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa"),
        rpm_obs=_m("engine_rpm", 2400.0, "rpm"),
    )
    assert pt_missing_cht.quality == QualityStatus.MISSING
    assert pt_missing_cht.residual_deg_c is None


def test_mechanical_helpers_and_shaft_reference_gate() -> None:
    rms = compute_rms([1.0, -1.0, 1.0, -1.0])
    assert rms is not None and abs(rms - 1.0) < 1e-9
    cf = compute_crest_factor([2.0, 0.0, 0.0, 0.0])
    assert cf is not None and cf > 1.0
    assert compute_crest_factor([0.0, 0.0]) is None

    assert gearbox_order_ratios(shaft_reference=ShaftReference.UNSPECIFIED) is None
    orders = gearbox_order_ratios(
        gear_ratio_crank_to_prop=2.43,
        blade_count=2,
        shaft_reference=ShaftReference.CRANKSHAFT,
    )
    assert orders is not None
    assert abs(orders["prop_shaft_order_wrt_crank"] - (1.0 / 2.43)) < 1e-9