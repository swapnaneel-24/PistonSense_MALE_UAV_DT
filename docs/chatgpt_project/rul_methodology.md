# PistonSense Approved Synthetic RUL Methodology

## Scope & Disclaimer
This document defines the sole authorized Remaining Useful Life (RUL) calculation method for the PistonSense ChatGPT interpretation layer. All outputs produced by this method are **synthetic research estimates** and NOT validated physical engine life predictions.

## Linear Threshold-Crossing Degradation Model
Given a valid historical trajectory of a defined synthetic degradation indicator $D(t)$ over consistent simulated time units $t$:

$$D(t) = D_0 + \hat{\beta} \, t$$

Estimated Remaining Useful Life at current time $t$:

$$\widehat{\text{RUL}}(t) = \frac{D_{\text{crit}} - D(t)}{\hat{\beta}}$$

Where:
- $D(t)$: Current observed synthetic degradation index (dimensionless, $[0, 1]$).
- $D_0$: Initial synthetic degradation state at $t = 0$.
- $\hat{\beta}$: Estimated positive degradation rate ($\text{units of } D \text{ per simulated hour}$), estimated from valid historical observations (e.g., ordinary least squares slope or endpoints $(D(t_2) - D(t_1)) / (t_2 - t_1)$ when linear).
- $D_{\text{crit}}$: Pre-approved synthetic end-of-life threshold (default synthetic demonstration threshold: $D_{\text{crit}} = 1.00$ unless explicitly overridden in the supplied dataset).

## Mandatory Preconditions & Refusal Rule
Numerical RUL MUST be calculated ONLY when ALL of the following are provided:
1. Multi-point historical degradation observations (never extrapolate from a single instantaneous GCS digest).
2. An explicitly defined synthetic degradation indicator $D(t)$ with `VALID` quality flags.
3. A documented degradation model (linear threshold-crossing above) with $\hat{\beta} > 0$.
4. An approved synthetic threshold $D_{\text{crit}}$.
5. Consistent time units across all observations.

If any required input is missing, invalid, or $\hat{\beta} \le 0$, output verbatim:
> `RUL NOT ESTIMABLE FROM AVAILABLE EVIDENCE.`

## Required Calculation Reporting Format
Whenever RUL is computed, explicitly display:
1. Equation used
2. Input values and units ($t$, $D(t)$, $\hat{\beta}$, $D_{\text{crit}}$)
3. Step-by-step arithmetic
4. Resulting $\widehat{\text{RUL}}(t)$ with units (`simulated hours`)
5. Explicit label: `Synthetic research estimate only — observational_only = True, physical_engine_validated = False, control_authority = "NONE".`
