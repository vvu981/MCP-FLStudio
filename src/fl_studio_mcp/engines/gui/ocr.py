"""OCR engine with dark-UI preprocessing and pluggable backend support."""

from __future__ import annotations

import logging
from typing import Any

from .config import GUIConfig
from .exceptions import DependencyMissingError, OCRError
from .models import CaptureResult, OCRItem, WindowRect
from .protocols import OCRBackend

logger = logging.getLogger(__name__)


class RapidOCRBackend:
    """Self-contained ONNX OCR backend via ``rapidocr-onnxruntime``."""

    name = "rapidocr"

    def __init__(self) -> None:
        self._engine: Any = None

    def _get_engine(self) -> Any:
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:
                raise DependencyMissingError(
                    "rapidocr-onnxruntime is required for OCR. "
                    "Install with: pip install -e '.[gui]'"
                ) from exc
            self._engine = RapidOCR()
        return self._engine

    def recognize(self, image: Any) -> list[tuple[list[tuple[float, float]], str, float]]:
        try:
            import numpy as np
        except ImportError as exc:
            raise DependencyMissingError("numpy is required for OCR.") from exc

        arr = np.asarray(image)
        if arr.ndim == 3 and arr.shape[2] == 4:
            arr = arr[:, :, :3]
        engine = self._get_engine()
        result, _elapsed = engine(arr)
        if not result:
            return []
        detections: list[tuple[list[tuple[float, float]], str, float]] = []
        for entry in result:
            box, text, score = entry[0], str(entry[1]), float(entry[2])
            pts = [(float(p[0]), float(p[1])) for p in box]
            detections.append((pts, text, score))
        return detections


class OCREngine:
    """Extracts and searches UI text with window-relative bounding boxes."""

    def __init__(
        self,
        config: GUIConfig | None = None,
        backend: OCRBackend | None = None,
    ) -> None:
        self.config = config or GUIConfig.from_env()
        self._backend = backend

    @property
    def backend(self) -> OCRBackend:
        if self._backend is None:
            if self.config.ocr_backend == "rapidocr":
                self._backend = RapidOCRBackend()
            else:
                raise OCRError(f"Unsupported OCR backend: {self.config.ocr_backend!r}")
        return self._backend

    def _prepare_image(
        self,
        capture: CaptureResult,
        *,
        region: WindowRect | None = None,
    ) -> tuple[Any, float, int, int]:
        """Crop optional ROI and upscale for small dark-UI fonts."""
        try:
            import numpy as np
        except ImportError as exc:
            raise DependencyMissingError("numpy is required for OCR.") from exc

        arr = np.asarray(capture.image)
        if arr.ndim == 3 and arr.shape[2] > 3:
            arr = arr[:, :, :3]

        scale = capture.scale_factor if capture.scale_factor > 0 else 1.0
        offset_x, offset_y = 0, 0
        if region is not None:
            px0 = max(0, int(round(region.x * scale)))
            py0 = max(0, int(round(region.y * scale)))
            px1 = min(arr.shape[1], int(round(region.right * scale)))
            py1 = min(arr.shape[0], int(round(region.bottom * scale)))
            if px1 <= px0 or py1 <= py0:
                raise OCRError(f"OCR region {region.to_dict()} is outside capture bounds.")
            arr = arr[py0:py1, px0:px1]
            offset_x, offset_y = region.x, region.y

        upscale = max(1.0, float(self.config.ocr_upscale))
        if upscale > 1.0:
            arr = self._upscale(arr, upscale)
        return arr, upscale, offset_x, offset_y

    @staticmethod
    def _upscale(arr: Any, factor: float) -> Any:
        try:
            import cv2

            h, w = arr.shape[:2]
            return cv2.resize(
                arr,
                (max(1, int(round(w * factor))), max(1, int(round(h * factor)))),
                interpolation=cv2.INTER_CUBIC,
            )
        except ImportError:
            from PIL import Image

            img = Image.fromarray(arr)
            w, h = img.size
            resized = img.resize(
                (max(1, int(round(w * factor))), max(1, int(round(h * factor)))),
                Image.Resampling.BICUBIC,
            )
            import numpy as np

            return np.asarray(resized)

    def extract_text(
        self,
        capture: CaptureResult,
        *,
        region: WindowRect | None = None,
        min_confidence: float | None = None,
    ) -> list[OCRItem]:
        """Recognize text items in ``capture`` mapped to window-relative coordinates."""
        prepared, upscale, off_x, off_y = self._prepare_image(capture, region=region)
        raw = self.backend.recognize(prepared)

        thresh = (
            self.config.ocr_min_confidence
            if min_confidence is None
            else float(min_confidence)
        )
        cap_scale = capture.scale_factor if capture.scale_factor > 0 else 1.0
        total_scale = upscale * cap_scale

        items: list[OCRItem] = []
        for pts, text, conf in raw:
            clean = text.strip()
            if not clean or conf < thresh or not pts:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            x0 = int(round(min(xs) / total_scale)) + off_x
            y0 = int(round(min(ys) / total_scale)) + off_y
            x1 = int(round(max(xs) / total_scale)) + off_x
            y1 = int(round(max(ys) / total_scale)) + off_y
            rect = WindowRect(x0, y0, max(1, x1 - x0), max(1, y1 - y0))
            cx, cy = rect.center
            items.append(
                OCRItem(
                    text=clean,
                    rect=rect,
                    center_x=cx,
                    center_y=cy,
                    confidence=float(conf),
                )
            )
        items.sort(key=lambda item: (item.rect.y, item.rect.x))
        return items

    def find_text(
        self,
        capture: CaptureResult,
        query: str,
        *,
        region: WindowRect | None = None,
        exact: bool = False,
        case_sensitive: bool = False,
        min_confidence: float | None = None,
    ) -> list[OCRItem]:
        """Find OCR items matching ``query``, ordered by match quality and confidence."""
        needle = query.strip()
        if not needle:
            raise OCRError("OCR search query must not be empty.")
        items = self.extract_text(
            capture, region=region, min_confidence=min_confidence
        )
        cmp_needle = needle if case_sensitive else needle.lower()

        exact_hits: list[OCRItem] = []
        sub_hits: list[OCRItem] = []
        for item in items:
            hay = item.text if case_sensitive else item.text.lower()
            if hay == cmp_needle:
                exact_hits.append(item)
            elif not exact and cmp_needle in hay:
                sub_hits.append(item)

        exact_hits.sort(key=lambda i: i.confidence, reverse=True)
        sub_hits.sort(key=lambda i: i.confidence, reverse=True)
        return exact_hits + sub_hits
