"""MCP tool integration tests for fl_gui_* (mocked backends, no FL required)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastmcp import Client
from PIL import Image

from fl_studio_mcp import safety
from fl_studio_mcp.engines.gui import GUIConfig, create_gui_engine
from fl_studio_mcp.engines.gui.exceptions import (
    InputGuardError,
    OCRError,
    WindowNotFoundError,
)
from fl_studio_mcp.engines.gui.models import (
    UIAControlState,
    UIElementInfo,
    WindowInfo,
    WindowRect,
)
from fl_studio_mcp.engines.gui.workflows import plugin_controls
from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import gui as gui_tools


class _StubWindowBackend:
    def __init__(self) -> None:
        self.main_hwnd = 100
        self.fg_hwnd = 100
        self.minimized = False
        self.uia_elements: list[UIElementInfo] = []
        self.secondary: list[WindowInfo] = []
        self.uia_states: dict[tuple[str, str], UIAControlState] = {}
        self.uia_set_calls: list[tuple[int, str, str, float]] = []
        self.ignore_uia_set = False

    def find_main_window(self, class_name: str) -> int | None:
        return self.main_hwnd

    def get_window_info(self, hwnd: int, *, is_main: bool = False) -> WindowInfo:
        if hwnd == self.main_hwnd:
            return WindowInfo(
                hwnd=self.main_hwnd,
                pid=4242,
                title="FL Studio 2025",
                class_name="TFruityLoopsMainForm",
                rect=WindowRect(100, 50, 1200, 800),
                is_minimized=self.minimized,
                is_visible=True,
                is_foreground=(self.fg_hwnd == self.main_hwnd),
                is_main_window=True,
            )
        if hwnd == 999:
            return WindowInfo(
                hwnd=999,
                pid=7777,
                title="Other",
                class_name="Other",
                rect=WindowRect(0, 0, 400, 300),
                is_foreground=(self.fg_hwnd == 999),
            )
        for window in self.secondary:
            if hwnd == window.hwnd:
                return window
        raise WindowNotFoundError(f"Unknown hwnd {hwnd}")

    def get_foreground_hwnd(self) -> int:
        return self.fg_hwnd

    def focus_window(self, hwnd: int) -> bool:
        self.minimized = False
        self.fg_hwnd = hwnd
        return True

    def list_process_windows(self, pid: int) -> list[WindowInfo]:
        if self.main_hwnd is None:
            return []
        main = self.get_window_info(self.main_hwnd, is_main=True)
        return [main, *(item for item in self.secondary if item.pid == pid)]

    def find_uia_elements(
        self,
        hwnd: int,
        *,
        title: str | None = None,
        control_type: str | None = None,
        max_elements: int = 60,
    ) -> list[UIElementInfo]:
        items = self.uia_elements if hwnd in {100, *(w.hwnd for w in self.secondary)} else []
        if title is not None:
            items = [e for e in items if title.lower() in e.name.lower()]
        return items[:max_elements]

    def get_uia_control_state(
        self, hwnd: int, *, name: str, automation_id: str
    ) -> UIAControlState:
        assert any(window.hwnd == hwnd for window in self.secondary)
        return self.uia_states[(name, automation_id)]

    def set_uia_range_value(
        self, hwnd: int, *, name: str, automation_id: str, value: float
    ) -> None:
        self.uia_set_calls.append((hwnd, name, automation_id, value))
        if not self.ignore_uia_set:
            current = self.uia_states[(name, automation_id)]
            self.uia_states[(name, automation_id)] = UIAControlState(
                value=str(value),
                range_value=value,
                minimum=current.minimum,
                maximum=current.maximum,
                is_read_only=False,
            )


class _StubInputBackend:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def move_mouse(self, x: int, y: int, *, duration_s: float = 0.0) -> None:
        self.events.append(("move_mouse", x, y))

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        clicks: int = 1,
        interval_s: float = 0.05,
    ) -> None:
        self.events.append(("click", x, y, button, clicks))

    def scroll(self, clicks: int, *, x: int | None = None, y: int | None = None) -> None:
        self.events.append(("scroll", clicks, x, y))

    def press_key(self, key: str) -> None:
        self.events.append(("press_key", key))

    def hotkey(self, keys: tuple[str, ...]) -> None:
        self.events.append(("hotkey", keys))

    def type_text(self, text: str, *, interval_s: float = 0.01) -> None:
        self.events.append(("type_text", text))


class _StubCaptureBackend:
    def __init__(self, frames: list[Image.Image]) -> None:
        self.frames = list(frames)

    def capture_region(self, rect: WindowRect | None) -> Image.Image:
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        if rect is not None and (frame.size[0] != rect.width or frame.size[1] != rect.height):
            return frame.resize((rect.width, rect.height))
        return frame

    def save_png(self, image: Image.Image, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, format="PNG")


class _StubOCRBackend:
    name = "stub_ocr"

    def __init__(self, detections: list[tuple[list[tuple[float, float]], str, float]]) -> None:
        self.detections = detections

    def recognize(self, image):
        return list(self.detections)


@pytest.fixture
def gui_env(tmp_path: Path):
    base_img = Image.new("RGB", (1200, 800), (15, 20, 25))
    changed_arr = np.zeros((800, 1200, 3), dtype=np.uint8)
    changed_arr[40:240, 40:340] = [210, 210, 210]
    changed_img = Image.fromarray(changed_arr)

    wb = _StubWindowBackend()
    wb.uia_elements.append(
        UIElementInfo(
            name="Options",
            control_type="MenuItem",
            automation_id="menu_options",
            class_name="TMenuItem",
            rect=WindowRect(150, 70, 60, 24),
        )
    )
    ib = _StubInputBackend()
    cb = _StubCaptureBackend(frames=[base_img, changed_img, changed_img])
    ob = _StubOCRBackend([
        ([(400.0, 200.0), (520.0, 200.0), (520.0, 240.0), (400.0, 240.0)], "Browser", 0.94),
    ])
    cfg = GUIConfig(
        focus_settle_s=0.0,
        action_delay_s=0.0,
        default_timeout_s=0.1,
        poll_interval_s=0.01,
        shots_dir=tmp_path / "shots",
    )
    engine = create_gui_engine(
        config=cfg,
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
        ocr_backend=ob,
    )
    gui_tools.set_gui_engine(engine)
    safety.set_dry_run(False)
    try:
        yield {"engine": engine, "wb": wb, "ib": ib, "cb": cb, "ob": ob, "tmp": tmp_path}
    finally:
        safety.set_dry_run(False)
        gui_tools.set_gui_engine(None)


async def _call(tool_name: str, args: dict | None = None) -> dict:
    async with Client(build_server()) as client:
        res = await client.call_tool(tool_name, args or {})
    return res.data


@pytest.mark.asyncio
async def test_gui_tools_are_registered() -> None:
    async with Client(build_server()) as client:
        names = {t.name for t in await client.list_tools()}
    expected = {
        "fl_gui_get_window_info",
        "fl_gui_focus_window",
        "fl_gui_screenshot",
        "fl_gui_find_text",
        "fl_gui_find_image",
        "fl_gui_click",
        "fl_gui_double_click",
        "fl_gui_move_mouse",
        "fl_gui_press_key",
        "fl_gui_hotkey",
        "fl_gui_type_text",
        "fl_gui_scroll",
        "fl_gui_verify_workflow",
        "fl_gui_load_plugin",
        "fl_gui_load_preset",
        "fl_gui_inspect_plugin_controls",
        "fl_gui_set_plugin_control",
    }
    assert expected.issubset(names)


def _plugin_window(gui_env, controls: list[UIElementInfo]) -> None:
    wb = gui_env["wb"]
    wb.secondary = [window for window in wb.secondary if window.title != "Vital"]
    wb.secondary.append(
        WindowInfo(
            hwnd=101,
            pid=4242,
            title="Vital",
            class_name="TPluginForm",
            rect=WindowRect(250, 150, 600, 400),
            is_foreground=True,
            owner_hwnd=100,
        )
    )
    wb.fg_hwnd = 101
    wb.uia_elements = controls
    for control in controls:
        wb.uia_states[(control.name, control.automation_id)] = UIAControlState(
            value="0.25",
            range_value=0.25,
            minimum=0.0,
            maximum=1.0,
            is_read_only=False,
        )


def _native_plugin_params(monkeypatch, params: list[dict] | None = None) -> None:
    monkeypatch.setattr(plugin_controls, "get_bridge", lambda: object())
    monkeypatch.setattr(
        plugin_controls,
        "fetch_all_pages",
        lambda *_args, **_kwargs: {"plugin": "Vital", "params": params or []},
    )


@pytest.mark.asyncio
async def test_plugin_control_inspection_is_scoped_to_named_plugin_window(gui_env) -> None:
    _plugin_window(
        gui_env,
        [
            UIElementInfo(
                name="Gain",
                control_type="Slider",
                automation_id="gain",
                class_name="Slider",
                rect=WindowRect(300, 200, 30, 30),
            )
        ],
    )

    res = await _call("fl_gui_inspect_plugin_controls", {"plugin_name": "Vital"})

    assert res["ok"] is True
    assert res["target_window"]["hwnd"] == 101
    assert res["result"]["controls"][0]["name"] == "Gain"
    assert res["result"]["controls"][0]["value_state"]["range_value"] == 0.25


@pytest.mark.asyncio
async def test_plugin_control_set_reads_native_list_and_verifies_uia_value(
    gui_env, monkeypatch
) -> None:
    control = UIElementInfo(
        name="Output",
        control_type="Slider",
        automation_id="output",
        class_name="Slider",
        rect=WindowRect(300, 200, 30, 30),
    )
    _plugin_window(gui_env, [control])
    _native_plugin_params(monkeypatch)

    res = await _call(
        "fl_gui_set_plugin_control",
        {
            "plugin_name": "Vital",
            "control_name": "Output",
            "value": 0.75,
            "track": 0,
            "slot": -1,
            "confirmed": True,
        },
    )

    assert res["ok"] is True
    assert res["verification"]["verified"] is True
    assert res["verification"]["method"] == "uia_range_value_readback"
    assert res["result"]["before"]["range_value"] == 0.25
    assert res["result"]["after"]["range_value"] == 0.75
    assert gui_env["wb"].uia_set_calls == [(101, "Output", "output", 0.75)]
    assert gui_env["ib"].events == []


@pytest.mark.asyncio
async def test_plugin_control_set_rejects_missing_or_ambiguous_controls(
    gui_env, monkeypatch
) -> None:
    _plugin_window(gui_env, [])
    _native_plugin_params(monkeypatch)
    args = {
        "plugin_name": "Vital",
        "control_name": "Gain",
        "value": 0.5,
        "track": 0,
        "slot": -1,
        "confirmed": True,
    }

    missing = await _call("fl_gui_set_plugin_control", args)
    assert missing["status"] == "CONTROL_NOT_FOUND"

    duplicates = [
        UIElementInfo(
            name="Gain",
            control_type="Slider",
            automation_id=automation_id,
            class_name="Slider",
            rect=WindowRect(300 + offset, 200, 30, 30),
        )
        for offset, automation_id in enumerate(("gain-a", "gain-b"))
    ]
    _plugin_window(gui_env, duplicates)
    ambiguous = await _call("fl_gui_set_plugin_control", args)
    assert ambiguous["status"] == "CONTROL_AMBIGUOUS"
    assert gui_env["wb"].uia_set_calls == []


@pytest.mark.asyncio
async def test_plugin_control_set_reports_failed_readback_with_evidence(
    gui_env, monkeypatch
) -> None:
    control = UIElementInfo(
        name="Output",
        control_type="Slider",
        automation_id="output",
        class_name="Slider",
        rect=WindowRect(300, 200, 30, 30),
    )
    _plugin_window(gui_env, [control])
    gui_env["wb"].ignore_uia_set = True
    _native_plugin_params(monkeypatch)

    res = await _call(
        "fl_gui_set_plugin_control",
        {
            "plugin_name": "Vital",
            "control_name": "Output",
            "value": 0.75,
            "track": 0,
            "slot": -1,
            "confirmed": True,
        },
    )

    assert res["ok"] is False
    assert res["status"] == "VERIFICATION_FAILED"
    assert res["verification"]["verified"] is False
    assert res["result"]["before"]["range_value"] == 0.25
    assert res["result"]["after"]["range_value"] == 0.25


@pytest.mark.asyncio
async def test_plugin_control_set_stops_for_dialog_wrong_window_and_native_param(
    gui_env, monkeypatch
) -> None:
    control = UIElementInfo(
        name="Gain",
        control_type="Slider",
        automation_id="gain",
        class_name="Slider",
        rect=WindowRect(300, 200, 30, 30),
    )
    _plugin_window(gui_env, [control])
    args = {
        "plugin_name": "Vital",
        "control_name": "Gain",
        "value": 0.75,
        "track": 0,
        "slot": -1,
        "confirmed": True,
    }

    _native_plugin_params(monkeypatch)
    gui_env["wb"].secondary.append(
        WindowInfo(
            hwnd=102,
            pid=4242,
            title="Unexpected confirmation",
            class_name="TMessageForm",
            rect=WindowRect(300, 200, 200, 100),
            owner_hwnd=100,
        )
    )
    dialog = await _call("fl_gui_set_plugin_control", args)
    assert dialog["status"] == "UNEXPECTED_WINDOW"
    assert gui_env["wb"].uia_set_calls == []
    gui_env["wb"].secondary.pop()

    wrong_window = await _call(
        "fl_gui_set_plugin_control", {**args, "window_hwnd": 999}
    )
    assert wrong_window["status"] == "PLUGIN_WINDOW_NOT_FOUND"

    _native_plugin_params(monkeypatch, [{"i": 0, "name": "Gain"}])
    native = await _call("fl_gui_set_plugin_control", args)
    assert native["status"] == "NATIVE_CONTROL_AVAILABLE"
    assert gui_env["wb"].uia_set_calls == []


@pytest.mark.asyncio
async def test_plugin_control_set_requires_confirmation_and_supports_dry_run(
    gui_env, monkeypatch
) -> None:
    _plugin_window(gui_env, [])
    _native_plugin_params(monkeypatch)
    args = {
        "plugin_name": "Vital",
        "control_name": "Gain",
        "value": 0.75,
        "track": 0,
        "slot": -1,
    }

    blocked = await _call("fl_gui_set_plugin_control", args)
    assert blocked["status"] == "CONFIRMATION_REQUIRED"
    assert blocked["result"]["dry_run_available"] is True
    assert gui_env["wb"].uia_set_calls == []
    assert gui_env["ib"].events == []

    dry = await _call("fl_gui_set_plugin_control", {**args, "dry_run": True})
    assert dry["ok"] is True
    assert dry["status"] == "DRY_RUN"
    assert dry["verification"]["verified"] is False
    assert dry["result"]["planned"]["no_gui_input_sent"] is True
    assert gui_env["wb"].uia_set_calls == []


@pytest.mark.asyncio
async def test_plugin_control_set_respects_focus_and_cancellation_guards(
    gui_env, monkeypatch
) -> None:
    control = UIElementInfo(
        name="Output",
        control_type="Slider",
        automation_id="output",
        class_name="Slider",
        rect=WindowRect(300, 200, 30, 30),
    )
    _plugin_window(gui_env, [control])
    _native_plugin_params(monkeypatch)
    args = {
        "plugin_name": "Vital",
        "control_name": "Output",
        "value": 0.75,
        "track": 0,
        "slot": -1,
        "confirmed": True,
    }

    gui_env["wb"].fg_hwnd = 999
    wrong_focus = await _call("fl_gui_set_plugin_control", args)
    assert wrong_focus["status"] == "FOCUS_FAILED"
    assert gui_env["wb"].uia_set_calls == []

    gui_env["wb"].fg_hwnd = 101
    gui_env["engine"].input.cancel()
    cancelled = await _call("fl_gui_set_plugin_control", args)
    assert cancelled["status"] == "OPERATION_CANCELLED"
    assert gui_env["wb"].uia_set_calls == []


@pytest.mark.asyncio
async def test_plugin_control_set_requires_reported_range_and_allows_native_fallback(
    gui_env, monkeypatch
) -> None:
    control = UIElementInfo(
        name="Gain",
        control_type="Slider",
        automation_id="gain",
        class_name="Slider",
        rect=WindowRect(300, 200, 30, 30),
    )
    _plugin_window(gui_env, [control])
    _native_plugin_params(monkeypatch, [{"i": 0, "name": "Gain"}])

    failed_native = await _call(
        "fl_gui_set_plugin_control",
        {
            "plugin_name": "Vital",
            "control_name": "Gain",
            "value": 0.75,
            "track": 0,
            "slot": -1,
            "confirmed": True,
            "native_attempt_failed": True,
        },
    )
    assert failed_native["ok"] is True
    assert failed_native["result"]["native_fallback"] is True

    gui_env["wb"].uia_states[("Gain", "gain")] = UIAControlState(
        value="unknown",
        is_read_only=False,
    )
    _native_plugin_params(monkeypatch)
    unverifiable = await _call(
        "fl_gui_set_plugin_control",
        {
            "plugin_name": "Vital",
            "control_name": "Gain",
            "value": 0.75,
            "track": 0,
            "slot": -1,
            "confirmed": True,
        },
    )
    assert unverifiable["status"] == "CONTROL_VALUE_UNVERIFIABLE"

    gui_env["wb"].uia_states[("Gain", "gain")] = UIAControlState(
        value="0.75",
        range_value=0.75,
        minimum=0.0,
        maximum=1.0,
        is_read_only=False,
    )
    _native_plugin_params(monkeypatch)
    out_of_range = await _call(
        "fl_gui_set_plugin_control",
        {
            "plugin_name": "Vital",
            "control_name": "Gain",
            "value": 1.5,
            "track": 0,
            "slot": -1,
            "confirmed": True,
        },
    )
    assert out_of_range["status"] == "CONTROL_VALUE_OUT_OF_RANGE"

@pytest.mark.asyncio
async def test_window_info_focus_and_screenshot(gui_env) -> None:
    info = await _call("fl_gui_get_window_info", {"include_uia": True})
    assert info["ok"] is True
    assert info["target_window"]["title"] == "FL Studio 2025"
    assert info["result"]["uia_elements"][0]["name"] == "Options"

    gui_env["wb"].minimized = True
    gui_env["wb"].fg_hwnd = 999
    focused = await _call("fl_gui_focus_window")
    assert focused["ok"] is True
    assert focused["result"]["focused"] is True

    shot = await _call("fl_gui_screenshot", {"path": "snap.png"})
    assert shot["ok"] is True
    assert Path(shot["result"]["path"]).is_file()


@pytest.mark.asyncio
async def test_click_prioritizes_uia_then_ocr_then_coords(gui_env) -> None:
    # 1. UIA target: Options rect=(150,70,60,24) -> center=(180,82)
    r1 = await _call("fl_gui_click", {"uia_title": "Options"})
    assert r1["ok"] is True
    assert r1["result"]["matched_by"] == "uia"
    assert gui_env["ib"].events[-1] == ("click", 180, 82, "left", 1)

    # 2. OCR target: Browser at upscale=2.0 -> window-rel center (230,110) -> abs (330,160)
    r2 = await _call("fl_gui_double_click", {"text": "Browser"})
    assert r2["ok"] is True
    assert r2["result"]["matched_by"] == "ocr"
    assert gui_env["ib"].events[-1] == ("click", 330, 160, "left", 2)

    # 3. Window-relative coordinates (10, 20) -> abs (110, 70)
    r3 = await _call("fl_gui_click", {"x": 10, "y": 20})
    assert r3["ok"] is True
    assert r3["result"]["matched_by"] == "coordinates"
    assert gui_env["ib"].events[-1] == ("click", 110, 70, "left", 1)


@pytest.mark.asyncio
async def test_find_text_and_find_image_tools(gui_env) -> None:
    text_res = await _call("fl_gui_find_text", {"query": "Browser"})
    assert text_res["ok"] is True
    assert text_res["result"]["count"] == 1

    tpl = np.full((20, 20, 3), 210, dtype=np.uint8)
    tpl_path = gui_env["tmp"] / "patch.png"
    Image.fromarray(tpl).save(tpl_path)
    # Force capture frame to changed_img which contains the [210,210,210] patch
    gui_env["cb"].frames = [gui_env["cb"].frames[-1]]
    img_res = await _call("fl_gui_find_image", {"template_path": str(tpl_path), "confidence": 0.9})
    assert img_res["ok"] is True
    assert img_res["result"]["count"] >= 1


@pytest.mark.asyncio
async def test_keyboard_scroll_dry_run_and_destructive_guard(gui_env) -> None:
    safety.set_dry_run(True)
    dry = await _call("fl_gui_press_key", {"key": "f6"})
    assert dry["ok"] is True
    assert dry["status"] == "DRY_RUN"
    assert gui_env["ib"].events == []
    safety.set_dry_run(False)

    blocked = await _call("fl_gui_hotkey", {"keys": ["alt", "f4"]})
    assert blocked["ok"] is False
    assert blocked["status"] == "CONFIRMATION_REQUIRED"

    ok_key = await _call("fl_gui_type_text", {"text": "Serum", "verify_visual": False})
    assert ok_key["ok"] is True
    assert gui_env["ib"].events[-1] == ("type_text", "Serum")

    ok_scroll = await _call(
        "fl_gui_scroll", {"clicks": -3, "x": 100, "y": 100, "verify_visual": False}
    )
    assert ok_scroll["ok"] is True
    assert gui_env["ib"].events[-1] == ("scroll", -3, 200, 150)


@pytest.mark.asyncio
async def test_load_plugin_catalog_confirmation_and_dry_run(
    gui_env, monkeypatch, tmp_path: Path
) -> None:
    catalog = tmp_path / "installed"
    generators = catalog / "Generators" / "VST"
    generators.mkdir(parents=True)
    (generators / "Vital.fst").write_text("", encoding="utf-8")
    monkeypatch.setenv("FLSTUDIO_MCP_PLUGIN_DB", str(catalog))

    blocked = await _call(
        "fl_gui_load_plugin",
        {"name": "Vital", "as_generator": True, "confirmed": False},
    )
    assert blocked["ok"] is False
    assert blocked["status"] == "CONFIRMATION_REQUIRED"

    safety.set_dry_run(True)
    dry = await _call(
        "fl_gui_load_plugin",
        {"name": "Vital", "as_generator": True, "confirmed": True, "timeout_s": 2.0},
    )
    assert dry["ok"] is True
    assert dry["status"] == "DRY_RUN"
    assert gui_env["ib"].events == []
    safety.set_dry_run(False)


@pytest.mark.asyncio
async def test_load_plugin_rejects_plugin_not_in_catalog(
    gui_env, monkeypatch, tmp_path: Path
) -> None:
    catalog = tmp_path / "installed"
    effects = catalog / "Effects" / "VST"
    effects.mkdir(parents=True)
    (effects / "FabFilter.fst").write_text("", encoding="utf-8")
    monkeypatch.setenv("FLSTUDIO_MCP_PLUGIN_DB", str(catalog))

    res = await _call(
        "fl_gui_load_plugin",
        {"name": "Unknown Synth", "as_generator": True, "confirmed": True},
    )
    assert res["ok"] is False
    assert res["status"] == "PLUGIN_NOT_INSTALLED"


@pytest.mark.asyncio
async def test_load_preset_catalog_confirmation_and_dry_run(
    gui_env, monkeypatch, tmp_path: Path
) -> None:
    serum = tmp_path / "Serum 2 Presets"
    serum.mkdir()
    (serum / "Bright Pluck.serumpreset").write_text("", encoding="utf-8")
    monkeypatch.setenv("FLSTUDIO_MCP_SERUM_PRESETS", str(serum))

    blocked = await _call(
        "fl_gui_load_preset",
        {"plugin_name": "Serum", "preset_name": "Bright Pluck", "confirmed": False},
    )
    assert blocked["ok"] is False
    assert blocked["status"] == "CONFIRMATION_REQUIRED"

    safety.set_dry_run(True)
    dry = await _call(
        "fl_gui_load_preset",
        {"plugin_name": "Serum", "preset_name": "bright pluck", "confirmed": True},
    )
    assert dry["ok"] is True
    assert dry["status"] == "DRY_RUN"
    assert dry["result"]["preset"] == "Bright Pluck"
    safety.set_dry_run(False)


@pytest.mark.asyncio
async def test_load_preset_rejects_preset_not_in_catalog(
    gui_env, monkeypatch, tmp_path: Path
) -> None:
    serum = tmp_path / "Serum 2 Presets"
    serum.mkdir()
    (serum / "Warm Pad.serumpreset").write_text("", encoding="utf-8")
    monkeypatch.setenv("FLSTUDIO_MCP_SERUM_PRESETS", str(serum))

    res = await _call(
        "fl_gui_load_preset",
        {"plugin_name": "Serum", "preset_name": "Unknown Preset", "confirmed": True},
    )
    assert res["ok"] is False
    assert res["status"] == "PRESET_NOT_IN_CATALOG"


@pytest.mark.asyncio
async def test_verify_workflow_tool(gui_env) -> None:
    res = await _call("fl_gui_verify_workflow", {"toggle_key": "f6", "restore": True})
    assert res["ok"] is True
    assert res["verification"]["verified"] is True


def test_gui_helpers_validate_regions_errors_and_lazy_engine(monkeypatch, gui_env) -> None:
    assert gui_tools._parse_region(None) is None
    assert gui_tools._parse_region([1, 2, 30, 40]) == WindowRect(1, 2, 30, 40)
    with pytest.raises(InputGuardError, match="4 integers"):
        gui_tools._parse_region([1, 2, 3])
    with pytest.raises(InputGuardError, match="width,height > 0"):
        gui_tools._parse_region([1, 2, 0, 4])
    assert gui_tools._safe_window_dict(gui_env["engine"])["hwnd"] == 100
    gui_env["wb"].main_hwnd = None
    assert gui_tools._safe_window_dict(gui_env["engine"]) is None

    custom = object()
    gui_tools.set_gui_engine(None)
    monkeypatch.setattr(gui_tools, "create_gui_engine", lambda: custom)
    assert gui_tools.get_gui_engine() is custom
    assert gui_tools.get_gui_engine() is custom


def test_gui_error_results_and_click_target_guards(gui_env) -> None:
    gui_env["wb"].uia_elements.clear()
    with pytest.raises(InputGuardError, match="not found"):
        gui_tools._resolve_click_target(
            gui_env["engine"], x=None, y=None, text=None,
            uia_title="Missing", relative=True,
        )
    gui_env["ob"].detections = []
    with pytest.raises(OCRError, match="No visible text"):
        gui_tools._resolve_click_target(
            gui_env["engine"], x=None, y=None, text="Missing",
            uia_title=None, relative=True,
        )
    with pytest.raises(InputGuardError, match="Provide either"):
        gui_tools._resolve_click_target(
            gui_env["engine"], x=None, y=None, text=None,
            uia_title=None, relative=True,
        )

    result = gui_tools._error_result(
        gui_env["engine"], "click", InputGuardError("blocked", code="BLOCKED"), 0.0
    )
    assert result["status"] == "BLOCKED"
    unexpected = gui_tools._error_result(gui_env["engine"], "click", ValueError("bad"), 0.0)
    assert unexpected["status"] == "UNEXPECTED_ERROR"


@pytest.mark.asyncio
async def test_gui_window_missing_and_text_extract_paths(gui_env) -> None:
    gui_env["wb"].main_hwnd = None
    missing = await _call("fl_gui_get_window_info")
    assert missing["ok"] is False and missing["result"]["running"] is False

    gui_env["wb"].main_hwnd = 100
    gui_env["ob"].detections = [
        ([(1.0, 1.0), (11.0, 1.0), (11.0, 11.0), (1.0, 11.0)], "FL", 0.8),
        ([(20.0, 1.0), (30.0, 1.0), (30.0, 11.0), (20.0, 11.0)], "Studio", 0.7),
    ]
    result = await _call("fl_gui_find_text", {"limit": 1})
    assert result["ok"] is True
    assert result["result"]["count"] == 2
    assert len(result["result"]["matches"]) == 1


@pytest.mark.asyncio
async def test_gui_input_guard_and_failure_paths(gui_env, monkeypatch) -> None:
    blocked_click = await _call(
        "fl_gui_click", {"x": 5, "y": 5, "destructive": True}
    )
    assert blocked_click["status"] == "CONFIRMATION_REQUIRED"
    blocked_key = await _call(
        "fl_gui_press_key", {"key": "delete", "destructive": True}
    )
    assert blocked_key["status"] == "CONFIRMATION_REQUIRED"
    blocked_text = await _call(
        "fl_gui_type_text", {"text": "remove", "destructive": True}
    )
    assert blocked_text["status"] == "CONFIRMATION_REQUIRED"

    monkeypatch.setattr(
        gui_env["engine"].workflows, "run_verified_action",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("workflow failed")),
    )
    failed = await _call("fl_gui_move_mouse", {"x": 1, "y": 2})
    assert failed["status"] == "UNEXPECTED_ERROR"
    assert "workflow failed" in failed["errors"][0]


@pytest.mark.asyncio
async def test_plugin_tool_native_verification_for_generator_and_effect(
    gui_env, monkeypatch
) -> None:
    monkeypatch.setattr(
        gui_tools, "list_installed",
        lambda: {"found": True, "generators": ["Vital"], "effects": ["Fruity Reverb"]},
    )
    monkeypatch.setattr(
        gui_tools, "load_plugin_from_picker",
        lambda *_a, **_kw: {"ok": True, "status": "OK", "result": {}},
    )
    monkeypatch.setattr(gui_tools, "get_bridge", lambda: object())
    channel_responses = iter([
        {"channels": [{"name": "Piano"}]},
        {"channels": [{"name": "Piano"}, {"name": "Vital"}]},
    ])
    monkeypatch.setattr(
        gui_tools, "fetch_all_pages", lambda *_a: next(channel_responses)
    )
    generator = await _call(
        "fl_gui_load_plugin", {"name": "vital", "confirmed": True}
    )
    assert generator["ok"] is True
    assert generator["result"]["native_verification"]["verified"] is True
    assert generator["result"]["native_verification"]["details"]["added_names"] == ["vital"]

    class Bridge:
        def call(self, *_args):
            return {"slots": [{"slot": 2, "name": "Fruity Reverb"}]}

    monkeypatch.setattr(gui_tools, "get_bridge", lambda: Bridge())
    effect = await _call(
        "fl_gui_load_plugin",
        {"name": "Fruity Reverb", "as_generator": False, "track": 1, "slot": 2, "confirmed": True},
    )
    assert effect["ok"] is True
    assert effect["result"]["native_verification"]["verified"] is True


@pytest.mark.asyncio
async def test_plugin_and_preset_catalog_errors_and_pending_verification(
    gui_env, monkeypatch
) -> None:
    monkeypatch.setattr(
        gui_tools, "list_installed", lambda: {"found": False, "error": "db missing"}
    )
    missing_plugin_db = await _call("fl_gui_load_plugin", {"name": "Vital"})
    assert missing_plugin_db["status"] == "PLUGIN_CATALOG_NOT_FOUND"

    monkeypatch.setattr(
        gui_tools, "list_installed",
        lambda: {"found": True, "generators": ["Vital"], "effects": []},
    )
    monkeypatch.setattr(
        gui_tools, "load_plugin_from_picker",
        lambda *_a, **_kw: {"ok": True, "status": "OK", "result": {}},
    )
    monkeypatch.setattr(gui_tools, "get_bridge", lambda: object())
    monkeypatch.setattr(gui_tools, "fetch_all_pages", lambda *_a: {"channels": []})
    pending = await _call("fl_gui_load_plugin", {"name": "Vital", "confirmed": True})
    assert pending["status"] == "GUI_ACTION_VERIFIED_NATIVE_PENDING"
    assert pending["ok"] is False

    monkeypatch.setattr(gui_tools, "list_presets", lambda **_kw: {"found": False})
    missing_preset_db = await _call(
        "fl_gui_load_preset",
        {"plugin_name": "Serum", "preset_name": "Init"},
    )
    assert missing_preset_db["status"] == "PRESET_CATALOG_NOT_FOUND"

    monkeypatch.setattr(
        gui_tools, "list_presets",
        lambda **_kw: {"found": True, "presets": {"Factory": ["Init"]}},
    )
    monkeypatch.setattr(
        gui_tools, "load_preset_from_plugin",
        lambda *_a, **_kw: {"ok": True, "status": "OK", "result": {}},
    )

    class NoPresetBridge:
        def call(self, *_args):
            return {"name_f6": "Other"}

    monkeypatch.setattr(gui_tools, "get_bridge", lambda: NoPresetBridge())
    preset_pending = await _call(
        "fl_gui_load_preset",
        {"plugin_name": "Serum", "preset_name": "Init", "confirmed": True},
    )
    assert preset_pending["status"] == "GUI_ACTION_VERIFIED_NATIVE_PENDING"
