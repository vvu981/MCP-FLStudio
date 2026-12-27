import ctypes
import sys
import types

import pytest

from fl_studio_mcp.engines.gui import input_controller as ic
from fl_studio_mcp.engines.gui import window_manager as wm
from fl_studio_mcp.engines.gui.config import GUIConfig
from fl_studio_mcp.engines.gui.exceptions import (
    DependencyMissingError,
    DestructiveActionBlockedError,
    FocusError,
    InputGuardError,
    OperationCancelledError,
    OperationTimeoutError,
    UnexpectedWindowError,
    UnsupportedPlatformError,
    WindowMinimizedError,
    WindowNotFoundError,
)
from fl_studio_mcp.engines.gui.models import UIAControlState, WindowInfo, WindowRect


class _User32:
    def __init__(self, monkeypatch, *, dpi=144, dwm_hr=0, client_ok=True, origin_ok=True):
        self.ctypes = ctypes
        self.wintypes = ctypes.wintypes
        self.dpi = dpi
        self.dwm_hr = dwm_hr
        self.client_ok = client_ok
        self.origin_ok = origin_ok
        self.sent_inputs = []
        self.keys = []

    def FindWindowW(self, _class_name, _title):
        return 42

    def GetForegroundWindow(self):
        return 42

    def IsWindow(self, hwnd):
        return bool(hwnd)

    def GetWindowThreadProcessId(self, _hwnd, ptr):
        ctypes.cast(ptr, ctypes.POINTER(ctypes.wintypes.DWORD)).contents.value = 1234
        return 1

    def GetWindowTextLengthW(self, _hwnd):
        return len("FL Studio")

    def GetWindowTextW(self, _hwnd, buf, _length):
        buf.value = "FL Studio"
        return len(buf.value)

    def GetClassNameW(self, _hwnd, buf, _length):
        buf.value = "TFruityLoopsMainForm"
        return len(buf.value)

    def GetWindowRect(self, _hwnd, ptr):
        rect = ctypes.cast(ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 10, 20, 810, 620
        return 1

    def GetClientRect(self, _hwnd, ptr):
        if not self.client_ok:
            return 0
        rect = ctypes.cast(ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 0, 0, 780, 560
        return 1

    def ClientToScreen(self, _hwnd, ptr):
        if not self.origin_ok:
            return 0
        point = ctypes.cast(ptr, ctypes.POINTER(ctypes.wintypes.POINT)).contents
        point.x, point.y = 15, 25
        return 1

    def GetDpiForWindow(self, _hwnd):
        return self.dpi

    def GetWindow(self, _hwnd, _command):
        return 7

    def IsIconic(self, _hwnd):
        return 0

    def IsWindowVisible(self, _hwnd):
        return 1

    def EnumWindows(self, callback, lparam):
        callback(42, lparam)
        callback(43, lparam)
        return 1

    def MapVirtualKeyW(self, vk, _map_type):
        return vk + 1

    def keybd_event(self, vk, scan, flags, _extra):
        self.keys.append((vk, scan, flags))

    def SendInput(self, count, ptr, size):
        self.sent_inputs.append((count, ptr, size))
        return count


def _install_fake_win32(monkeypatch, *, user32=None, dwm_hr=0):
    user32 = user32 or _User32(monkeypatch, dwm_hr=dwm_hr)
    wintypes = ctypes.wintypes

    class DwmApi:
        def DwmGetWindowAttribute(self, _hwnd, _attr, ptr, _size):
            rect = ctypes.cast(ptr, ctypes.POINTER(wintypes.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = 11, 22, 811, 622
            return user32.dwm_hr

    monkeypatch.setattr(
        ctypes, "windll",
        types.SimpleNamespace(user32=user32, kernel32=types.SimpleNamespace(), dwmapi=DwmApi()),
        raising=False,
    )
    return user32


def test_window_backend_window_metadata_and_geometry_paths(monkeypatch):
    user32 = _install_fake_win32(monkeypatch)
    monkeypatch.setattr(wm.sys, "platform", "win32")
    monkeypatch.setattr(wm, "_DPI_INITIALIZED", False)
    backend = wm.Win32WindowBackend()
    assert backend.find_main_window("FL") == 42
    assert backend.get_foreground_hwnd() == 42
    info = backend.get_window_info(42, is_main=True)
    assert info.title == "FL Studio"
    assert info.pid == 1234
    assert info.rect == WindowRect(11, 22, 800, 600)
    assert info.client_rect == WindowRect(15, 25, 780, 560)
    assert info.dpi == 144
    assert info.scale_factor == 1.5
    assert info.owner_hwnd == 7
    assert info.is_foreground is True and info.is_main_window is True
    with pytest.raises(WindowNotFoundError):
        backend.get_window_info(0)
    assert wm.Win32WindowBackend._window_dpi(42, types.SimpleNamespace()) == 96

    fallback = _User32(monkeypatch, dpi=0, dwm_hr=1, client_ok=False)
    _install_fake_win32(monkeypatch, user32=fallback)
    dwm = types.SimpleNamespace(DwmGetWindowAttribute=lambda *_args: 1)
    rect = wm.Win32WindowBackend._extended_frame_rect(
        42, ctypes, ctypes.wintypes, fallback, dwm
    )
    assert rect == WindowRect(10, 20, 800, 600)
    assert wm.Win32WindowBackend._client_rect_screen(42, ctypes, ctypes.wintypes, fallback) is None

    no_origin = _User32(monkeypatch, origin_ok=False)
    assert wm.Win32WindowBackend._client_rect_screen(
        42, ctypes, ctypes.wintypes, no_origin
    ) is None
    assert user32.keys == []


def test_window_backend_enumeration_filters_invalid_and_zero_sized_windows(monkeypatch):
    _install_fake_win32(monkeypatch)
    monkeypatch.setattr(wm.sys, "platform", "win32")
    backend = wm.Win32WindowBackend()
    windows = backend.list_process_windows(1234)
    assert [window.hwnd for window in windows] == [42, 43]
    assert all(window.pid == 1234 for window in windows)


def test_window_backend_uia_filters_and_skips_bad_elements(monkeypatch):
    class Element:
        def __init__(self, name):
            self.element_info = types.SimpleNamespace(
                name=name, control_type="Button", automation_id="ok",
                class_name="TButton",
                rectangle=types.SimpleNamespace(left=1, top=2, right=31, bottom=22),
            )

        def is_enabled(self):
            return True

        def is_visible(self):
            return True

    bad = types.SimpleNamespace(element_info=types.SimpleNamespace(
        rectangle=types.SimpleNamespace(left=0, top=0, right=1, bottom=1)
    ))
    captured = {}

    class Root:
        def descendants(self, **kwargs):
            captured.update(kwargs)
            return [Element("Apply"), bad, Element("Cancel")]

    class Desktop:
        def __init__(self, **kwargs):
            captured["backend"] = kwargs["backend"]

        def window(self, **kwargs):
            captured["hwnd"] = kwargs["handle"]
            return Root()

    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = Desktop
    monkeypatch.setitem(sys.modules, "pywinauto", pywinauto)
    backend = wm.Win32WindowBackend.__new__(wm.Win32WindowBackend)
    found = backend.find_uia_elements(42, title="Apply", control_type="Button", max_elements=2)
    assert captured == {
        "backend": "uia", "hwnd": 42, "title_re": ".*Apply.*", "control_type": "Button"
    }
    assert [item.name for item in found] == ["Apply"]
    assert found[0].rect == WindowRect(1, 2, 30, 20)
    assert found[0].is_enabled is True

    class BrokenDesktop:
        def __init__(self, **_kwargs):
            raise RuntimeError("UIA unavailable")

    pywinauto.Desktop = BrokenDesktop
    assert backend.find_uia_elements(42) == []


def test_window_backend_reports_missing_uia_dependency(monkeypatch):
    original_import = __import__

    def missing(name, *args, **kwargs):
        if name == "pywinauto":
            raise ImportError("no uia")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", missing)
    backend = wm.Win32WindowBackend.__new__(wm.Win32WindowBackend)
    with pytest.raises(DependencyMissingError, match="pywinauto is required"):
        backend.find_uia_elements(42)


def test_window_backend_reads_and_sets_exact_uia_range_control(monkeypatch):
    class Element:
        def __init__(self):
            self.element_info = types.SimpleNamespace(name="Gain", automation_id="gain")
            self.value = 0.25
            self.iface_range_value = types.SimpleNamespace(
                IsReadOnly=False,
                Minimum=0.0,
                Maximum=1.0,
                SetValue=self.set_value,
            )
            self.iface_range_value.__dict__["CurrentValue"] = self.value

        def set_value(self, value):
            self.value = value
            self.iface_range_value.CurrentValue = value

    element = Element()

    class Root:
        def descendants(self):
            return [element]

    class Desktop:
        def __init__(self, **_kwargs):
            pass

        def window(self, **_kwargs):
            return Root()

    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = Desktop
    monkeypatch.setitem(sys.modules, "pywinauto", pywinauto)
    backend = wm.Win32WindowBackend.__new__(wm.Win32WindowBackend)

    state = backend.get_uia_control_state(42, name="Gain", automation_id="gain")
    assert state == UIAControlState(
        value="0.25",
        range_value=0.25,
        minimum=0.0,
        maximum=1.0,
        is_read_only=False,
    )
    backend.set_uia_range_value(42, name="Gain", automation_id="gain", value=0.75)
    assert backend.get_uia_control_state(42, name="Gain", automation_id="gain").range_value == 0.75


def test_window_backend_rejects_ambiguous_uia_control_and_readonly_range(monkeypatch):
    class Element:
        element_info = types.SimpleNamespace(name="Gain", automation_id="")
        iface_range_value = types.SimpleNamespace(
            CurrentValue=0.25, Minimum=0.0, Maximum=1.0, IsReadOnly=True
        )

    class Root:
        def descendants(self):
            return [Element(), Element()]

    class Desktop:
        def __init__(self, **_kwargs):
            pass

        def window(self, **_kwargs):
            return Root()

    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = Desktop
    monkeypatch.setitem(sys.modules, "pywinauto", pywinauto)
    backend = wm.Win32WindowBackend.__new__(wm.Win32WindowBackend)

    with pytest.raises(InputGuardError, match="ambiguous"):
        backend.get_uia_control_state(42, name="Gain", automation_id="")
    with pytest.raises(InputGuardError, match="ambiguous"):
        backend.set_uia_range_value(42, name="Gain", automation_id="", value=0.75)

    class ReadonlyRoot:
        def descendants(self):
            return [Element()]

    class ReadonlyDesktop(Desktop):
        def window(self, **_kwargs):
            return ReadonlyRoot()

    pywinauto.Desktop = ReadonlyDesktop
    with pytest.raises(InputGuardError, match="read-only"):
        backend.set_uia_range_value(42, name="Gain", automation_id="", value=0.75)


def test_window_backend_reads_value_pattern_without_inventing_range(monkeypatch):
    class Element:
        element_info = types.SimpleNamespace(name="Mode", automation_id="mode")
        iface_value = types.SimpleNamespace(
            CurrentValue="Stereo",
            CurrentIsReadOnly=True,
        )

    class Root:
        def descendants(self):
            return [Element()]

    class Desktop:
        def __init__(self, **_kwargs):
            pass

        def window(self, **_kwargs):
            return Root()

    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = Desktop
    monkeypatch.setitem(sys.modules, "pywinauto", pywinauto)
    backend = wm.Win32WindowBackend.__new__(wm.Win32WindowBackend)

    state = backend.get_uia_control_state(42, name="Mode", automation_id="mode")
    assert state.value == "Stereo"
    assert state.supports_range_value is False
    with pytest.raises(InputGuardError, match="no longer available"):
        backend.get_uia_control_state(42, name="Missing", automation_id="")


def test_window_manager_high_level_foreground_and_list_paths():
    class Backend:
        def __init__(self):
            self.main = WindowInfo(
                hwnd=1, pid=10, title="FL", class_name="Main",
                rect=WindowRect(0, 0, 100, 100), is_foreground=True, is_main_window=True,
            )
            self.secondary = WindowInfo(
                hwnd=2, pid=10, title="Plugin", class_name="Plugin",
                rect=WindowRect(1, 1, 20, 20), owner_hwnd=1,
            )

        def find_main_window(self, _class):
            return 1

        def get_window_info(self, hwnd, *, is_main=False):
            if hwnd == 1:
                return self.main
            if hwnd == 2:
                return self.secondary
            raise WindowNotFoundError("gone")

        def get_foreground_hwnd(self):
            return 2

        def list_process_windows(self, _pid):
            return [self.secondary]

    manager = wm.WindowManager(backend=Backend())
    assert manager.get_window_by_hwnd(1).is_main_window is True
    assert manager.get_foreground_window().hwnd == 2
    assert [window.hwnd for window in manager.list_fl_windows()] == [1, 2]
    assert [window.hwnd for window in manager.list_secondary_windows()] == [2]
    assert manager.detect_unexpected_dialogs() == []


def test_input_controller_win32_mapping_and_native_events(monkeypatch):
    user32 = _install_fake_win32(monkeypatch)
    monkeypatch.setattr(ic.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(
        moveTo=lambda *_a, **_k: None, click=lambda **_k: None,
        scroll=lambda *_a: None, press=lambda *_a: None, hotkey=lambda *_a: None,
    ))
    backend = ic.Win32InputBackend()
    assert backend._resolve_vk("control") == 0x11
    assert backend._resolve_vk("a") == ord("A")
    assert backend._resolve_vk("!") is None

    events = []
    monkeypatch.setattr(backend, "_key_event_vk", lambda vk, **kw: events.append((vk, kw)))
    monkeypatch.setattr(ic.time, "sleep", lambda _delay: None)
    backend.press_key("left")
    assert events == [(0x25, {"key_up": False, "extended": True}),
                      (0x25, {"key_up": True, "extended": True})]
    events.clear()
    backend.hotkey(("ctrl", "s"))
    assert events == [
        (0x11, {"key_up": False, "extended": False}),
        (ord("S"), {"key_up": False, "extended": False}),
        (ord("S"), {"key_up": True, "extended": False}),
        (0x11, {"key_up": True, "extended": False}),
    ]
    backend.hotkey(("unknown", "x"))
    backend.press_key("unknown")
    backend.move_mouse(1, 2, duration_s=-1)
    backend.click(1, 2, interval_s=-1)
    backend.scroll(1, x=2, y=3)
    assert user32.keys == []


def test_input_controller_sends_unicode_and_falls_back_to_pyautogui(monkeypatch):
    user32 = _install_fake_win32(monkeypatch)
    monkeypatch.setattr(ic.sys, "platform", "win32")
    calls = []
    pg = types.SimpleNamespace(
        moveTo=lambda *a, **k: calls.append(("move", a, k)),
        click=lambda **kw: calls.append(("click", kw)),
        scroll=lambda *a: calls.append(("scroll", a)),
        press=lambda *a: calls.append(("press", a)),
        hotkey=lambda *a: calls.append(("hotkey", a)),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", pg)
    backend = ic.Win32InputBackend()
    monkeypatch.setattr(backend, "press_key", lambda key: calls.append(("key", key)))
    monkeypatch.setattr(ic.time, "sleep", lambda _delay: None)
    backend.type_text("A\n\té", interval_s=0)
    assert [call[1] for call in calls if call[0] == "key"] == ["enter", "tab"]
    assert len(user32.sent_inputs) == 2

    backend.press_key = lambda _key: None
    backend._key_event_vk = lambda *_a, **_k: None
    backend.hotkey(("left", "right"))
    backend.hotkey(("unknown", "x"))
    assert calls[-1] == ("hotkey", ("unknown", "x"))


class _Manager:
    def __init__(self):
        self.main = WindowInfo(
            hwnd=1, pid=10, title="FL", class_name="Main",
            rect=WindowRect(100, 50, 100, 100),
        )
        self.foreground = self.main
        self.dialogs = []
        self.config = GUIConfig(action_delay_s=0, default_timeout_s=1, poll_interval_s=0.01)

    def get_main_window(self):
        return self.main

    def get_foreground_window(self):
        return self.foreground

    def focus_main_window(self, *, restore_if_minimized=True):
        self.main = WindowInfo(
            hwnd=1, pid=10, title="FL", class_name="Main",
            rect=WindowRect(100, 50, 100, 100),
        )
        self.foreground = self.main
        return self.main

    def detect_unexpected_dialogs(self, *, allowed_hwnds=None):
        return [dialog for dialog in self.dialogs if dialog.hwnd not in (allowed_hwnds or set())]


class _Recorder:
    def __init__(self):
        self.calls = []

    def move_mouse(self, *args, **kwargs):
        self.calls.append(("move", args, kwargs))

    def click(self, *args, **kwargs):
        self.calls.append(("click", args, kwargs))

    def scroll(self, *args, **kwargs):
        self.calls.append(("scroll", args, kwargs))

    def press_key(self, *args, **kwargs):
        self.calls.append(("press", args, kwargs))

    def hotkey(self, *args, **kwargs):
        self.calls.append(("hotkey", args, kwargs))

    def type_text(self, *args, **kwargs):
        self.calls.append(("text", args, kwargs))


def test_guarded_input_controller_actions_and_validation():
    manager = _Manager()
    backend = _Recorder()
    controller = ic.InputController(manager, backend=backend)
    assert controller.resolve_coordinates(0, 0) == (100, 50)
    assert controller.resolve_coordinates(110, 60, relative=False) == (110, 60)
    with pytest.raises(InputGuardError, match="outside"):
        controller.resolve_coordinates(100, 0)
    with pytest.raises(InputGuardError, match="both x and y"):
        controller.scroll(1, x=2)
    with pytest.raises(InputGuardError, match="button"):
        controller.click(1, 1, button="bad")
    with pytest.raises(InputGuardError, match="click count"):
        controller.click(1, 1, clicks=4)
    with pytest.raises(InputGuardError, match="must not be empty"):
        controller.press_key(" ")
    with pytest.raises(InputGuardError, match="at least two"):
        controller.hotkey("ctrl")
    with pytest.raises(InputGuardError, match="must not be empty"):
        controller.type_text("")
    with pytest.raises(DestructiveActionBlockedError):
        controller.click(1, 1, destructive=True)
    with pytest.raises(DestructiveActionBlockedError):
        controller.hotkey("ctrl", "s")

    controller.move_mouse(1, 2)
    controller.click(3, 4, confirmed=True, destructive=True)
    controller.scroll(2, x=5, y=6)
    controller.press_key("f6")
    controller.hotkey("ctrl", "x")
    controller.type_text("ok")
    assert [entry["action"] for entry in controller.action_log] == [
        "move_mouse", "click", "scroll", "press_key", "hotkey", "type_text",
    ]
    assert backend.calls[0][1] == (101, 52)

    dry = controller.click(1, 1, dry_run=True)
    assert dry["dry_run"] is True
    assert len(backend.calls) == 6
    for index in range(205):
        controller._record("test", {"index": index})
    assert len(controller.action_log) == 200


def test_input_controller_target_safety_wait_and_cancellation(monkeypatch):
    manager = _Manager()
    backend = _Recorder()
    controller = ic.InputController(manager, backend=backend)
    controller.cancel()
    with pytest.raises(OperationCancelledError):
        controller.ensure_safe_target()
    controller.reset_cancel()

    manager.main = WindowInfo(
        hwnd=1, pid=10, title="FL", class_name="Main",
        rect=WindowRect(100, 50, 100, 100), is_minimized=True,
    )
    with pytest.raises(WindowMinimizedError):
        controller.ensure_safe_target()
    assert controller.ensure_safe_target(auto_focus=True).is_minimized is False

    foreign = WindowInfo(
        hwnd=2, pid=99, title="Other", class_name="Other", rect=WindowRect(0, 0, 10, 10)
    )
    manager.foreground = foreign
    with pytest.raises(FocusError):
        controller.ensure_safe_target()
    assert controller.ensure_safe_target(auto_focus=True).pid == 10

    manager.dialogs = [foreign]
    with pytest.raises(UnexpectedWindowError):
        controller.ensure_safe_target()
    assert controller.ensure_safe_target(allowed_dialog_hwnds={2}).pid == 10

    assert controller.wait_until(lambda: True, timeout_s=0) is True
    with pytest.raises(OperationTimeoutError):
        controller.wait_until(lambda: False, timeout_s=0)
    controller.cancel()
    with pytest.raises(OperationCancelledError):
        controller.wait_until(lambda: True)
    controller.reset_cancel()
    assert controller.wait_until(lambda: True)
    assert backend.calls == []


def test_win32_backend_pyautogui_operations_clamp_and_fallback(monkeypatch):
    monkeypatch.setattr(ic.sys, "platform", "win32")
    calls = []
    pg = types.SimpleNamespace(
        moveTo=lambda *a, **k: calls.append(("move", a, k)),
        click=lambda **k: calls.append(("click", k)),
        scroll=lambda *a: calls.append(("scroll", a)),
        press=lambda *a: calls.append(("press", a)),
        hotkey=lambda *a: calls.append(("hotkey", a)),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", pg)
    backend = ic.Win32InputBackend()
    backend.move_mouse(1, 2, duration_s=-1)
    backend.click(2, 3, interval_s=-1)
    backend.scroll(4, x=5, y=6)
    backend.press_key("custom")
    backend.hotkey(("custom", "x"))
    assert calls == [
        ("move", (1, 2), {"duration": 0.0}),
        ("click", {"x": 2, "y": 3, "clicks": 1, "interval": 0.0, "button": "left"}),
        ("move", (5, 6), {}),
        ("scroll", (4,)),
        ("press", ("custom",)),
        ("hotkey", ("custom", "x")),
    ]


def test_native_key_event_typing_interval_and_lazy_backend(monkeypatch):
    monkeypatch.setattr(ic.sys, "platform", "win32")
    user32 = _User32(monkeypatch)
    _install_fake_win32(monkeypatch, user32=user32)
    ic.Win32InputBackend._key_event_vk(0x25, key_up=True, extended=True)
    assert user32.keys == [(0x25, 0x26, 0x0003)]

    backend = ic.Win32InputBackend()
    monkeypatch.setattr(backend, "press_key", lambda _key: None)
    sleeps = []
    monkeypatch.setattr(ic.time, "sleep", lambda delay: sleeps.append(delay))
    backend.type_text("é", interval_s=0.01)
    assert sleeps == [0.01]
    assert len(user32.sent_inputs) == 1

    manager = _Manager()
    recorder = _Recorder()
    controller = ic.InputController(
        manager,
        config=GUIConfig(action_delay_s=0.2),
        backend=recorder,
    )
    clicked = controller.double_click(2, 3)
    assert clicked["x"] == 102 and clicked["y"] == 53
    assert recorder.calls[0][0] == "click" and recorder.calls[0][2]["clicks"] == 2
    assert sleeps[-1] == 0.2

    lazy = ic.InputController(manager, backend=None)
    sentinel = _Recorder()
    monkeypatch.setattr(ic, "Win32InputBackend", lambda: sentinel)
    assert lazy.backend is sentinel
    assert lazy.backend is sentinel


def test_native_backends_reject_non_windows_platform(monkeypatch):
    monkeypatch.setattr(wm, "sys", types.SimpleNamespace(platform="linux"))
    monkeypatch.setattr(ic, "sys", types.SimpleNamespace(platform="linux"))
    with pytest.raises(UnsupportedPlatformError):
        wm.Win32WindowBackend()
    with pytest.raises(UnsupportedPlatformError):
        ic.Win32InputBackend()
