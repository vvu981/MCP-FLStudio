"""Abstract backend protocols enabling dependency injection and mock testing."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .models import UIAControlState, UIElementInfo, WindowInfo, WindowRect


@runtime_checkable
class WindowBackend(Protocol):
    """Low-level OS window inspection and focus control contract."""

    def find_main_window(self, class_name: str) -> int | None: ...

    def get_window_info(self, hwnd: int, *, is_main: bool = False) -> WindowInfo: ...

    def get_foreground_hwnd(self) -> int: ...

    def focus_window(self, hwnd: int) -> bool: ...

    def list_process_windows(self, pid: int) -> list[WindowInfo]: ...

    def find_uia_elements(
        self,
        hwnd: int,
        *,
        title: str | None = None,
        control_type: str | None = None,
        max_elements: int = 60,
    ) -> list[UIElementInfo]: ...

    def get_uia_control_state(
        self, hwnd: int, *, name: str, automation_id: str
    ) -> UIAControlState: ...

    def set_uia_range_value(
        self, hwnd: int, *, name: str, automation_id: str, value: float
    ) -> None: ...


@runtime_checkable
class InputBackend(Protocol):
    """Low-level keyboard and pointer actuation contract."""

    def move_mouse(self, x: int, y: int, *, duration_s: float = 0.0) -> None: ...

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        clicks: int = 1,
        interval_s: float = 0.05,
    ) -> None: ...

    def scroll(self, clicks: int, *, x: int | None = None, y: int | None = None) -> None: ...

    def press_key(self, key: str) -> None: ...

    def hotkey(self, keys: tuple[str, ...]) -> None: ...

    def type_text(self, text: str, *, interval_s: float = 0.01) -> None: ...


@runtime_checkable
class CaptureBackend(Protocol):
    """Low-level screen/region image capture contract."""

    def capture_region(self, rect: WindowRect | None) -> Any: ...

    def save_png(self, image: Any, path: Path) -> None: ...


@runtime_checkable
class OCRBackend(Protocol):
    """Pluggable OCR recognition engine contract."""

    name: str

    def recognize(self, image: Any) -> list[tuple[list[tuple[float, float]], str, float]]:
        """Return ``(polygon_4pts, text, confidence)`` detections in image pixel space."""
        ...
