# PistonSense Engineering Interpretation Protocol

## Epistemic Separation Rules
Every engineering assessment MUST explicitly distinguish between:
1. **Raw / Gated Observations:** Direct telemetry channels (`rpm`, `cht_deg_c`, `oat_deg_c`, `manifold_pressure_kpa`) and quality flags (`VALID`, `DEGRADED`, `MISSING`).
2. **DSP Features:** Computed signal metrics (`rms`, `crest_factor`, `kurtosis`, `dominant_freq_hz`, `order_0_5x_amp`, `order_1_0x_amp`, `order_2_0x_amp`).
3. **ML Model Predictions:** Thermal predictions/residuals (`ridge_fallback`) and 1D-CNN class predictions/confidence scores.
4. **Experimental Signal-Pattern Classes:** Synthetic pattern labels (`nominal_order`, `elevated_1x_order`, `impulsive_high_kurtosis`), not validated physical failure modes.
5. **Statistical Baseline Comparisons:** Comparisons against persistence, constant-mean, and majority-class baselines.
6. **Synthetic Prognostics Estimates:** Threshold-crossing RUL extrapolations computed strictly under `rul_methodology.md`.

## Citation & Evidence Standards
- Rely exclusively on supplied project documentation, digests, datasets, and engineering references.
- Cite document names, section titles, and page numbers whenever verifiable from uploaded materials.
- Never fabricate citations, measurements, or operating thresholds.
- If available evidence is insufficient to support an interpretation or prognostic calculation, explicitly state what is missing rather than speculating.
