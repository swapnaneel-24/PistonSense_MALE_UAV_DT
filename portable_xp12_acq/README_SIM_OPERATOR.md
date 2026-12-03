# PistonSense Portable X-Plane 12 Acquisition (Read-Only)

## Purpose
Minimal read-only telemetry discovery, recording, manifest generation, and quality checking for X-Plane 12.
- Does NOT send flight/aircraft control commands.
- Does NOT require Git, WSL2, Docker, or ML/training packages.
- Simulation outputs are synthetic research measurements, NOT physical engine validation.

## Step 1: Prepare X-Plane 12
1. Launch X-Plane 12 and load an aircraft/flight (discovery returns active session DataRefs once a flight is loaded).
2. In X-Plane Settings > Network, confirm incoming connections are not blocked (127.0.0.1:8086 default Web API port).

## Step 2: Run Discovery & Short Pilot Recording (Read-Only)
Extract this ZIP folder, open PowerShell in the extracted folder, and run:
python xp12_portable_acquire.py --duration-sec 20 --interval-sec 0.25 --aircraft-label "UNVERIFIED_AIRCRAFT" --engine-candidate "ROTAX_914_CANDIDATE"

## Step 3: Validate Pilot Recording & Zip Output for WhatsApp Transfer
$latestRun = Get-ChildItem -Path "runs" -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1
python validate_pilot_recording.py --session-dir $latestRun.FullName
Compress-Archive -Path $latestRun.FullName -DestinationPath "$($latestRun.FullName).zip" -Force

Send the generated .zip file inside runs\ back over WhatsApp.

## Acquisition Software Provenance
Distinguish the repository's portable acquisition scripts from externally distributed packages and local wrappers.

The owner-reported December 1 workflow used:
- Portable package: `pistonsense_xp12_portable_v0.1.0`
- External wrapper: `record_and_diagnose.py`
- Recorder: `xp12_portable_acquire.py`
- Validator: `validate_pilot_recording.py`

The external wrapper is not present in the repository tree reviewed at `54672da`.

Its implementation and behavior must not be attributed automatically to the repository revision.

Record the actual package version, script identity, and available checksums when documenting acquisition provenance.

## Session Identity and Configuration
Each independently recorded session should retain its own session ID.

Record the applicable configuration ID and fingerprint when established. Keep related recordings associated with their common experiment lineage for downstream partitioning.

An independently recorded session is not automatically a scientifically independent experiment if it shares relevant experimental lineage.

Do not invent missing configuration identities or fingerprints.

The owner-reported session `xp12_20261201T152852Z` retains its original null configuration ID until a separately documented association can be supported.

## Descriptive Operating Context
Use descriptive regime labels for recorded observations:
- `stationary`: Stationary observation context
- `transient`: Changing operating or environmental conditions
- `steady_state`: Approximately stable observed conditions
- `unspecified`: Context not established

Stationary conditions and transient conditions may coexist. Record additional descriptive notes where a single label cannot adequately describe an observation.

Regime labels:
- Are not hidden fault-reference labels.
- Do not establish healthy or faulty physical engine behavior.
- Do not automatically invalidate legitimate recordings.
- Do not replace measurement quality or timing evidence.

Where multiple regimes occur within one session, retain descriptive segment notes without inventing new independent session identities.

## Historical Artifact Preservation
After acquisition and finalization, preserve the original recording directory, manifest, raw telemetry, discovery evidence, and checksums.

Historical sessions, including `xp12_20261201T152852Z` and earlier diagnostic captures, remain immutable.

Do not overwrite historical raw values, manifests, configuration fields, or timestamps.

Keep supplementary provenance notes and audit outputs outside all source session directories.

The optional session capture provenance template provides a separate location for recording context and unresolved observations.

## Evidence Boundary
All acquisition and downstream assessment remain:
- `observational_only=True`
- `physical_engine_validated=False`

The recorder is observational and read-only. It does not operate the aircraft or provide flight-control authority.

A successful recording, validator result, or experimental advisory is not evidence of physical engine validation.

Preserve legitimate telemetry even when its scientific applicability remains limited or unresolved.
