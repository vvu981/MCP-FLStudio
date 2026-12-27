"""Offline unit tests for the GUI Automation Engine (no FL Studio required)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from fl_studio_mcp.engines.gui import (
    GUIConfig,
    create_gui_engine,
)
from fl_studio_mcp.engines.gui.exceptions import (
    DestructiveActionBlockedError,
    FocusError,
    InputGuardError,
    OperationCancelledError,
    OperationTimeoutError,
    UnexpectedWindowError,
    WindowMinimizedError,
    WindowNotFoundError,
)
from fl_studio_mcp.engines.gui.models import UIElementInfo, WindowInfo, WindowRect
from fl_studio_mcp.engines.gui.workflows.health_check import run_basic_fl_verification
from fl_studio_mcp.engines.gui.workflows.plugin_loader import load_plugin_from_picker
from fl_studio_mcp.engines.gui.workflows.preset_loader import load_preset_from_plugin


class FakeWindowBackend:
    def __init__(
        self, *, fl_present: bool = True, minimized: bool = False, fg_hwnd: int = 100
    ) -> None:
        self.fl_present = fl_present
        self.main_hwnd = 100
        self.fg_hwnd = fg_hwnd
        self.minimized = minimized
        self.focus_should_succeed = True
        self.secondary: list[WindowInfo] = []
        self.uia_elements: list[UIElementInfo] = []
        self.focus_calls = 0

    def find_main_window(self, class_name: str) -> int | None:
        return self.main_hwnd if self.fl_present else None

    def get_window_info(self, hwnd: int, *, is_main: bool = False) -> WindowInfo:
        if not self.fl_present and hwnd == self.main_hwnd:
            raise WindowNotFoundError("FL closed")
        if hwnd == self.main_hwnd:
            return WindowInfo(
                hwnd=self.main_hwnd,
                pid=4242,
                title="FL Studio 2025",
                class_name="TFruityLoopsMainForm",
                rect=WindowRect(100, 50, 1200, 800),
                client_rect=WindowRect(108, 80, 1184, 762),
                dpi=96,
                scale_factor=1.0,
                is_minimized=self.minimized,
                is_visible=True,
                is_foreground=(self.fg_hwnd == self.main_hwnd),
                is_main_window=True,
                owner_hwnd=0,
            )
        if hwnd == 999:
            return WindowInfo(
                hwnd=999,
                pid=7777,
                title="Notepad",
                class_name="Notepad",
                rect=WindowRect(0, 0, 600, 400),
                is_foreground=(self.fg_hwnd == 999),
            )
        for win in self.secondary:
            if win.hwnd == hwnd:
                return win
        raise WindowNotFoundError(f"Unknown hwnd {hwnd}")

    def get_foreground_hwnd(self) -> int:
        return self.fg_hwnd

    def focus_window(self, hwnd: int) -> bool:
        self.focus_calls += 1
        if self.focus_should_succeed:
            self.minimized = False
            self.fg_hwnd = hwnd
            return True
        return False

    def list_process_windows(self, pid: int) -> list[WindowInfo]:
        out = [self.get_window_info(self.main_hwnd, is_main=True)] if self.fl_present else []
        out.extend(w for w in self.secondary if w.pid == pid)
        return out

    def find_uia_elements(
        self,
        hwnd: int,
        *,
        title: str | None = None,
        control_type: str | None = None,
        max_elements: int = 60,
    ) -> list[UIElementInfo]:
        items = self.uia_elements
        if title is not None:
            items = [e for e in items if title.lower() in e.name.lower()]
        if control_type is not None:
            items = [e for e in items if e.control_type == control_type]
        return items[:max_elements]


class FakeInputBackend:
    def __init__(self, on_action=None) -> None:
        self.events: list[tuple] = []
        self.on_action = on_action

    def move_mouse(self, x: int, y: int, *, duration_s: float = 0.0) -> None:
        self.events.append(("move_mouse", x, y, duration_s))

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
        if self.on_action:
            self.on_action("click", x, y)

    def scroll(self, clicks: int, *, x: int | None = None, y: int | None = None) -> None:
        self.events.append(("scroll", clicks, x, y))
        if self.on_action:
            self.on_action("scroll", clicks)

    def press_key(self, key: str) -> None:
        self.events.append(("press_key", key))
        if self.on_action:
            self.on_action("press_key", key)

    def hotkey(self, keys: tuple[str, ...]) -> None:
        self.events.append(("hotkey", keys))
        if self.on_action:
            self.on_action("hotkey", keys)

    def type_text(self, text: str, *, interval_s: float = 0.01) -> None:
        self.events.append(("type_text", text))
        if self.on_action:
            self.on_action("type_text", text)


class FakeCaptureBackend:
    def __init__(self, frames: list[Image.Image] | None = None) -> None:
        self.frames = list(frames or [Image.new("RGB", (1200, 800), (20, 24, 30))])
        self.saved: list[Path] = []
        self.calls: list[WindowRect | None] = []

    def capture_region(self, rect: WindowRect | None) -> Image.Image:
        self.calls.append(rect)
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        if rect is not None and (frame.size[0] != rect.width or frame.size[1] != rect.height):
            return frame.resize((rect.width, rect.height))
        return frame

    def save_png(self, image: Image.Image, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, format="PNG")
        self.saved.append(path)


class FakeOCRBackend:
    name = "fake_ocr"

    def __init__(
        self,
        detections: list[tuple[list[tuple[float, float]], str, float]] | None = None,
    ) -> None:
        self.detections = list(detections or [])

    def recognize(self, image):
        return list(self.detections)


def _make_config(tmp_path: Path) -> GUIConfig:
    return GUIConfig(
        focus_settle_s=0.0,
        action_delay_s=0.0,
        default_timeout_s=0.25,
        poll_interval_s=0.01,
        shots_dir=tmp_path / "shots",
    )


def test_window_manager_detects_and_focuses_fl(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, minimized=True, fg_hwnd=999)
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb)

    assert engine.window_manager.is_running() is True
    focused = engine.window_manager.focus_main_window()
    assert focused.is_minimized is False
    assert focused.is_foreground is True
    assert wb.focus_calls == 1


def test_window_manager_raises_when_missing_or_focus_fails(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=False)
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb)
    assert engine.window_manager.is_running() is False
    with pytest.raises(WindowNotFoundError):
        engine.window_manager.get_main_window()

    wb2 = FakeWindowBackend(fl_present=True, minimized=False, fg_hwnd=999)
    wb2.focus_should_succeed = False
    engine2 = create_gui_engine(config=_make_config(tmp_path), window_backend=wb2)
    with pytest.raises(FocusError):
        engine2.window_manager.focus_main_window()


def test_window_manager_detects_unexpected_modal_dialog(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    wb.secondary.append(
        WindowInfo(
            hwnd=202,
            pid=4242,
            title="Confirm Overwrite",
            class_name="#32770",
            rect=WindowRect(300, 200, 320, 140),
            is_foreground=True,
            owner_hwnd=100,
        )
    )
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb)
    dialogs = engine.window_manager.detect_unexpected_dialogs()
    assert len(dialogs) == 1
    assert dialogs[0].title == "Confirm Overwrite"
    assert engine.window_manager.detect_unexpected_dialogs(allowed_hwnds={202}) == []


def test_input_controller_guards_focus_dialogs_bounds_and_destructive(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=999)
    ib = FakeInputBackend()
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb, input_backend=ib)

    # Focus lost to Notepad -> blocks when auto_focus=False
    with pytest.raises(FocusError):
        engine.input.click(50, 50, auto_focus=False)

    # Minimized -> blocks when auto_focus=False
    wb.minimized = True
    with pytest.raises(WindowMinimizedError):
        engine.input.press_key("f6", auto_focus=False)
    wb.minimized = False
    wb.fg_hwnd = 100

    # Modal dialog blocks input
    wb.secondary.append(
        WindowInfo(
            hwnd=303,
            pid=4242,
            title="Save changes?",
            class_name="TMessageForm",
            rect=WindowRect(200, 200, 300, 150),
            owner_hwnd=100,
        )
    )
    with pytest.raises(UnexpectedWindowError):
        engine.input.press_key("f6")
    wb.secondary.clear()

    # Out of window bounds rejected
    with pytest.raises(InputGuardError):
        engine.input.click(5000, 5000, relative=True)

    # Destructive hotkey blocked without confirmation
    with pytest.raises(DestructiveActionBlockedError):
        engine.input.hotkey("alt", "f4")

    # Confirmed destructive hotkey passes
    res = engine.input.hotkey("alt", "f4", confirmed=True)
    assert res["keys"] == ["alt", "f4"]
    assert ib.events[-1] == ("hotkey", ("alt", "f4"))


def test_input_controller_cancel_and_wait_until(tmp_path: Path) -> None:
    wb = FakeWindowBackend()
    ib = FakeInputBackend()
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb, input_backend=ib)

    engine.input.cancel()
    with pytest.raises(OperationCancelledError):
        engine.input.press_key("f6")
    engine.input.reset_cancel()

    counter = {"n": 0}

    def ready() -> bool:
        counter["n"] += 1
        return counter["n"] >= 3

    assert engine.input.wait_until(ready, timeout_s=0.5, poll_interval_s=0.005) is True

    with pytest.raises(OperationTimeoutError):
        engine.input.wait_until(lambda: False, timeout_s=0.03, poll_interval_s=0.01)


def test_input_controller_allows_only_explicit_dialog_handles(tmp_path: Path) -> None:
    wb = FakeWindowBackend()
    wb.secondary.extend([
        WindowInfo(
            hwnd=401,
            pid=4242,
            title="PlugList",
            class_name="TPlugListForm",
            rect=WindowRect(200, 150, 500, 300),
            is_foreground=True,
            owner_hwnd=100,
        ),
        WindowInfo(
            hwnd=402,
            pid=4242,
            title="Confirm overwrite",
            class_name="TMessageForm",
            rect=WindowRect(300, 200, 400, 200),
            is_foreground=False,
            owner_hwnd=100,
        ),
    ])
    ib = FakeInputBackend()
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
    )

    with pytest.raises(UnexpectedWindowError):
        engine.input.press_key("enter", allowed_dialog_hwnds={401})
    assert ib.events == []

    wb.secondary.pop()
    engine.input.press_key("enter", allowed_dialog_hwnds={401})
    assert ib.events == [("press_key", "enter")]


def test_vision_compare_and_template_matching(tmp_path: Path) -> None:
    img_a = np.zeros((800, 1200, 3), dtype=np.uint8)
    img_b = img_a.copy()
    img_b[20:100, 40:180] = [200, 220, 240]

    # Create a distinct textured template inside img_b (matching 1:1 window pixels)
    tpl_arr = np.zeros((24, 30, 3), dtype=np.uint8)
    for y in range(24):
        for x in range(30):
            tpl_arr[y, x] = [(x * 9) % 255, (y * 11) % 255, ((x + y) * 7) % 255]
    img_b[50:74, 100:130] = tpl_arr

    pil_a = Image.fromarray(img_a)
    pil_b = Image.fromarray(img_b)

    tpl_path = tmp_path / "tpl.png"
    Image.fromarray(tpl_arr).save(tpl_path)

    wb = FakeWindowBackend()
    cb = FakeCaptureBackend(frames=[pil_a, pil_b])
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb, capture_backend=cb)

    cap_a = engine.vision.capture(save=True, path="a.png")
    cap_b = engine.vision.capture(save=True, path="b.png")
    assert Path(cap_a.path).is_file()

    same = engine.vision.compare(cap_a, cap_a)
    assert same.changed is False
    assert same.diff_ratio == 0.0

    diff = engine.vision.compare(cap_a, cap_b)
    assert diff.changed is True
    assert diff.diff_ratio > 0.01
    assert len(diff.changed_regions) >= 1

    matches = engine.vision.find_template(tpl_path, capture=cap_b, confidence=0.9)
    assert len(matches) == 1
    assert abs(matches[0].rect.x - 100) <= 2
    assert abs(matches[0].rect.y - 50) <= 2


def test_vision_shot_path_guards(tmp_path: Path) -> None:
    wb = FakeWindowBackend()
    cb = FakeCaptureBackend()
    engine = create_gui_engine(config=_make_config(tmp_path), window_backend=wb, capture_backend=cb)

    with pytest.raises(Exception, match="inside"):
        engine.vision.capture(save=True, path="../escape.png")
    with pytest.raises(Exception, match=".png"):
        engine.vision.capture(save=True, path="bad.jpg")
    first = engine.vision.capture(save=True, path="once.png")
    assert Path(first.path).is_file()
    with pytest.raises(Exception, match="overwrite"):
        engine.vision.capture(save=True, path="once.png")


def test_ocr_engine_scales_coordinates_and_filters_confidence(tmp_path: Path) -> None:
    # Default upscale is 2.0, so box at (200, 100)..(300, 140) maps to (100, 50)..(150, 70)
    detections = [
        ([(200.0, 100.0), (300.0, 100.0), (300.0, 140.0), (200.0, 140.0)], "Channel Rack", 0.92),
        ([(10.0, 10.0), (40.0, 10.0), (40.0, 20.0), (10.0, 20.0)], "Noise", 0.15),
        ([(400.0, 200.0), (500.0, 200.0), (500.0, 240.0), (400.0, 240.0)], "Channel", 0.85),
    ]
    wb = FakeWindowBackend()
    cb = FakeCaptureBackend()
    ob = FakeOCRBackend(detections)
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        capture_backend=cb,
        ocr_backend=ob,
    )
    cap = engine.vision.capture(save=False)
    items = engine.ocr.extract_text(cap)
    assert [i.text for i in items] == ["Channel Rack", "Channel"]
    assert items[0].rect == WindowRect(100, 50, 50, 20)
    assert (items[0].center_x, items[0].center_y) == (125, 60)

    # Exact match ranked before substring
    hits = engine.ocr.find_text(cap, "Channel")
    assert hits[0].text == "Channel"
    assert len(hits) == 2


def test_workflow_basic_fl_verification_e2e_mocked(tmp_path: Path) -> None:
    base_img = Image.new("RGB", (1200, 800), (20, 24, 30))
    changed_arr = np.zeros((800, 1200, 3), dtype=np.uint8)
    changed_arr[100:400, 100:500] = [180, 180, 180]
    changed_img = Image.fromarray(changed_arr)

    wb = FakeWindowBackend(fl_present=True, minimized=True, fg_hwnd=999)
    cb = FakeCaptureBackend(frames=[base_img, changed_img, changed_img])
    ib = FakeInputBackend()
    ob = FakeOCRBackend([
        ([(20.0, 20.0), (140.0, 20.0), (140.0, 50.0), (20.0, 50.0)], "FL Studio", 0.95)
    ])
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
        ocr_backend=ob,
    )

    res = run_basic_fl_verification(engine, toggle_key="f6", restore=True, save_evidence=True)
    assert res.ok is True
    assert res.status == "OK"
    assert res.verification is not None and res.verification.verified is True
    assert res.result["ocr_count"] == 1
    assert res.result["interaction"] == {"type": "press_key", "key": "f6", "restored": True}
    assert ib.events == [("press_key", "f6"), ("press_key", "f6")]


def test_workflow_fails_cleanly_if_screen_unchanged(tmp_path: Path) -> None:
    static_img = Image.new("RGB", (1200, 800), (20, 24, 30))
    wb = FakeWindowBackend(fl_present=True, minimized=False, fg_hwnd=100)
    cb = FakeCaptureBackend(frames=[static_img, static_img, static_img])
    ib = FakeInputBackend()
    ob = FakeOCRBackend()
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
        ocr_backend=ob,
    )

    res = run_basic_fl_verification(engine, timeout_s=0.05, save_evidence=False)
    assert res.ok is False
    assert res.status == "VERIFICATION_FAILED"


def test_plugin_picker_workflow_requires_confirmation(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    ib = FakeInputBackend()
    cb = FakeCaptureBackend()
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
    )

    res = load_plugin_from_picker(engine, name="Vital", confirmed=False)
    assert res["ok"] is False
    assert res["status"] == "CONFIRMATION_REQUIRED"
    assert ib.events == []


def test_plugin_picker_workflow_dry_run(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    ib = FakeInputBackend()
    cb = FakeCaptureBackend()
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
    )

    res = load_plugin_from_picker(
        engine,
        name="Vital",
        confirmed=True,
        dry_run=True,
        timeout_s=0.5,
    )
    assert res["ok"] is True
    assert res["status"] == "DRY_RUN"
    assert res["verification"]["verified"] is False
    assert ib.events == []


def test_preset_workflow_requires_confirmation(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    ib = FakeInputBackend()
    cb = FakeCaptureBackend()
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
    )

    res = load_preset_from_plugin(
        engine,
        plugin_name="Vital",
        preset_name="Bright Pluck",
        confirmed=False,
    )
    assert res["ok"] is False
    assert res["status"] == "CONFIRMATION_REQUIRED"
    assert ib.events == []


def test_preset_workflow_dry_run(tmp_path: Path) -> None:
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    ib = FakeInputBackend()
    cb = FakeCaptureBackend()
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
    )

    res = load_preset_from_plugin(
        engine,
        plugin_name="Vital",
        preset_name="Bright Pluck",
        confirmed=True,
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["status"] == "DRY_RUN"
    assert ib.events == []


def test_preset_workflow_uses_partial_ocr_match_and_selects_it(tmp_path: Path) -> None:
    base = Image.new("RGB", (1200, 800), (20, 24, 30))
    changed = Image.fromarray(
        np.ascontiguousarray(
            np.vstack([
                np.full((400, 1200, 3), 35, dtype=np.uint8),
                np.full((400, 1200, 3), 190, dtype=np.uint8),
            ])
        )
    )
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    wb.secondary.append(
        WindowInfo(
            hwnd=202,
            pid=4242,
            title="Vital",
            class_name="TPluginForm",
            rect=WindowRect(800, 200, 400, 500),
            is_foreground=False,
            owner_hwnd=100,
        )
    )
    ib = FakeInputBackend()
    cb = FakeCaptureBackend(frames=[base, changed, changed])
    ob = FakeOCRBackend([
        ([(800.0, 400.0), (900.0, 400.0), (900.0, 440.0), (800.0, 440.0)], "Preset", 0.96),
        (
            [(400.0, 200.0), (600.0, 200.0), (600.0, 240.0), (400.0, 240.0)],
            "Bright Pluck Factory",
            0.95,
        ),
    ])
    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
        ocr_backend=ob,
    )

    res = load_preset_from_plugin(
        engine,
        plugin_name="Vital",
        preset_name="Bright Pluck",
        confirmed=True,
        timeout_s=0.5,
    )
    assert res["ok"] is True
    assert res["status"] == "OK"
    assert res["result"]["matched_text"] == "Bright Pluck Factory"
    assert ("type_text", "Bright Pluck") in ib.events
    assert ("press_key", "enter") in ib.events


@pytest.mark.parametrize(
    ("picker_text", "expected_status"),
    [
        ("Fruity Reeverb 2", "OK"),
        ("Fruity Reeverb2", "OK"),
        ("Effects", "PLUGIN_RESULT_NOT_FOUND"),
    ],
)
def test_plugin_picker_searches_its_window_and_reports_misses(
    tmp_path: Path, picker_text: str, expected_status: str
) -> None:
    base = Image.new("RGB", (1200, 800), (20, 24, 30))
    picker = Image.new("RGB", (1200, 800), (35, 39, 45))
    selected = Image.fromarray(
        np.ascontiguousarray(
            np.vstack(
                [
                    np.full((400, 1200, 3), 35, dtype=np.uint8),
                    np.full((400, 1200, 3), 190, dtype=np.uint8),
                ]
            )
        )
    )
    wb = FakeWindowBackend(fl_present=True, fg_hwnd=100)
    def open_plugin_picker(action: str, *args) -> None:
        if action == "press_key" and args == ("f8",):
            wb.secondary.append(
                WindowInfo(
                    hwnd=303,
                    pid=4242,
                    title="PlugList",
                    class_name="TPlugListForm",
                    rect=WindowRect(300, 180, 600, 500),
                    is_foreground=True,
                    owner_hwnd=100,
                )
            )

    ib = FakeInputBackend(on_action=open_plugin_picker)
    cb = FakeCaptureBackend(frames=[base, picker, selected, selected])

    class WindowAwareOCRBackend:
        name = "window_aware_fake"

        def recognize(self, image):
            if image.shape[:2] == (1600, 2400):
                return [
                    (
                        [(20.0, 20.0), (180.0, 20.0), (180.0, 60.0), (20.0, 60.0)],
                        "FL Studio",
                        0.96,
                    )
                ]
            return [
                (
                    [(400.0, 200.0), (520.0, 200.0), (520.0, 240.0), (400.0, 240.0)],
                    picker_text,
                    0.96,
                )
            ]

    engine = create_gui_engine(
        config=_make_config(tmp_path),
        window_backend=wb,
        input_backend=ib,
        capture_backend=cb,
        ocr_backend=WindowAwareOCRBackend(),
    )
    dialog_scopes: list[set[int]] = []
    for method_name in ("click", "press_key", "type_text"):
        original = getattr(engine.input, method_name)

        def record_dialog_scope(*args, _original=original, **kwargs):
            scope = kwargs.get("allowed_dialog_hwnds")
            if scope is not None:
                dialog_scopes.append(scope)
            return _original(*args, **kwargs)

        setattr(engine.input, method_name, record_dialog_scope)

    res = load_plugin_from_picker(
        engine,
        name="Fruity Reeverb 2",
        confirmed=True,
        timeout_s=0.5,
    )
    assert res["status"] == expected_status
    assert ("press_key", "f8") in ib.events
    assert ("type_text", "Fruity Reeverb 2") in ib.events
    assert cb.calls[1:3] == [
        WindowRect(300, 180, 600, 500),
        WindowRect(300, 180, 600, 500),
    ]
    if expected_status == "OK":
        assert res["ok"] is True
        assert res["result"]["matched_text"] == picker_text
        assert ("click", 530, 290, "left", 1) in ib.events
        assert dialog_scopes == [{303}, {303}, {303}]
    else:
        assert res["ok"] is False
        assert res["result"]["visible_ocr_text"] == ["Effects"]
        assert res["result"]["picker_window"]["hwnd"] == 303
