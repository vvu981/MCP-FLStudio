"""Conservative UI Automation fallback for plugin controls."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

from .... import protocol
from ....connection import fetch_all_pages, get_bridge
from ..exceptions import GUIError, InputGuardError, VerificationError
from ..models import GUIActionResult, UIAControlState, VerificationResult, WindowInfo

if TYPE_CHECKING:
    from ... import GUIEngine

_DIALOG_CLASSES = frozenset({"#32770", "TMessageForm", "TInputQueryForm"})


def _title_matches(title: str, plugin_name: str) -> bool:
    visible = title.strip().casefold()
    wanted = plugin_name.strip().casefold()
    return visible == wanted or visible.startswith(
        tuple(wanted + suffix for suffix in (" (", " - ", " — ", ": "))
    )


def _resolve_plugin_window(
    engine: GUIEngine, plugin_name: str, window_hwnd: int | None
) -> WindowInfo:
    clean_name = plugin_name.strip()
    if not clean_name:
        raise InputGuardError("plugin_name must not be empty.")

    windows = engine.window_manager.list_secondary_windows()
    candidates = [
        item
        for item in windows
        if item.is_visible
        and _title_matches(item.title, clean_name)
        and item.class_name not in _DIALOG_CLASSES
    ]
    if window_hwnd is not None:
        candidates = [item for item in candidates if item.hwnd == window_hwnd]
    if not candidates:
        detail = f" with hwnd={window_hwnd}" if window_hwnd is not None else ""
        raise InputGuardError(
            f"No visible FL Studio plugin window matched {clean_name!r}{detail}. "
            "Use the exact plugin window title and a current hwnd.",
            code="PLUGIN_WINDOW_NOT_FOUND",
        )
    if len(candidates) != 1:
        raise InputGuardError(
            f"Plugin window title {clean_name!r} matched multiple windows; "
            "provide the intended window_hwnd.",
            code="PLUGIN_WINDOW_AMBIGUOUS",
        )
    return candidates[0]


def _ensure_plugin_safe(engine: GUIEngine, window: WindowInfo) -> None:
    current = engine.window_manager.get_window_by_hwnd(window.hwnd)
    if (
        current.pid != engine.window_manager.get_main_window().pid
        or current.is_main_window
        or not current.is_visible
        or not _title_matches(current.title, window.title)
    ):
        raise InputGuardError(
            "The plugin window identity changed; refusing UI Automation access.",
            code="PLUGIN_WINDOW_CHANGED",
        )
    engine.input.ensure_safe_target(
        auto_focus=False,
        allowed_dialog_hwnds={window.hwnd},
    )


def _find_control(engine: GUIEngine, window: WindowInfo, control_name: str):
    hits = [
        item
        for item in engine.window_manager.find_uia_elements(
            hwnd=window.hwnd, max_elements=200
        )
        if item.is_visible
        and item.is_enabled
        and item.rect.width > 0
        and item.rect.height > 0
        and item.name.strip().casefold() == control_name.strip().casefold()
    ]
    if not hits:
        raise InputGuardError(
            f"No visible, enabled UI Automation control exactly named "
            f"{control_name!r} was found in {window.title!r}.",
            code="CONTROL_NOT_FOUND",
        )
    if len(hits) != 1:
        raise InputGuardError(
            f"Control name {control_name!r} is ambiguous in {window.title!r} "
            f"({len(hits)} visible exact matches).",
            code="CONTROL_AMBIGUOUS",
        )
    return hits[0]


def _native_plugin_params(
    plugin_name: str, track: int, slot: int
) -> tuple[str, list[dict[str, Any]]]:
    dump = fetch_all_pages(
        get_bridge(),
        protocol.CMD_PLUGIN_GET_PARAMS,
        "params",
        {"track": track, "slot": slot},
    )
    native_name = str(dump.get("plugin") or "").strip()
    if not native_name:
        raise InputGuardError(
            "Native plugin identity is unavailable; refusing an unverified GUI write.",
            code="NATIVE_PLUGIN_UNVERIFIED",
        )
    if native_name.casefold() != plugin_name.strip().casefold():
        raise InputGuardError(
            f"Native slot identifies {native_name!r}, not {plugin_name!r}; "
            "verify track, slot, and plugin window before retrying.",
            code="NATIVE_PLUGIN_MISMATCH",
        )
    params = dump.get("params")
    if not isinstance(params, list):
        raise InputGuardError(
            "Native plugin parameter listing was malformed; refusing GUI write.",
            code="NATIVE_PARAMS_UNAVAILABLE",
        )
    return native_name, params


def _control_state(
    engine: GUIEngine, window: WindowInfo, control: Any
) -> UIAControlState:
    return engine.window_manager.get_uia_control_state(
        window.hwnd,
        name=control.name,
        automation_id=control.automation_id,
    )


def _range_state(state: UIAControlState, control_name: str) -> tuple[float, float, float]:
    if (
        not state.supports_range_value
        or state.is_read_only is not False
        or not all(
            math.isfinite(value)
            for value in (state.range_value, state.minimum, state.maximum)
            if value is not None
        )
    ):
        raise InputGuardError(
            f"Control {control_name!r} does not expose a writable, readable "
            "UIA RangeValue with a verifiable range.",
            code="CONTROL_VALUE_UNVERIFIABLE",
        )
    current = state.range_value
    minimum = state.minimum
    maximum = state.maximum
    if (
        current is None
        or minimum is None
        or maximum is None
        or minimum > maximum
        or not minimum <= current <= maximum
    ):
        raise InputGuardError(
            f"Control {control_name!r} returned an invalid UIA value range.",
            code="CONTROL_VALUE_UNVERIFIABLE",
        )
    return current, minimum, maximum


def _result(
    *,
    action: str,
    started: float,
    ok: bool,
    status: str,
    target: WindowInfo | None = None,
    result: dict[str, Any] | None = None,
    verification: VerificationResult | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return GUIActionResult(
        ok=ok,
        status=status,
        action=action,
        target_window=target.to_dict() if target else None,
        result=result or {},
        verification=verification,
        errors=[error] if error else [],
        duration_ms=int((time.monotonic() - started) * 1000),
    ).to_dict()


def inspect_plugin_controls(
    engine: GUIEngine, *, plugin_name: str, window_hwnd: int | None = None
) -> dict[str, Any]:
    """List visible accessible controls inside one exact FL Studio plugin window."""
    started = time.monotonic()
    target = None
    try:
        target = _resolve_plugin_window(engine, plugin_name, window_hwnd)
        _ensure_plugin_safe(engine, target)
        controls = []
        for item in engine.window_manager.find_uia_elements(
            hwnd=target.hwnd, max_elements=200
        ):
            if not item.is_visible or item.rect.width <= 0 or item.rect.height <= 0:
                continue
            entry = item.to_dict()
            try:
                entry["value_state"] = _control_state(engine, target, item).to_dict()
            except GUIError as exc:
                entry["value_state_error"] = f"{exc.code}: {exc}"
            controls.append(entry)
        if not controls:
            return _result(
                action="inspect_plugin_controls",
                started=started,
                ok=False,
                status="NO_ACCESSIBLE_CONTROLS",
                target=target,
                result={"plugin": plugin_name, "controls": []},
                verification=VerificationResult(
                    verified=False,
                    method="uia_enumeration",
                    details={"count": 0},
                ),
                error=(
                    f"No visible UI Automation controls were exposed by "
                    f"{target.title!r}; custom-drawn controls cannot be safely "
                    "identified through this tool."
                ),
            )
        return _result(
            action="inspect_plugin_controls",
            started=started,
            ok=True,
            status="OK",
            target=target,
            result={"plugin": plugin_name, "controls": controls},
            verification=VerificationResult(
                verified=True,
                method="uia_enumeration",
                details={"count": len(controls), "window_hwnd": target.hwnd},
            ),
        )
    except Exception as exc:
        status = exc.code if isinstance(exc, GUIError) else "UNEXPECTED_ERROR"
        return _result(
            action="inspect_plugin_controls",
            started=started,
            ok=False,
            status=status,
            target=target,
            error=f"{type(exc).__name__}: {exc}",
        )


def set_plugin_control(
    engine: GUIEngine,
    *,
    plugin_name: str,
    control_name: str,
    value: float,
    track: int,
    slot: int,
    window_hwnd: int | None = None,
    native_attempt_failed: bool = False,
    confirmed: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Set one bounded UIA RangeValue and verify it through an independent read."""
    started = time.monotonic()
    action = "set_plugin_control"
    plan = {
        "plugin": plugin_name,
        "control": control_name,
        "requested_value": value,
        "track": track,
        "slot": slot,
        "window_hwnd": window_hwnd,
        "native_attempt_failed": native_attempt_failed,
        "would_use": "UI Automation RangeValue only",
        "no_gui_input_sent": True,
    }
    if not math.isfinite(value):
        return _result(
            action=action,
            started=started,
            ok=False,
            status="INPUT_GUARD_BLOCKED",
            result={"planned": plan},
            error="value must be a finite number.",
        )
    if dry_run:
        return _result(
            action=action,
            started=started,
            ok=True,
            status="DRY_RUN",
            result={"planned": plan},
            verification=VerificationResult(
                verified=False,
                method="dry_run",
                details={"no GUI or project action executed": True},
            ),
        )
    if not confirmed:
        return _result(
            action=action,
            started=started,
            ok=False,
            status="CONFIRMATION_REQUIRED",
            result={"planned": plan, "dry_run_available": True},
            error=(
                "Changing a plugin control modifies the project. Re-run with "
                "confirmed=True after explicit user approval, or use dry_run=True."
            ),
        )

    target = None
    before: UIAControlState | None = None
    after: UIAControlState | None = None
    control = None
    try:
        _, native_params = _native_plugin_params(plugin_name, track, slot)
        native_matches = [
            item
            for item in native_params
            if str(item.get("name", "")).strip().casefold()
            == control_name.strip().casefold()
        ]
        if native_matches and not native_attempt_failed:
            raise InputGuardError(
                f"Native parameter {native_matches[0].get('name')!r} is available; "
                "use fl_plugin_set_param. Set native_attempt_failed=True only "
                "after that native write was attempted and did not work.",
                code="NATIVE_CONTROL_AVAILABLE",
            )

        target = _resolve_plugin_window(engine, plugin_name, window_hwnd)
        _ensure_plugin_safe(engine, target)
        control = _find_control(engine, target, control_name)
        before = _control_state(engine, target, control)
        current, minimum, maximum = _range_state(before, control_name)
        if not minimum <= value <= maximum:
            raise InputGuardError(
                f"Requested value {value} is outside the UIA-reported range "
                f"[{minimum}, {maximum}] for {control_name!r}.",
                code="CONTROL_VALUE_OUT_OF_RANGE",
            )

        engine.window_manager.set_uia_range_value(
            target.hwnd,
            name=control.name,
            automation_id=control.automation_id,
            value=value,
        )
        _ensure_plugin_safe(engine, target)
        after = _control_state(engine, target, control)
        _range_state(after, control_name)
        if not math.isclose(after.range_value or 0.0, value, rel_tol=0.0, abs_tol=1e-6):
            raise VerificationError(
                f"UIA write returned {after.range_value}, not requested value {value}.",
            )
        return _result(
            action=action,
            started=started,
            ok=True,
            status="OK",
            target=target,
            result={
                "plugin": plugin_name,
                "control": control.to_dict(),
                "before": before.to_dict(),
                "requested_value": value,
                "after": after.to_dict(),
                "native_fallback": True,
            },
            verification=VerificationResult(
                verified=True,
                method="uia_range_value_readback",
                details={
                    "before": current,
                    "requested": value,
                    "after": after.range_value,
                    "minimum": minimum,
                    "maximum": maximum,
                },
            ),
        )
    except Exception as exc:
        if target is not None and control is not None and before is not None and after is None:
            try:
                _ensure_plugin_safe(engine, target)
                after = _control_state(engine, target, control)
            except GUIError:
                after = None
        status = exc.code if isinstance(exc, GUIError) else "UNEXPECTED_ERROR"
        evidence = {
            "plugin": plugin_name,
            "control_name": control_name,
            "requested_value": value,
        }
        if control is not None:
            evidence["control"] = control.to_dict()
        if before is not None:
            evidence["before"] = before.to_dict()
        if after is not None:
            evidence["after"] = after.to_dict()
        verification = None
        if before is not None:
            verification = VerificationResult(
                verified=False,
                method="uia_range_value_readback",
                details={
                    "requested": value,
                    "before": before.range_value,
                    "after": after.range_value if after else None,
                },
            )
        return _result(
            action=action,
            started=started,
            ok=False,
            status=status,
            target=target,
            result=evidence,
            verification=verification,
            error=f"{type(exc).__name__}: {exc}",
        )
