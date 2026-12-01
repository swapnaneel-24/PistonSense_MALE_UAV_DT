"""Slice 1 regression tests for source vs. availability clock domains and thermal boundaries."""

from pathlib import Path
import pytest

from pistonsense.adapters.xp12_raw_adapter import load_and_map_session
from pistonsense.baselines import evaluate_causal_thermal_baseline
from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus, TimestampBundle
from pistonsense.contracts.measurement import check_temporal_eligibility
from pistonsense.integrity import build_pilot_freeze_fixture_session
from pistonsense.pipeline import run_offline_session_audit


def _m(
    sig: str,
    val: float | None,
    unit: str,
    ts: TimestampBundle,
    q: QualityStatus = QualityStatus.VALID,
    session_id: str = "dom_s1",
) -> CanonicalMeasurement:
    return CanonicalMeasurement(
        signal_id=sig,
        value=val if q == QualityStatus.VALID else None,
        unit=unit,
        provenance=ProvenanceCategory.EMULATED,
        quality=q,
        timestamps=ts,
        source_id="emu",
        session_id=session_id,
    )


def test_independent_clock_origins_and_availability_gating() -> None:
    ok_high_sim, q_high, _ = check_temporal_eligibility(
        timestamps=TimestampBundle(
            source_time_s=121.0,
            mono_elapsed_s=6.0,
            clock_domain="source_time_s",
            availability_clock_domain="source_time_s",
            available_time_s=121.0,
        ),
        observation_clock_domain="source_time_s",
        target_time_s=121.0,
        decision_time_s=121.0,
        availability_clock_domain="source_time_s",
    )
    assert ok_high_sim is True and q_high == QualityStatus.VALID

    ok_low_sim, q_low, _ = check_temporal_eligibility(
        timestamps=TimestampBundle(
            source_time_s=4.0,
            mono_elapsed_s=150.0,
            clock_domain="source_time_s",
        ),
        observation_clock_domain="source_time_s",
        target_time_s=5.0,
    )
    assert ok_low_sim is True and q_low == QualityStatus.VALID

    delayed_ts = TimestampBundle(
        source_time_s=9.5,
        clock_domain="source_time_s",
        availability_clock_domain="source_time_s",
        available_time_s=12.0,
    )
    ok_early, q_early, _ = check_temporal_eligibility(
        timestamps=delayed_ts,
        observation_clock_domain="source_time_s",
        target_time_s=10.0,
        decision_time_s=10.0,
        availability_clock_domain="source_time_s",
    )
    assert ok_early is False and q_early == QualityStatus.MISSING

    ok_later, q_later, _ = check_temporal_eligibility(
        timestamps=delayed_ts,
        observation_clock_domain="source_time_s",
        target_time_s=12.0,
        decision_time_s=12.0,
        availability_clock_domain="source_time_s",
    )
    assert ok_later is True and q_later == QualityStatus.VALID


