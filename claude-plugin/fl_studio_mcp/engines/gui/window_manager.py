"""Window detection, geometry, focus, secondary dialogs, and UIA inspection."""

from __future__ import annotations

import logging
import sys
import time
from typing import Any

from .config import GUIConfig
from .exceptions import (
    DependencyMissingError,
    FocusError,
    InputGuardError,
    UnsupportedPlatformError,
    WindowNotFoundError,
)
from .models import UIAControlState, UIElementInfo, WindowInfo, WindowRect
from .protocols import WindowBackend

logger = logging.getLogger(__name__)

_DIALOG_CLASS_NAMES = frozenset({
    "#32770",          # Standard Win32 dialog
    "TMessageForm",    # Delphi VCL message dialog
    "TInputQueryForm",
})

_DPI_INITIALIZED = False


def _ensure_dpi_awareness() -> None:
    """Opt into per-monitor DPI awareness once so Win32 rects match screen pixels."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED or sys.platform != "win32":
        return
    _DPI_INITIALIZED = True
    try:
        import ctypes

        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        elif hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
    except Exception:
        logger.debug("Could not update DPI awareness context", exc_info=True)


class Win32WindowBackend:
    """Windows implementation of :class:`WindowBackend` using ctypes + pywinauto UIA."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise UnsupportedPlatformError(
                f"Win32WindowBackend requires Windows (got sys.platform={sys.platform!r})."
            )
        _ensure_dpi_awareness()

    @staticmethod
    def _user32_kernel32():
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        dwmapi = getattr(ctypes.windll, "dwmapi", None)
        return ctypes, wintypes, user32, kernel32, dwmapi

    def find_main_window(self, class_name: str) -> int | None:
        _ctypes, _wt, user32, _k32, _dwm = self._user32_kernel32()
        hwnd = user32.FindWindowW(class_name, None)
        return int(hwnd) if hwnd else None

    def get_foreground_hwnd(self) -> int:
        _ctypes, _wt, user32, _k32, _dwm = self._user32_kernel32()
        return int(user32.GetForegroundWindow() or 0)

    def get_window_info(self, hwnd: int, *, is_main: bool = False) -> WindowInfo:
        ctypes, wintypes, user32, _k32, dwmapi = self._user32_kernel32()
        if not hwnd or not user32.IsWindow(hwnd):
            raise WindowNotFoundError(f"Window handle {hwnd} is no longer valid.")

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        title_len = user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(title_len + 1)
        user32.GetWindowTextW(hwnd, title_buf, title_len + 1)

        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)

        rect = self._extended_frame_rect(hwnd, ctypes, wintypes, user32, dwmapi)
        client_rect = self._client_rect_screen(hwnd, ctypes, wintypes, user32)
        dpi = self._window_dpi(hwnd, user32)

        _GW_OWNER = 4
        owner = int(user32.GetWindow(hwnd, _GW_OWNER) or 0)
        fg = int(user32.GetForegroundWindow() or 0)

        return WindowInfo(
            hwnd=int(hwnd),
            pid=int(pid.value),
            title=title_buf.value,
            class_name=cls_buf.value,
            rect=rect,
            client_rect=client_rect,
            dpi=dpi,
            scale_factor=round(dpi / 96.0, 4),
            is_minimized=bool(user32.IsIconic(hwnd)),
            is_visible=bool(user32.IsWindowVisible(hwnd)),
            is_foreground=(fg == int(hwnd)),
            is_main_window=is_main,
            owner_hwnd=owner,
        )

    @staticmethod
    def _extended_frame_rect(
        hwnd: int, ctypes: Any, wintypes: Any, user32: Any, dwmapi: Any
    ) -> WindowRect:
        rect = wintypes.RECT()
        _DWMWA_EXTENDED_FRAME_BOUNDS = 9
        used_dwm = False
        if dwmapi is not None and hasattr(dwmapi, "DwmGetWindowAttribute"):
            hr = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            used_dwm = hr == 0
        if not used_dwm:
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return WindowRect(
            x=int(rect.left),
            y=int(rect.top),
            width=max(0, int(rect.right - rect.left)),
            height=max(0, int(rect.bottom - rect.top)),
        )

    @staticmethod
    def _client_rect_screen(
        hwnd: int, ctypes: Any, wintypes: Any, user32: Any
    ) -> WindowRect | None:
        crect = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(crect)):
            return None
        origin = wintypes.POINT(0, 0)
        if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
            return None
        return WindowRect(
            x=int(origin.x),
            y=int(origin.y),
            width=max(0, int(crect.right - crect.left)),
            height=max(0, int(crect.bottom - crect.top)),
        )

    @staticmethod
    def _window_dpi(hwnd: int, user32: Any) -> int:
        if hasattr(user32, "GetDpiForWindow"):
            dpi = int(user32.GetDpiForWindow(hwnd) or 0)
            if dpi > 0:
                return dpi
        return 96

    def focus_window(self, hwnd: int) -> bool:
        from ...pyscript_trigger import force_focus

        return bool(force_focus(hwnd))

    def list_process_windows(self, pid: int) -> list[WindowInfo]:
        ctypes, wintypes, user32, _k32, _dwm = self._user32_kernel32()
        handles: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            win_pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if int(win_pid.value) == pid and user32.IsWindowVisible(hwnd):
                handles.append(int(hwnd))
            return True

        cb = WNDENUMPROC(_enum_cb)
        user32.EnumWindows(cb, 0)

        windows: list[WindowInfo] = []
        for hwnd in handles:
            try:
                info = self.get_window_info(hwnd)
            except WindowNotFoundError:
                continue
            if info.rect.width > 0 and info.rect.height > 0:
                windows.append(info)
        return windows

    def find_uia_elements(
        self,
        hwnd: int,
        *,
        title: str | None = None,
        control_type: str | None = None,
        max_elements: int = 60,
    ) -> list[UIElementInfo]:
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise DependencyMissingError(
                "pywinauto is required for Windows UI Automation inspection. "
                "Install with: pip install -e '.[gui]'"
            ) from exc

        try:
            desktop = Desktop(backend="uia")
            root = desktop.window(handle=hwnd)
            kwargs: dict[str, Any] = {}
            if title is not None:
                kwargs["title_re"] = f".*{title}.*"
            if control_type is not None:
                kwargs["control_type"] = control_type
            wrappers = root.descendants(**kwargs) if kwargs else root.descendants()
        except Exception as exc:
            logger.debug("UIA inspection failed for hwnd=%s: %s", hwnd, exc)
            return []

        results: list[UIElementInfo] = []
        for item in wrappers[: max(1, max_elements)]:
            try:
                info = item.element_info
                r = info.rectangle
                rect = WindowRect(
                    x=int(r.left),
                    y=int(r.top),
                    width=max(0, int(r.right - r.left)),
                    height=max(0, int(r.bottom - r.top)),
                )
                results.append(
                    UIElementInfo(
                        name=str(info.name or ""),
                        control_type=str(info.control_type or ""),
                        automation_id=str(info.automation_id or ""),
                        class_name=str(info.class_name or ""),
                        rect=rect,
                        is_enabled=bool(item.is_enabled()),
                        is_visible=bool(item.is_visible()),
                    )
                )
            except Exception:
                continue
        return results

    def _find_uia_wrapper(self, hwnd: int, *, name: str, automation_id: str) -> Any:
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise DependencyMissingError(
                "pywinauto is required for Windows UI Automation control access. "
                "Install with: pip install -e '.[gui]'"
            ) from exc

        try:
            root = Desktop(backend="uia").window(handle=hwnd)
            matches = []
            for item in root.descendants():
                info = item.element_info
                if (
                    str(info.name or "") == name
                    and str(info.automation_id or "") == automation_id
                ):
                    matches.append(item)
        except Exception as exc:
            raise InputGuardError(
                f"Could not inspect UI Automation control {name!r}: {exc}",
                code="UIA_INSPECTION_FAILED",
            ) from exc

        if not matches:
            raise InputGuardError(
                f"UI Automation control {name!r} is no longer available.",
                code="CONTROL_NOT_FOUND",
            )
        if len(matches) != 1:
            raise InputGuardError(
                f"UI Automation control {name!r} is ambiguous "
                f"({len(matches)} exact matches).",
                code="CONTROL_AMBIGUOUS",
            )
        return matches[0]

    def get_uia_control_state(
        self, hwnd: int, *, name: str, automation_id: str
    ) -> UIAControlState:
        """Read a uniquely identified UIA control without inferring its scale."""
        item = self._find_uia_wrapper(
            hwnd, name=name, automation_id=automation_id
        )

        try:
            pattern = item.iface_range_value
            current = float(pattern.CurrentValue)
            minimum = float(pattern.Minimum)
            maximum = float(pattern.Maximum)
            return UIAControlState(
                value=str(current),
                range_value=current,
                minimum=minimum,
                maximum=maximum,
                is_read_only=bool(pattern.IsReadOnly),
            )
        except Exception:
            logger.debug(
                "UIA control %r does not expose a readable RangeValue pattern",
                name,
                exc_info=True,
            )

        try:
            pattern = item.iface_value
            return UIAControlState(
                value=str(pattern.CurrentValue),
                is_read_only=bool(pattern.CurrentIsReadOnly),
            )
        except Exception:
            logger.debug(
                "UIA control %r does not expose a readable Value pattern",
                name,
                exc_info=True,
            )
            return UIAControlState()

    def set_uia_range_value(
        self, hwnd: int, *, name: str, automation_id: str, value: float
    ) -> None:
        """Set a UIA RangeValue control; callers must verify with a fresh read."""
        item = self._find_uia_wrapper(
            hwnd, name=name, automation_id=automation_id
        )
        try:
            pattern = item.iface_range_value
            if bool(pattern.IsReadOnly):
                raise InputGuardError(
                    f"UI Automation control {name!r} is read-only.",
                    code="CONTROL_READ_ONLY",
                )
            pattern.SetValue(value)
        except InputGuardError:
            raise
        except Exception as exc:
            raise InputGuardError(
                f"Could not set UI Automation range control {name!r}: {exc}",
                code="CONTROL_SET_FAILED",
            ) from exc


