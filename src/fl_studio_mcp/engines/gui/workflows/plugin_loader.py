"""Verified GUI workflows for installing plugins into an existing FL Studio project."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

from ..exceptions import GUIError, VerificationError
from ..models import GUIActionResult, VerificationResult
from ._selection import activate_ocr_match, find_ocr_match, wait_for_visual_change

if TYPE_CHECKING:
    from ... import GUIEngine


def load_plugin_from_picker(
    engine: GUIEngine,
    *,
    name: str,
    as_generator: bool = True,
    confirmed: bool = False,
    dry_run: bool = False,
    timeout_s: float = 8.0,
) -> GUIActionResult:
    """Open FL's Plugin Picker, search for an exact plugin name, and load it."""
    started = time.monotonic()
    action = "load_plugin"
    clean_name = name.strip()

    if not clean_name:
        return GUIActionResult(
            ok=False,
            status="INPUT_GUARD_BLOCKED",
            action=action,
            errors=["Plugin name must not be empty."],
            duration_ms=int((time.monotonic() - started) * 1000),
        ).to_dict()

    if not confirmed and not dry_run:
        return GUIActionResult(
            ok=False,
            status="CONFIRMATION_REQUIRED",
            action=action,
            errors=[
                "Loading a plugin changes the project. Re-run with confirmed=True "
                "after the user has confirmed the plugin name."
            ],
            result={"requested_plugin": clean_name, "as_generator": as_generator},
            duration_ms=int((time.monotonic() - started) * 1000),
        ).to_dict()

    try:
        win = engine.window_manager.focus_main_window(restore_if_minimized=True)
        before = engine.vision.capture(save=False, window=win)

        if dry_run:
            return GUIActionResult(
                ok=True,
                status="DRY_RUN",
                action=action,
                target_window=win.to_dict(),
                result={
                    "planned": [
                        "focus FL Studio",
                        "press F8 to open Plugin Picker",
                        "type the exact plugin name",
                        "match and activate the exact result",
                        "verify the plugin appears or visual state changes",
                    ],
                    "requested_plugin": clean_name,
                    "as_generator": as_generator,
                },
                verification=VerificationResult(
                    verified=False,
                    method="dry_run",
                    details={"no GUI action executed": True},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        engine.input.press_key("f8")
        deadline = time.monotonic() + max(0.5, timeout_s)
        picker_window = None
        allowed_picker_hwnds: set[int] = set()
        while time.monotonic() < deadline:
            if engine.input.cancel_event.is_set():
                raise GUIError("Operation cancelled.", code="OPERATION_CANCELLED")
            picker_windows = [
                item
                for item in engine.window_manager.list_secondary_windows()
                if item.class_name == "TPlugListForm"
            ]
            allowed_picker_hwnds.update(item.hwnd for item in picker_windows)
            for candidate in picker_windows:
                cap = engine.vision.capture(save=False, window=candidate)
                if engine.ocr.extract_text(cap):
                    picker_window = candidate
                    break
            if picker_window is not None:
                break
            time.sleep(engine.config.poll_interval_s)

        if picker_window is None:
            raise VerificationError(
                "The expected FL Studio Plugin Picker window (TPlugListForm) "
                "did not become visible after F8."
            )

        engine.input.type_text(
            clean_name,
            allowed_dialog_hwnds=allowed_picker_hwnds,
        )
        time.sleep(max(0.1, engine.config.action_delay_s))

        hit = None
        search_window = None
        search_capture = None
        for candidate in picker_windows:
            cap = engine.vision.capture(save=False, window=candidate)
            matches = find_ocr_match(engine, cap, clean_name)
            if matches:
                picker_window = candidate
                hit = matches[0]
                break
            search_window = candidate
            search_capture = cap
        if hit is None:
            visible_ocr_text = (
                [item.text for item in engine.ocr.extract_text(search_capture)[:30]]
                if search_capture is not None
                else []
            )
            return GUIActionResult(
                ok=False,
                status="PLUGIN_RESULT_NOT_FOUND",
                action=action,
                target_window=win.to_dict(),
                result={
                    "requested_plugin": clean_name,
                    "search_text_entered": True,
                    "picker_open": True,
                    "picker_window": (
                        {
                            "hwnd": search_window.hwnd,
                            "rect": search_window.rect.to_dict(),
                        }
                        if search_window is not None
                        else None
                    ),
                    "visible_ocr_text": visible_ocr_text,
                },
                errors=[
                    f"No visible OCR match for plugin {clean_name!r} was found "
                    "after opening Plugin Picker."
                ],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        activate_ocr_match(
            engine,
            hit,
            allowed_dialog_hwnds=allowed_picker_hwnds,
            coordinate_offset=(
                picker_window.rect.x - win.rect.x,
                picker_window.rect.y - win.rect.y,
            ),
        )

        diff = wait_for_visual_change(
            engine,
            before,
            win,
            timeout_s=timeout_s,
        )
        if diff is None:
            raise VerificationError(
                "The plugin name was selected, but the FL interface did not "
                "produce a measurable visual change."
            )

        return GUIActionResult(
            ok=True,
            status="OK",
            action=action,
            target_window=win.to_dict(),
            result={
                "requested_plugin": clean_name,
                "as_generator": as_generator,
                "matched_text": hit.text,
                "matched_confidence": hit.confidence,
                "picker_opened": True,
            },
            verification=VerificationResult(
                verified=True, method="visual_diff", details=diff.to_dict()
            ),
            duration_ms=int((time.monotonic() - started) * 1000),
        ).to_dict()
    except GUIError as exc:
        target = None
        with contextlib.suppress(GUIError):
            target = engine.window_manager.get_main_window().to_dict()
        return GUIActionResult(
            ok=False,
            status=exc.code,
            action=action,
            target_window=target,
            errors=[str(exc)],
            duration_ms=int((time.monotonic() - started) * 1000),
        ).to_dict()
