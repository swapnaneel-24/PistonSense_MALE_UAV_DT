# PistonSense — Edge-to-Cloud Digital Twin for Aero-Piston Engine Health Monitoring

PistonSense is an observational, physics-informed aero-piston-engine health-monitoring research demonstrator governed by `PistonSense_MASTER_FRAMEWORK_v1.1.md`. It ingests simulated and independently emulated telemetry, preserves explicit provenance and quality semantics (`INV-04`, `INV-09`), and separates offline intelligence (Domain B), latency-constrained Edge monitoring (Domain C), and ground-side diagnostics/explainability (Domain D).

## Scope & Evidence Boundary
- **Observational research demonstrator:** Does not control an aircraft, issue autonomous maintenance authority, or establish airworthiness (`INV-11`).
- **Simulation surrogate:** Uses a Plane Maker-modified X-Plane 12 surrogate (`xp12_rotax914f_surrogate_v1`, `MQ-1_Predator_AvengerMod_v2`) alongside a deterministic synthetic stream emulator (`src/pistonsense/emulation/`). Simulator parameters are owner-reported and do **not** constitute physical engine validation (`INV-10`).

## Repository Layout
- `src/pistonsense/contracts/` — Canonical measurement & waveform contracts (`B-02`)
- `src/pistonsense/adapters/` — X-Plane 12 raw-to-canonical adapter & summaries (`B-03`)
- `src/pistonsense/integrity/` — Session integrity, clock/stall/reset checks, eligibility gating, and replay (`B-04` / `B-04R`)
- `src/pistonsense/preprocessing/` — Source-independent causal environmental preprocessing (`B-05`)
- `src/pistonsense/dataset/` — Eligibility filtering, lineage-grouped partitioning, and causal windowing (`B-06`)
- `src/pistonsense/emulation/` — Seeded deterministic synthetic measurement stream generator
- `portable_xp12_acq/` — Standalone standard-library X-Plane 12 Web API recorder & validator for simulator hosts
- `configs/simulation/` & `docs/simulation/` — Versioned simulation configuration records (`xp12_rotax914f_surrogate_v1`)
- `docs/decisions/` — Architectural Decision Records (`ADR-001`)
- `tests/unit/` — Automated regression suite (`pytest`) verified across Windows and WSL2

## Current implementation checkpoint (2026-12-03)

Source reviewed at `54672da8e450ebe81c556a68f0de47cf50d53c2a`. The measurement contract is v0.2.1-draft. Offline audit, experimental thermal and mechanical baseline helpers, Edge advisory summaries and GCS digest reporting are implemented; live deployment and scientific validation are not established.

- `src/pistonsense/baselines/` — source-independent experimental thermal prediction and numerical RMS, crest factor and shaft-order helpers.
- `src/pistonsense/edge/`, `gcs/`, `pipeline/` — independent quality/advisory/applicability dimensions, structured digest and read-only offline audit.
- `python -m pistonsense.pipeline.cli --help` — CLI entry point; package uses lazy CLI import. Warning-free execution remains a runtime verification item.
- See [provenance log](docs/provenance_log.md) for owner-reported acquisition evidence and outstanding verification. The [v4.0 proposal](docs/Digital_Twin_Aero_Piston_Engine_MALE_UAV.md) is historical, not an implementation inventory.

All outputs remain observational_only=True and physical_engine_validated=False. Technical eligibility does not establish scientific admission. Preserve legitimate stationary and transient records; use descriptive context rather than fault labels. Write audit outputs outside every input session directory.

## Running Tests
```bash
pytest -v
```