class WindowManager:
    """High-level manager for FL Studio main window, focus, and child/modal dialogs."""

    def __init__(
        self,
        config: GUIConfig | None = None,
        backend: WindowBackend | None = None,
    ) -> None:
        self.config = config or GUIConfig.from_env()
        self._backend = backend

    @property
    def backend(self) -> WindowBackend:
        if self._backend is None:
            self._backend = Win32WindowBackend()
        return self._backend

    def is_running(self) -> bool:
        """Return True when FL Studio's main window is present."""
        return self.backend.find_main_window(self.config.fl_window_class) is not None

    def get_main_window(self) -> WindowInfo:
        """Return live metadata for FL Studio's main window or raise."""
        hwnd = self.backend.find_main_window(self.config.fl_window_class)
        if not hwnd:
            raise WindowNotFoundError(
                f"FL Studio main window ({self.config.fl_window_class}) was not found. "
                "Ensure FL Studio is open."
            )
        return self.backend.get_window_info(hwnd, is_main=True)

    def get_window_by_hwnd(self, hwnd: int) -> WindowInfo:
        """Return metadata for a specific window handle."""
        main_hwnd = self.backend.find_main_window(self.config.fl_window_class)
        return self.backend.get_window_info(hwnd, is_main=(hwnd == main_hwnd))

    def get_foreground_window(self) -> WindowInfo | None:
        """Return metadata for the current OS foreground window, if valid."""
        fg = self.backend.get_foreground_hwnd()
        if not fg:
            return None
        try:
            main_hwnd = self.backend.find_main_window(self.config.fl_window_class)
            return self.backend.get_window_info(fg, is_main=(fg == main_hwnd))
        except WindowNotFoundError:
            return None

    def focus_main_window(self, *, restore_if_minimized: bool = True) -> WindowInfo:
        """Bring FL Studio to the foreground and verify focus succeeded."""
        main = self.get_main_window()
        if main.is_minimized and not restore_if_minimized:
            raise FocusError("FL Studio is minimized and restore_if_minimized=False.")
        if main.is_foreground and not main.is_minimized:
            return main

        self.backend.focus_window(main.hwnd)
        deadline = time.monotonic() + max(self.config.focus_settle_s, 0.5)
        while True:
            updated = self.get_main_window()
            fg_hwnd = self.backend.get_foreground_hwnd()
            if not updated.is_minimized and (
                updated.is_foreground or self._belongs_to_pid(fg_hwnd, updated.pid)
            ):
                return updated
            if time.monotonic() >= deadline:
                break
            time.sleep(min(self.config.poll_interval_s, 0.05))

        fg_info = self.get_foreground_window()
        fg_desc = f"{fg_info.title!r} ({fg_info.class_name})" if fg_info else "none"
        raise FocusError(
            f"Could not focus FL Studio window (hwnd={main.hwnd}); "
            f"foreground remains {fg_desc}."
        )

    def _belongs_to_pid(self, hwnd: int, pid: int) -> bool:
        if not hwnd:
            return False
        try:
            return self.backend.get_window_info(hwnd).pid == pid
        except WindowNotFoundError:
            return False

    def list_fl_windows(self) -> list[WindowInfo]:
        """List all visible windows belonging to the FL Studio process."""
        main = self.get_main_window()
        windows = self.backend.list_process_windows(main.pid)
        out: list[WindowInfo] = []
        seen_hwnds: set[int] = set()
        for win in windows:
            seen_hwnds.add(win.hwnd)
            if win.hwnd == main.hwnd:
                out.append(main)
            else:
                out.append(win)
        if main.hwnd not in seen_hwnds:
            out.insert(0, main)
        return out

    def list_secondary_windows(self) -> list[WindowInfo]:
        """Return visible secondary windows, floating plugin windows, or dialogs."""
        main = self.get_main_window()
        return [w for w in self.list_fl_windows() if w.hwnd != main.hwnd]

    def detect_unexpected_dialogs(
        self,
        *,
        allowed_hwnds: set[int] | None = None,
    ) -> list[WindowInfo]:
        """Detect modal or popup dialogs belonging to FL Studio that could block input."""
        allowed = allowed_hwnds or set()
        dialogs: list[WindowInfo] = []
        for win in self.list_secondary_windows():
            if win.hwnd in allowed:
                continue
            is_dialog_class = win.class_name in _DIALOG_CLASS_NAMES
            is_owned_popup = win.owner_hwnd != 0 and win.is_foreground
            if is_dialog_class or is_owned_popup:
                dialogs.append(win)
        return dialogs

    def find_uia_elements(
        self,
        *,
        hwnd: int | None = None,
        title: str | None = None,
        control_type: str | None = None,
        max_elements: int = 60,
    ) -> list[UIElementInfo]:
        """Inspect accessible UI Automation controls inside FL Studio or a subwindow."""
        target = hwnd or self.get_main_window().hwnd
        return self.backend.find_uia_elements(
            target,
            title=title,
            control_type=control_type,
            max_elements=max_elements,
        )

    def get_uia_control_state(
        self, hwnd: int, *, name: str, automation_id: str
    ) -> UIAControlState:
        """Read the value pattern of a uniquely identified UIA control."""
        return self.backend.get_uia_control_state(
            hwnd, name=name, automation_id=automation_id
        )

    def set_uia_range_value(
        self, hwnd: int, *, name: str, automation_id: str, value: float
    ) -> None:
        """Set a uniquely identified control that exposes UIA RangeValue."""
        self.backend.set_uia_range_value(
            hwnd, name=name, automation_id=automation_id, value=value
        )
