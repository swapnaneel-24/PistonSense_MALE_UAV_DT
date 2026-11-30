"""Deterministic synthetic measurement emulator for offline/SITL testing (Domain A support)."""

from pistonsense.emulation.stream_emulator import (
    EmulatedStep,
    EmulatorConfig,
    RuntimeEmulatedStream,
    generate_emulated_stream,
    iter_runtime_measurements,
)

__all__ = [
    "EmulatedStep",
    "EmulatorConfig",
    "RuntimeEmulatedStream",
    "generate_emulated_stream",
    "iter_runtime_measurements",
]