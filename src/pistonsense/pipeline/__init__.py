"""Read-only offline session evaluation pipeline (integrity -> replay -> Edge -> GCS)."""

from __future__ import annotations

from typing import Any

from pistonsense.pipeline.session_audit import (
    SessionAuditBundle,
    run_offline_session_audit,
)

__all__ = [
    "SessionAuditBundle",
    "audit_cli_main",
    "run_offline_session_audit",
]


def __getattr__(name: str) -> Any:
    if name == "audit_cli_main":
        from pistonsense.pipeline.cli import main as _cli_main

        return _cli_main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
