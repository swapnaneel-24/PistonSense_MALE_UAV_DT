from __future__ import annotations

import json
from pathlib import Path

from l0_sim.generator import L0ScenarioConfig, run_l0_simulation
from l0_sim.l1_disturbances import L1DisturbanceConfig, load_l0_with_l1_disturbance
from pistonsense.contracts import QualityStatus


def _make_l0_run(tmp_path: Path) -> Path:
    cfg = L0ScenarioConfig(
        scenario_id="l1_base",
        scenario_family="reduced_order_reference",
        lineage_id="lineage_l1",
        random_seed=42,
        duration_sec=3.0,
        dt_sec=0.5,
    )
    return run_l0_simulation(cfg, tmp_path)


def test_l1_modes_noise_bias_dropout_jitter_combined(tmp_path: Path) -> None:
    run_dir = _make_l0_run(tmp_path)

    # 1. Noise
    m_noise, _ = load_l0_with_l1_disturbance(
        run_dir,
        L1DisturbanceConfig(mode="noise", random_seed=11, rpm_noise_std=15.0, cht_noise_std=1.5),
    )
    m_noise_repeat, _ = load_l0_with_l1_disturbance(
        run_dir,
        L1DisturbanceConfig(mode="noise", random_seed=11, rpm_noise_std=15.0, cht_noise_std=1.5),
    )
    assert [m.value for m in m_noise] == [m.value for m in m_noise_repeat]

    # 2. Bias
    m_clean, _ = load_l0_with_l1_disturbance(run_dir, L1DisturbanceConfig(mode="none"))
    m_bias, _ = load_l0_with_l1_disturbance(
        run_dir,
        L1DisturbanceConfig(mode="bias", cht_bias_c=12.0),
    )
    clean_cht = [m.value for m in m_clean if m.signal_id == "cht_deg_c"]
    bias_cht = [m.value for m in m_bias if m.signal_id == "cht_deg_c"]
    assert all(abs((b - c) - 12.0) < 1e-4 for c, b in zip(clean_cht, bias_cht))

    # 3. Dropout (INV-09: MISSING must have value=None)
    m_drop, eff_drop = load_l0_with_l1_disturbance(
        run_dir,
        L1DisturbanceConfig(mode="dropout", dropout_cht_steps=(1, 3)),
    )
    dropped_chts = [m for m in m_drop if m.signal_id == "cht_deg_c" and m.timestamps.source_time_s in (0.5, 1.5)]
    assert len(dropped_chts) == 2
    assert all(m.quality == QualityStatus.MISSING and m.value is None for m in dropped_chts)
    assert sum(1 for e in eff_drop if e["cht_dropped_missing"]) == 2

    # 4. Jitter
    m_jit, eff_jit = load_l0_with_l1_disturbance(
        run_dir,
        L1DisturbanceConfig(mode="jitter", random_seed=21, time_jitter_std_s=0.05),
    )
    assert any(e["time_jitter_delta_s"] != 0.0 for e in eff_jit)
    assert any(m.timestamps.observed_time_s != m.timestamps.source_time_s for m in m_jit)

    # 5. Combined (truth file remains untouched)
    truth_before = (run_dir / "reference_truth.json").read_text(encoding="utf-8")
    m_comb, _ = load_l0_with_l1_disturbance(
        run_dir,
        L1DisturbanceConfig(
            mode="combined",
            random_seed=31,
            rpm_noise_std=10.0,
            cht_noise_std=1.0,
            cht_bias_c=5.0,
            dropout_cht_steps=(2,),
            time_jitter_std_s=0.03,
        ),
    )
    assert len(m_comb) == len(m_clean)
    assert (run_dir / "reference_truth.json").read_text(encoding="utf-8") == truth_before
