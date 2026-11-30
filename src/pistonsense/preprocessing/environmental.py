"""Source-independent causal environmental preprocessing (Task B-05)."""

from __future__ import annotations

import math
from typing import Iterable, Sequence

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
)

DRY_AIR_GAS_CONSTANT_J_KG_K = 287.05
KELVIN_OFFSET_C = 273.15


def _measurement_time_s(m: CanonicalMeasurement) -> float | None:
    if m.timestamps.source_time_s is not None and math.isfinite(m.timestamps.source_time_s):
        return m.timestamps.source_time_s
    if m.timestamps.mono_elapsed_s is not None and math.isfinite(m.timestamps.mono_elapsed_s):
        return m.timestamps.mono_elapsed_s
    return None


def select_causal_measurement(
    observations: Iterable[CanonicalMeasurement],
    *,
    signal_id: str,
    target_time_s: float,
    max_age_s: float = 2.0,
) -> CanonicalMeasurement | None:
    """Select the latest observation at or before target_time_s within max_age_s.

    Never selects observations with timestamps strictly greater than target_time_s.
    """
    if max_age_s < 0.0 or not math.isfinite(max_age_s) or not math.isfinite(target_time_s):
        raise ValueError("target_time_s and max_age_s must be finite with max_age_s >= 0")

    best: CanonicalMeasurement | None = None
    best_t: float | None = None

    for obs in observations:
        if obs.signal_id != signal_id:
            continue
        t_obs = _measurement_time_s(obs)
        if t_obs is None:
            continue
        if t_obs > target_time_s:
            continue
        age = target_time_s - t_obs
        if age > max_age_s:
            continue
        if best_t is None or t_obs >= best_t:
            best = obs
            best_t = t_obs

    return best


def _derived_measurement(
    *,
    signal_id: str,
    unit: str,
    value: float | None,
    quality: QualityStatus,
    target_time_s: float,
    source_id: str,
    session_id: str,
    input_ids: Sequence[str],
    extra: dict[str, object] | None = None,
) -> CanonicalMeasurement:
    final_val = float(value) if (quality == QualityStatus.VALID and value is not None and math.isfinite(value)) else None
    final_qual = final_val is not None and quality == QualityStatus.VALID
    resolved_quality = quality if final_qual else (QualityStatus.INVALID if quality == QualityStatus.VALID else quality)

    merged_extra: dict[str, object] = {
        "input_signal_ids": list(input_ids),
        "causal_target_time_s": target_time_s,
    }
    if extra:
        merged_extra.update(extra)

    return CanonicalMeasurement(
        signal_id=signal_id,
        value=final_val,
        unit=unit,
        provenance=ProvenanceCategory.DERIVED,
        quality=resolved_quality,
        timestamps=TimestampBundle(source_time_s=target_time_s),
        source_id=source_id,
        session_id=session_id,
        shaft_reference=ShaftReference.UNSPECIFIED,
        extra=merged_extra,
    )


