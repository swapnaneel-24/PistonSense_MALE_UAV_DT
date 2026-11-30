"""Unit tests for Domain C observational Edge health-state aggregator."""

from pistonsense.baselines import evaluate_causal_thermal_baseline
from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus, TimestampBundle
from pistonsense.edge import EdgeAdvisoryConfig, EdgeHealthState, evaluate_edge_health_window


def _obs(sig: str, val: float | None, unit: str, t_s: float, q: QualityStatus = QualityStatus.VALID) -> CanonicalMeasurement:
    return CanonicalMeasurement(
        signal_id=sig,
        value=val if q == QualityStatus.VALID else None,
        unit=unit,
        provenance=ProvenanceCategory.EMULATED,
        quality=q,
        timestamps=TimestampBundle(source_time_s=t_s, available_time_s=t_s),
        source_id="emu",
        session_id="edge_s1",
    )


def test_edge_nominal_and_advisory_elevation() -> None:
    nominal_pts = [
        evaluate_causal_thermal_baseline(
            time_s=float(i),
            cht_obs=_obs("cht_deg_c", 105.0, "deg_C", float(i)),
            oat_obs=_obs("oat_deg_c", 15.0, "deg_C", float(i)),
            map_kpa_obs=_obs("manifold_pressure_kpa", 95.0, "kPa", float(i)),
            rpm_obs=_obs("engine_rpm", 2200.0, "rpm", float(i)),
        )
        for i in range(1, 4)
    ]
    nom_summary = evaluate_edge_health_window(session_id="edge_s1", thermal_points=nominal_pts)
    assert nom_summary.state == EdgeHealthState.NOMINAL
    assert nom_summary.observational_only is True
    assert nom_summary.physical_engine_validated is False

    elevated_pts = [
        evaluate_causal_thermal_baseline(
            time_s=float(i),
            cht_obs=_obs("cht_deg_c", 205.0, "deg_C", float(i)),
            oat_obs=_obs("oat_deg_c", 15.0, "deg_C", float(i)),
            map_kpa_obs=_obs("manifold_pressure_kpa", 95.0, "kPa", float(i)),
            rpm_obs=_obs("engine_rpm", 2200.0, "rpm", float(i)),
        )
        for i in range(1, 5)
    ]
    cfg = EdgeAdvisoryConfig(thermal_residual_warn_deg_c=20.0, consecutive_thermal_exceedances=3)
    elev_summary = evaluate_edge_health_window(session_id="edge_s1", thermal_points=elevated_pts, config=cfg)
    assert elev_summary.state == EdgeHealthState.ADVISORY_ELEVATED
    assert elev_summary.consecutive_residual_exceedances >= 3


def test_edge_degraded_quality_and_insufficient_data() -> None:
    empty_summary = evaluate_edge_health_window(session_id="edge_s1", thermal_points=[])
    assert empty_summary.state == EdgeHealthState.INSUFFICIENT_DATA

    mixed_pts = [
        evaluate_causal_thermal_baseline(
            time_s=1.0,
            cht_obs=_obs("cht_deg_c", 105.0, "deg_C", 1.0),
            oat_obs=_obs("oat_deg_c", 15.0, "deg_C", 1.0),
            map_kpa_obs=_obs("manifold_pressure_kpa", 95.0, "kPa", 1.0),
            rpm_obs=_obs("engine_rpm", 2200.0, "rpm", 1.0),
        ),
        evaluate_causal_thermal_baseline(
            time_s=2.0,
            cht_obs=_obs("cht_deg_c", None, "deg_C", 2.0, QualityStatus.MISSING),
            oat_obs=_obs("oat_deg_c", 15.0, "deg_C", 2.0),
            map_kpa_obs=_obs("manifold_pressure_kpa", 95.0, "kPa", 2.0),
            rpm_obs=_obs("engine_rpm", 2200.0, "rpm", 2.0),
        ),
        evaluate_causal_thermal_baseline(
            time_s=3.0,
            cht_obs=_obs("cht_deg_c", None, "deg_C", 3.0, QualityStatus.STALE),
            oat_obs=_obs("oat_deg_c", 15.0, "deg_C", 3.0),
            map_kpa_obs=_obs("manifold_pressure_kpa", 95.0, "kPa", 3.0),
            rpm_obs=_obs("engine_rpm", 2200.0, "rpm", 3.0),
        ),
    ]
    cfg = EdgeAdvisoryConfig(max_non_valid_fraction=0.5)
    deg_summary = evaluate_edge_health_window(session_id="edge_s1", thermal_points=mixed_pts, config=cfg)
    assert deg_summary.state == EdgeHealthState.DEGRADED_QUALITY
    assert deg_summary.non_valid_residual_count == 2