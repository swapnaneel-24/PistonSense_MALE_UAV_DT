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