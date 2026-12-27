"""Centralized configuration for the GUI Automation Engine."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "off", "no")


@dataclass(frozen=True)
class GUIConfig:
    """Runtime settings for window management, input safety, vision, and OCR."""

    fl_window_class: str = "TFruityLoopsMainForm"
    fl_process_names: tuple[str, ...] = (
        "fl64.exe",
        "fl.exe",
        "fl64 (scaled).exe",
    )
    focus_settle_s: float = 0.25
    action_delay_s: float = 0.10
    default_timeout_s: float = 5.0
    poll_interval_s: float = 0.10
    verify_diff_threshold: float = 0.002
    pixel_diff_tolerance: int = 12
    template_confidence: float = 0.85
    ocr_min_confidence: float = 0.45
    ocr_upscale: float = 2.0
    ocr_backend: str = "rapidocr"
    shots_dir: Path = Path.home() / ".flstudio-mcp" / "shots"
    shots_max_age_s: int = 7 * 24 * 3600
    require_active_focus: bool = True
    fail_on_unexpected_dialog: bool = True

    @classmethod
    def from_env(cls) -> GUIConfig:
        """Build configuration from ``FLSTUDIO_GUI_*`` environment variables."""
        shots_override = os.environ.get("FLSTUDIO_GUI_SHOTS_DIR")
        shots_dir = Path(shots_override) if shots_override else cls.shots_dir
        ocr_backend = (
            os.environ.get("FLSTUDIO_GUI_OCR_BACKEND", cls.ocr_backend).strip().lower()
            or cls.ocr_backend
        )
        return cls(
            focus_settle_s=_env_float("FLSTUDIO_GUI_FOCUS_SETTLE_S", cls.focus_settle_s),
            action_delay_s=_env_float("FLSTUDIO_GUI_ACTION_DELAY_S", cls.action_delay_s),
            default_timeout_s=_env_float("FLSTUDIO_GUI_TIMEOUT_S", cls.default_timeout_s),
            poll_interval_s=_env_float("FLSTUDIO_GUI_POLL_INTERVAL_S", cls.poll_interval_s),
            verify_diff_threshold=_env_float(
                "FLSTUDIO_GUI_VERIFY_DIFF_THRESHOLD", cls.verify_diff_threshold
            ),
            template_confidence=_env_float(
                "FLSTUDIO_GUI_TEMPLATE_CONFIDENCE", cls.template_confidence
            ),
            ocr_min_confidence=_env_float(
                "FLSTUDIO_GUI_OCR_MIN_CONFIDENCE", cls.ocr_min_confidence
            ),
            ocr_upscale=_env_float("FLSTUDIO_GUI_OCR_UPSCALE", cls.ocr_upscale),
            ocr_backend=ocr_backend,
            shots_dir=shots_dir,
            require_active_focus=_env_bool(
                "FLSTUDIO_GUI_REQUIRE_FOCUS", cls.require_active_focus
            ),
            fail_on_unexpected_dialog=_env_bool(
                "FLSTUDIO_GUI_FAIL_ON_DIALOG", cls.fail_on_unexpected_dialog
            ),
        )
