from __future__ import annotations

from pathlib import Path

from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset
from l0_sim.edge_pipeline import run_edge_model_fusion_pipeline
from l0_sim.transport import (
    LoopbackCanBus,
    LoopbackMqttBroker,
    publish_edge_fusion_over_transport,
)


def test_loopback_can_and_mqtt_transport(tmp_path: Path) -> None:
    ds_cfg = DatasetBuildConfig(
        dataset_id="ds_e9_transport",
        base_seed=91,
        num_lineages=4,
        duration_sec=2.5,
        dt_sec=0.5,
        waveform_windows_per_lineage=4,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, tmp_path)
    fusion = run_edge_model_fusion_pipeline(dataset_dir=ds_dir, session_id="e9_sess")

    can_bus = LoopbackCanBus(channel="vcan0")
    mqtt_broker = LoopbackMqttBroker()
    topic = "pistonsense/edge/ENG01/health"

    pkt = publish_edge_fusion_over_transport(
        fusion=fusion,
        can_bus=can_bus,
        mqtt_broker=mqtt_broker,
        mqtt_topic=topic,
        timestamp_s=12.5,
    )

    frames = can_bus.recv_all()
    assert len(frames) == 1
    assert frames[0].arbitration_id == 0x301

    received = mqtt_broker.read_packets(topic)
    assert len(received) == 1
    assert received[0] == pkt
    assert received[0].observational_only is True
    assert received[0].physical_engine_validated is False
    assert received[0].control_authority == "NONE"
