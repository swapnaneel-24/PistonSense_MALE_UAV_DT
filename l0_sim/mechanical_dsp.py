from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from pistonsense.baselines.mechanical import compute_crest_factor, compute_rms

try:
    import numpy as np  # type: ignore
except ImportError:  # pragma: no cover
    np = None  # type: ignore


@dataclass(frozen=True)
class MechanicalFeatures:
    """Deterministic time-domain, FFT, and shaft-order summary for a waveform window."""

    sample_count: int
    rms: float | None
    crest_factor: float | None
    kurtosis: float | None
    dominant_freq_hz: float | None
    order_0_5x_amp: float | None
    order_1_0x_amp: float | None
    order_2_0x_amp: float | None


def compute_kurtosis(samples: Sequence[float]) -> float | None:
    """Compute Pearson kurtosis (mean((x - mu)^4) / var^2); returns None if undefined."""
    if len(samples) < 2:
        return None
    vals: list[float] = []
    for s in samples:
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s)):
            return None
        vals.append(float(s))

    n = float(len(vals))
    mean = sum(vals) / n
    centered = [v - mean for v in vals]
    m2 = sum(c * c for c in centered) / n
    if m2 <= 1e-24:
        return None
    m4 = sum((c * c) ** 2 for c in centered) / n
    return m4 / (m2 * m2)


def compute_fft_spectrum(
    samples: Sequence[float],
    *,
    sample_rate_hz: float,
) -> tuple[list[float], list[float]] | None:
    """Return (freqs_hz, single_sided_amp) for finite samples and positive sample_rate_hz."""
    if not samples:
        return None
    if (
        isinstance(sample_rate_hz, bool)
        or not isinstance(sample_rate_hz, (int, float))
        or not math.isfinite(float(sample_rate_hz))
        or float(sample_rate_hz) <= 0.0
    ):
        raise ValueError("sample_rate_hz must be positive and finite")

    vals: list[float] = []
    for s in samples:
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s)):
            return None
        vals.append(float(s))

    n = len(vals)
    fs = float(sample_rate_hz)

    if np is not None:
        arr = np.asarray(vals, dtype=float)
        # Hann window to reduce spectral leakage on finite windows
        win = np.hanning(n)
        win_sum = float(np.sum(win))
        scale = (2.0 / win_sum) if win_sum > 0.0 else (2.0 / n)
        spec = np.fft.rfft(arr * win)
        amps = (np.abs(spec) * scale).tolist()
        freqs = np.fft.rfftfreq(n, d=1.0 / fs).tolist()
        return freqs, amps

    # Pure-Python fallback via DFT if numpy is unavailable
    half = n // 2 + 1
    freqs = [k * fs / n for k in range(half)]
    amps = []
    for k in range(half):
        re = 0.0
        im = 0.0
        for idx, x in enumerate(vals):
            angle = -2.0 * math.pi * k * idx / n
            re += x * math.cos(angle)
            im += x * math.sin(angle)
        amps.append((2.0 / n) * math.hypot(re, im))
    return freqs, amps


def _nearest_bin_amp(freqs: Sequence[float], amps: Sequence[float], target_hz: float, tol_hz: float) -> float:
    best_amp = 0.0
    best_dist = float("inf")
    for f, a in zip(freqs, amps):
        d = abs(f - target_hz)
        if d <= tol_hz and d < best_dist:
            best_dist = d
            best_amp = a
    return best_amp


def extract_mechanical_features(
    samples: Sequence[float],
    *,
    sample_rate_hz: float,
    rpm: float,
) -> MechanicalFeatures:
    """Extract RMS, crest factor, kurtosis, dominant frequency, and 0.5x/1.0x/2.0x orders."""
    rms = compute_rms(samples)
    cf = compute_crest_factor(samples, eps=1e-12) if rms is not None else None
    kurt = compute_kurtosis(samples)
    spec = compute_fft_spectrum(samples, sample_rate_hz=sample_rate_hz)

    if spec is None:
        return MechanicalFeatures(
            sample_count=len(samples),
            rms=rms,
            crest_factor=cf,
            kurtosis=kurt,
            dominant_freq_hz=None,
            order_0_5x_amp=None,
            order_1_0x_amp=None,
            order_2_0x_amp=None,
        )

    freqs, amps = spec
    # Ignore DC bin (index 0) when finding dominant oscillation frequency
    if len(freqs) > 1:
        max_idx = max(range(1, len(amps)), key=lambda i: amps[i])
        dom_freq: float | None = freqs[max_idx]
    else:
        dom_freq = None

    # Cutoff guard when RPM <= 0 or non-finite to avoid division/order errors
    if isinstance(rpm, bool) or not isinstance(rpm, (int, float)) or not math.isfinite(float(rpm)) or float(rpm) <= 0.0:
        return MechanicalFeatures(
            sample_count=len(samples),
            rms=rms,
            crest_factor=cf,
            kurtosis=kurt,
            dominant_freq_hz=dom_freq,
            order_0_5x_amp=None,
            order_1_0x_amp=None,
            order_2_0x_amp=None,
        )

    f_shaft_hz = float(rpm) / 60.0
    df = freqs[1] - freqs[0] if len(freqs) > 1 else 1.0
    tol = max(df * 1.5, f_shaft_hz * 0.05)
    nyquist = 0.5 * float(sample_rate_hz)

    def _order_val(order_mult: float) -> float | None:
        target_f = order_mult * f_shaft_hz
        if target_f <= 0.0 or target_f > nyquist:
            return None
        return round(_nearest_bin_amp(freqs, amps, target_f, tol), 6)

    return MechanicalFeatures(
        sample_count=len(samples),
        rms=round(rms, 6) if rms is not None else None,
        crest_factor=round(cf, 6) if cf is not None else None,
        kurtosis=round(kurt, 6) if kurt is not None else None,
        dominant_freq_hz=round(dom_freq, 4) if dom_freq is not None else None,
        order_0_5x_amp=_order_val(0.5),
        order_1_0x_amp=_order_val(1.0),
        order_2_0x_amp=_order_val(2.0),
    )
