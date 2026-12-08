# PistonSense (SIH PS ID 26054) — Deep Math, Physics & Engineering Analysis, Actual Evaluation Metrics & Enhancement Roadmap

**Document Role:** Technical engineering reference capturing non-trivial mathematical formulations, aero-thermodynamic and rotordynamic nuances, actual measured Edge PoC metrics, candid internal critiques, and prioritized enhancements.  
**Governance & Evidence Boundary:** `observational_only = True`, `physical_engine_validated = False`, `control_authority = "NONE"`, `measurement_disturbance_not_physical_fault = True`[cite: 1].

---

## 1. Non-Trivial Mathematics, Physics & Systems Engineering

### 1.1 Discrete-Time State-Space Twin, Causal Windows & Residuals
A monitoring twin tracks expected behaviour against observations without actuating controls[cite: 1]:

$$
x_{k+1} = f_\theta(x_k, u_k) + w_k, \qquad y_k = h_\theta(x_k) + v_k
$$

where $x_k$ is latent state, $u_k$ is prescribed operating/environmental context (never a control command), $y_k$ is the observation, $\theta$ denotes model parameters, and $w_k, v_k$ represent process and measurement disturbances[cite: 1]. Residuals are defined as:

$$
r_k = y_k - \hat{y}_k, \qquad z_k = \frac{r_k - \mu_r}{\sigma_r} \quad (\sigma_r > 0)
$$

**Engineering nuance:** A residual is a discrepancy relative to a model, *not* a physical fault proof[cite: 1]. Moreover, causal feature construction strictly requires availability before decision time $t_d$ within compatible session/continuity segments ($\mathcal{H}(t_d) = \{y_i : t_{a,i} \le t_d,\ s_i = s,\ c_i = c\}$)[cite: 1]. Mixing clock domains (simulator time vs. monotonic host time vs. UTC) or allowing future/overlapping leakage invalidates temporal claims[cite: 1].

### 1.2 Lumped Thermal Inertia, Phase Lag & High-Altitude Convective Cooling
First-order lumped thermal dynamics capture why temperature states lag excitation changes[cite: 1]:

$$
C \frac{dT}{dt} = \dot{Q}_{\text{in}} - G(T - T_a), \qquad \tau = \frac{C}{G}, \qquad H(s) = \frac{1}{1 + s\tau}
$$

With frequency response magnitude $|H(j\omega)| = \frac{1}{\sqrt{1 + (\omega\tau)^2}}$ and phase lag $\angle H(j\omega) = -\arctan(\omega\tau)$[cite: 1]:
- Thermal capacitance $C$ (in $\text{J/K}$) and conductance $G$ (in $\text{W/K}$) govern the time constant $\tau$ (in $\text{s}$): after $1\tau$, initial departure decays to $\approx 36.8\%$; after $3\tau$, to $\approx 5.0\%$[cite: 1].
- **Nuance on CHT vs. EGT & Lean-of-Peak (LOP):** Cylinder Head Temperature (CHT) and Exhaust Gas Temperature (EGT) have distinct thermal masses and locations; CHT typically lags behind EGT and manifold/power transients[cite: 1]. Furthermore, pushing mixture across peak EGT into lean-of-peak regimes alters combustion temperature dynamics—so neither EGT nor CHT follows a naive linear rule with fuel flow[cite: 1].
- **Nuance on Altitude & Cooling:** At higher density altitudes and lower convective airflow, convective cooling drops, raising baseline thermal demand without automatically indicating a mechanical breakdown[cite: 1]. Avoid loose superlatives like "extreme altitude" when referring to realistic MALE UAV envelopes (such as ~15,000–28,000 ft depending on engine/airframe)[cite: 1, 3].

### 1.3 Crank-Angle Reconstruction, Order Tracking & Impulsive/Spectral Statistics
For variable shaft speed, tracking angular phase rather than raw time prevents spectral smearing across changing RPM[cite: 1]:

$$
\theta(t) = \left( \int_{t_0}^{t} 6 \cdot \text{RPM}(\tau)\, d\tau \right) \pmod{720^\circ}
$$

(since $\frac{360^\circ}{60\,\text{s}} \cdot \text{RPM} = 6 \cdot \text{RPM}\ \text{deg/s}$, and $720^\circ$ spans a complete four-stroke cycle)[cite: 1, 3]. Angular resampling maps $V(t) \rightarrow V(\theta)$, while dimensionless orders $o = f / f_{\text{ref}}$ index rotational harmonics ($0.5\times, 1.0\times, 2.0\times$, etc.)[cite: 1, 3].

Key window descriptors over $N$ samples:

$$
x_{\text{RMS}} = \sqrt{\frac{1}{N}\sum_{i=1}^{N} x_i^2}, \qquad
CF = \frac{\max_i |x_i|}{x_{\text{RMS}}}, \qquad
\kappa = \frac{\frac{1}{N}\sum_{i=1}^{N}(x_i - \bar{x})^4}{\left[\frac{1}{N}\sum_{i=1}^{N}(x_i - \bar{x})^2\right]^2}
$$

**Nuance on DSP & Aeroelasticity:** High crest factor or kurtosis indicates peakiness/impulsiveness (or outliers/corruption), not automatically a confirmed physical fault[cite: 1]. Likewise, $1.0\times$/$2.0\times$ energy can arise from propeller/rotor unbalance *or* aerodynamic/gyroscopic maneuver loads[cite: 1, 3], and low-rate macro telemetry cannot substitute for high-rate mechanical waveform bandwidth[cite: 1].

### 1.4 1D-CNN, Regularized Regression, Temporal Attribution & Hybrid Retrieval
- **1D Convolution & Softmax:** Cross-correlation $z_{j,t} = b_j + \sum_{c=1}^{C_{\text{in}}} \sum_{i=0}^{K-1} w_{j,c,i}\, x_{c,t+i}$ with parameter count $C_{\text{out}}(K C_{\text{in}} + 1)$ and dominant compute $O(L C_{\text{in}} C_{\text{out}} K)$, followed by $p_j = e^{z_j} / \sum_l e^{z_l}$[cite: 1]. Softmax outputs are model scores over synthetic classes—*not* calibrated physical failure probabilities[cite: 1].
- **Ridge / Tree Regression & Temporal SHAP:** Linear/regularized models (such as closed-form Ridge fallback) and gradient-boosted trees predict target trajectories from lagged/rolling features[cite: 1]. Shapley attributions $\phi_i = \sum_{S \subseteq F \setminus \{i\}} \frac{|S|!(p-|S|-1)!}{p!}[v(S \cup \{i\}) - v(S)]$ (and grouped lag sums $\Phi_G = \sum_{i \in G} \phi_i$) explain *model attribution* relative to a baseline, never *physical causation*[cite: 1].
- **Hybrid Retrieval & RRF:** Combining lexical BM25 with dense cosine similarity $\cos(q,d) = \frac{q^\top d}{\|q\|_2 \|d\|_2}$ via Reciprocal Rank Fusion $\text{RRF}(d) = \sum_{j: d \in L_j} \frac{1}{k + \text{rank}_{L_j}(d)}$ aids document lookup, but retrieval rank is not proof of factual entailment or flight safety[cite: 1].

### 1.5 Synthetic Threshold-Crossing RUL & Strict Refusal
Under a declared linear synthetic indicator $D(t) = D_0 + \hat{\beta}t$ with approved synthetic threshold $D_{\text{crit}}$ and $\hat{\beta} > 0$:

$$
\widehat{\text{RUL}}(t) = \frac{D_{\text{crit}} - D(t)}{\hat{\beta}}
$$

**Nuance on RUL:** This is strictly a *synthetic research calculation* on a declared indicator—not certified or physical remaining engine life[cite: 1]. Whenever multi-point valid history, a defined indicator, a valid current observation, $\hat{\beta} > 0$, or an approved threshold is missing, the system must refuse (`RUL NOT ESTIMABLE FROM AVAILABLE EVIDENCE.`) rather than inventing slopes, imputing missingness, or reporting pseudo-infinite life[cite: 1].

---

## 2. Actual Edge PoC Evaluation Metrics (Measured vs. Deferred)

The figures below record the **actual measured Edge PoC evaluation outputs** (seed `42`, `24` independent lineages, `3,072` mechanical windows, `10,080` thermal rows), rather than aspirational targets:

### 2.1 1D-CNN Mechanical Classifier (`CompactMechanicalCNN`, `475` trainable parameters)
- **Split:** `2,250` train / `375` val / `375` test windows across `24` lineages (`18` / `3` / `3`).
- **Test Metrics:** Accuracy `1.0`, Macro Precision `1.0`, Macro Recall `1.0`, Macro F1 `1.0` (`125` test windows per class across `nominal_order`, `elevated_1x_order`, and `impulsive_high_kurtosis`), vs. majority baseline (`0.3333` accuracy, `0.1667` macro F1).
- **Warmed Single-Window Latency:** Mean `0.217 ms`, Median `0.1988 ms`, P95 `0.2922 ms`, Max `0.5254 ms`.

