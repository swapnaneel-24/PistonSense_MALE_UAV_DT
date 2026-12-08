# PistonSense (SIH PS ID 26054) — File Usage Guide, Internal Critiques & Enhancement Roadmap

## 1. Purpose & Governance Baseline
This guide documents how the files in `PistonSense_MALE_UAV_DT` are organized and used across local Edge proof-of-concept (PoC) execution, Git version control, and reference-grounded interpretation.

All current artifacts and interpretations operate under strict research and safety boundaries:
- `observational_only = True`
- `physical_engine_validated = False`
- `control_authority = "NONE"`
- `measurement_disturbance_not_physical_fault = True`

Nothing in this repository constitutes airworthiness certification, flight authorization, engine control authority, or validated physical engine fault diagnosis.

---

## 2. How to Use the Project Files & Workflow

### A. Core Edge PoC & Test Suite (Frozen Baseline)
- **Source & Simulation Modules (`src/pistonsense/`, `l0_sim/`, `tests/`):** Contain the numerical simulation (`L0`/`L1`), multi-order waveform synthesis, DSP/order feature extraction, lineage-aware dataset preparation, compact 1D-CNN mechanical classifier, temporal thermal regressor (`ridge_fallback` active), edge health fusion, `vcan0`/MQTT transport abstractions, and the `74`-test `pytest` suite.
- **Evaluation & Demo Runners:**
  - `l0_sim/edge_poc_evaluation.py` generates stratified lineage splits, model metrics, 100-repetition separated latency/memory benchmarks, and scenario/digest artifacts under `outputs/edge_evaluation/`.
  - `l0_sim/edge_poc_demo.py` runs an end-to-end demonstration (CAN/virtual CAN + MQTT + digest + benchmark summary) while preserving governance guardrails.

### B. ChatGPT Project & Reference Files (`docs/chatgpt_project/`)
- **Governance & Methodology Markdowns:**
  - `scope_and_constraints.md`: Enforces non-negotiable flags, distinguishes measurement disturbances from physical faults, and notes active backend/model boundaries.
  - `interpretation_protocol.md`: Enforces epistemic separation between raw observations, DSP features, ML predictions, experimental classes, statistical baselines, and synthetic RUL estimates.
  - `rul_methodology.md`: Defines the synthetic linear threshold-crossing calculation ($\widehat{\mathrm{RUL}}(t) = (D_{\mathrm{crit}} - D(t)) / \hat{\beta}$), requires valid multi-point history and $\hat{\beta} > 0$, and mandates `"RUL NOT ESTIMABLE FROM AVAILABLE EVIDENCE."` when preconditions fail.
- **Illustrative Trajectory Data:** `synthetic_degradation_history.csv` provides a controlled multi-step synthetic sequence for testing RUL slope estimation and refusal logic (kept separate from instantaneous digests and real physical wear).
- **Reference PDFs:** Downloaded engineering references (such as `FAA-H-8083-32B.pdf`, vibration monitoring reviews, order-analysis guides, reliability handbooks, and prognostics papers) provide domain context. Reference manuals (such as Rotax documentation) inform general engineering concepts only and are not applied directly as hard limits for the generic numerical simulator.
- **Per-Chat Digests:** Attach `nominal_digest.md` and `elevated_digest.md` from `outputs/edge_evaluation/` inside individual interpretation chats rather than treating single snapshots as permanent baseline truth.

### C. Proposal, Architecture & Provenance Docs (`docs/`)
- Proposal, pipeline, and provenance documents track how the architecture evolved for SIH Problem Statement 26054 (`26054`), anchoring technical choices to MALE UAV constraints (such as RF/SATCOM bandwidth limits, crank-angle order tracking during transients, and CHT/EGT thermal inertia) while recording pivots transparently.

### D. Git & GitHub Hygiene
- Keep `src/`, `l0_sim/`, and `tests/` stable unless fixing a verified defect.
- Ensure `.gitignore` excludes generated run outputs (`outputs/`), large reference PDFs, local virtual environments, and raw/generated CSV logs unless a specific file is intentionally tracked.
- Always verify `git status` before staging (`git add`), committing (`git commit`), and pushing (`git push origin main`) so large binaries or unintended local files are not pushed.

