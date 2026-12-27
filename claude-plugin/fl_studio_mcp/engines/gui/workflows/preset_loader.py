"""Conservative GUI workflow for opening a plugin preset browser and selecting a named preset."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

from ..exceptions import GUIError, VerificationError
from ..models import GUIActionResult, VerificationResult

if TYPE_CHECKING:
    from ... import GUIEngine


def load_preset_from_plugin(
    engine: GUIEngine,
    *,
    plugin_name: str,
    preset_name: str,
    confirmed: bool = False,
    dry_run: bool = False,
    timeout_s: float = 8.0,
) -> GUIActionResult:
    """Search for a preset in a currently visible plugin window using OCR."""
    started = time.monotonic()
    action = "load_preset"
    plugin = plugin_name.strip()
    preset = preset_name.strip()

    if not plugin or not preset:
        return GUIActionResult(
            ok=False,
            status="INPUT_GUARD_BLOCKED",
            action=action,
            errors=["plugin_name and preset_name must not be empty."],
            duration_ms=int((time.monotonic() - started) * 1000),
        ).to_dict()
    if not confirmed and not dry_run:
        return GUIActionResult(
            ok=False,
            status="CONFIRMATION_REQUIRED",
            action=action,
            result={"plugin": plugin, "preset": preset},
            errors=[
                "Loading a preset changes plugin state. Re-run with confirmed=True."
            ],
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
                        "locate the plugin window or plugin text",
                        "open or locate the preset browser",
                        "search and activate the exact preset name",
                        "verify visual and, where exposed, native preset state",
                    ],
                    "plugin": plugin,
                    "preset": preset,
                },
                verification=VerificationResult(
                    verified=False,
                    method="dry_run",
                    details={"no GUI action executed": True},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        secondary = engine.window_manager.list_secondary_windows()
        plugin_window_visible = any(
            plugin.lower() in item.title.lower()
            or plugin.lower() in item.class_name.lower()
            for item in secondary
        )
        if not plugin_window_visible:
            cap = engine.vision.capture(save=False, window=win)
            plugin_hits = engine.ocr.find_text(
                cap, plugin, exact=False, case_sensitive=False
            )
            if not plugin_hits:
                return GUIActionResult(
                    ok=False,
                    status="PLUGIN_WINDOW_NOT_FOUND",
                    action=action,
                    target_window=win.to_dict(),
                    result={"plugin": plugin, "preset": preset},
                    errors=[
                        f"Plugin {plugin!r} was not visible by window title or OCR."
                    ],
                    duration_ms=int((time.monotonic() - started) * 1000),
                ).to_dict()

        cap = engine.vision.capture(save=False, window=win)
        preset_menu_hits = engine.ocr.find_text(
            cap, "Preset", exact=False, case_sensitive=False
        )
        if not preset_menu_hits:
            return GUIActionResult(
                ok=False,
                status="PRESET_MENU_NOT_FOUND",
                action=action,
                target_window=win.to_dict(),
                result={"plugin": plugin, "preset": preset},
                errors=[
                    "No visible preset-browser label was found. "
                    "Open the plugin preset menu manually before retrying."
                ],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        menu_hit = preset_menu_hits[0]
        engine.input.click(menu_hit.center_x, menu_hit.center_y, relative=True)
        time.sleep(max(0.1, engine.config.action_delay_s))
        engine.input.type_text(preset)
        time.sleep(max(0.1, engine.config.action_delay_s))

        cap = engine.vision.capture(save=False, window=win)
        preset_hits = engine.ocr.find_text(
            cap, preset, exact=True, case_sensitive=False
        )
        if not preset_hits:
            preset_hits = engine.ocr.find_text(
                cap, preset, exact=False, case_sensitive=False
            )
        if not preset_hits:
            return GUIActionResult(
                ok=False,
                status="PRESET_RESULT_NOT_FOUND",
                action=action,
                target_window=win.to_dict(),
                result={"plugin": plugin, "preset": preset},
                errors=[f"No visible OCR match for preset {preset!r} was found."],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        hit = preset_hits[0]
        engine.input.click(hit.center_x, hit.center_y, relative=True)
        engine.input.press_key("enter")

        deadline = time.monotonic() + max(0.5, timeout_s)
        while time.monotonic() < deadline:
            after = engine.vision.capture(save=False, window=win)
            diff = engine.vision.compare(before, after)
            if diff.changed:
                return GUIActionResult(
                    ok=True,
                    status="OK",
                    action=action,
                    target_window=win.to_dict(),
                    result={
                        "plugin": plugin,
                        "preset": preset,
                        "matched_text": hit.text,
                        "matched_confidence": hit.confidence,
                    },
                    verification=VerificationResult(
                        verified=True,
                        method="visual_diff",
                        details=diff.to_dict(),
                    ),
                    duration_ms=int((time.monotonic() - started) * 1000),
                ).to_dict()
            time.sleep(engine.config.poll_interval_s)

        raise VerificationError(
            "The preset was selected, but the plugin interface did not "
            "produce a measurable visual change."
        )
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
