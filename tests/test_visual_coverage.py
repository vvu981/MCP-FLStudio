import ctypes
import struct
import sys
import types

import pytest
from fastmcp import Client, FastMCP

from fl_studio_mcp.tools import visual


def _png(path, width=320, height=200):
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
        + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    )


async def _call_screenshot(args=None):
    server = FastMCP("visual-test")
    visual.register(server)
    async with Client(server) as client:
        result = await client.call_tool("fl_screenshot", args or {})
    return result.data


def test_cleanup_old_shots_removes_only_expired_pngs(monkeypatch, tmp_path):
    old = tmp_path / "old.png"
    recent = tmp_path / "recent.png"
    other = tmp_path / "notes.txt"
    for path in (old, recent, other):
        path.write_text("x")
    monkeypatch.setattr(visual.time, "time", lambda: 1_000_000)
    old_time = 1_000_000 - visual._MAX_AGE_SECONDS - 1
    import os
    os.utime(old, (old_time, old_time))
    visual._cleanup_old_shots(tmp_path)
    assert not old.exists()
    assert recent.exists() and other.exists()
    visual._cleanup_old_shots(tmp_path / "missing")


def test_png_size_validates_header(tmp_path):
    path = tmp_path / "valid.png"
    _png(path, 123, 45)
    assert visual._png_size(path) == (123, 45)
    path.write_bytes(b"not a png")
    with pytest.raises(ValueError, match="not a PNG"):
        visual._png_size(path)


def test_capture_screencapture_builds_commands_and_validates_output(monkeypatch, tmp_path):
    output = tmp_path / "shot.png"
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        _png(output, 80, 60)
        return types.SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(visual.subprocess, "run", run)
    visual._capture_screencapture(output, [1, 2, 30, 40])
    assert commands[-1][1:] == ["-x", "-R", "1,2,30,40", str(output)]
    visual._capture_screencapture(output, None, window_id=456)
    assert commands[-1][1:] == ["-x", "-o", "-l", "456", str(output)]

    monkeypatch.setattr(
        visual.subprocess, "run",
        lambda *_a, **_k: types.SimpleNamespace(returncode=2, stderr="denied", stdout=""),
    )
    with pytest.raises(RuntimeError, match="screencapture exited 2: denied"):
        visual._capture_screencapture(output, None)

    monkeypatch.setattr(
        visual.subprocess, "run",
        lambda *_a, **_k: types.SimpleNamespace(returncode=0, stderr="", stdout=""),
    )
    output.unlink()
    with pytest.raises(RuntimeError, match="produced no file"):
        visual._capture_screencapture(output, None)


def test_capture_pyautogui_passes_crop(monkeypatch, tmp_path):
    calls = []

    class Shot:
        def save(self, path, *, format):
            calls.append((path, format))

    monkeypatch.setitem(
        sys.modules, "pyautogui",
        types.SimpleNamespace(screenshot=lambda **kwargs: (calls.append(kwargs) or Shot())),
    )
    output = tmp_path / "shot.png"
    visual._capture_pyautogui(output, [1, 2, 3, 4])
    assert calls == [{"region": (1, 2, 3, 4)}, (output, "PNG")]


def test_mac_window_selects_largest_fl_window_and_handles_errors(monkeypatch):
    windows = [
        {"id": 1, "owner": "FL Studio", "layer": 0, "x": 1, "y": 2, "w": 20, "h": 20},
        {"id": 2, "owner": "FL Studio", "layer": 0, "x": 3, "y": 4, "w": 200, "h": 100},
        {"id": 3, "owner": "Other", "layer": 0, "x": 0, "y": 0, "w": 900, "h": 900},
        {"id": 4, "owner": "FL Studio", "layer": 1, "x": 0, "y": 0, "w": 900, "h": 900},
    ]
    monkeypatch.setattr(visual, "_cg_windows", lambda: windows)
    assert visual._mac_fl_window() == {"id": 2, "x": 3, "y": 4, "w": 200, "h": 100}
    monkeypatch.setattr(visual, "_cg_windows", lambda: [])
    assert visual._mac_fl_window() is None
    monkeypatch.setattr(visual, "_cg_windows", lambda: (_ for _ in ()).throw(OSError("API")))
    assert visual._mac_fl_window() is None


def test_coregraphics_window_listing_reads_fields_and_releases_refs(monkeypatch):
    strings = {}
    released = []
    next_ref = iter(range(1, 100))

    def create_string(_alloc, raw, _encoding):
        ref = next(next_ref)
        strings[ref] = raw.decode()
        return ref

    def dictionary_value(dictionary, key):
        label = strings[key]
        if dictionary == 101:
            return {"kCGWindowNumber": 201, "kCGWindowOwnerName": 202,
                    "kCGWindowLayer": 203, "kCGWindowBounds": 102}[label]
        return {"X": 204, "Y": 205, "Width": 206, "Height": 207}[label]

    def number_value(ref, _number_type, ptr):
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_longlong)).contents.value = {
            201: 77, 203: 0, 204: 10, 205: 20, 206: 300, 207: 200,
        }[ref]
        return 1

    def string_value(_ref, buf, _length, _encoding):
        buf.value = b"FL Studio"
        return 1

    cf = types.SimpleNamespace(
        CFArrayGetCount=lambda _array: 1,
        CFArrayGetValueAtIndex=lambda *_args: 101,
        CFStringCreateWithCString=create_string,
        CFDictionaryGetValue=dictionary_value,
        CFNumberGetValue=number_value,
        CFStringGetCString=string_value,
        CFRelease=lambda ref: released.append(ref),
    )
    cg = types.SimpleNamespace(CGWindowListCopyWindowInfo=lambda *_args: 100)
    monkeypatch.setattr(
        ctypes, "CDLL",
        lambda path: cf if "CoreFoundation" in path else cg,
    )

    assert visual._cg_windows() == [
        {"id": 77, "owner": "FL Studio", "layer": 0, "x": 10, "y": 20, "w": 300, "h": 200}
    ]
    assert len(released) == 9