### 2.2 Thermal Regressor (`TemporalThermalRegressor`, `ridge_fallback` active)
- **Valid Rows:** `7,548` train / `1,260` val / `1,258` test (`10,066` valid of `10,080` total rows across `24` trajectories).
- **Test Metrics:** MAE `0.477`, RMSE `0.8916`, $R^2$ `0.9788`, Mean Residual `-0.0029`, Max |Residual| `9.9608` °C.
- **Baselines on Identical Test Set:**
  - Persistence baseline: MAE `0.5133`, RMSE `1.0336`, $R^2$ `0.9716`.
  - Constant-mean baseline: MAE `4.8096`, RMSE `6.1286`, $R^2$ `-0.0`.
- **Warmed Single-Row Latency:** Mean `0.0225 ms`, Median `0.021 ms`, P95 `0.0303 ms`, Max `0.0533 ms`.

### 2.3 Separated Runtime Latency & Memory (`100` repetitions, `10` warm-up)
- **Model Init:** `0.2249 ms`.
- **DSP Window:** Mean `0.6429 ms`, Median `0.6089 ms`, P95 `0.8465 ms`, Max `1.011 ms`.
- **Full Edge Pipeline Loop (includes retraining inside benchmark loop):** Mean `1642.1832 ms`, Median `1630.3643 ms`, P95 `1713.5136 ms`, Max `2024.9559 ms`.
- **Peak Traced Python Memory (`tracemalloc`):** `11572.73 KiB` (traced Python heap allocations only—not total OS RSS).

### 2.4 Deferred / Non-Edge Layers
- Full automated cloud/flight-to-GCS RAG pipelines, learned multi-fault physical diagnostics, and physical engine validation (`V4`) remain unestablished/deferred (`observational_only = True`, `physical_engine_validated = False`, `control_authority = "NONE"`).

---

## 3. Internal Critiques (Balancing Strengths with Real Limitations)

1. **Perfect `1.0` CNN Score Can Mask Sim-to-Real Brittleness:** `1.0` accuracy/F1 across `375` test windows shows the three synthetic waveform classes are cleanly separable under the generator's rules—not that the model is immune to real sensor noise, unmodeled harmonics, or out-of-distribution maneuvers.
2. **`ridge_fallback` vs. Nonlinear/Boosting Claims:** Because `ridge_fallback` is the active thermal backend in the evaluated build, presenting results as if a complex nonlinear model ran would overstate what was actually executed.
3. **Retraining Inside Full Loop Latency:** Reporting `~1642 ms` full-loop latency without noting that training occurs inside the benchmark loop conflates training/setup cost with steady-state inference latency.
4. **`tracemalloc` vs. Process/System Footprint:** `11572.73 KiB` captures Python heap allocations tracked by `tracemalloc`, not full OS process RSS or native library memory.
5. **Advisory & Digest Nuances:** Subtle differences between session summaries, sustained exceedance counts, and peak values require careful inspection so nominal vs. elevated labels are never over-read as physical faults.
6. **Manual Interpretation Layer vs. Automated System:** Grounded LLM interpretation and synthetic RUL calculations currently rely on manual evidence transfer, explicit rules, and human citation/math verification—LLMs can still misformat tables or slip if unchecked.
7. **Avoiding Over-Claiming & Buzzwords:** Every technical term (edge processing, order tracking, thermal residuals, RUL) must stay tied to concrete constraints and data boundaries rather than sounding like a certified flight system.

---

## 4. Practical Suggestions & Ways to Enhance the Project

1. **Separate Training, Warm Inference & Transport Benchmarks:** Split model fitting time from warmed-up inference and `vcan0`/MQTT serialization latency so steady-state edge timing is crystal clear.
2. **Add Hard Stress & Edge-Case Tests:** Expand `pytest` coverage for non-monotonic degradation slopes, `MISSING`/`DEGRADED` quality flags, out-of-bounds values, clock gaps/jitter, and strict guardrail invariants.
3. **Stress-Test Synthetic Class Boundaries:** Add harder synthetic test cases (overlapping noise levels, subtle order shifts, and transient ramp regimes) to test where the `475`-parameter 1D-CNN and thermal regressor actually start making errors.
4. **Clarify & Document Advisory State Logic:** Document exact rules behind sustained residual counts and advisory states (`NOMINAL`, `ADVISORY_ELEVATED`, `DEGRADED_QUALITY`, `INSUFFICIENT_DATA`) and reconcile any cross-report discrepancies.
5. **Automate Schema, Math & Guardrail Checks on Interpretation Outputs:** Add lightweight automated checks (e.g., verifying required guardrail strings, refusal tokens, and RUL arithmetic on canned test fixtures) to reduce manual audit burden.
6. **Keep Observational Boundaries Strict on Any External/X-Plane Data:** Treat any X-Plane 12 or external reference data strictly as observational/comparative research (`observational_only = True`, `physical_engine_validated = False`, `control_authority = "NONE"`), never as physical engine ground truth.