def compute_dry_air_density_kg_m3(
    pressure_kpa_obs: CanonicalMeasurement | None,
    temperature_c_obs: CanonicalMeasurement | None,
    *,
    target_time_s: float,
    max_age_s: float = 2.0,
    session_id: str = "unknown_session",
    source_id: str = "b05_env_preprocessor",
    pressure_semantics_verified: bool = True,
) -> CanonicalMeasurement:
    """Compute dry-air density rho = (1000 * P_kPa) / (287.05 * (T_C + 273.15)) in kg/m^3."""
    inputs = ("atmospheric_pressure_kpa", "oat_deg_c")
    if not pressure_semantics_verified:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"reason": "unverified_pressure_semantics"},
        )

    if pressure_kpa_obs is None or temperature_c_obs is None:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.MISSING,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"reason": "missing_causal_input"},
        )

    if pressure_kpa_obs.quality == QualityStatus.MISSING or temperature_c_obs.quality == QualityStatus.MISSING:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.MISSING,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    if pressure_kpa_obs.quality == QualityStatus.INVALID or temperature_c_obs.quality == QualityStatus.INVALID:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    if pressure_kpa_obs.quality == QualityStatus.STALE or temperature_c_obs.quality == QualityStatus.STALE:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.STALE,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    t_p = _measurement_time_s(pressure_kpa_obs)
    t_t = _measurement_time_s(temperature_c_obs)
    if t_p is None or t_t is None or t_p > target_time_s or t_t > target_time_s:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"reason": "noncausal_or_missing_timestamp"},
        )

    if (target_time_s - t_p) > max_age_s or (target_time_s - t_t) > max_age_s:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.STALE,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"reason": "exceeded_max_age_s"},
        )

    p_kpa = pressure_kpa_obs.value
    temp_c = temperature_c_obs.value
    temp_k = (temp_c + KELVIN_OFFSET_C) if temp_c is not None else None
    if p_kpa is None or temp_k is None or p_kpa <= 0.0 or temp_k <= 0.0:
        return _derived_measurement(
            signal_id="air_density_kg_m3",
            unit="kg/m^3",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"reason": "nonpositive_pressure_or_kelvin_temperature"},
        )

    rho = (1000.0 * p_kpa) / (DRY_AIR_GAS_CONSTANT_J_KG_K * temp_k)
    return _derived_measurement(
        signal_id="air_density_kg_m3",
        unit="kg/m^3",
        value=rho,
        quality=QualityStatus.VALID,
        target_time_s=target_time_s,
        source_id=source_id,
        session_id=session_id,
        input_ids=inputs,
        extra={"formula": "1000*P_kPa/(287.05*(T_C+273.15))"},
    )


def compute_mass_flux_proxy_kg_m2_s(
    density_obs: CanonicalMeasurement | None,
    true_airspeed_obs: CanonicalMeasurement | None,
    *,
    target_time_s: float,
    max_age_s: float = 2.0,
    session_id: str = "unknown_session",
    source_id: str = "b05_env_preprocessor",
) -> CanonicalMeasurement:
    """Compute candidate mass-flux proxy rho * V_TAS (kg/(m^2*s)), not actual cooling mass flow."""
    inputs = ("air_density_kg_m3", "true_airspeed_m_s")
    if density_obs is None or true_airspeed_obs is None:
        return _derived_measurement(
            signal_id="tas_mass_flux_proxy_kg_m2_s",
            unit="kg/(m^2*s)",
            value=None,
            quality=QualityStatus.MISSING,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"proxy_only": True, "not_actual_cooling_mass_flow": True},
        )

    for obs in (density_obs, true_airspeed_obs):
        if obs.quality == QualityStatus.MISSING:
            return _derived_measurement(
                signal_id="tas_mass_flux_proxy_kg_m2_s",
                unit="kg/(m^2*s)",
                value=None,
                quality=QualityStatus.MISSING,
                target_time_s=target_time_s,
                source_id=source_id,
                session_id=session_id,
                input_ids=inputs,
                extra={"proxy_only": True},
            )
        if obs.quality == QualityStatus.INVALID:
            return _derived_measurement(
                signal_id="tas_mass_flux_proxy_kg_m2_s",
                unit="kg/(m^2*s)",
                value=None,
                quality=QualityStatus.INVALID,
                target_time_s=target_time_s,
                source_id=source_id,
                session_id=session_id,
                input_ids=inputs,
                extra={"proxy_only": True},
            )
        if obs.quality == QualityStatus.STALE:
            return _derived_measurement(
                signal_id="tas_mass_flux_proxy_kg_m2_s",
                unit="kg/(m^2*s)",
                value=None,
                quality=QualityStatus.STALE,
                target_time_s=target_time_s,
                source_id=source_id,
                session_id=session_id,
                input_ids=inputs,
                extra={"proxy_only": True},
            )

    t_d = _measurement_time_s(density_obs)
    t_v = _measurement_time_s(true_airspeed_obs)
    if t_d is None or t_v is None or t_d > target_time_s or t_v > target_time_s:
        return _derived_measurement(
            signal_id="tas_mass_flux_proxy_kg_m2_s",
            unit="kg/(m^2*s)",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"proxy_only": True, "reason": "noncausal_or_missing_timestamp"},
        )

    if (target_time_s - t_d) > max_age_s or (target_time_s - t_v) > max_age_s:
        return _derived_measurement(
            signal_id="tas_mass_flux_proxy_kg_m2_s",
            unit="kg/(m^2*s)",
            value=None,
            quality=QualityStatus.STALE,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"proxy_only": True, "reason": "exceeded_max_age_s"},
        )

    if density_obs.value is None or true_airspeed_obs.value is None or density_obs.value <= 0.0:
        return _derived_measurement(
            signal_id="tas_mass_flux_proxy_kg_m2_s",
            unit="kg/(m^2*s)",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
            extra={"proxy_only": True, "reason": "invalid_density_or_tas"},
        )

    flux = density_obs.value * true_airspeed_obs.value
    return _derived_measurement(
        signal_id="tas_mass_flux_proxy_kg_m2_s",
        unit="kg/(m^2*s)",
        value=flux,
        quality=QualityStatus.VALID,
        target_time_s=target_time_s,
        source_id=source_id,
        session_id=session_id,
        input_ids=inputs,
        extra={"proxy_only": True, "not_actual_cooling_mass_flow": True},
    )


