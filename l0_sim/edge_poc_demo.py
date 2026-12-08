from __future__ import annotations

import json
from pathlib import Path

from l0_sim.benchmark import benchmark_edge_pipeline, save_benchmark_report
from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset
from l0_sim.edge_pipeline import run_edge_model_fusion_pipeline
from l0_sim.transport import (
    LoopbackCanBus,
    LoopbackMqttBroker,
    publish_edge_fusion_over_transport,
)


def main() -> None:
    work_root = Path("outputs/edge_poc_demo")
    ds_cfg = DatasetBuildConfig(
        dataset_id="edge_poc_demo_ds",
        base_seed=42,
        num_lineages=4,
        duration_sec=3.0,
        dt_sec=0.25,
        waveform_windows_per_lineage=4,
        waveform_sample_rate_hz=1000.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, work_root)
    fusion = run_edge_model_fusion_pipeline(
        dataset_dir=ds_dir,
        session_id="edge_poc_demo_session",
    )

    can_bus = LoopbackCanBus(channel="vcan0")
    mqtt_broker = LoopbackMqttBroker()
    topic = "pistonsense/edge/ENG01/health"
    pkt = publish_edge_fusion_over_transport(
        fusion=fusion,
        can_bus=can_bus,
        mqtt_broker=mqtt_broker,
        mqtt_topic=topic,
        timestamp_s=3.0,
    )

    bench = benchmark_edge_pipeline(
        dataset_dir=ds_dir,
        session_id="edge_poc_demo_bench",
        runs=3,
    )
    bench_path = save_benchmark_report(bench, work_root / "benchmark_report.json")

    print("=== FUSED EDGE STATUS ===")
    print(json.dumps({
        "session_id": fusion.session_id,
        "fused_advisory_level": fusion.fused_advisory_level,
        "mechanical_predicted_classes": fusion.mechanical_predicted_classes,
        "mechanical_max_confidence": fusion.mechanical_max_confidence,
        "max_abs_thermal_residual_deg_c": fusion.max_abs_thermal_residual_deg_c,
        "mqtt_topic": topic,
        "mqtt_packets_published": len(mqtt_broker.read_packets(topic)),
        "can_frames_sent": len(can_bus.recv_all()),
        "packet_guards": {
            "observational_only": pkt.observational_only,
            "physical_engine_validated": pkt.physical_engine_validated,
            "control_authority": pkt.control_authority,
        },
        "benchmark": json.loads(bench_path.read_text(encoding="utf-8")),
    }, indent=2))
    print("\n" + fusion.digest_markdown)


if __name__ == "__main__":
    main()
