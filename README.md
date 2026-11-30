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

## Running Tests
```bash
pytest -v
```