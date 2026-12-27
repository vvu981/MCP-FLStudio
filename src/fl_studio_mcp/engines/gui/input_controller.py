"""Safe mouse and keyboard input controller with active-window and dialog guards."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from .config import GUIConfig
from .exceptions import (
    DestructiveActionBlockedError,
    FocusError,
    InputGuardError,
    OperationCancelledError,
    OperationTimeoutError,
    UnexpectedWindowError,
    UnsupportedPlatformError,
    WindowMinimizedError,
)
from .models import WindowInfo
from .protocols import InputBackend
from .window_manager import WindowManager

logger = logging.getLogger(__name__)

# Virtual-Key map for reliable layout-independent key presses on Windows.
_WIN_VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}

_EXTENDED_KEYS = frozenset({
    "insert", "delete", "del", "home", "end", "pageup", "pagedown",
    "left", "up", "right", "down", "win",
})

_DESTRUCTIVE_HOTKEYS: frozenset[frozenset[str]] = frozenset({
    frozenset({"alt", "f4"}),
    frozenset({"ctrl", "s"}),
    frozenset({"ctrl", "n"}),
    frozenset({"ctrl", "shift", "del"}),
    frozenset({"ctrl", "shift", "delete"}),
})


def _normalize_key(key: str) -> str:
    k = str(key).strip().lower()
    aliases = {"control": "ctrl", "return": "enter", "escape": "esc", "del": "delete"}
    return aliases.get(k, k)


def _is_destructive_hotkey(keys: tuple[str, ...]) -> bool:
    norm = frozenset(_normalize_key(k) for k in keys)
    return norm in _DESTRUCTIVE_HOTKEYS


class Win32InputBackend:
    """Windows implementation of :class:`InputBackend` using pyautogui + Win32 ctypes."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise UnsupportedPlatformError(
                f"Win32InputBackend requires Windows (got sys.platform={sys.platform!r})."
            )

    @staticmethod
    def _pyautogui():
        import pyautogui

        return pyautogui

    @staticmethod
    def _resolve_vk(key: str) -> int | None:
        norm = _normalize_key(key)
        if norm in _WIN_VK_MAP:
            return _WIN_VK_MAP[norm]
        if len(norm) == 1:
            ch = norm.upper()
            if "A" <= ch <= "Z" or "0" <= ch <= "9":
                return ord(ch)
        return None

    @staticmethod
    def _key_event_vk(vk: int, *, key_up: bool = False, extended: bool = False) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        flags = (0x0001 if extended else 0) | (0x0002 if key_up else 0)
        scan = user32.MapVirtualKeyW(vk, 0)
        user32.keybd_event(vk, scan, flags, 0)

    def move_mouse(self, x: int, y: int, *, duration_s: float = 0.0) -> None:
        self._pyautogui().moveTo(x, y, duration=max(0.0, duration_s))

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        clicks: int = 1,
        interval_s: float = 0.05,
    ) -> None:
        self._pyautogui().click(
            x=x,
            y=y,
            clicks=clicks,
            interval=max(0.0, interval_s),
            button=button,
        )

    def scroll(self, clicks: int, *, x: int | None = None, y: int | None = None) -> None:
        pg = self._pyautogui()
        if x is not None and y is not None:
            pg.moveTo(x, y)
        pg.scroll(clicks)

    def press_key(self, key: str) -> None:
        vk = self._resolve_vk(key)
        if vk is not None:
            ext = _normalize_key(key) in _EXTENDED_KEYS
            self._key_event_vk(vk, key_up=False, extended=ext)
            time.sleep(0.02)
            self._key_event_vk(vk, key_up=True, extended=ext)
            return
        self._pyautogui().press(key)

    def hotkey(self, keys: tuple[str, ...]) -> None:
        vks = [self._resolve_vk(k) for k in keys]
        if all(v is not None for v in vks):
            pressed: list[tuple[int, bool]] = []
            try:
                for key, vk in zip(keys, vks, strict=True):
                    assert vk is not None
                    ext = _normalize_key(key) in _EXTENDED_KEYS
                    self._key_event_vk(vk, key_up=False, extended=ext)
                    pressed.append((vk, ext))
                    time.sleep(0.02)
            finally:
                for vk, ext in reversed(pressed):
                    self._key_event_vk(vk, key_up=True, extended=ext)
                    time.sleep(0.02)
            return
        self._pyautogui().hotkey(*keys)

    def type_text(self, text: str, *, interval_s: float = 0.01) -> None:
        """Send Unicode characters via Win32 SendInput so layout does not corrupt text."""
        import ctypes
        from ctypes import wintypes

        _INPUT_KEYBOARD = 1
        _KEYEVENTF_UNICODE = 0x0004
        _KEYEVENTF_KEYUP = 0x0002

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]

        user32 = ctypes.windll.user32
        for ch in text:
            if ch == "\n":
                self.press_key("enter")
            elif ch == "\t":
                self.press_key("tab")
            else:
                code = ord(ch)
                down = INPUT(
                    type=_INPUT_KEYBOARD,
                    union=_INPUTUNION(
                        ki=KEYBDINPUT(0, code, _KEYEVENTF_UNICODE, 0, 0)
                    ),
                )
                up = INPUT(
                    type=_INPUT_KEYBOARD,
                    union=_INPUTUNION(
                        ki=KEYBDINPUT(
                            0, code, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, 0, 0
                        )
                    ),
                )
                arr = (INPUT * 2)(down, up)
                user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))
            if interval_s > 0:
                time.sleep(interval_s)


