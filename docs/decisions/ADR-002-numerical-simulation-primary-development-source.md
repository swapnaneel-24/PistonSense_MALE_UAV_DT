# ADR-002: Numerical Research Simulator & Measurement Emulators as Primary Development Sources

- **Status:** Accepted (Deadline-Oriented Pivot)
- **Date:** 2026-12-08
- **Context:** SIH Problem Statement ID 26054 (Piston-Sense: Edge-to-Cloud Digital Twin for MALE UAV Aero Piston Engines)

## Context & Problem Statement
During earlier development, Piston-Sense integrated X-Plane 12 to obtain observational aero-propulsion telemetry (`xp12_*` recordings and `full_sortie_mission.py`). Those efforts demonstrated external simulator interoperability and surfaced practical data/system issues (such as array-vs.-scalar shapes, manifest checksums, acquisition versions, polling cadence, temperature units, and distinguishing technical eligibility from scientific applicability).

However, converting a jet airframe (`Avenger Predator C` / `.acf`) toward a Rotax 914F-class reciprocating piston configuration, modifying airfoils/fuselage, and running automated sortie scripts introduced recurring friction—including runway takeoff skimming, silent/stalled engines, dark instrumentation, joystick override/failure states, and slow progress against an approaching submission deadline.

## Decision
1. **Primary Development & Verification Source:** Adopt a controlled, reduced-order **numerical research simulator** and **independent measurement/waveform emulators** (`L0 -> L1 -> L2`) as the primary day-to-day sources for repeatable software verification, synthetic experiments, and end-to-end Edge (`vcan0` / SocketCAN / ONNX) to GCS (MQTT / RUL / Temporal SHAP / RAG / Dashboard) integration.
2. **Retained Observational Source:** Retain X-Plane 12 and existing recordings as a secondary observational and interoperability source. All historical X-Plane recordings remain immutable, and their original eligibility decisions remain unchanged.
3. **Strict Separation of State, Observation, and Ground Truth:** Keep latent simulator state and synthetic reference labels isolated from observed telemetry and model inputs so downstream ML/prognostics do not suffer from target leakage.
4. **Honest Claim Boundaries:** Enforce explicit non-overclaiming flags across documentation, telemetry manifests, and UI/reports:
   - `observational_only = True`
   - `physical_engine_validated = False`
   - `control_authority = "NONE"`

## Consequences
- **Positive:** Unblocks rapid, deterministic, and reproducible end-to-end testing of Edge, transport, RUL, SHAP, and RAG components without making successful X-Plane takeoff or `.acf` tuning a critical-path blocker before submission.
- **Trade-offs & Guardrails:** Synthetic and emulated signals represent general research/verification models rather than calibrated physical Rotax 914/916 flight-performance or certified Remaining Useful Life (RUL) predictors. Validation before submission covers numerical verification (`V1`), software integration (`V2`), and synthetic experimental evaluation (`V3`), while physical engine validation (`V4`) remains explicitly unestablished.