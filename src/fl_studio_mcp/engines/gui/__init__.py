"""GUI Automation Engine public facade and factory."""

from __future__ import annotations

from dataclasses import dataclass

from .config import GUIConfig
from .input_controller import InputController
from .ocr import OCREngine
from .protocols import CaptureBackend, InputBackend, OCRBackend, WindowBackend
from .vision import VisionEngine
from .window_manager import WindowManager
from .workflows.runner import WorkflowEngine


@dataclass
class GUIEngine:
    """Cohesive container uniting WindowManager, Input, Vision, OCR, and Workflows."""

    config: GUIConfig
    window_manager: WindowManager
    input: InputController
    vision: VisionEngine
    ocr: OCREngine
    workflows: WorkflowEngine


def create_gui_engine(
    *,
    config: GUIConfig | None = None,
    window_backend: WindowBackend | None = None,
    input_backend: InputBackend | None = None,
    capture_backend: CaptureBackend | None = None,
    ocr_backend: OCRBackend | None = None,
) -> GUIEngine:
    """Construct a :class:`GUIEngine` with default or injected backends."""
    cfg = config or GUIConfig.from_env()
    wm = WindowManager(config=cfg, backend=window_backend)
    ic = InputController(window_manager=wm, config=cfg, backend=input_backend)
    vis = VisionEngine(window_manager=wm, config=cfg, backend=capture_backend)
    ocr = OCREngine(config=cfg, backend=ocr_backend)
    wf = WorkflowEngine(
        window_manager=wm,
        input_controller=ic,
        vision=vis,
        ocr=ocr,
        config=cfg,
    )
    return GUIEngine(
        config=cfg,
        window_manager=wm,
        input=ic,
        vision=vis,
        ocr=ocr,
        workflows=wf,
    )


__all__ = [
    "GUIConfig",
    "GUIEngine",
    "InputController",
    "OCREngine",
    "VisionEngine",
    "WindowManager",
    "WorkflowEngine",
    "create_gui_engine",
]
