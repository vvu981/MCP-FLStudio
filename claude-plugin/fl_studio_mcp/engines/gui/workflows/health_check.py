"""Phase 1 end-to-end verification workflow against FL Studio."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING, Any

from ..exceptions import GUIError, VerificationError
from ..models import GUIActionResult, VerificationResult

if TYPE_CHECKING:
    from .. import GUIEngine


def run_basic_fl_verification(
    engine: GUIEngine,
    *,
    toggle_key: str = "f6",
    restore: bool = True,
    save_evidence: bool = True,
    ocr_limit: int = 25,
    timeout_s: float = 2.0,
) -> GUIActionResult:
    """Demonstrate and verify end-to-end Phase 1 GUI control on FL Studio.

    Steps:
      1. Detect FL Studio process/window and check it is running.
      2. Inspect window metadata (title, rect, DPI, secondary windows).
      3. Focus and restore FL Studio if minimized.
      4. Capture the main window screenshot.
      5. Extract visible UI texts via OCR.
      6. Perform a safe, non-destructive toggle (default ``F6`` = Channel Rack).
      7. Capture after-state and verify visual change.
      8. Optionally toggle back to restore original UI layout.
    """
    started = time.monotonic()
    action_name = "verify_fl_gui_workflow"
    try:
        if not engine.window_manager.is_running():
            return GUIActionResult(
                ok=False,
                status="WINDOW_NOT_FOUND",
                action=action_name,
                errors=["FL Studio is not running (main window not found)."],
                duration_ms=int((time.monotonic() - started) * 1000),
            )

        win = engine.window_manager.focus_main_window(restore_if_minimized=True)
        secondary = engine.window_manager.list_secondary_windows()
        before_cap = engine.vision.capture(save=save_evidence, window=win)

        ocr_items: list[dict[str, Any]] = []
        ocr_error: str | None = None
        try:
            items = engine.ocr.extract_text(before_cap)
            ocr_items = [item.to_dict() for item in items[: max(1, ocr_limit)]]
            total_ocr = len(items)
        except GUIError as exc:
            total_ocr = 0
            ocr_error = str(exc)

        engine.input.press_key(toggle_key, auto_focus=True)

        diff = None
        after_cap = None
        deadline = time.monotonic() + max(0.2, timeout_s)
        while True:
            engine.input._check_cancelled()
            after_cap = engine.vision.capture(save=False, window=win)
            diff = engine.vision.compare(before_cap, after_cap, roi=None)
            if diff.changed or time.monotonic() >= deadline:
                break
            time.sleep(min(engine.config.poll_interval_s, 0.1))

        after_path = None
        if save_evidence and after_cap is not None:
            after_path = engine.vision.capture(save=True, window=win).path

        restored = False
        if restore:
            engine.input.press_key(toggle_key, auto_focus=True)
            restored = True

        assert diff is not None
        if not diff.changed:
            raise VerificationError(
                f"Pressed {toggle_key!r} on FL Studio, but screen diff "
                f"({diff.diff_ratio:.6f}) stayed below threshold "
                f"({engine.config.verify_diff_threshold})."
            )

        return GUIActionResult(
            ok=True,
            status="OK",
            action=action_name,
            target_window=win.to_dict(),
            result={
                "secondary_windows": [w.to_dict() for w in secondary],
                "before_screenshot": before_cap.to_dict(),
                "after_screenshot": after_path,
                "ocr_count": total_ocr,
                "ocr_sample": ocr_items,
                "ocr_error": ocr_error,
                "interaction": {"type": "press_key", "key": toggle_key, "restored": restored},
            },
            verification=VerificationResult(
                verified=True,
                method="visual_diff",
                details=diff.to_dict(),
            ),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except GUIError as exc:
        target = None
        with contextlib.suppress(GUIError):
            target = engine.window_manager.get_main_window().to_dict()
        return GUIActionResult(
            ok=False,
            status=exc.code,
            action=action_name,
            target_window=target,
            errors=[str(exc)],
            duration_ms=int((time.monotonic() - started) * 1000),
        )
