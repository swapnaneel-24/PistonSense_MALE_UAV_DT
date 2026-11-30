"""Deterministic synthetic measurement emulator for offline/SITL testing (Domain A support)."""

from pistonsense.emulation.stream_emulator import (
    EmulatedStep,
    EmulatorConfig,
    generate_emulated_stream,
)

__all__ = [
    "EmulatedStep",
    "EmulatorConfig",
    "generate_emulated_stream",
]