def test_missing_timestamps_bad_domains_stale_future_and_overflow() -> None:
    ok_missing, q_missing, _ = check_temporal_eligibility(
        timestamps=TimestampBundle(mono_elapsed_s=50.0),
        observation_clock_domain="source_time_s",
        target_time_s=50.0,
    )
    assert ok_missing is False and q_missing == QualityStatus.MISSING

    with pytest.raises(ValueError):
        check_temporal_eligibility(
            timestamps=TimestampBundle(source_time_s=1.0),
            observation_clock_domain="unknown_clock",
            target_time_s=1.0,
        )

    with pytest.raises(ValueError):
        TimestampBundle(source_time_s=float("nan"))

    pt_stale = evaluate_causal_thermal_baseline(
        time_s=10.0,
        max_age_s=2.0,
        cht_obs=_m("cht_deg_c", 110.0, "deg_C", TimestampBundle(source_time_s=10.0)),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C", TimestampBundle(source_time_s=5.0)),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", TimestampBundle(source_time_s=10.0)),
        rpm_obs=_m("engine_rpm", 2200.0, "rpm", TimestampBundle(source_time_s=10.0)),
    )
    assert pt_stale.prediction_quality == QualityStatus.STALE
    assert pt_stale.residual_deg_c is None

    with pytest.raises(ValueError):
        evaluate_causal_thermal_baseline(
            time_s=10.0,
            cht_obs=_m("cht_deg_c", 110.0, "deg_C", TimestampBundle(source_time_s=11.0)),
            oat_obs=_m("oat_deg_c", 15.0, "deg_C", TimestampBundle(source_time_s=10.0)),
            map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", TimestampBundle(source_time_s=10.0)),
            rpm_obs=_m("engine_rpm", 2200.0, "rpm", TimestampBundle(source_time_s=10.0)),
        )

    with pytest.raises(ValueError):
        evaluate_causal_thermal_baseline(
            time_s=10.0,
            cht_obs=_m("cht_deg_c", 110.0, "deg_C", TimestampBundle(source_time_s=10.0)),
            oat_obs=_m("oat_deg_c", 15.0, "deg_C", TimestampBundle(source_time_s=10.0)),
            map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", TimestampBundle(source_time_s=10.0)),
            rpm_obs=_m("engine_rpm", 2200.0, "rpm", TimestampBundle(source_time_s=10.0)),
            prior_cht_obs=[_m("cht_deg_c", 105.0, "deg_C", TimestampBundle(source_time_s=10.0))],
        )

    pt_overflow = evaluate_causal_thermal_baseline(
        time_s=10.0,
        cht_obs=_m("cht_deg_c", 1.7e308, "deg_C", TimestampBundle(source_time_s=10.0)),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C", TimestampBundle(source_time_s=10.0)),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", TimestampBundle(source_time_s=10.0)),
        rpm_obs=_m("engine_rpm", 2200.0, "rpm", TimestampBundle(source_time_s=10.0)),
        prior_cht_obs=[_m("cht_deg_c", -1.7e308, "deg_C", TimestampBundle(source_time_s=9.0))],
    )
    assert pt_overflow.residual_deg_c is None
    assert pt_overflow.residual_quality == QualityStatus.INVALID


def test_metamorphic_source_time_shift_and_adapter_audit_integration(tmp_path: Path) -> None:
    shift = 500.0
    p_base = evaluate_causal_thermal_baseline(
        time_s=10.0,
        cht_obs=_m("cht_deg_c", 120.0, "deg_C", TimestampBundle(source_time_s=10.0)),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C", TimestampBundle(source_time_s=9.5)),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", TimestampBundle(source_time_s=10.0)),
        rpm_obs=_m("engine_rpm", 2200.0, "rpm", TimestampBundle(source_time_s=10.0)),
    )
    p_shifted = evaluate_causal_thermal_baseline(
        time_s=10.0 + shift,
        cht_obs=_m("cht_deg_c", 120.0, "deg_C", TimestampBundle(source_time_s=10.0 + shift)),
        oat_obs=_m("oat_deg_c", 15.0, "deg_C", TimestampBundle(source_time_s=9.5 + shift)),
        map_kpa_obs=_m("manifold_pressure_kpa", 95.0, "kPa", TimestampBundle(source_time_s=10.0 + shift)),
        rpm_obs=_m("engine_rpm", 2200.0, "rpm", TimestampBundle(source_time_s=10.0 + shift)),
    )
    assert p_base.residual_deg_c == p_shifted.residual_deg_c
    assert p_base.residual_quality == p_shifted.residual_quality

    sdir = build_pilot_freeze_fixture_session(tmp_path)
    mapped = load_and_map_session(sdir)
    assert len(mapped) > 0

    bundle = run_offline_session_audit(sdir, replay_mode="causal", stall_threshold_s=1.0)
    assert bundle.gcs_digest.observational_only is True
    assert bundle.gcs_digest.physical_engine_validated is False