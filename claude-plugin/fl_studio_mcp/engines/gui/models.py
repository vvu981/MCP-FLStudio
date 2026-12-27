"""Structured data models for the GUI Automation Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class WindowRect:
    """Axis-aligned screen rectangle in physical or logical pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def to_relative(self, abs_x: int, abs_y: int) -> tuple[int, int]:
        return (abs_x - self.x, abs_y - self.y)

    def to_absolute(self, rel_x: int, rel_y: int) -> tuple[int, int]:
        return (self.x + rel_x, self.y + rel_y)

    def to_list(self) -> list[int]:
        return [self.x, self.y, self.width, self.height]

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class WindowInfo:
    """Snapshot of a Win32 window belonging to FL Studio."""

    hwnd: int
    pid: int
    title: str
    class_name: str
    rect: WindowRect
    client_rect: WindowRect | None = None
    dpi: int = 96
    scale_factor: float = 1.0
    is_minimized: bool = False
    is_visible: bool = True
    is_foreground: bool = False
    is_main_window: bool = False
    owner_hwnd: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "pid": self.pid,
            "title": self.title,
            "class_name": self.class_name,
            "rect": self.rect.to_dict(),
            "client_rect": self.client_rect.to_dict() if self.client_rect else None,
            "dpi": self.dpi,
            "scale_factor": self.scale_factor,
            "is_minimized": self.is_minimized,
            "is_visible": self.is_visible,
            "is_foreground": self.is_foreground,
            "is_main_window": self.is_main_window,
            "owner_hwnd": self.owner_hwnd,
        }


@dataclass(frozen=True)
class UIElementInfo:
    """Accessible control metadata discovered through Windows UI Automation."""

    name: str
    control_type: str
    automation_id: str
    class_name: str
    rect: WindowRect
    is_enabled: bool = True
    is_visible: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "control_type": self.control_type,
            "automation_id": self.automation_id,
            "class_name": self.class_name,
            "rect": self.rect.to_dict(),
            "center": list(self.rect.center),
            "is_enabled": self.is_enabled,
            "is_visible": self.is_visible,
        }


@dataclass(frozen=True)
class UIAControlState:
    """Value-pattern state exposed by an accessible UI Automation control."""

    value: str | None = None
    range_value: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    is_read_only: bool | None = None

    @property
    def supports_range_value(self) -> bool:
        return (
            self.range_value is not None
            and self.minimum is not None
            and self.maximum is not None
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "range_value": self.range_value,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "is_read_only": self.is_read_only,
            "supports_range_value": self.supports_range_value,
        }


@dataclass
class CaptureResult:
    """Captured screenshot image paired with geometry and optional file path."""

    image: Any
    width: int
    height: int
    rect: WindowRect
    target: str
    path: str | None = None
    scale_factor: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "rect": self.rect.to_dict(),
            "target": self.target,
            "path": self.path,
            "scale_factor": self.scale_factor,
        }


@dataclass(frozen=True)
class DiffResult:
    """Comparison summary between two screenshots."""

    changed: bool
    diff_ratio: float
    changed_pixels: int
    total_pixels: int
    changed_regions: list[WindowRect] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "diff_ratio": round(self.diff_ratio, 6),
            "changed_pixels": self.changed_pixels,
            "total_pixels": self.total_pixels,
            "changed_regions": [r.to_dict() for r in self.changed_regions],
        }


@dataclass(frozen=True)
class TemplateMatch:
    """Visual template match located within a captured window or ROI."""

    rect: WindowRect
    center_x: int
    center_y: int
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "rect": self.rect.to_dict(),
            "center": {"x": self.center_x, "y": self.center_y},
            "confidence": round(self.confidence, 4),
        }


@dataclass(frozen=True)
class OCRItem:
    """Recognized text snippet with window-relative coordinates and confidence."""

    text: str
    rect: WindowRect
    center_x: int
    center_y: int
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "rect": self.rect.to_dict(),
            "center": {"x": self.center_x, "y": self.center_y},
            "confidence": round(self.confidence, 4),
        }


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of checking whether an action produced the expected UI change."""

    verified: bool
    method: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "method": self.method,
            "details": self.details,
        }


@dataclass(frozen=True)
class GUIActionResult:
    """Uniform structured result returned by GUI engine workflows and MCP tools."""

    ok: bool
    status: str
    action: str
    target_window: dict[str, Any] | None = None
    result: dict[str, Any] = field(default_factory=dict)
    verification: VerificationResult | None = None
    errors: list[str] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "action": self.action,
            "target_window": self.target_window,
            "result": self.result,
            "verification": self.verification.to_dict() if self.verification else None,
            "errors": self.errors,
            "duration_ms": self.duration_ms,
        }
