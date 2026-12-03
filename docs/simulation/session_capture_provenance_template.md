# Session Capture Provenance — Optional Research Notes Template

## 1. Purpose and Scope
This template records supplementary acquisition provenance and observational context.

It is not a runtime manifest schema, mandatory admission contract, aircraft operating procedure, or physical validation record.

Keep completed notes outside finalized source session directories.
- `observational_only=True`
- `physical_engine_validated=False`
- Control authority: None

## 2. Session Identity
| Field | Recorded value |
| :--- | :--- |
| Session ID | `UNRECORDED` |
| Experiment lineage ID | `UNRECORDED` |
| Capture date and time (UTC) | `UNRECORDED` |
| Source artifact location | `UNRECORDED` |
| Raw manifest SHA-256 | `UNRECORDED` |
| Raw telemetry SHA-256 | `UNRECORDED` |
| Related session IDs | `UNRECORDED` |
| Evidence status | `UNVERIFIED` |

## 3. Configuration Provenance
| Field | Recorded value |
| :--- | :--- |
| Aircraft label | `UNRECORDED` |
| Engine configuration note | `UNRECORDED` |
| Configuration ID | `UNRESOLVED` |
| Configuration fingerprint | `UNRECORDED` |
| Fingerprint algorithm | `UNRECORDED` |
| Fingerprinted artifact | `UNRECORDED` |
| Simulator version | `UNRECORDED` |
| Configuration changes since previous recording | `UNRECORDED` |
| Basis for configuration association | `UNRECORDED` |

Do not infer configuration equivalence from aircraft labels alone.

A missing fingerprint or unresolved association should be documented explicitly rather than fabricated.

## 4. Acquisition Software and Timing
| Field | Recorded value |
| :--- | :--- |
| Acquisition package | `UNRECORDED` |
| Package version | `UNRECORDED` |
| Recorder script | `UNRECORDED` |
| External wrapper, if applicable | `UNRECORDED` |
| Software checksum or revision | `UNRECORDED` |
| PistonSense repository revision, if applicable | `UNRECORDED` |
| Negotiated Web API version | `UNRECORDED` |
| Requested polling interval | `UNRECORDED` |
| Observed effective cadence | `UNRECORDED` |
| Recorded row count | `UNRECORDED` |
| Source clock identity | `UNRECORDED` |
| Host monotonic clock identity | `UNRECORDED` |
| Availability-time semantics | `UNRECORDED` |
| Known sequential-poll timing limitations | `UNRECORDED` |

Do not treat requested polling cadence as measured sampling frequency.

## 5. Descriptive Regime Segments
Complete this section retrospectively from recorded evidence and operator observations.

| Segment | Source start/end | Regime label | Observed context | Evidence / uncertainty |
| :--- | :--- | :--- | :--- | :--- |
| S01 | `UNRECORDED` | `unspecified` | `UNRECORDED` | `UNRECORDED` |
| S02 | `UNRECORDED` | `unspecified` | `UNRECORDED` | `UNRECORDED` |
| S03 | `UNRECORDED` | `unspecified` | `UNRECORDED` | `UNRECORDED` |

Descriptive labels:
- `stationary`
- `transient`
- `steady_state`
- `unspecified`

Regime descriptions are not fault labels, continuity-segment identifiers, or instructions for simulator operation.

Multiple regime segments may belong to the same recording and lineage.

Do not reject an otherwise legitimate recording merely because it includes transitions or mixed operating context.

## 6. Measurement Semantics
| Measurement | Raw alias / DataRef | Native unit | Canonical unit | Verification status |
| :--- | :--- | :--- | :--- | :--- |
| Engine speed | | | `rpm` | `UNVERIFIED` |
| Manifold pressure | | | `kPa` | `UNVERIFIED` |
| Atmospheric pressure | | | `kPa` | `UNVERIFIED` |
| OAT | | | `deg_C` | `UNVERIFIED` |
| CHT | | | `deg_C` | `UNVERIFIED` |
| EGT | | | `deg_C` | `UNVERIFIED` |
| Oil temperature | | | `deg_C` | `UNVERIFIED` |
| Oil pressure | | | `kPa` | `UNVERIFIED` |
| Fuel flow | | | `kg/s` | `UNVERIFIED` |
| IAS | | | `m/s` | `UNVERIFIED` |
| TAS | | | `m/s` | `UNVERIFIED` |
| Additional channels | | | | `UNVERIFIED` |

Additional observations:
- Shaft reference:
- Pressure reference:
- Temperature-unit evidence:
- Engine/cylinder array index:
- Missing or unsupported channels:
- Known channel availability limitations:

## 7. Simulator Observations and Quirks
Record observed simulator behavior without interpreting it automatically as a physical engine fault.
- Pause or reset events:
- Timing discontinuities:
- Unexpected simulator behavior:
- Observed configuration discrepancies:
- Visual or instrumentation discrepancies:
- Operator-reported context:
- Unresolved observations:

This section is descriptive and retrospective. It is not a troubleshooting or aircraft-control procedure.

## 8. Existing Integrity and Audit Evidence
Record references to existing results when available.

| Field | Recorded value |
| :--- | :--- |
| Integrity report reference | `NOT AVAILABLE` |
| Audit report reference | `NOT AVAILABLE` |
| Audit software revision | `NOT AVAILABLE` |
| Audit exit code | `NOT AVAILABLE` |
| Input frames | `NOT AVAILABLE` |
| Evaluated frames | `NOT AVAILABLE` |
| Skipped frames | `NOT AVAILABLE` |
| Residual coverage | `NOT AVAILABLE` |
| Thermal eligibility | `NOT AVAILABLE` |
| Mechanical eligibility | `NOT AVAILABLE` |
| Measurement quality | `NOT AVAILABLE` |
| Advisory evidence | `NOT AVAILABLE` |
| Assessment applicability | `NOT AVAILABLE` |

Technical eligibility does not establish scientific admission.

An elevated residual does not independently establish a physical fault.

Do not initiate historical reprocessing merely to populate this template.

## 9. Scientific Interpretation and Open Questions
- Supported observational conclusions:
- Unsupported conclusions:
- Measurement-semantics uncertainties:
- Configuration uncertainties:
- Relevant lineage limitations:
- Further evidence required:

## 10. Artifact Preservation
- Original recording preserved:
- Original manifest preserved:
- Original checksums preserved:
- Supplementary notes stored separately:
- Existing audit outputs stored outside source directories:

Unknown or unavailable information may remain unresolved.

This template introduces no additional runtime validation or automatic data-rejection rule.
