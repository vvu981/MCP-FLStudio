import builtins
import sys
import types

import numpy as np
import pytest

from fl_studio_mcp.engines.gui.config import GUIConfig
from fl_studio_mcp.engines.gui.exceptions import DependencyMissingError, OCRError
from fl_studio_mcp.engines.gui.models import CaptureResult, WindowRect
from fl_studio_mcp.engines.gui.ocr import OCREngine, RapidOCRBackend


class _Backend:
    name = "test"

    def __init__(self, detections):
        self.detections = detections
        self.images = []

    def recognize(self, image):
        self.images.append(image)
        return self.detections


def _capture(image=None, scale=1.0):
    image = image if image is not None else np.zeros((80, 100, 4), dtype=np.uint8)
    return CaptureResult(
        image=image, width=image.shape[1], height=image.shape[0],
        rect=WindowRect(0, 0, image.shape[1], image.shape[0]),
        target="window", scale_factor=scale,
    )


def test_rapidocr_engine_import_cache_empty_and_detection_paths(monkeypatch):
    module = types.ModuleType("rapidocr_onnxruntime")

    class Engine:
        def __call__(self, image):
            assert image.shape[2] == 3
            return [[[(1, 2), (5, 2), (5, 8), (1, 8)], " FL ", 0.9]], 0.1

    module.RapidOCR = Engine
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", module)
    backend = RapidOCRBackend()
    assert backend._get_engine() is backend._get_engine()
    assert backend.recognize(np.zeros((10, 20, 4), dtype=np.uint8)) == [
        ([(1.0, 2.0), (5.0, 2.0), (5.0, 8.0), (1.0, 8.0)], " FL ", 0.9),
    ]

    module.RapidOCR = lambda: lambda _image: (None, 0.1)
    empty_backend = RapidOCRBackend()
    assert empty_backend.recognize(np.zeros((2, 2, 3), dtype=np.uint8)) == []


def test_rapidocr_dependency_and_backend_configuration_errors(monkeypatch):
    original_import = builtins.__import__

    def missing_rapid(name, *args, **kwargs):
        if name == "rapidocr_onnxruntime":
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_rapid)
    with pytest.raises(DependencyMissingError, match="rapidocr-onnxruntime"):
        RapidOCRBackend()._get_engine()

    def missing_numpy(name, *args, **kwargs):
        if name == "numpy":
            raise ImportError("numpy missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_numpy)
    with pytest.raises(DependencyMissingError, match="numpy is required for OCR"):
        RapidOCRBackend().recognize(np.zeros((2, 2, 3), dtype=np.uint8))
    with pytest.raises(OCRError, match="Unsupported OCR backend"):
        _ = OCREngine(GUIConfig(ocr_backend="unknown")).backend
    assert isinstance(OCREngine(GUIConfig(ocr_backend="rapidocr")).backend, RapidOCRBackend)


def test_ocr_preparation_crop_upscale_and_out_of_bounds(monkeypatch):
    backend = _Backend([])
    engine = OCREngine(GUIConfig(ocr_upscale=1.0), backend=backend)
    prepared, upscale, offset_x, offset_y = engine._prepare_image(
        _capture(scale=2.0), region=WindowRect(5, 10, 15, 20)
    )
    assert prepared.shape == (40, 30, 3)
    assert (upscale, offset_x, offset_y) == (1.0, 5, 10)
    with pytest.raises(OCRError, match="outside capture bounds"):
        engine._prepare_image(_capture(), region=WindowRect(500, 500, 2, 2))
    enlarged = OCREngine._upscale(np.zeros((4, 5, 3), dtype=np.uint8), 2)
    assert enlarged.shape == (8, 10, 3)
    scaled, factor, _, _ = OCREngine(
        GUIConfig(ocr_upscale=2.0), backend
    )._prepare_image(_capture())
    assert scaled.shape == (160, 200, 3) and factor == 2.0

    original_import = builtins.__import__

    def missing_numpy(name, *args, **kwargs):
        if name == "numpy":
            raise ImportError("numpy missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_numpy)
    with pytest.raises(DependencyMissingError, match="numpy is required for OCR"):
        engine._prepare_image(_capture())

    def missing_cv2(name, *args, **kwargs):
        if name == "cv2":
            raise ImportError("cv2 missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_cv2)
    fallback = OCREngine._upscale(np.zeros((2, 3, 3), dtype=np.uint8), 2)
    assert fallback.shape == (4, 6, 3)


def test_extract_text_filters_maps_sorts_and_finds_text():
    backend = _Backend([
        ([(20, 20), (40, 30)], " lower ", 0.8),
        ([(2, 2), (10, 8)], "FL", 0.95),
        ([(0, 0), (1, 1)], "low", 0.2),
        ([(0, 0), (1, 1)], "  ", 0.99),
        ([], "missing box", 0.99),
    ])
    engine = OCREngine(GUIConfig(ocr_upscale=1.0), backend=backend)
    items = engine.extract_text(_capture(scale=2.0), region=WindowRect(5, 10, 20, 20))
    assert [item.text for item in items] == ["FL", "lower"]
    assert items[0].rect == WindowRect(6, 11, 4, 3)
    assert items[1].rect.x == 15 and items[1].rect.y == 20
    assert [item.text for item in engine.find_text(_capture(), "fl", exact=True)] == ["FL"]
    assert [item.text for item in engine.find_text(
        _capture(), "FL", case_sensitive=True, exact=True
    )] == ["FL"]
    assert [item.text for item in engine.find_text(_capture(), "l")] == ["FL", "lower"]
    with pytest.raises(OCRError, match="must not be empty"):
        engine.find_text(_capture(), "  ")
