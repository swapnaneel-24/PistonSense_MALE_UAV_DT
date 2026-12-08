from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time
import tracemalloc

from l0_sim.edge_pipeline import run_edge_model_fusion_pipeline
from l0_sim.transport import (
    LoopbackCanBus,
    LoopbackMqttBroker,
    publish_edge_fusion_over_transport,
)


@dataclass(frozen=True)
class EdgeBenchmarkReport:
    """Resource and latency benchmark summary for the Edge PoC pipeline."""

    session_id: str
    runs: int
    mean_latency_ms: float
    max_latency_ms: float
    mean_cpu_time_ms: float
    peak_memory_kib: float
    fused_advisory_level: str
    observational_only: bool = True
    physical_engine_validated: bool = False
    control_authority: str = "NONE"


def benchmark_edge_pipeline(
    *,
    dataset_dir: Path,
    session_id: str = "edge_poc_e10_bench",
    runs: int = 3,
) -> EdgeBenchmarkReport:
    """Measure end-to-end Edge pipeline + transport latency, CPU time, and peak memory."""
    if runs <= 0:
        raise ValueError("runs must be a positive integer")

    latencies_ms: list[float] = []
    cpu_times_ms: list[float] = []
    peak_bytes = 0
    last_level = "NOMINAL"

    for idx in range(runs):
        tracemalloc.start()
        t0_perf = time.perf_counter()
        t0_cpu = time.process_time()

        fusion = run_edge_model_fusion_pipeline(
            dataset_dir=dataset_dir,
            session_id=f"{session_id}_r{idx}",
        )
        can_bus = LoopbackCanBus(channel="vcan0")
        mqtt_broker = LoopbackMqttBroker()
        publish_edge_fusion_over_transport(
            fusion=fusion,
            can_bus=can_bus,
            mqtt_broker=mqtt_broker,
            timestamp_s=float(idx),
        )

        dt_cpu_ms = (time.process_time() - t0_cpu) * 1000.0
        dt_perf_ms = (time.perf_counter() - t0_perf) * 1000.0
        _, run_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        latencies_ms.append(dt_perf_ms)
        cpu_times_ms.append(dt_cpu_ms)
        peak_bytes = max(peak_bytes, int(run_peak))
        last_level = fusion.fused_advisory_level

    return EdgeBenchmarkReport(
        session_id=session_id,
        runs=runs,
        mean_latency_ms=round(sum(latencies_ms) / len(latencies_ms), 3),
        max_latency_ms=round(max(latencies_ms), 3),
        mean_cpu_time_ms=round(sum(cpu_times_ms) / len(cpu_times_ms), 3),
        peak_memory_kib=round(peak_bytes / 1024.0, 2),
        fused_advisory_level=last_level,
        observational_only=True,
        physical_engine_validated=False,
        control_authority="NONE",
    )


def save_benchmark_report(report: EdgeBenchmarkReport, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    return out_path