def test_windows_window_lookup_filters_hidden_and_bad_geometry(monkeypatch):
    class User32:
        visible = 1
        valid = 1

        def FindWindowW(self, *_args):
            return 15

        def IsWindowVisible(self, _hwnd):
            return self.visible

        def GetWindowRect(self, _hwnd, ptr):
            if not self.valid:
                return 0
            rect = ctypes.cast(ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = 10, 20, 410, 320
            return 1

    user32 = User32()
    monkeypatch.setattr(
        ctypes, "windll", types.SimpleNamespace(user32=user32), raising=False
    )
    assert visual._win_fl_window() == {"id": 15, "x": 10, "y": 20, "w": 400, "h": 300}
    user32.visible = 0
    assert visual._win_fl_window() is None
    user32.visible, user32.valid = 1, 0
    assert visual._win_fl_window() is None


def test_find_fl_window_selects_supported_platform(monkeypatch):
    monkeypatch.setattr(visual.sys, "platform", "darwin")
    monkeypatch.setattr(visual, "_mac_fl_window", lambda: {"id": 1})
    assert visual._find_fl_window() == {"id": 1}
    monkeypatch.setattr(visual.sys, "platform", "win32")
    monkeypatch.setattr(visual, "_win_fl_window", lambda: {"id": 2})
    assert visual._find_fl_window() == {"id": 2}
    monkeypatch.setattr(visual.sys, "platform", "linux")
    assert visual._find_fl_window() is None


@pytest.mark.asyncio
async def test_screenshot_tool_rejects_platform_region_and_path(monkeypatch, tmp_path):
    monkeypatch.setattr(visual, "_SHOTS_DIR", tmp_path / "shots")
    monkeypatch.setattr(visual.sys, "platform", "linux")
    unsupported = await _call_screenshot()
    assert unsupported["ok"] is False
    assert "supports macOS and Windows" in unsupported["error"]

    monkeypatch.setattr(visual.sys, "platform", "win32")
    invalid_region = await _call_screenshot({"region": [1, 2, -3, 4]})
    assert "region must be" in invalid_region["error"]
    invalid_name = await _call_screenshot({"path": "shot.jpg"})
    assert "path must end in .png" in invalid_name["error"]
    outside = await _call_screenshot({"path": "..\\outside.png"})
    assert "must stay inside" in outside["error"]


@pytest.mark.asyncio
async def test_screenshot_tool_windows_success_and_no_overwrite(monkeypatch, tmp_path):
    shots = tmp_path / "shots"
    monkeypatch.setattr(visual, "_SHOTS_DIR", shots)
    monkeypatch.setattr(visual.sys, "platform", "win32")
    monkeypatch.setattr(
        visual, "_find_fl_window",
        lambda: {"id": 77, "x": 10, "y": 20, "w": 300, "h": 200},
    )

    def capture(path, region):
        assert region == [10, 20, 300, 200]
        _png(path)

    monkeypatch.setattr(visual, "_capture_pyautogui", capture)
    result = await _call_screenshot({"path": "take.png"})
    assert result["ok"] is True
    assert result["target"] == "window"
    assert (result["width"], result["height"]) == (320, 200)
    assert result["region"] == [10, 20, 300, 200]
    duplicate = await _call_screenshot({"path": "take.png"})
    assert "refusing to overwrite" in duplicate["error"]


@pytest.mark.asyncio
async def test_screenshot_tool_no_window_and_capture_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(visual, "_SHOTS_DIR", tmp_path / "shots")
    monkeypatch.setattr(visual.sys, "platform", "win32")
    monkeypatch.setattr(visual, "_find_fl_window", lambda: None)
    missing = await _call_screenshot()
    assert "window was not found" in missing["error"]
    assert missing["hint"]

    def fail_capture(*_args):
        raise OSError("no display")

    monkeypatch.setattr(visual, "_capture_pyautogui", fail_capture)
    failed = await _call_screenshot({"whole_screen": True, "path": "fail.png"})
    assert failed["ok"] is False
    assert "OSError: no display" in failed["error"]
    assert "Windows:" in failed["hint"]
    assert not (tmp_path / "shots" / "fail.png").exists()


@pytest.mark.asyncio
async def test_screenshot_tool_macos_capture_and_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(visual, "_SHOTS_DIR", tmp_path / "shots")
    monkeypatch.setattr(visual.sys, "platform", "darwin")
    monkeypatch.setattr(
        visual, "_find_fl_window",
        lambda: {"id": 13, "x": 2, "y": 3, "w": 40, "h": 50},
    )
    monkeypatch.setattr(visual, "_capture_screencapture", lambda path, *_args: _png(path, 40, 50))
    window = await _call_screenshot({"path": "mac.png"})
    assert window["ok"] and window["target"] == "window"

    calls = []

    def fallback(path, region):
        calls.append(region)
        _png(path, 70, 60)

    monkeypatch.setattr(
        visual, "_capture_screencapture",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("permission denied")),
    )
    monkeypatch.setattr(visual, "_capture_pyautogui", fallback)
    region = await _call_screenshot({"region": [1, 2, 70, 60], "path": "region.png"})
    assert region["ok"] and region["target"] == "region"
    assert calls == [[1, 2, 70, 60]]

    failure = await _call_screenshot({"path": "window-fail.png"})
    assert failure["ok"] is False
    assert "permission denied" in failure["error"]
    assert "Screen Recording" in failure["hint"]