---

## 3. Honest Internal Critiques (Balancing Claims with Reality)

A credible engineering review requires examining weak spots and over-reaches rather than treating every metric or design note as complete:

1. **Synthetic Separability vs. Real-World Fault Generalization:** Perfect or near-perfect classification scores on synthetic `L0`/`L1` windows demonstrate clean separability under controlled simulation rules—not real-world robustness against unmodeled engine wear, sensor aging, or complex flight regimes.
2. **Active Fallback Backend vs. Planned Models:** The thermal regression path runs via `ridge_fallback` rather than a full gradient-boosted or deep temporal model; claims must match what actually executed (`ridge_fallback`), not aspirational model names.
3. **Benchmark Timing Nuances:** Separated single-step DSP and inference latencies are sub-millisecond to millisecond range, whereas full loop timings that include model fitting/execution inside each iteration reflect loop overhead rather than pure steady-state inference alone. Similarly, `tracemalloc` measures traced Python heap allocations rather than total OS process memory.
4. **Advisory State Nuances:** Comparisons between nominal and elevated runs/digests can surface subtle threshold or state-evaluation behaviors (such as sustained residual exceedance vs. peak values) that require careful reading rather than assuming a label automatically matches a scenario name.
5. **Manual Transfer vs. Automated Edge-to-Cloud RAG:** Currently, transferring digests/CSVs to the hosted interpretation assistant is manual and rule-constrained, not a live automated flight-to-cloud RAG pipeline. Treating prompt rules as infallible is also risky—citations, arithmetic, and scope boundaries should still be spot-checked.
6. **MALE UAV & Engine Context Realism:** Phrases like "extreme high altitude" or sweeping superlatives can sound imprecise or over-sold relative to actual reciprocating/turbocharged UAV operating envelopes (e.g., density altitude, true airspeed, and convective cooling limits). Precise, bounded physical terms are stronger than hype.
7. **Scope Creep Risk:** Earlier brainstorming covered broad capabilities (full HMI/mission replay, rich hybrid RAG pipelines, particle filters/survival models, hardware-in-the-loop/edge boards). Freezing a focused PoC prevents half-built features from diluting a clear demonstration.

---

## 4. Practical Suggestions & Ways to Enhance the Project

Once the core demonstration is solid, the highest-value improvements are disciplined, targeted upgrades:

1. **Expand Edge-Case & Refusal Test Coverage:** Add automated unit tests covering boundary conditions—zero/negative degradation slopes, `MISSING` or `DEGRADED` quality flags, out-of-range indicators, timestamp jitter/dropout, and strict schema/guardrail checks.
2. **Separate Training, Warm Inference & End-to-End Telemetry Benchmarks:** Keep fitting/initialization timings distinct from warmed per-window/per-row inference and `vcan0`/MQTT serialization overhead so latency numbers tell an unambiguous story.
3. **Calibrate & Document Advisory Thresholds:** Clarify and document how sustained residual counts, window lengths, and mechanical indicators map to advisory states (`NOMINAL`, `ADVISORY_ELEVATED`, `DEGRADED_QUALITY`, `INSUFFICIENT_DATA`) so nominal vs. elevated behavior is predictable and well-explained.
4. **Build a Lightweight, Read-Only Verification Harness for Interpretation Outputs:** Even without heavy RAG infrastructure, a small checklist/script that validates required governance fields, refusal strings, and arithmetic consistency on sample test cases reduces manual review error.
5. **Bridge Simulation & Real/X-Plane Reference Data Carefully:** When incorporating X-Plane 12 or external reference telemetry, keep validation strictly observational and out-of-distribution (`observational_only = True`, `physical_engine_validated = False`), comparing feature distributions and phase lags rather than claiming physical certification.
6. **Maintain Clear Documentation & Commit Discipline:** Keep provenance logs accurate when decisions change, avoid unverified citations or ungrounded numerical claims, and keep commits focused and reproducible.
