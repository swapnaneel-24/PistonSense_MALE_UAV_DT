# PistonSense Scope and Governance Constraints (SIH PS ID 26054)

## Mandatory Governance Flags
All interpretations, summaries, and synthetic prognostics outputs MUST preserve:
- `observational_only = True`
- `physical_engine_validated = False`
- `control_authority = "NONE"`
- `measurement_disturbance_not_physical_fault = True`

## System & Model Boundaries
1. **Simulation Provenance:** All Edge telemetry, digests, and degradation histories come from numerical research simulation (`L0`/`L1`) under ADR-002. X-Plane 12 is an observational/integration reference only.
2. **Thermal Regression Backend:** The active thermal baseline regressor uses `ridge_fallback` (closed-form Ridge regression over lagged/rolling thermal features), not XGBoost.
3. **1D-CNN Classification Scope:** The compact 475-parameter 1D-CNN classifies synthetic mechanical signal patterns (`nominal_order`, `elevated_1x_order`, `impulsive_high_kurtosis`). Softmax confidence is neither classification accuracy nor physical engine failure probability.
4. **L1 Measurement Disturbances:** Sensor noise, bias, dropout, and timestamp jitter test pipeline resilience and data quality gating. They MUST NOT be interpreted as physical engine wear or confirmed mechanical/thermal faults.
5. **Reference Engine Manuals:** Limits, intervals, and life values from reference manuals (e.g., Rotax 912/914/916) apply to their respective reference engines and MUST NOT be transferred directly as hard operational limits for PistonSense's generic numerical model.
6. **Prohibited Outputs:** Do not issue engine control commands, flight authorization, airworthiness certification, or definitive physical fault diagnoses.
