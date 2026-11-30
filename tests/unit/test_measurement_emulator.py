"""Unit tests for deterministic measurement emulator."""

from pistonsense.contracts import ProvenanceCategory, QualityStatus
from pistonsense.emulation import EmulatorConfig, generate_emulated_stream


def test_emulator_is_deterministic_and_preserves_missing_stale_none() -> None:
    cfg = EmulatorConfig(
        seed=123,
        num_steps=6,
        missing_step_indices=(2,),
        stale_step_indices=(4,),
    )
    run_a = generate_emulated_stream(cfg)
    run_b = generate_emulated_stream(cfg)

    assert len(run_a) == 6
    vals_a = [m.value for st in run_a for m in st.measurements if m.signal_id == "engine_rpm"]
    vals_b = [m.value for st in run_b for m in st.measurements if m.signal_id == "engine_rpm"]
    assert vals_a == vals_b

    for st in run_a:
        for m in st.measurements:
            assert m.provenance == ProvenanceCategory.EMULATED

    cht_step_2 = [m for m in run_a[2].measurements if m.signal_id == "cht_deg_c"][0]
    assert cht_step_2.quality == QualityStatus.MISSING
    assert cht_step_2.value is None

    cht_step_4 = [m for m in run_a[4].measurements if m.signal_id == "cht_deg_c"][0]
    assert cht_step_4.quality == QualityStatus.STALE
    assert cht_step_4.value is None