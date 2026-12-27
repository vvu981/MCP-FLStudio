"""Shared OCR selection and visual-verification steps for GUI workflows."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..models import CaptureResult, DiffResult, OCRItem, WindowInfo

if TYPE_CHECKING:
    from .. import GUIEngine


def find_ocr_match(engine: GUIEngine, capture: CaptureResult, query: str) -> list[OCRItem]:
    """Prefer exact and partial matches, then tolerate OCR whitespace errors."""
    items = engine.ocr.extract_text(capture)
    needle = query.strip().casefold()

    exact = [item for item in items if item.text.casefold() == needle]
    if exact:
        return sorted(exact, key=lambda item: item.confidence, reverse=True)

    partial = [item for item in items if needle in item.text.casefold()]
    if partial:
        return sorted(partial, key=lambda item: item.confidence, reverse=True)

    normalized_needle = "".join(char for char in needle if char.isalnum())
    if not normalized_needle:
        return []
    normalized = [
        item
        for item in items
        if normalized_needle
        in "".join(char for char in item.text.casefold() if char.isalnum())
    ]
    return sorted(normalized, key=lambda item: item.confidence, reverse=True)


def activate_ocr_match(
    engine: GUIEngine,
    match: OCRItem,
    *,
    allowed_dialog_hwnds: set[int] | None = None,
    coordinate_offset: tuple[int, int] = (0, 0),
) -> None:
    """Click an OCR match and activate it, preserving optional dialog scoping."""
    engine.input.click(
        match.center_x + coordinate_offset[0],
        match.center_y + coordinate_offset[1],
        relative=True,
        allowed_dialog_hwnds=allowed_dialog_hwnds,
    )
    engine.input.press_key("enter", allowed_dialog_hwnds=allowed_dialog_hwnds)


def wait_for_visual_change(
    engine: GUIEngine,
    before: CaptureResult,
    window: WindowInfo,
    *,
    timeout_s: float,
) -> DiffResult | None:
    """Return the first visible change before timeout, or ``None``."""
    deadline = time.monotonic() + max(0.5, timeout_s)
    while time.monotonic() < deadline:
        after = engine.vision.capture(save=False, window=window)
        diff = engine.vision.compare(before, after)
        if diff.changed:
            return diff
        time.sleep(engine.config.poll_interval_s)
    return None
