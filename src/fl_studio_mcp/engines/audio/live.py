"""Bounded, in-memory loopback capture and objective signal metrics."""

from __future__ import annotations

import math
import sys
from typing import Any

SAMPLE_RATE = 48_000
MAX_CAPTURE_SECONDS = 30
_FULL_SCALE_THRESHOLD = 0.999
_SILENCE_THRESHOLD = 1e-8


class LiveAudioError(RuntimeError):
    """Base error for live audio capture."""


class LiveAudioUnsupported(LiveAudioError):
    """Raised when the current platform does not provide the requested backend."""


class LiveAudioDependencyMissing(LiveAudioError):
    """Raised when the optional live audio dependency is not installed."""


def _soundcard():
    if sys.platform != "win32":
        raise LiveAudioUnsupported(
            "Live WASAPI loopback capture is currently supported on Windows."
        )
    try:
        import soundcard
    except ImportError as exc:
        raise LiveAudioDependencyMissing(
            "Live audio capture is optional. Install it with "
            "`pip install -e '.[audio-live]'`."
        ) from exc
    return soundcard


def list_loopback_devices() -> list[dict[str, Any]]:
    """List Windows speaker loopback devices without starting a capture."""
    soundcard = _soundcard()
    try:
        devices = soundcard.all_microphones(include_loopback=True)
        loopbacks = [device for device in devices if device.isloopback]
    except Exception as exc:
        raise LiveAudioError(
            f"Could not enumerate WASAPI loopback devices: {type(exc).__name__}: {exc}"
        ) from exc

    return sorted(
        (
            {
                "id": str(device.id),
                "name": device.name,
                "channels": len(device.channels)
                if not isinstance(device.channels, int)
                else device.channels,
            }
            for device in loopbacks
        ),
        key=lambda device: (device["name"].casefold(), device["id"]),
    )


def _dbfs(amplitude: float) -> float | None:
    return round(20.0 * math.log10(amplitude), 2) if amplitude > 0 else None


def analyze_samples(samples, *, sample_rate: int = SAMPLE_RATE) -> dict[str, Any]:
    """Summarize captured frames; does not store or transmit the samples."""
    import numpy as np

    audio = np.asarray(samples, dtype=np.float64)
    if audio.ndim == 1:
        audio = audio.reshape(-1, 1)
    if audio.ndim != 2 or audio.shape[0] == 0 or audio.shape[1] == 0:
        raise LiveAudioError("Loopback returned no audio frames.")
    if not np.isfinite(audio).all():
        raise LiveAudioError("Loopback returned non-finite audio samples.")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive.")

    frame_count, channel_count = audio.shape
    peak = float(np.max(np.abs(audio)))
    rms = float(np.sqrt(np.mean(np.square(audio))))
    full_scale_count = int(np.count_nonzero(np.abs(audio) >= _FULL_SCALE_THRESHOLD))
    frames_per_window = max(1, sample_rate // 10)
    window_rms = np.array([
        np.sqrt(np.mean(np.square(audio[start:start + frames_per_window])))
        for start in range(0, frame_count, frames_per_window)
    ])
    quiet_window_pct = round(
        100.0 * float(np.count_nonzero(window_rms <= 10 ** (-60.0 / 20.0)))
        / len(window_rms),
        2,
    )
    quiet_window_level_dbfs = _dbfs(float(np.percentile(window_rms, 10)))

    if rms <= _SILENCE_THRESHOLD:
        bands_pct = None
        centroid_hz = None
        assessment = "silence_or_no_signal"
        observations = ["No meaningful signal was captured."]
    else:
        window = np.hanning(frame_count).reshape(-1, 1)
        spectrum = np.fft.rfft(audio * window, axis=0)
        power = np.mean(np.square(np.abs(spectrum)), axis=1)
        frequencies = np.fft.rfftfreq(frame_count, d=1.0 / sample_rate)
        low = float(power[frequencies < 250].sum())
        mid = float(power[(frequencies >= 250) & (frequencies < 4000)].sum())
        high = float(power[frequencies >= 4000].sum())
        total = low + mid + high
        bands_pct = (
            {
                "low": round(100.0 * low / total, 2),
                "mid": round(100.0 * mid / total, 2),
                "high": round(100.0 * high / total, 2),
            }
            if total > 0
            else None
        )
        centroid_hz = (
            round(float(np.sum(frequencies * power) / total), 1)
            if total > 0
            else None
        )
        if full_scale_count:
            assessment = "possible_clipping"
            observations = [
                "Samples reached near full scale; this indicates clipping risk, "
                "not proof of audible distortion."
            ]
        elif peak >= 10 ** (-1.0 / 20.0):
            assessment = "low_headroom"
            observations = ["Peak is within 1 dB of full scale; little peak headroom remains."]
        else:
            assessment = "signal_present"
            observations = [
                "No near-full-scale samples were observed; metrics describe this "
                "capture, not overall mix quality."
            ]

    peak_dbfs = _dbfs(peak)
    rms_dbfs = _dbfs(rms)
    return {
        "sample_rate_hz": sample_rate,
        "duration_sec": round(frame_count / sample_rate, 3),
        "channel_count": channel_count,
        "rms_dbfs": rms_dbfs,
        "peak_dbfs": peak_dbfs,
        "crest_factor_db": (
            round(peak_dbfs - rms_dbfs, 2)
            if peak_dbfs is not None and rms_dbfs is not None
            else None
        ),
        "full_scale_sample_count": full_scale_count,
        "full_scale_sample_pct": round(
            100.0 * full_scale_count / audio.size, 6
        ),
        "quiet_window_pct_below_minus60_dbfs": quiet_window_pct,
        "quiet_window_10th_percentile_dbfs": quiet_window_level_dbfs,
        "spectral_centroid_hz": centroid_hz,
        "bands_pct": bands_pct,
        "band_edges_hz": {"low": "<250", "mid": "250-4000", "high": ">4000"},
        "assessment": assessment,
        "observations": observations,
    }


def capture_and_analyze(
    device_id: str,
    *,
    duration_sec: float = 5.0,
) -> dict[str, Any]:
    """Record a bounded loopback sample in memory and return signal metrics."""
    if not math.isfinite(duration_sec) or not 1 <= duration_sec <= MAX_CAPTURE_SECONDS:
        raise ValueError(f"duration_sec must be between 1 and {MAX_CAPTURE_SECONDS} seconds.")
    if not device_id:
        raise ValueError("device_id is required; list loopback devices first.")

    soundcard = _soundcard()
    try:
        devices = soundcard.all_microphones(include_loopback=True)
        device = next(
            (
                item for item in devices
                if item.isloopback and str(item.id) == device_id
            ),
            None,
        )
        if device is None:
            raise LiveAudioError(
                "The selected loopback device is unavailable; list devices again "
                "and choose a current id."
            )
        frames = int(round(duration_sec * SAMPLE_RATE))
        # Record all channels: SoundCard documents a WASAPI issue when only one
        # channel is requested. The capture remains in memory and is discarded.
        samples = device.record(numframes=frames, samplerate=SAMPLE_RATE)
    except LiveAudioError:
        raise
    except Exception as exc:
        raise LiveAudioError(
            f"WASAPI loopback capture failed: {type(exc).__name__}: {exc}"
        ) from exc

    metrics = analyze_samples(samples)
    return {
        "capture_mode": "WASAPI loopback",
        "device": {"id": device_id, "name": device.name},
        **metrics,
    }
