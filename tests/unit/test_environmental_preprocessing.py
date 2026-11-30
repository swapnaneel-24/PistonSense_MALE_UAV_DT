"""Unit tests for B-05 causal environmental preprocessing."""

import pytest

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    TimestampBundle,
)
from pistonsense.preprocessing import (
    compute_dry_air_density_kg_m3,
    compute_mass_flux_proxy_kg_m2_s,
    compute_temperature_delta_deg_c,
    select_causal_measurement,
)


def _obs(
    signal_id: str,
    value: float | None,
    unit: str,
    t_s: float,
    quality: QualityStatus = QualityStatus.VALID,
    session_id: str = "test_sess",
) -> CanonicalMeasurement:
    return CanonicalMeasurement(
        signal_id=signal_id,
        value=value if quality == QualityStatus.VALID else None,
        unit=unit,
        provenance=ProvenanceCategory.NATIVE,
        quality=quality,
        timestamps=TimestampBundle(source_time_s=t_s),
        source_id="test_src",
        session_id=session_id,
    )


def test_dry_air_density_reference_cases() -> None:
    p_obs = _obs("atmospheric_pressure_kpa", 101.325, "kPa", 10.0)
    t_obs = _obs("oat_deg_c", 15.0, "deg_C", 10.0)

    unverified = compute_dry_air_density_kg_m3(p_obs, t_obs, target_time_s=10.0, session_id="test_sess")
    assert unverified.quality == QualityStatus.INVALID
    assert unverified.value is None

    rho = compute_dry_air_density_kg_m3(
        p_obs,
        t_obs,
        target_time_s=10.0,
        session_id="test_sess",
        pressure_semantics_verified=True,
    )
    assert rho.quality == QualityStatus.VALID
    assert rho.provenance == ProvenanceCategory.DERIVED
    assert rho.value is not None
    assert abs(rho.value - 1.225008) < 1e-4
    assert rho.extra is not None
    assert "max_constituent_age_s" in rho.extra


def test_causal_selection_blocks_future_and_stale_observations() -> None:
    obs_list = [
        _obs("oat_deg_c", 10.0, "deg_C", 1.0),
        _obs("oat_deg_c", 25.0, "deg_C", 5.0),
    ]
    picked = select_causal_measurement(obs_list, signal_id="oat_deg_c", target_time_s=3.0, max_age_s=5.0)
    assert picked is not None
    assert picked.value == 10.0

    expired = select_causal_measurement(obs_list, signal_id="oat_deg_c", target_time_s=10.0, max_age_s=2.0)
    assert expired is None


def test_quality_propagation_and_invalid_domains() -> None:
    bad_temp = _obs("oat_deg_c", -300.0, "deg_C", 2.0)
    p_obs = _obs("atmospheric_pressure_kpa", 101.325, "kPa", 2.0)
    rho_bad = compute_dry_air_density_kg_m3(
        p_obs,
        bad_temp,
        target_time_s=2.0,
        session_id="test_sess",
        pressure_semantics_verified=True,
    )
    assert rho_bad.quality == QualityStatus.INVALID
    assert rho_bad.value is None

    stale_p = _obs("atmospheric_pressure_kpa", 101.325, "kPa", 1.0, quality=QualityStatus.STALE)
    ok_t = _obs("oat_deg_c", 15.0, "deg_C", 5.0)
    rho_stale = compute_dry_air_density_kg_m3(
        stale_p,
        ok_t,
        target_time_s=5.0,
        max_age_s=1.0,
        session_id="test_sess",
        pressure_semantics_verified=True,
    )
    assert rho_stale.quality == QualityStatus.STALE
    assert rho_stale.value is None

    rho_valid = _obs("air_density_kg_m3", 1.2, "kg/m^3", 5.0)
    tas_valid = _obs("true_airspeed_m_s", 40.0, "m/s", 5.0)
    flux = compute_mass_flux_proxy_kg_m2_s(rho_valid, tas_valid, target_time_s=5.0, session_id="test_sess")
    assert flux.quality == QualityStatus.VALID
    assert flux.value == 48.0

    neg_tas = _obs("true_airspeed_m_s", -5.0, "m/s", 5.0)
    flux_neg = compute_mass_flux_proxy_kg_m2_s(rho_valid, neg_tas, target_time_s=5.0, session_id="test_sess")
    assert flux_neg.quality == QualityStatus.INVALID
    assert flux_neg.value is None

    with pytest.raises(ValueError):
        compute_mass_flux_proxy_kg_m2_s(rho_valid, ok_t, target_time_s=5.0, session_id="test_sess")

    cht_obs = _obs("cht_deg_c", 190.0, "deg_C", 5.0)
    delta_t = compute_temperature_delta_deg_c(cht_obs, ok_t, target_time_s=5.0, session_id="test_sess")
    assert delta_t.quality == QualityStatus.VALID
    assert delta_t.value == 175.0