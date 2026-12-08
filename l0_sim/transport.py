from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import time
from typing import Any, Protocol

from l0_sim.edge_pipeline import EdgeFusionResult


@dataclass(frozen=True)
class CanFrameMessage:
    """Lightweight CAN-style frame abstraction (compatible with SocketCAN/vcan0 or loopback)."""

    arbitration_id: int
    data_hex: str
    timestamp_s: float
    interface: str = "loopback_vcan0"


@dataclass(frozen=True)
class EdgeTelemetryPacket:
    """Compact Edge-to-GCS health state payload (no raw waveform dump)."""

    session_id: str
    timestamp_s: float
    fused_advisory_level: str
    mechanical_predicted_classes: list[int]
    mechanical_max_confidence: float | None
    max_abs_thermal_residual_deg_c: float | None
    observational_only: bool = True
    physical_engine_validated: bool = False
    control_authority: str = "NONE"

    def to_json_bytes(self) -> bytes:
        return json.dumps(asdict(self), separators=(",", ":")).encode("utf-8")

    @classmethod
    def from_json_bytes(cls, raw: bytes) -> EdgeTelemetryPacket:
        obj = json.loads(raw.decode("utf-8"))
        return cls(
            session_id=str(obj["session_id"]),
            timestamp_s=float(obj["timestamp_s"]),
            fused_advisory_level=str(obj["fused_advisory_level"]),
            mechanical_predicted_classes=[int(x) for x in obj.get("mechanical_predicted_classes", [])],
            mechanical_max_confidence=obj.get("mechanical_max_confidence"),
            max_abs_thermal_residual_deg_c=obj.get("max_abs_thermal_residual_deg_c"),
            observational_only=bool(obj.get("observational_only", True)),
            physical_engine_validated=bool(obj.get("physical_engine_validated", False)),
            control_authority=str(obj.get("control_authority", "NONE")),
        )


class CanBusSender(Protocol):
    def send_frame(self, frame: CanFrameMessage) -> None:
        ...


class MqttPublisher(Protocol):
    def publish_packet(self, topic: str, packet: EdgeTelemetryPacket) -> None:
        ...


class LoopbackCanBus:
    """Deterministic in-memory CAN bus for cross-platform (Windows/Linux) unit & PoC testing."""

    def __init__(self, channel: str = "vcan0") -> None:
        self.channel = channel
        self.sent_frames: list[CanFrameMessage] = []

    def send_frame(self, frame: CanFrameMessage) -> None:
        self.sent_frames.append(
            CanFrameMessage(
                arbitration_id=frame.arbitration_id,
                data_hex=frame.data_hex,
                timestamp_s=frame.timestamp_s,
                interface=self.channel,
            )
        )

    def recv_all(self) -> list[CanFrameMessage]:
        return list(self.sent_frames)


class LoopbackMqttBroker:
    """Deterministic in-memory MQTT topic bus for testing without an external broker."""

    def __init__(self) -> None:
        self.messages_by_topic: dict[str, list[bytes]] = {}

    def publish_packet(self, topic: str, packet: EdgeTelemetryPacket) -> None:
        self.messages_by_topic.setdefault(topic, []).append(packet.to_json_bytes())

    def read_packets(self, topic: str) -> list[EdgeTelemetryPacket]:
        return [EdgeTelemetryPacket.from_json_bytes(b) for b in self.messages_by_topic.get(topic, [])]


def build_telemetry_packet(fusion: EdgeFusionResult, *, timestamp_s: float | None = None) -> EdgeTelemetryPacket:
    ts = float(timestamp_s) if timestamp_s is not None else round(time.time(), 3)
    return EdgeTelemetryPacket(
        session_id=fusion.session_id,
        timestamp_s=ts,
        fused_advisory_level=fusion.fused_advisory_level,
        mechanical_predicted_classes=list(fusion.mechanical_predicted_classes),
        mechanical_max_confidence=fusion.mechanical_max_confidence,
        max_abs_thermal_residual_deg_c=fusion.max_abs_thermal_residual_deg_c,
        observational_only=True,
        physical_engine_validated=False,
        control_authority="NONE",
    )


def publish_edge_fusion_over_transport(
    *,
    fusion: EdgeFusionResult,
    can_bus: CanBusSender,
    mqtt_broker: MqttPublisher,
    mqtt_topic: str = "pistonsense/edge/ENG01/health",
    can_arb_id: int = 0x301,
    timestamp_s: float = 0.0,
) -> EdgeTelemetryPacket:
    """Emit a compact CAN status frame and publish the compressed JSON packet over MQTT."""
    packet = build_telemetry_packet(fusion, timestamp_s=timestamp_s)
    payload_bytes = packet.to_json_bytes()
    # Compact 8-byte summary frame (e.g., byte 0 = mech class count, byte 1 = advisory code)
    level_map = {"NOMINAL": 0, "ADVISORY_ELEVATED": 1, "DEGRADED_QUALITY": 2, "INSUFFICIENT_DATA": 3}
    lvl_code = level_map.get(packet.fused_advisory_level, 9)
    mech_cnt = min(255, len(packet.mechanical_predicted_classes))
    compact_hex = f"{lvl_code:02x}{mech_cnt:02x}{len(payload_bytes) & 0xFFFF:04x}"

    can_bus.send_frame(
        CanFrameMessage(
            arbitration_id=can_arb_id,
            data_hex=compact_hex,
            timestamp_s=timestamp_s,
            interface="vcan0",
        )
    )
    mqtt_broker.publish_packet(mqtt_topic, packet)
    return packet
