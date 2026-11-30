# X-Plane 12 Simulation Reference Configuration: `xp12_rotax914f_surrogate_v1`

- **Configuration ID:** `xp12_rotax914f_surrogate_v1`
- **Aircraft Label:** `MQ-1_Predator_AvengerMod_v2`
- **Engine Configuration Note:** `Rotax_914F_115hp`
- **Status:** Owner-reported experimental simulator configuration (`observational_only = true`, `physical_engine_validated = false`)

## 1. Purpose and Evidence Boundary
This record documents the X-Plane 12 Plane Maker modification derived from a freeware General Atomics Predator C Avenger `.acf` into a lightweight, turbocharged piston-powered MQ-1-style surrogate.

In accordance with `PistonSense_MASTER_FRAMEWORK_v1.1.md` (`INV-04`, `INV-10`, `INV-11`, Section 1.2):
- All parameters below are **owner-reported simulator settings**, not verified Rotax 914F physical characteristics.
- Setting pressure limits, critical altitude, and radiator areas in Plane Maker does **not** establish realistic dynamic wastegate behavior, TCU equivalence, or physical heat-transfer fidelity.
- Historical recordings captured prior to this configuration retain their original provenance and must not be retroactively relabeled.

## 2. Owner-Reported Plane Maker Parameters
| Subsystem | Parameter | Owner-Reported Setting |
| :--- | :--- | :--- |
| **Engine & Turbocharger** | Type & power | Single 4-cylinder carbureted reciprocating; 115.0 hp takeoff, 100.0 hp continuous |
| **Engine & Turbocharger** | Speed limits | 5,500 RPM top-of-green, 5,800 RPM redline, 1,400 RPM min governor, 1,200 RPM min running |
| **Engine & Turbocharger** | Boost & altitude | 16,000 ft critical altitude; 39.50 inHg max MP (15.00–35.50 inHg continuous green) |
| **TCU & Fuel** | Mixture & coordination | Automatic mixture compensation; single-lever coordination (2,387 max / 2,263 WOT / 576 idle prop RPM) |
| **TCU & Fuel** | Reciprocating SFC | 0.500–0.520 lb/hp·hr (best power); 0.450–0.470 lb/hp·hr (best economy) |
| **Gearbox & Propeller** | Reduction & prop | 2.43:1 reduction gearbox; rear-mounted 2-blade constant-speed pusher |
| **Gearbox & Propeller** | Geometry & design | 3.10 ft radius, 7.0 in root / 3.5 in tip chord, 10.0°–45.0° pitch, 2,260 design prop RPM @ 85 kt TAS |
| **Thermal & Fluids** | Radiator & CHT/EGT | 0.35 sq ft radiator in propwash; CHT 240°F steady (140–250°F green, 275°F red); EGT 1,450°F steady |
| **Thermal & Fluids** | Oil & fuel limits | Oil temp 120–230°F (265°F red); Oil press 50 PSI nom (22–73 green, 12–100 red); Fuel press 6.0 PSI nom (3.0–7.5 green) |
| **Airframe & Aero** | Mass & geometry | 1,130 lb empty, 665 lb fuel, 2,250 lb MTOW; 48.7 ft span (8.00 ft inner + 16.35 ft outer), 4° sweep, +2.0°/+1.0° incidence, Cd 0.025 |
| **Instrumentation** | Cockpit & visuals | 2-D reciprocating gauges; external 3D `.obj` meshes retained from base Predator C |

## 3. Implications for Downstream Workstreams
- **Mechanical Ear (Domain B/C):** With reduction ratio G = 2.43 (crankshaft/propeller) and B = 2 blades, nominal propeller shaft order is 1 / 2.43 ~ 0.4115x crankshaft order and blade-passing order is 2 / 2.43 ~ 0.8230x crankshaft order. Mechanical calculations must verify whether `engine_speed_rpm` reports crankshaft or propeller speed before computing order frequencies.
- **Thermal Twin (Domain B/C):** Manifold-to-ambient pressure ratio may be studied as a contextual feature once local static atmospheric pressure semantics are confirmed, without labeling it a validated compressor pressure ratio.
- **Diagnostic Session Record (`xp12_20261130T064218Z`):** Initial connectivity capture matched all 13 candidate DataRefs (91 rows, valid SHA-256 checksums), but simulator pause (P) held `sim_time_total_sec` at 28.093609 s, causing `assess_session_integrity` to flag a sustained clock stall and reject training eligibility as designed.