"""MCP tools exposing the verified GUI Automation Engine (Phase 1)."""

from __future__ import annotations

import threading
import time
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from pydantic import Field

from .. import protocol, safety
from ..connection import fetch_all_pages, get_bridge
from ..engines.gui import GUIEngine, create_gui_engine
from ..engines.gui.exceptions import GUIError, InputGuardError, OCRError, WindowNotFoundError
from ..engines.gui.models import GUIActionResult, VerificationResult, WindowRect
from ..engines.gui.workflows.health_check import run_basic_fl_verification
from ..engines.gui.workflows.plugin_controls import (
    inspect_plugin_controls,
    set_plugin_control,
)
from ..engines.gui.workflows.plugin_loader import load_plugin_from_picker
from ..engines.gui.workflows.preset_loader import load_preset_from_plugin
from ..music.plugin_library import list_installed
from ..music.preset_library import list_presets

_engine_lock = threading.Lock()
_engine: GUIEngine | None = None


def get_gui_engine() -> GUIEngine:
    """Return the process-wide GUIEngine singleton (lazy-initialized)."""
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = create_gui_engine()
        return _engine


def set_gui_engine(engine: GUIEngine | None) -> None:
    """Inject a custom or mocked GUIEngine (primarily for testing)."""
    global _engine
    with _engine_lock:
        _engine = engine


def _find_catalog_name(names: list[str], requested: str) -> str | None:
    """Return the first case-insensitive catalog match, preserving its spelling."""
    return next((name for name in names if name.lower() == requested.lower()), None)


def _parse_region(region: list[int] | None) -> WindowRect | None:
    if region is None:
        return None
    if len(region) != 4:
        raise InputGuardError(
            f"region must be [x, y, width, height] with 4 integers; got {region!r}."
        )
    x, y, w, h = (int(v) for v in region)
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        raise InputGuardError(
            f"region requires x,y >= 0 and width,height > 0; got {region!r}."
        )
    return WindowRect(x=x, y=y, width=w, height=h)


def _safe_window_dict(engine: GUIEngine) -> dict[str, Any] | None:
    try:
        return engine.window_manager.get_main_window().to_dict()
    except GUIError:
        return None


def _error_result(
    engine: GUIEngine,
    action: str,
    exc: Exception,
    started: float,
) -> dict[str, Any]:
    code = exc.code if isinstance(exc, GUIError) else "UNEXPECTED_ERROR"
    return GUIActionResult(
        ok=False,
        status=code,
        action=action,
        target_window=_safe_window_dict(engine),
        errors=[f"{type(exc).__name__}: {exc}"],
        duration_ms=int((time.monotonic() - started) * 1000),
    ).to_dict()


def _resolve_click_target(
    engine: GUIEngine,
    *,
    x: int | None,
    y: int | None,
    text: str | None,
    uia_title: str | None,
    relative: bool,
) -> tuple[int, int, bool, dict[str, Any]]:
    """Resolve click target prioritizing UIA, then OCR text, then explicit coords."""
    if uia_title:
        win = engine.window_manager.get_main_window()
        elements = engine.window_manager.find_uia_elements(
            hwnd=win.hwnd, title=uia_title, max_elements=10
        )
        visible = [
            el for el in elements if el.is_visible and el.rect.width > 0 and el.rect.height > 0
        ]
        if not visible:
            raise InputGuardError(f"UIA element matching {uia_title!r} not found.")
        el = visible[0]
        cx, cy = el.rect.center
        rel_x, rel_y = win.rect.to_relative(cx, cy)
        return rel_x, rel_y, True, {"matched_by": "uia", "element": el.to_dict()}

    if text:
        win = engine.window_manager.focus_main_window(restore_if_minimized=True)
        cap = engine.vision.capture(save=False, window=win)
        hits = engine.ocr.find_text(cap, text)
        if not hits:
            raise OCRError(f"No visible text matching {text!r} found via OCR.")
        hit = hits[0]
        return hit.center_x, hit.center_y, True, {"matched_by": "ocr", "match": hit.to_dict()}

    if x is not None and y is not None:
        return int(x), int(y), relative, {"matched_by": "coordinates"}

    raise InputGuardError(
        "Provide either uia_title, text (OCR), or both x and y coordinates."
    )