class InputController:
    """Guarded keyboard and mouse controller bound to FL Studio's active window."""

    def __init__(
        self,
        window_manager: WindowManager,
        config: GUIConfig | None = None,
        backend: InputBackend | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.window_manager = window_manager
        self.config = config or window_manager.config
        self._backend = backend
        self.cancel_event = cancel_event or threading.Event()
        self.action_log: list[dict[str, Any]] = []

    @property
    def backend(self) -> InputBackend:
        if self._backend is None:
            self._backend = Win32InputBackend()
        return self._backend

    def cancel(self) -> None:
        """Signal cooperative cancellation for pending operations."""
        self.cancel_event.set()

    def reset_cancel(self) -> None:
        """Clear any prior cancellation flag."""
        self.cancel_event.clear()

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise OperationCancelledError("GUI operation was cancelled.")

    def ensure_safe_target(
        self,
        *,
        auto_focus: bool = False,
        allowed_dialog_hwnds: set[int] | None = None,
        destructive: bool = False,
        confirmed: bool = False,
    ) -> WindowInfo:
        """Validate FL Studio is open, visible, focused, and free of blocking dialogs."""
        self._check_cancelled()
        if destructive and not confirmed:
            raise DestructiveActionBlockedError(
                "Destructive GUI action requires explicit confirmed=True."
            )

        main = self.window_manager.get_main_window()
        if main.is_minimized:
            if auto_focus:
                main = self.window_manager.focus_main_window(restore_if_minimized=True)
            else:
                raise WindowMinimizedError(
                    "FL Studio is minimized; focus/restore it before sending input."
                )

        if self.config.fail_on_unexpected_dialog:
            dialogs = self.window_manager.detect_unexpected_dialogs(
                allowed_hwnds=allowed_dialog_hwnds
            )
            if dialogs:
                titles = ", ".join(f"{d.title!r} ({d.class_name})" for d in dialogs)
                raise UnexpectedWindowError(
                    f"Unexpected FL Studio dialog detected: {titles}. "
                    "Handle or allow this dialog before sending input."
                )

        if self.config.require_active_focus:
            fg = self.window_manager.get_foreground_window()
            if fg is None or fg.pid != main.pid:
                if auto_focus:
                    main = self.window_manager.focus_main_window(restore_if_minimized=True)
                else:
                    fg_title = fg.title if fg else "none"
                    raise FocusError(
                        f"FL Studio is not the active window (foreground: {fg_title!r})."
                    )
        return main

    def resolve_coordinates(
        self,
        x: int,
        y: int,
        *,
        relative: bool = True,
        window: WindowInfo | None = None,
    ) -> tuple[int, int]:
        """Translate and bounds-check pointer coordinates against FL Studio's window."""
        win = window or self.window_manager.get_main_window()
        abs_x, abs_y = win.rect.to_absolute(x, y) if relative else (x, y)
        if not win.rect.contains(abs_x, abs_y):
            raise InputGuardError(
                f"Target coordinates ({abs_x}, {abs_y}) lie outside FL Studio "
                f"window bounds {win.rect.to_dict()}."
            )
        return abs_x, abs_y

    def _record(self, action: str, details: dict[str, Any]) -> None:
        entry = {"ts": time.time(), "action": action, **details}
        self.action_log.append(entry)
        if len(self.action_log) > 200:
            self.action_log = self.action_log[-200:]
        logger.debug("GUI action: %s", entry)

    def move_mouse(
        self,
        x: int,
        y: int,
        *,
        relative: bool = True,
        duration_s: float = 0.0,
        auto_focus: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        win = self.ensure_safe_target(auto_focus=auto_focus)
        abs_x, abs_y = self.resolve_coordinates(x, y, relative=relative, window=win)
        payload = {"x": abs_x, "y": abs_y, "relative": relative, "dry_run": dry_run}
        if not dry_run:
            self.backend.move_mouse(abs_x, abs_y, duration_s=duration_s)
            self._after_action_pause()
        self._record("move_mouse", payload)
        return payload

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        clicks: int = 1,
        relative: bool = True,
        auto_focus: bool = True,
        destructive: bool = False,
        confirmed: bool = False,
        allowed_dialog_hwnds: set[int] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if button not in ("left", "right", "middle"):
            raise InputGuardError(f"Unsupported mouse button: {button!r}")
        if clicks not in (1, 2, 3):
            raise InputGuardError(f"Unsupported click count: {clicks!r}")
        win = self.ensure_safe_target(
            auto_focus=auto_focus,
            destructive=destructive,
            confirmed=confirmed,
            allowed_dialog_hwnds=allowed_dialog_hwnds,
        )
        abs_x, abs_y = self.resolve_coordinates(x, y, relative=relative, window=win)
        payload = {
            "x": abs_x,
            "y": abs_y,
            "button": button,
            "clicks": clicks,
            "relative": relative,
            "dry_run": dry_run,
        }
        if not dry_run:
            self.backend.click(abs_x, abs_y, button=button, clicks=clicks)
            self._after_action_pause()
        self._record("click", payload)
        return payload

    def double_click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        relative: bool = True,
        auto_focus: bool = True,
        destructive: bool = False,
        confirmed: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        return self.click(
            x,
            y,
            button=button,
            clicks=2,
            relative=relative,
            auto_focus=auto_focus,
            destructive=destructive,
            confirmed=confirmed,
            dry_run=dry_run,
        )

    def scroll(
        self,
        clicks: int,
        *,
        x: int | None = None,
        y: int | None = None,
        relative: bool = True,
        auto_focus: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        win = self.ensure_safe_target(auto_focus=auto_focus)
        abs_x: int | None = None
        abs_y: int | None = None
        if x is not None and y is not None:
            abs_x, abs_y = self.resolve_coordinates(x, y, relative=relative, window=win)
        elif x is not None or y is not None:
            raise InputGuardError("Provide both x and y, or omit both.")

        payload = {"clicks": clicks, "x": abs_x, "y": abs_y, "dry_run": dry_run}
        if not dry_run:
            self.backend.scroll(clicks, x=abs_x, y=abs_y)
            self._after_action_pause()
        self._record("scroll", payload)
        return payload

    def press_key(
        self,
        key: str,
        *,
        auto_focus: bool = True,
        destructive: bool = False,
        confirmed: bool = False,
        allowed_dialog_hwnds: set[int] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if not str(key).strip():
            raise InputGuardError("key must not be empty.")
        self.ensure_safe_target(
            auto_focus=auto_focus,
            destructive=destructive,
            confirmed=confirmed,
            allowed_dialog_hwnds=allowed_dialog_hwnds,
        )
        payload = {"key": key, "dry_run": dry_run}
        if not dry_run:
            self.backend.press_key(key)
            self._after_action_pause()
        self._record("press_key", payload)
        return payload

    def hotkey(
        self,
        *keys: str,
        auto_focus: bool = True,
        destructive: bool = False,
        confirmed: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        cleaned = tuple(str(k).strip() for k in keys if str(k).strip())
        if len(cleaned) < 2:
            raise InputGuardError("hotkey requires at least two keys.")
        is_destructive = destructive or _is_destructive_hotkey(cleaned)
        self.ensure_safe_target(
            auto_focus=auto_focus, destructive=is_destructive, confirmed=confirmed
        )
        payload = {"keys": list(cleaned), "dry_run": dry_run}
        if not dry_run:
            self.backend.hotkey(cleaned)
            self._after_action_pause()
        self._record("hotkey", payload)
        return payload

    def type_text(
        self,
        text: str,
        *,
        interval_s: float = 0.01,
        auto_focus: bool = True,
        destructive: bool = False,
        confirmed: bool = False,
        allowed_dialog_hwnds: set[int] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if not text:
            raise InputGuardError("text must not be empty.")
        self.ensure_safe_target(
            auto_focus=auto_focus,
            destructive=destructive,
            confirmed=confirmed,
            allowed_dialog_hwnds=allowed_dialog_hwnds,
        )
        payload = {"length": len(text), "dry_run": dry_run}
        if not dry_run:
            self.backend.type_text(text, interval_s=interval_s)
            self._after_action_pause()
        self._record("type_text", payload)
        return payload

    def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_s: float | None = None,
        poll_interval_s: float | None = None,
        description: str = "condition",
    ) -> bool:
        """Poll ``predicate`` until True, cancelled, or timeout expires."""
        limit = self.config.default_timeout_s if timeout_s is None else float(timeout_s)
        interval = (
            self.config.poll_interval_s if poll_interval_s is None else float(poll_interval_s)
        )
        deadline = time.monotonic() + max(0.0, limit)
        while True:
            self._check_cancelled()
            if predicate():
                return True
            if time.monotonic() >= deadline:
                raise OperationTimeoutError(
                    f"Timed out after {limit:.2f}s waiting for {description}."
                )
            time.sleep(min(interval, max(0.01, deadline - time.monotonic())))

    def _after_action_pause(self) -> None:
        if self.config.action_delay_s > 0:
            time.sleep(self.config.action_delay_s)
