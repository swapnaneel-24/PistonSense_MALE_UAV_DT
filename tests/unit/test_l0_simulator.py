from __future__ import annotations

import json
from pathlib import Path

from l0_sim.contract_adapter import load_l0_observations_as_measurements
from l0_sim.generator import L0ScenarioConfig, run_l0_simulation
from l0_sim.pipeline_smoke import run_l0_to_gcs_smoke
from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus


def test_l0_determinism_and_manifest_hashes(tmp_path: Path) -> None:
    cfg = L0ScenarioConfig(
        scenario_id="l0_test_001",
        scenario_family="reduced_order_reference",
        lineage_id="lineage_test_a",
        random_seed=123,
        duration_sec=5.0,
        dt_sec=0.5,
    )
    run_a = run_l0_simulation(cfg, tmp_path)
    hash_a_obs = json.loads((run_a / "manifest.json").read_text(encoding="utf-8"))["artifacts"]["observations.json"]["sha256"]
    hash_a_truth = json.loads((run_a / "manifest.json").read_text(encoding="utf-8"))["artifacts"]["reference_truth.json"]["sha256"]

    run_b = run_l0_simulation(cfg, tmp_path)
    hash_b_obs = json.loads((run_b / "manifest.json").read_text(encoding="utf-8"))["artifacts"]["observations.json"]["sha256"]
    hash_b_truth = json.loads((run_b / "manifest.json").read_text(encoding="utf-8"))["artifacts"]["reference_truth.json"]["sha256"]

    assert run_a == run_b
    assert hash_a_obs == hash_b_obs
    assert hash_a_truth == hash_b_truth


def test_l0_schema_timestamps_and_truth_separation(tmp_path: Path) -> None:
    cfg = L0ScenarioConfig(
        scenario_id="l0_test_002",
        scenario_family="reduced_order_reference",
        lineage_id="lineage_test_b",
        random_seed=7,
        duration_sec=2.0,
        dt_sec=0.5,
        endpoint_cycles=100,
    )
    run_dir = run_l0_simulation(cfg, tmp_path)
    obs_rows = json.loads((run_dir / "observations.json").read_text(encoding="utf-8"))
    truth_rows = json.loads((run_dir / "reference_truth.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))

    expected_steps = int(cfg.duration_sec / cfg.dt_sec) + 1
    assert len(obs_rows) == expected_steps
    assert len(truth_rows) == expected_steps

    required_obs_keys = {
        "step",
        "t_sec",
        "regime",
        "rpm",
        "crank_angle_deg",
        "temp_fast_c",
        "temp_slow_c",
        "vib_order_composite",
    }
    for idx, row in enumerate(obs_rows):
        assert required_obs_keys.issubset(row.keys())
        assert row["step"] == idx
        assert row["t_sec"] == round(idx * cfg.dt_sec, 6)
        if idx > 0:
            assert obs_rows[idx]["t_sec"] > obs_rows[idx - 1]["t_sec"]

    assert truth_rows[0]["rul_sim_cycles"] == 100
    assert truth_rows[-1]["rul_sim_cycles"] < 100
    assert manifest["governance_flags"] == {
        "observational_only": True,
        "physical_engine_validated": False,
        "control_authority": "NONE",
    }


def test_l0_adapter_and_edge_gcs_smoke(tmp_path: Path) -> None:
    cfg = L0ScenarioConfig(
        scenario_id="l0_test_003",
        scenario_family="reduced_order_reference",
        lineage_id="lineage_test_c",
        random_seed=99,
        duration_sec=3.0,
        dt_sec=0.5,
    )
    run_dir = run_l0_simulation(cfg, tmp_path)

    # Corrupt reference_truth.json to prove adapter/smoke never depend on it
    (run_dir / "reference_truth.json").write_text("{invalid json", encoding="utf-8")

    measurements = load_l0_observations_as_measurements(run_dir)
    assert len(measurements) > 0
    assert all(isinstance(m, CanonicalMeasurement) for m in measurements)
    assert all(m.provenance == ProvenanceCategory.EMULATED for m in measurements)
    assert all(m.quality == QualityStatus.VALID for m in measurements)

    md = run_l0_to_gcs_smoke(run_dir)
    assert "# GCS Observational Digest" in md
    assert "`True`" in md
    assert "`False`" in md