def _perform_click(
    *,
    action_name: str,
    clicks: int,
    x: int | None,
    y: int | None,
    text: str | None,
    uia_title: str | None,
    button: str,
    relative: bool,
    verify_visual: bool,
    require_change: bool,
    destructive: bool,
    confirmed: bool,
) -> dict[str, Any]:
    started = time.monotonic()
    engine = get_gui_engine()
    try:
        if destructive and not confirmed:
            raise InputGuardError(
                "Destructive click requires explicit confirmed=True.",
                code="CONFIRMATION_REQUIRED",
            )
        tx, ty, use_rel, target_meta = _resolve_click_target(
            engine, x=x, y=y, text=text, uia_title=uia_title, relative=relative
        )
        res = engine.workflows.run_verified_action(
            action_name,
            lambda: {
                **engine.input.click(
                    tx,
                    ty,
                    button=button,
                    clicks=clicks,
                    relative=use_rel,
                    destructive=destructive,
                    confirmed=confirmed,
                    dry_run=safety.is_dry_run(),
                ),
                **target_meta,
            },
            verify_visual=verify_visual,
            require_change=require_change,
            dry_run=safety.is_dry_run(),
        )
        return res.to_dict()
    except Exception as exc:
        return _error_result(engine, action_name, exc, started)


