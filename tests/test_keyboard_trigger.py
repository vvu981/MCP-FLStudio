"""Win32 key sequence contract without sending any real keyboard events."""
import ctypes
import subprocess
from types import SimpleNamespace

import pytest

from fl_studio_mcp import pyscript_trigger as trigger


@pytest.mark.parametrize('layout', ['English', 'Tamil'])
def test_uses_layout_independent_virtual_keys(monkeypatch, layout):
    events = []
    user32 = SimpleNamespace(
        MapVirtualKeyW=lambda vk, mode: vk + 100,
        keybd_event=lambda *event: events.append(event),
        VkKeyScanA=lambda *_: pytest.fail('Layout-sensitive lookup must not be used: ' + layout))
    monkeypatch.setattr(ctypes, 'windll', SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(trigger.time, 'sleep', lambda *_: None)
    trigger._send_ctrl_alt_y()
    assert events == [(vk, vk + 100, flags, 0) for flags, keys in
                      [(0, [0x11, 0x12, 0x59]), (2, [0x59, 0x12, 0x11])]
                      for vk in keys]


def test_modifiers_released_after_keydown_failure(monkeypatch):
    events = []

    def send(vk, scan, flags, extra):
        events.append((vk, flags))
        if vk == 0x59 and flags == 0:
            raise RuntimeError('injected send failure')

    monkeypatch.setattr(ctypes, 'windll', SimpleNamespace(user32=SimpleNamespace(
        MapVirtualKeyW=lambda *_: 0, keybd_event=send)), raising=False)
    monkeypatch.setattr(trigger.time, 'sleep', lambda *_: None)
    with pytest.raises(RuntimeError):
        trigger._send_ctrl_alt_y()
    assert events[-3:] == [(0x59, 2), (0x12, 2), (0x11, 2)]


def _windows_api(monkeypatch, *, iconic=False):
    calls = []
    foreground = {"hwnd": 10}

    def find_window(*args):
        calls.append(("find", args))
        return 20

    def get_foreground():
        return foreground["hwnd"]

    def get_thread(hwnd, _pid):
        return hwnd + 100

    def set_foreground(hwnd):
        foreground["hwnd"] = hwnd
        return 1

    user32 = SimpleNamespace(
        FindWindowW=find_window,
        GetForegroundWindow=get_foreground,
        GetWindowThreadProcessId=get_thread,
        SetForegroundWindow=set_foreground,
        BringWindowToTop=lambda hwnd: calls.append(("top", hwnd)),
        ShowWindow=lambda *args: calls.append(("show", args)),
        AttachThreadInput=lambda *args: calls.append(("attach", args)),
        IsIconic=lambda _hwnd: iconic,
        keybd_event=lambda *args: calls.append(("key", args)),
    )
    kernel32 = SimpleNamespace(GetCurrentThreadId=lambda: 5)
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(user32=user32, kernel32=kernel32), raising=False
    )
    return calls, foreground


def test_find_hwnd_and_force_focus_attach_detach(monkeypatch):
    calls, _foreground = _windows_api(monkeypatch, iconic=True)
    monkeypatch.setattr(trigger.sys, "platform", "win32")
    assert trigger.find_fl_hwnd() == 20
    assert trigger.find_fl_hwnd() == 20
    assert ("find", ("TFruityLoopsMainForm", None)) in calls
    assert trigger.force_focus(20) is True
    assert ("show", (20, 9)) in calls
    assert [entry[1][-1] for entry in calls if entry[0] == "attach"] == [True, True, False, False]
    assert trigger.force_focus(0) is False


def test_non_windows_focus_helpers_return_without_native_calls(monkeypatch):
    monkeypatch.setattr(trigger.sys, "platform", "linux")
    assert trigger.find_fl_hwnd() is None
    assert trigger.force_focus(10) is False


def test_macos_trigger_success_and_permission_errors(monkeypatch):
    calls = []
    monkeypatch.setattr(trigger.time, "sleep", lambda delay: calls.append(("sleep", delay)))
    monkeypatch.setattr(
        trigger.subprocess, "check_call",
        lambda command, **_kwargs: calls.append(("command", command)),
    )
    assert trigger._trigger_macos(0) == {
        "platform": "macos", "fl_found": True, "focused": True,
        "sent_hotkey": True, "shortcut": "Cmd+Opt+Y",
    }
    assert len([item for item in calls if item[0] == "command"]) == 2

    monkeypatch.setattr(
        trigger.subprocess, "check_call",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("osascript")),
    )
    first_failure = trigger._trigger_macos(0)
    assert first_failure["fl_found"] is False and not first_failure["sent_hotkey"]
    assert "FileNotFoundError" in first_failure["error"]

    commands = iter((None, subprocess.CalledProcessError(1, "osascript")))

    def fail_second(*_args, **_kwargs):
        error = next(commands)
        if error is not None:
            raise error

    monkeypatch.setattr(trigger.subprocess, "check_call", fail_second)
    second_failure = trigger._trigger_macos(0)
    assert second_failure["fl_found"] is True and not second_failure["sent_hotkey"]
    assert "Accessibility permission" in second_failure["error"]


def test_windows_trigger_and_platform_dispatch(monkeypatch):
    monkeypatch.setattr(trigger.sys, "platform", "win32")
    events = []
    monkeypatch.setattr(trigger, "find_fl_hwnd", lambda: 23)
    monkeypatch.setattr(trigger, "force_focus", lambda hwnd: hwnd == 23)
    monkeypatch.setattr(trigger, "_send_ctrl_alt_y", lambda: events.append("hotkey"))
    monkeypatch.setattr(trigger.time, "sleep", lambda _delay: None)
    result = trigger._trigger_windows(0)
    assert result == {
        "platform": "windows", "fl_found": True, "focused": True,
        "sent_hotkey": True, "shortcut": "Ctrl+Alt+Y",
    }
    assert events == ["hotkey"]
    assert trigger.trigger_run_last_script(0) == result

    monkeypatch.setattr(trigger, "find_fl_hwnd", lambda: None)
    no_window = trigger._trigger_windows(0)
    assert not no_window["fl_found"] and not no_window["focused"]

    monkeypatch.setattr(trigger.sys, "platform", "darwin")
    monkeypatch.setattr(trigger, "_trigger_macos", lambda settle: {"settle": settle})
    assert trigger.trigger_run_last_script(0.2) == {"settle": 0.2}
    monkeypatch.setattr(trigger.sys, "platform", "freebsd")
    unsupported = trigger.trigger_run_last_script()
    assert unsupported["platform"] == "freebsd"
    assert unsupported["sent_hotkey"] is False