def compute_temperature_delta_deg_c(
    cht_obs: CanonicalMeasurement | None,
    oat_obs: CanonicalMeasurement | None,
    *,
    target_time_s: float,
    max_age_s: float = 2.0,
    session_id: str = "unknown_session",
    source_id: str = "b05_env_preprocessor",
) -> CanonicalMeasurement:
    """Compute CHT minus OAT in deg_C without compensating for engine load or cooling history."""
    inputs = ("cht_deg_c", "oat_deg_c")
    if cht_obs is None or oat_obs is None:
        return _derived_measurement(
            signal_id="cht_minus_oat_deg_c",
            unit="deg_C",
            value=None,
            quality=QualityStatus.MISSING,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    for obs in (cht_obs, oat_obs):
        if obs.quality in (QualityStatus.MISSING, QualityStatus.INVALID, QualityStatus.STALE):
            return _derived_measurement(
                signal_id="cht_minus_oat_deg_c",
                unit="deg_C",
                value=None,
                quality=obs.quality,
                target_time_s=target_time_s,
                source_id=source_id,
                session_id=session_id,
                input_ids=inputs,
            )

    t_c = _measurement_time_s(cht_obs)
    t_o = _measurement_time_s(oat_obs)
    if t_c is None or t_o is None or t_c > target_time_s or t_o > target_time_s:
        return _derived_measurement(
            signal_id="cht_minus_oat_deg_c",
            unit="deg_C",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    if (target_time_s - t_c) > max_age_s or (target_time_s - t_o) > max_age_s:
        return _derived_measurement(
            signal_id="cht_minus_oat_deg_c",
            unit="deg_C",
            value=None,
            quality=QualityStatus.STALE,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    if cht_obs.value is None or oat_obs.value is None:
        return _derived_measurement(
            signal_id="cht_minus_oat_deg_c",
            unit="deg_C",
            value=None,
            quality=QualityStatus.INVALID,
            target_time_s=target_time_s,
            source_id=source_id,
            session_id=session_id,
            input_ids=inputs,
        )

    return _derived_measurement(
        signal_id="cht_minus_oat_deg_c",
        unit="deg_C",
        value=cht_obs.value - oat_obs.value,
        quality=QualityStatus.VALID,
        target_time_s=target_time_s,
        source_id=source_id,
        session_id=session_id,
        input_ids=inputs,
    )