def register(mcp: FastMCP) -> None:
    """Register high-level GUI automation tools on ``mcp``."""
    _RO = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": True}
    _UI_ACT = {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    }

    @mcp.tool(annotations={"title": "GUI: get FL Studio window info", **_RO})
    def fl_gui_get_window_info(
        include_secondary: Annotated[
            bool, Field(description="Include child, floating plugin, and dialog windows.")
        ] = True,
        include_uia: Annotated[
            bool, Field(description="Inspect accessible UI Automation controls.")
        ] = False,
        uia_limit: Annotated[int, Field(ge=1, le=200)] = 40,
    ) -> dict:
        """Detect FL Studio, inspect main window geometry/DPI/focus, and list secondary dialogs."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            main = engine.window_manager.get_main_window()
            secondary = (
                [w.to_dict() for w in engine.window_manager.list_secondary_windows()]
                if include_secondary
                else []
            )
            dialogs = [
                w.to_dict() for w in engine.window_manager.detect_unexpected_dialogs()
            ]
            uia = (
                [
                    el.to_dict()
                    for el in engine.window_manager.find_uia_elements(
                        hwnd=main.hwnd, max_elements=uia_limit
                    )
                ]
                if include_uia
                else []
            )
            return GUIActionResult(
                ok=True,
                status="OK",
                action="get_window_info",
                target_window=main.to_dict(),
                result={
                    "running": True,
                    "secondary_windows": secondary,
                    "unexpected_dialogs": dialogs,
                    "uia_elements": uia,
                },
                verification=VerificationResult(
                    verified=True,
                    method="win32_window_lookup",
                    details={"hwnd": main.hwnd, "pid": main.pid},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()
        except WindowNotFoundError as exc:
            return GUIActionResult(
                ok=False,
                status=exc.code,
                action="get_window_info",
                target_window=None,
                result={"running": False},
                errors=[str(exc)],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()
        except Exception as exc:
            return _error_result(engine, "get_window_info", exc, started)

    @mcp.tool(
        annotations={
            "title": "GUI: focus FL Studio window",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    def fl_gui_focus_window(
        restore_if_minimized: Annotated[
            bool, Field(description="Restore FL Studio if currently minimized.")
        ] = True,
    ) -> dict:
        """Restore and bring FL Studio to the foreground, verifying focus succeeded."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            win = engine.window_manager.focus_main_window(
                restore_if_minimized=restore_if_minimized
            )
            return GUIActionResult(
                ok=True,
                status="OK",
                action="focus_window",
                target_window=win.to_dict(),
                result={"focused": win.is_foreground, "minimized": win.is_minimized},
                verification=VerificationResult(
                    verified=True,
                    method="foreground_pid_check",
                    details={"hwnd": win.hwnd, "is_foreground": win.is_foreground},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()
        except Exception as exc:
            return _error_result(engine, "focus_window", exc, started)

    @mcp.tool(annotations={"title": "GUI: capture FL Studio screenshot", **_RO})
    def fl_gui_screenshot(
        region: Annotated[
            list[int] | None,
            Field(description="Window-relative [x, y, width, height] crop."),
        ] = None,
        whole_screen: Annotated[
            bool, Field(description="Capture entire display instead of FL Studio window.")
        ] = False,
        path: Annotated[
            str | None,
            Field(description="Optional PNG filename inside ~/.flstudio-mcp/shots/."),
        ] = None,
        save: Annotated[bool, Field(description="Persist PNG screenshot to disk.")] = True,
    ) -> dict:
        """Capture FL Studio's window (or relative ROI) with DPI metadata."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            roi = _parse_region(region)
            win = None if whole_screen and roi is None else engine.window_manager.get_main_window()
            cap = engine.vision.capture(
                region=roi,
                whole_screen=whole_screen,
                save=save,
                path=path,
                window=win,
            )
            return GUIActionResult(
                ok=True,
                status="OK",
                action="screenshot",
                target_window=win.to_dict() if win else None,
                result=cap.to_dict(),
                verification=VerificationResult(
                    verified=True,
                    method="image_capture",
                    details={"width": cap.width, "height": cap.height, "path": cap.path},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()
        except Exception as exc:
            return _error_result(engine, "screenshot", exc, started)

    @mcp.tool(annotations={"title": "GUI: find or read text (OCR)", **_RO})
    def fl_gui_find_text(
        query: Annotated[
            str | None,
            Field(description="Text to locate; omit to extract all visible labels."),
        ] = None,
        region: Annotated[
            list[int] | None,
            Field(description="Optional window-relative [x, y, width, height] ROI."),
        ] = None,
        exact: Annotated[bool, Field(description="Require exact text match.")] = False,
        case_sensitive: Annotated[bool, Field(description="Match letter case.")] = False,
        min_confidence: Annotated[
            float | None, Field(ge=0.0, le=1.0, description="Minimum OCR confidence.")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> dict:
        """Extract visible UI text via OCR or search for a label with clickable coordinates."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            roi = _parse_region(region)
            win = engine.window_manager.get_main_window()
            cap = engine.vision.capture(save=False, window=win)
            if query and query.strip():
                items = engine.ocr.find_text(
                    cap,
                    query,
                    region=roi,
                    exact=exact,
                    case_sensitive=case_sensitive,
                    min_confidence=min_confidence,
                )
            else:
                items = engine.ocr.extract_text(
                    cap, region=roi, min_confidence=min_confidence
                )
            trimmed = [item.to_dict() for item in items[:limit]]
            return GUIActionResult(
                ok=True,
                status="OK",
                action="find_text",
                target_window=win.to_dict(),
                result={
                    "query": query,
                    "count": len(items),
                    "matches": trimmed,
                },
                verification=VerificationResult(
                    verified=bool(trimmed) if query else True,
                    method="ocr",
                    details={"backend": engine.ocr.backend.name, "total_matches": len(items)},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()
        except Exception as exc:
            return _error_result(engine, "find_text", exc, started)

    @mcp.tool(annotations={"title": "GUI: find visual template (OpenCV)", **_RO})
    def fl_gui_find_image(
        template_path: Annotated[str, Field(description="Path to PNG template image.")],
        confidence: Annotated[
            float | None, Field(ge=0.1, le=1.0, description="Match threshold (0.1..1.0).")
        ] = None,
        max_results: Annotated[int, Field(ge=1, le=20)] = 5,
    ) -> dict:
        """Locate occurrences of a PNG template inside FL Studio's window via OpenCV."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            win = engine.window_manager.get_main_window()
            cap = engine.vision.capture(save=False, window=win)
            matches = engine.vision.find_template(
                template_path,
                capture=cap,
                confidence=confidence,
                max_results=max_results,
            )
            return GUIActionResult(
                ok=True,
                status="OK",
                action="find_image",
                target_window=win.to_dict(),
                result={
                    "template_path": template_path,
                    "count": len(matches),
                    "matches": [m.to_dict() for m in matches],
                },
                verification=VerificationResult(
                    verified=bool(matches),
                    method="template_match",
                    details={"count": len(matches)},
                ),
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()
        except Exception as exc:
            return _error_result(engine, "find_image", exc, started)

    @mcp.tool(annotations={"title": "GUI: click target in FL Studio", **_UI_ACT})
    def fl_gui_click(
        x: Annotated[int | None, Field(description="Target X coordinate.")] = None,
        y: Annotated[int | None, Field(description="Target Y coordinate.")] = None,
        text: Annotated[
            str | None, Field(description="Locate click target by OCR text.")
        ] = None,
        uia_title: Annotated[
            str | None, Field(description="Locate click target by UI Automation title (preferred).")
        ] = None,
        button: Annotated[Literal["left", "right", "middle"], Field()] = "left",
        relative: Annotated[
            bool, Field(description="True = relative to FL Studio window; False = screen coords.")
        ] = True,
        verify_visual: Annotated[bool, Field(description="Check screen diff after click.")] = True,
        require_change: Annotated[
            bool, Field(description="Fail if no visual change is detected.")
        ] = False,
        destructive: Annotated[bool, Field(description="Mark action as destructive.")] = False,
        confirmed: Annotated[
            bool, Field(description="Explicit confirmation for destructive actions.")
        ] = False,
    ) -> dict:
        """Click an element in FL Studio (UIA title > OCR text > coordinates) with safety guards."""
        return _perform_click(
            action_name="click",
            clicks=1,
            x=x,
            y=y,
            text=text,
            uia_title=uia_title,
            button=button,
            relative=relative,
            verify_visual=verify_visual,
            require_change=require_change,
            destructive=destructive,
            confirmed=confirmed,
        )

    @mcp.tool(annotations={"title": "GUI: double-click target in FL Studio", **_UI_ACT})
    def fl_gui_double_click(
        x: Annotated[int | None, Field(description="Target X coordinate.")] = None,
        y: Annotated[int | None, Field(description="Target Y coordinate.")] = None,
        text: Annotated[str | None, Field(description="Locate target by OCR text.")] = None,
        uia_title: Annotated[
            str | None, Field(description="Locate target by UI Automation title (preferred).")
        ] = None,
        button: Annotated[Literal["left", "right", "middle"], Field()] = "left",
        relative: Annotated[bool, Field()] = True,
        verify_visual: Annotated[bool, Field()] = True,
        require_change: Annotated[bool, Field()] = False,
        destructive: Annotated[bool, Field()] = False,
        confirmed: Annotated[bool, Field()] = False,
    ) -> dict:
        """Double-click an element in FL Studio (UIA title > OCR text > coordinates)."""
        return _perform_click(
            action_name="double_click",
            clicks=2,
            x=x,
            y=y,
            text=text,
            uia_title=uia_title,
            button=button,
            relative=relative,
            verify_visual=verify_visual,
            require_change=require_change,
            destructive=destructive,
            confirmed=confirmed,
        )

    @mcp.tool(annotations={"title": "GUI: move mouse inside FL Studio", **_UI_ACT})
    def fl_gui_move_mouse(
        x: Annotated[int, Field(description="Target X coordinate.")],
        y: Annotated[int, Field(description="Target Y coordinate.")],
        relative: Annotated[bool, Field()] = True,
        duration_s: Annotated[float, Field(ge=0.0, le=5.0)] = 0.0,
    ) -> dict:
        """Move the mouse cursor inside FL Studio's verified window bounds."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            res = engine.workflows.run_verified_action(
                "move_mouse",
                lambda: engine.input.move_mouse(
                    x,
                    y,
                    relative=relative,
                    duration_s=duration_s,
                    dry_run=safety.is_dry_run(),
                ),
                verify_visual=False,
                dry_run=safety.is_dry_run(),
            )
            return res.to_dict()
        except Exception as exc:
            return _error_result(engine, "move_mouse", exc, started)

    @mcp.tool(annotations={"title": "GUI: press key in FL Studio", **_UI_ACT})
    def fl_gui_press_key(
        key: Annotated[str, Field(description="Key name, e.g. 'f6', 'enter', 'esc', 'space'.")],
        verify_visual: Annotated[bool, Field()] = True,
        require_change: Annotated[bool, Field()] = False,
        destructive: Annotated[bool, Field()] = False,
        confirmed: Annotated[bool, Field()] = False,
    ) -> dict:
        """Send a single key press to FL Studio after verifying active focus."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            if destructive and not confirmed:
                raise InputGuardError(
                    "Destructive key press requires explicit confirmed=True.",
                    code="CONFIRMATION_REQUIRED",
                )
            res = engine.workflows.run_verified_action(
                "press_key",
                lambda: engine.input.press_key(
                    key,
                    destructive=destructive,
                    confirmed=confirmed,
                    dry_run=safety.is_dry_run(),
                ),
                verify_visual=verify_visual,
                require_change=require_change,
                dry_run=safety.is_dry_run(),
            )
            return res.to_dict()
        except Exception as exc:
            return _error_result(engine, "press_key", exc, started)

    @mcp.tool(annotations={"title": "GUI: send hotkey to FL Studio", **_UI_ACT})
    def fl_gui_hotkey(
        keys: Annotated[
            list[str],
            Field(min_length=2, max_length=5, description="Ordered key combo, e.g. ['alt', 'f8']."),
        ],
        verify_visual: Annotated[bool, Field()] = True,
        require_change: Annotated[bool, Field()] = False,
        destructive: Annotated[bool, Field()] = False,
        confirmed: Annotated[bool, Field()] = False,
    ) -> dict:
        """Send a keyboard shortcut to FL Studio (blocks destructive keys unless confirmed)."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            res = engine.workflows.run_verified_action(
                "hotkey",
                lambda: engine.input.hotkey(
                    *keys,
                    destructive=destructive,
                    confirmed=confirmed,
                    dry_run=safety.is_dry_run(),
                ),
                verify_visual=verify_visual,
                require_change=require_change,
                dry_run=safety.is_dry_run(),
            )
            return res.to_dict()
        except Exception as exc:
            return _error_result(engine, "hotkey", exc, started)

    @mcp.tool(annotations={"title": "GUI: type text in FL Studio", **_UI_ACT})
    def fl_gui_type_text(
        text: Annotated[str, Field(min_length=1, description="Text to type.")],
        interval_s: Annotated[float, Field(ge=0.0, le=0.5)] = 0.01,
        verify_visual: Annotated[bool, Field()] = True,
        destructive: Annotated[bool, Field()] = False,
        confirmed: Annotated[bool, Field()] = False,
    ) -> dict:
        """Type Unicode text into FL Studio's focused window."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            if destructive and not confirmed:
                raise InputGuardError(
                    "Destructive text input requires explicit confirmed=True.",
                    code="CONFIRMATION_REQUIRED",
                )
            res = engine.workflows.run_verified_action(
                "type_text",
                lambda: engine.input.type_text(
                    text,
                    interval_s=interval_s,
                    destructive=destructive,
                    confirmed=confirmed,
                    dry_run=safety.is_dry_run(),
                ),
                verify_visual=verify_visual,
                dry_run=safety.is_dry_run(),
            )
            return res.to_dict()
        except Exception as exc:
            return _error_result(engine, "type_text", exc, started)

    @mcp.tool(annotations={"title": "GUI: scroll in FL Studio", **_UI_ACT})
    def fl_gui_scroll(
        clicks: Annotated[int, Field(description="Wheel notches (+ up, - down).")],
        x: Annotated[int | None, Field(description="Optional target X.")] = None,
        y: Annotated[int | None, Field(description="Optional target Y.")] = None,
        relative: Annotated[bool, Field()] = True,
        verify_visual: Annotated[bool, Field()] = True,
    ) -> dict:
        """Scroll mouse wheel inside FL Studio's active window."""
        started = time.monotonic()
        engine = get_gui_engine()
        try:
            res = engine.workflows.run_verified_action(
                "scroll",
                lambda: engine.input.scroll(
                    clicks,
                    x=x,
                    y=y,
                    relative=relative,
                    dry_run=safety.is_dry_run(),
                ),
                verify_visual=verify_visual,
                dry_run=safety.is_dry_run(),
            )
            return res.to_dict()
        except Exception as exc:
            return _error_result(engine, "scroll", exc, started)

    @mcp.tool(
        annotations={
            "title": "GUI: load an installed plugin",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    def fl_gui_load_plugin(
        name: Annotated[
            str,
            Field(min_length=1, description="Exact installed plugin name."),
        ],
        as_generator: Annotated[
            bool,
            Field(description="True for a Channel Rack generator; False for a mixer effect."),
        ] = True,
        track: Annotated[
            int,
            Field(ge=0, description="Mixer track used for native verification of an effect."),
        ] = 1,
        slot: Annotated[
            int,
            Field(ge=0, le=9, description="Mixer effect slot used for native verification."),
        ] = 0,
        confirmed: Annotated[
            bool,
            Field(description="Explicit confirmation that loading this plugin is allowed."),
        ] = False,
        timeout_s: Annotated[
            float,
            Field(ge=1.0, le=30.0, description="Maximum GUI workflow timeout."),
        ] = 8.0,
    ) -> dict:
        """Load an installed plugin through FL Studio's Plugin Picker.

        The plugin must exist in FL's installed-plugin database. The workflow
        opens F8, searches by exact name, activates the visible result, and
        verifies both visual change and project state where possible. Loading
        a project plugin requires confirmed=True.
        """
        started = time.monotonic()
        engine = get_gui_engine()
        clean_name = name.strip()

        catalog = list_installed()
        if not catalog.get("found"):
            return GUIActionResult(
                ok=False,
                status="PLUGIN_CATALOG_NOT_FOUND",
                action="load_plugin",
                target_window=_safe_window_dict(engine),
                result={"requested_plugin": clean_name},
                errors=[str(catalog.get("error") or "FL plugin database was not found.")],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        category = "generators" if as_generator else "effects"
        names = catalog.get(category, [])
        canonical_name = _find_catalog_name(names, clean_name)
        if canonical_name is None:
            available = names[:30]
            return GUIActionResult(
                ok=False,
                status="PLUGIN_NOT_INSTALLED",
                action="load_plugin",
                target_window=_safe_window_dict(engine),
                result={
                    "requested_plugin": clean_name,
                    "category": ("generator" if as_generator else "effect"),
                    "available_sample": available,
                },
                errors=[
                    f"{clean_name!r} was not found in the installed "
                    f"{'generators' if as_generator else 'effects'} database."
                ],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        before_channels = None
        bridge = None
        if not safety.is_dry_run():
            try:
                bridge = get_bridge()
                if as_generator:
                    before_channels = fetch_all_pages(
                        bridge, protocol.CMD_CHANNEL_LIST, "channels"
                    )
            except Exception:
                bridge = None

        res = load_plugin_from_picker(
            engine,
            name=canonical_name,
            as_generator=as_generator,
            confirmed=confirmed,
            dry_run=safety.is_dry_run(),
            timeout_s=timeout_s,
        )

        if safety.is_dry_run() or res.get("status") != "OK":
            return res

        native_verified = False
        native_details: dict[str, Any] = {}
        try:
            if bridge is not None and as_generator:
                after_channels = fetch_all_pages(
                    bridge, protocol.CMD_CHANNEL_LIST, "channels"
                )
                before_list = (
                    before_channels.get("channels", []) if isinstance(before_channels, dict) else []
                )
                after_list = (
                    after_channels.get("channels", []) if isinstance(after_channels, dict) else []
                )
                before_names = {
                    str(item.get("name", "")).lower() for item in before_list
                }
                after_names = {
                    str(item.get("name", "")).lower() for item in after_list
                }
                added_names = sorted(after_names - before_names)
                native_verified = (
                    len(after_list) > len(before_list)
                    or canonical_name.lower() in after_names
                    or any(canonical_name.lower() in item.lower() for item in added_names)
                )
                native_details = {
                    "before_channel_count": len(before_list),
                    "after_channel_count": len(after_list),
                    "added_names": added_names,
                }
            elif bridge is not None:
                after_plugins = bridge.call(
                    protocol.CMD_PLUGIN_LIST, {"track": track}
                )
                slots = (
                    after_plugins.get("slots", [])
                    if isinstance(after_plugins, dict)
                    else []
                )
                matching = [
                    item for item in slots
                    if int(item.get("slot", item.get("index", -1))) == slot
                    and canonical_name.lower()
                    in str(item.get("name", "")).lower()
                ]
                native_verified = bool(matching)
                native_details = {
                    "track": track,
                    "slot": slot,
                    "plugins": slots,
                }
        except Exception as exc:
            native_details = {
                "note": "native verification unavailable",
                "error": f"{type(exc).__name__}: {exc}",
            }

        res["result"]["native_verification"] = {
            "verified": native_verified,
            "method": ("channel_count_or_name" if as_generator else "mixer_plugin_slot"),
            "details": native_details,
        }
        if not native_verified:
            res["ok"] = False
            res["status"] = "GUI_ACTION_VERIFIED_NATIVE_PENDING"
            res["errors"] = [
                "The GUI action produced a visual change, but native FL state "
                "did not yet confirm the plugin. Inspect FL Studio before retrying."
            ]
        return res

    @mcp.tool(
        annotations={
            "title": "GUI: load a named preset",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    def fl_gui_load_preset(
        plugin_name: Annotated[str, Field(min_length=1, description="Loaded plugin name.")],
        preset_name: Annotated[str, Field(min_length=1, description="Cataloged preset name.")],
        track: Annotated[int, Field(ge=0, description="Channel index or mixer track.")] = 0,
        slot: Annotated[
            int,
            Field(ge=-1, le=9, description="Generator -1 or mixer slot 0-9."),
        ] = -1,
        confirmed: Annotated[
            bool, Field(description="Explicit confirmation that loading this preset is allowed.")
        ] = False,
        timeout_s: Annotated[
            float, Field(ge=1.0, le=30.0, description="Maximum GUI workflow timeout.")
        ] = 8.0,
    ) -> dict:
        """Load a cataloged preset through a plugin UI after explicit confirmation.

        The preset must exist in FL/Serum preset folders. The workflow locates
        the plugin and a visible preset label, selects the exact OCR match, and
        verifies visual change. Native preset-name verification is best-effort
        and reported separately because FL/third-party wrappers are inconsistent.
        """
        started = time.monotonic()
        engine = get_gui_engine()
        catalog = list_presets(plugin_filter=plugin_name)
        if not catalog.get("found"):
            return GUIActionResult(
                ok=False,
                status="PRESET_CATALOG_NOT_FOUND",
                action="load_preset",
                target_window=_safe_window_dict(engine),
                result={"plugin": plugin_name, "preset": preset_name},
                errors=[str(catalog.get("error") or "Preset folders were not found.")],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        names = [
            name
            for values in catalog.get("presets", {}).values()
            for name in values
        ]
        canonical_name = _find_catalog_name(names, preset_name)
        if canonical_name is None:
            return GUIActionResult(
                ok=False,
                status="PRESET_NOT_IN_CATALOG",
                action="load_preset",
                target_window=_safe_window_dict(engine),
                result={
                    "plugin": plugin_name,
                    "preset": preset_name,
                    "available_sample": names[:30],
                },
                errors=[f"{preset_name!r} was not found in the catalog for {plugin_name!r}."],
                duration_ms=int((time.monotonic() - started) * 1000),
            ).to_dict()

        res = load_preset_from_plugin(
            engine,
            plugin_name=plugin_name,
            preset_name=canonical_name,
            confirmed=confirmed,
            dry_run=safety.is_dry_run(),
            timeout_s=timeout_s,
        )
        if safety.is_dry_run() or res.get("status") != "OK":
            return res

        native_verified = False
        native_details: dict[str, Any] = {}
        try:
            bridge = get_bridge()
            info = bridge.call(
                protocol.CMD_PLUGIN_PRESET,
                {"track": track, "slot": slot, "op": "info"},
            )
            candidates = [
                str(info.get(key, "")).strip()
                for key in ("name_f6", "name_f3", "plugin_name")
                if str(info.get(key, "")).strip()
            ]
            native_verified = any(
                canonical_name.lower() in candidate.lower()
                or candidate.lower() in canonical_name.lower()
                for candidate in candidates
            )
            native_details = {"reported_names": candidates, "info": info}
        except Exception as exc:
            native_details = {
                "note": "native preset verification unavailable",
                "error": f"{type(exc).__name__}: {exc}",
            }

        res["result"]["native_verification"] = {
            "verified": native_verified,
            "method": "plugin_preset_info",
            "details": native_details,
        }
        if not native_verified:
            res["ok"] = False
            res["status"] = "GUI_ACTION_VERIFIED_NATIVE_PENDING"
            res["errors"] = [
                "The GUI action produced a visual change, but native preset "
                "state did not confirm the exact preset."
            ]
        return res

    @mcp.tool(annotations={"title": "GUI: inspect plugin controls", **_RO})
    def fl_gui_inspect_plugin_controls(
        plugin_name: Annotated[
            str, Field(min_length=1, description="Exact FL Studio plugin window title.")
        ],
        window_hwnd: Annotated[
            int | None, Field(ge=1, description="Optional HWND from fl_gui_get_window_info.")
        ] = None,
    ) -> dict:
        """List visible UI Automation controls in one unambiguous plugin window.

        Prefer fl_plugin_get_params/fl_plugin_find_params for native plugin
        parameters. This tool is for controls not exposed by the native API;
        custom-drawn controls absent from UI Automation are not guessed.
        """
        return inspect_plugin_controls(
            get_gui_engine(), plugin_name=plugin_name, window_hwnd=window_hwnd
        )

    @mcp.tool(
        annotations={
            "title": "GUI: set a plugin control",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    def fl_gui_set_plugin_control(
        plugin_name: Annotated[
            str, Field(min_length=1, description="Exact FL Studio plugin window title.")
        ],
        control_name: Annotated[
            str, Field(min_length=1, description="Exact visible UI Automation control name.")
        ],
        value: Annotated[
            float, Field(allow_inf_nan=False, description="Value inside the UIA-reported range.")
        ],
        track: Annotated[int, Field(ge=0, description="Native plugin track/channel index.")],
        slot: Annotated[
            int,
            Field(ge=-1, le=9, description="Effect slot 0-9 or generator slot -1."),
        ],
        window_hwnd: Annotated[
            int | None, Field(ge=1, description="Optional exact plugin HWND.")
        ] = None,
        native_attempt_failed: Annotated[
            bool,
            Field(
                description=(
                    "Set true only after fl_plugin_set_param was attempted and failed; "
                    "required to use GUI for a control already exposed natively."
                )
            ),
        ] = False,
        confirmed: Annotated[
            bool, Field(description="Explicit approval to modify the open project.")
        ] = False,
        dry_run: Annotated[
            bool, Field(description="Describe the planned operation without GUI/project changes.")
        ] = False,
    ) -> dict:
        """Change one accessible, bounded UIA RangeValue control and verify readback.

        Native parameters are routed to fl_plugin_set_param unless the caller
        explicitly reports that its native write failed. This action never
        clicks or guesses knob scales and requires confirmed=True.
        """
        return set_plugin_control(
            get_gui_engine(),
            plugin_name=plugin_name,
            control_name=control_name,
            value=value,
            track=track,
            slot=slot,
            window_hwnd=window_hwnd,
            native_attempt_failed=native_attempt_failed,
            confirmed=confirmed,
            dry_run=dry_run or safety.is_dry_run(),
        )

    @mcp.tool(annotations={"title": "GUI: run Phase 1 verification workflow", **_UI_ACT})
    def fl_gui_verify_workflow(
        toggle_key: Annotated[
            str,
            Field(description="Safe non-destructive toggle key (e.g. 'f6' for Channel Rack)."),
        ] = "f6",
        restore: Annotated[
            bool, Field(description="Toggle back after verifying the visual UI change.")
        ] = True,
        save_evidence: Annotated[
            bool, Field(description="Save before/after PNG screenshots to ~/.flstudio-mcp/shots/.")
        ] = True,
        ocr_limit: Annotated[int, Field(ge=1, le=100)] = 25,
        timeout_s: Annotated[float, Field(ge=0.2, le=10.0)] = 2.0,
    ) -> dict:
        """Run the Phase 1 end-to-end GUI verification flow against a live FL Studio window."""
        engine = get_gui_engine()
        return run_basic_fl_verification(
            engine,
            toggle_key=toggle_key,
            restore=restore,
            save_evidence=save_evidence,
            ocr_limit=ocr_limit,
            timeout_s=timeout_s,
        ).to_dict()
