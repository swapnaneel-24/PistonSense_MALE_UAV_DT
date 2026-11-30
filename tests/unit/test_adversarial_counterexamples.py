"""Adversarial counterexample regression tests across B-02 through B-08."""

import hashlib
import json
from pathlib import Path

import pytest

from pistonsense.adapters import load_and_map_session
from pistonsense.baselines import (
    compute_crest_factor,
    compute_rms,
    evaluate_causal_thermal_baseline,
)
from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    TimestampBundle,
)
from pistonsense.dataset import build_causal_windows
from pistonsense.integrity import SessionReplayEngine, assess_session_integrity, build_pilot_freeze_fixture_session
from pistonsense.preprocessing import (
    compute_dry_air_density_kg_m3,
    compute_mass_flux_proxy_kg_m2_s,
    select_causal_measurement,
)


def _obs(
    sig: str,
    val: float | None,
    unit: str,
    t_s: float,
    *,
    session_id: str = "s1",
    avail_s: float | None = None,
    clock_domain: str | None = None,
    mono_s: float | None = None,
) -> CanonicalMeasurement:
    return CanonicalMeasurement(
        signal_id=sig,
        value=val,
        unit=unit,
        provenance=ProvenanceCategory.NATIVE,
        quality=QualityStatus.VALID if val is not None else QualityStatus.MISSING,
        timestamps=TimestampBundle(
            source_time_s=t_s,
            mono_elapsed_s=mono_s,
            clock_domain=clock_domain,
            available_time_s=t_s if avail_s is None else avail_s,
        ),
        source_id="src",
        session_id=session_id,
    )


def test_environmental_counterexamples_rejected() -> None:
    map_obs = _obs("manifold_pressure_kpa", 95.0, "kPa", 1.0)
    oat_obs = _obs("oat_deg_c", 15.0, "deg_C", 1.0)
    with pytest.raises(ValueError):
        compute_dry_air_density_kg_m3(
            map_obs,
            oat_obs,
            target_time_s=1.0,
            session_id="s1",
            pressure_semantics_verified=True,
        )

    p_other_sess = _obs("atmospheric_pressure_kpa", 101.3, "kPa", 1.0, session_id="s2")
    with pytest.raises(ValueError):
        compute_dry_air_density_kg_m3(
            p_other_sess,
            oat_obs,
            target_time_s=1.0,
            session_id="s1",
            pressure_semantics_verified=True,
        )

    ias_obs = _obs("indicated_airspeed_m_s", 45.0, "m/s", 1.0)
    rho_obs = _obs("air_density_kg_m3", 1.225, "kg/m^3", 1.0)
    with pytest.raises(ValueError):
        compute_mass_flux_proxy_kg_m2_s(rho_obs, ias_obs, target_time_s=1.0, session_id="s1")


def test_clock_domain_isolation_and_post_decision_availability() -> None:
    obs_mono_only = _obs("oat_deg_c", 12.0, "deg_C", 100.0, mono_s=5.0)
    picked_mono = select_causal_measurement(
        [obs_mono_only],
        signal_id="oat_deg_c",
        target_time_s=10.0,
        max_age_s=6.0,
        clock_domain="mono_elapsed_s",
    )
    assert picked_mono is not None

    # Delayed availability (observed at t=0.5, available at t=2.0) excluded from [0.0, 1.0] window
    delayed = _obs("cht_deg_c", 190.0, "deg_C", 0.5, avail_s=2.0)
    on_time = _obs("cht_deg_c", 185.0, "deg_C", 0.0, avail_s=0.0)
    wins = build_causal_windows("s1", [on_time, delayed], window_duration_s=1.0, step_s=1.0, end_time_s=1.0)
    assert len(wins) == 1
    assert len(wins[0].measurements) == 1
    assert wins[0].measurements[0].value == 185.0


def test_causal_replay_does_not_leak_future_stall_before_threshold(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    # In fixture, sim_time repeats 121.72138 starting at row 6 (mono=1.50); with stall_threshold_s=1.0,
    # elapsed repeat reaches 1.0 s at row 10 (mono=2.50).
    causal_frames = list(SessionReplayEngine(sdir, replay_mode="causal", stall_threshold_s=1.0).frames())
    assert causal_frames[6].measurements[0].quality == QualityStatus.VALID
    assert causal_frames[10].measurements[0].quality == QualityStatus.STALE
    assert causal_frames[10].measurements[0].value is None

    offline_frames = list(SessionReplayEngine(sdir, replay_mode="offline_cleaned", stall_threshold_s=1.0).frames())
    assert offline_frames[6].measurements[0].quality == QualityStatus.STALE


def test_manifest_checksum_binding_and_unknown_provenance(tmp_path: Path) -> None:
    sdir = tmp_path / "bad_manifest"
    sdir.mkdir()
    real_csv = sdir / "raw_telemetry.csv"
    decoy_csv = sdir / "decoy.csv"
    real_csv.write_text("sample_idx,mono_elapsed_s,sim_time_raw\n0,0.0,1.0\n", encoding="utf-8")
    decoy_csv.write_text("sample_idx,mono_elapsed_s,sim_time_raw\n0,0.0,2.0\n", encoding="utf-8")

    manifest = {
        "session_id": "bad_manifest",
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "artifacts": {
            "raw_telemetry_csv": {
                "path": "decoy.csv",
                "sha256": hashlib.sha256(decoy_csv.read_bytes()).hexdigest(),
            }
        },
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    rep = assess_session_integrity(sdir)
    assert rep.checksum_status["raw_telemetry_csv"] is False
    assert rep.task_eligibility["replay_testing"] is False

    # Unknown provenance must raise ValueError instead of promoting to NATIVE
    manifest["provenance_category"] = "MYSTERY_UNVERIFIED_SOURCE"
    (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        load_and_map_session(sdir)


def test_thermal_future_history_and_mechanical_overflow_guards() -> None:
    with pytest.raises(ValueError):
        evaluate_causal_thermal_baseline(
            time_s=1.0,
            cht_obs=_obs("cht_deg_c", 190.0, "deg_C", 1.0),
            oat_obs=_obs("oat_deg_c", 15.0, "deg_C", 1.0),
            map_kpa_obs=_obs("manifold_pressure_kpa", 95.0, "kPa", 1.0),
            rpm_obs=_obs("engine_rpm", 2400.0, "rpm", 1.0),
            prior_cht_obs=[_obs("cht_deg_c", 190.0, "deg_C", 1.0)],
        )

    huge = 1e200
    rms_huge = compute_rms([huge, -huge])
    assert rms_huge is not None and abs(rms_huge - huge) / huge < 1e-12

    with pytest.raises(ValueError):
        compute_crest_factor([1.0, 2.0], eps=-1e-6)