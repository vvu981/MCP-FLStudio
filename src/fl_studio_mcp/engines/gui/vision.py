"""Screen capture, visual diff verification, and OpenCV template matching."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import GUIConfig
from .exceptions import DependencyMissingError, VisionError
from .models import CaptureResult, DiffResult, TemplateMatch, WindowInfo, WindowRect
from .protocols import CaptureBackend
from .window_manager import WindowManager

logger = logging.getLogger(__name__)


class PyAutoGUICaptureBackend:
    """Default screenshot backend backed by pyautogui + Pillow."""

    @staticmethod
    def _pyautogui():
        try:
            import pyautogui
        except ImportError as exc:
            raise DependencyMissingError(
                "pyautogui and Pillow are required for GUI capture."
            ) from exc
        return pyautogui

    def capture_region(self, rect: WindowRect | None) -> Any:
        pg = self._pyautogui()
        region = (rect.x, rect.y, rect.width, rect.height) if rect is not None else None
        return pg.screenshot(region=region)

    def save_png(self, image: Any, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, format="PNG")


class VisionEngine:
    """Captures FL Studio views, compares frames, and locates visual templates."""

    def __init__(
        self,
        window_manager: WindowManager,
        config: GUIConfig | None = None,
        backend: CaptureBackend | None = None,
    ) -> None:
        self.window_manager = window_manager
        self.config = config or window_manager.config
        self._backend = backend

    @property
    def backend(self) -> CaptureBackend:
        if self._backend is None:
            self._backend = PyAutoGUICaptureBackend()
        return self._backend

    def _cleanup_old_shots(self) -> None:
        directory = self.config.shots_dir
        if not directory.is_dir():
            return
        cutoff = time.time() - self.config.shots_max_age_s
        for shot in directory.glob("*.png"):
            try:
                if shot.stat().st_mtime < cutoff:
                    shot.unlink()
            except OSError:
                pass

    def _resolve_shot_path(self, path: str | None) -> Path:
        shots = self.config.shots_dir.resolve()
        shots.mkdir(parents=True, exist_ok=True)
        self._cleanup_old_shots()
        if path is None:
            return shots / f"gui-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.png"
        if not str(path).lower().endswith(".png"):
            raise VisionError(f"Screenshot path must end in .png (got {path!r}).")
        candidate = Path(path).expanduser()
        out = (candidate if candidate.is_absolute() else shots / candidate).resolve()
        try:
            out.relative_to(shots)
        except ValueError as exc:
            raise VisionError(
                f"Screenshot path must remain inside {shots} (got {path!r})."
            ) from exc
        if out.exists():
            raise VisionError(f"Refusing to overwrite existing screenshot: {out}")
        return out

    def capture(
        self,
        *,
        region: WindowRect | None = None,
        whole_screen: bool = False,
        save: bool = False,
        path: str | None = None,
        window: WindowInfo | None = None,
    ) -> CaptureResult:
        """Capture FL Studio's window, a window-relative ROI, or the whole screen."""
        if whole_screen and region is None:
            image = self.backend.capture_region(None)
            w, h = self._image_size(image)
            capture_rect = WindowRect(0, 0, w, h)
            target = "screen"
            scale = 1.0
        else:
            win = window or self.window_manager.get_main_window()
            if region is not None:
                if region.width <= 0 or region.height <= 0 or region.x < 0 or region.y < 0:
                    raise VisionError(f"Invalid relative region: {region.to_dict()}")
                abs_x, abs_y = win.rect.to_absolute(region.x, region.y)
                capture_rect = WindowRect(
                    x=abs_x,
                    y=abs_y,
                    width=min(region.width, max(1, win.rect.right - abs_x)),
                    height=min(region.height, max(1, win.rect.bottom - abs_y)),
                )
                target = "region"
            else:
                capture_rect = win.rect
                target = "window"
            image = self.backend.capture_region(capture_rect)
            w, h = self._image_size(image)
            scale = (w / capture_rect.width) if capture_rect.width > 0 else 1.0

        saved_path: str | None = None
        if save or path is not None:
            out_path = self._resolve_shot_path(path)
            self.backend.save_png(image, out_path)
            saved_path = str(out_path)

        return CaptureResult(
            image=image,
            width=w,
            height=h,
            rect=capture_rect,
            target=target,
            path=saved_path,
            scale_factor=round(scale, 4),
        )

    @staticmethod
    def _image_size(image: Any) -> tuple[int, int]:
        if hasattr(image, "size") and isinstance(image.size, tuple) and len(image.size) == 2:
            return int(image.size[0]), int(image.size[1])
        if hasattr(image, "shape"):
            return int(image.shape[1]), int(image.shape[0])
        raise VisionError("Captured image has unknown dimensions.")

    @staticmethod
    def to_numpy_rgb(image: Any) -> Any:
        try:
            import numpy as np
        except ImportError as exc:
            raise DependencyMissingError(
                "numpy is required for visual comparison. Install with: pip install -e '.[gui]'"
            ) from exc
        arr = np.asarray(image)
        if arr.ndim == 2:
            return np.stack([arr, arr, arr], axis=-1)
        if arr.ndim == 3 and arr.shape[2] >= 3:
            return arr[:, :, :3]
        raise VisionError(f"Unsupported image array shape: {getattr(arr, 'shape', None)}")

    def compare(
        self,
        before: CaptureResult,
        after: CaptureResult,
        *,
        roi: WindowRect | None = None,
        threshold: float | None = None,
    ) -> DiffResult:
        """Compare two captures and return pixel diff metrics and changed regions."""
        try:
            import numpy as np
        except ImportError as exc:
            raise DependencyMissingError(
                "numpy is required for visual comparison. Install with: pip install -e '.[gui]'"
            ) from exc

        arr_a = self.to_numpy_rgb(before.image)
        arr_b = self.to_numpy_rgb(after.image)

        min_h = min(arr_a.shape[0], arr_b.shape[0])
        min_w = min(arr_a.shape[1], arr_b.shape[1])
        if min_h <= 0 or min_w <= 0:
            raise VisionError("Cannot compare empty images.")

        arr_a = arr_a[:min_h, :min_w]
        arr_b = arr_b[:min_h, :min_w]

        offset_x, offset_y = 0, 0
        if roi is not None:
            x0 = max(0, roi.x)
            y0 = max(0, roi.y)
            x1 = min(min_w, roi.right)
            y1 = min(min_h, roi.bottom)
            if x1 <= x0 or y1 <= y0:
                raise VisionError(f"ROI {roi.to_dict()} does not intersect captured image.")
            arr_a = arr_a[y0:y1, x0:x1]
            arr_b = arr_b[y0:y1, x0:x1]
            offset_x, offset_y = x0, y0

        diff = np.abs(arr_a.astype(np.int16) - arr_b.astype(np.int16))
        max_channel_diff = diff.max(axis=2)
        mask = max_channel_diff > self.config.pixel_diff_tolerance

        total_pixels = int(mask.size)
        changed_pixels = int(np.count_nonzero(mask))
        diff_ratio = (changed_pixels / total_pixels) if total_pixels > 0 else 0.0
        min_ratio = self.config.verify_diff_threshold if threshold is None else float(threshold)
        changed = diff_ratio >= min_ratio

        regions = self._extract_changed_regions(mask, offset_x=offset_x, offset_y=offset_y)
        return DiffResult(
            changed=changed,
            diff_ratio=diff_ratio,
            changed_pixels=changed_pixels,
            total_pixels=total_pixels,
            changed_regions=regions,
        )

    @staticmethod
    def _extract_changed_regions(
        mask: Any,
        *,
        offset_x: int = 0,
        offset_y: int = 0,
        max_regions: int = 10,
    ) -> list[WindowRect]:
        import numpy as np

        if not np.any(mask):
            return []
        try:
            import cv2

            u8 = (mask.astype(np.uint8) * 255)
            kernel = np.ones((5, 5), np.uint8)
            dilated = cv2.dilate(u8, kernel, iterations=2)
            contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            rects: list[WindowRect] = []
            for cnt in contours:
                x, y, w, h = cv2.boundingRect(cnt)
                if w * h >= 16:
                    rects.append(WindowRect(x + offset_x, y + offset_y, w, h))
            rects.sort(key=lambda r: r.width * r.height, reverse=True)
            return rects[:max_regions]
        except ImportError:
            ys, xs = np.nonzero(mask)
            x0, x1 = int(xs.min()), int(xs.max())
            y0, y1 = int(ys.min()), int(ys.max())
            return [WindowRect(x0 + offset_x, y0 + offset_y, x1 - x0 + 1, y1 - y0 + 1)]

    def find_template(
        self,
        template_path: str | Path,
        *,
        capture: CaptureResult | None = None,
        confidence: float | None = None,
        max_results: int = 5,
    ) -> list[TemplateMatch]:
        """Locate occurrences of a PNG template inside the FL Studio capture."""
        try:
            import cv2
        except ImportError as exc:
            raise DependencyMissingError(
                "opencv-python-headless is required for template matching. "
                "Install with: pip install -e '.[gui]'"
            ) from exc

        tpl_file = Path(template_path).expanduser()
        if not tpl_file.is_file():
            raise VisionError(f"Template image not found: {tpl_file}")

        needle = cv2.imread(str(tpl_file), cv2.IMREAD_COLOR)
        if needle is None:
            raise VisionError(f"Failed to decode template image: {tpl_file}")

        cap = capture or self.capture(save=False)
        hay_rgb = self.to_numpy_rgb(cap.image)
        hay_bgr = cv2.cvtColor(hay_rgb, cv2.COLOR_RGB2BGR)

        nh, nw = needle.shape[:2]
        hh, hw = hay_bgr.shape[:2]
        if nh > hh or nw > hw:
            return []

        result = cv2.matchTemplate(hay_bgr, needle, cv2.TM_CCOEFF_NORMED)
        thresh = self.config.template_confidence if confidence is None else float(confidence)
        scale = cap.scale_factor if cap.scale_factor > 0 else 1.0

        matches: list[TemplateMatch] = []
        work = result.copy()
        for _ in range(max(1, max_results)):
            _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(work)
            if float(max_val) < thresh:
                break
            mx, my = int(max_loc[0]), int(max_loc[1])
            wx = int(round(mx / scale))
            wy = int(round(my / scale))
            ww = max(1, int(round(nw / scale)))
            wh = max(1, int(round(nh / scale)))
            rect = WindowRect(wx, wy, ww, wh)
            cx, cy = rect.center
            matches.append(
                TemplateMatch(
                    rect=rect,
                    center_x=cx,
                    center_y=cy,
                    confidence=float(max_val),
                )
            )
            # Suppress neighborhood so overlapping hits do not repeat the same control.
            x_lo = max(0, mx - nw // 2)
            x_hi = min(work.shape[1], mx + nw // 2 + 1)
            y_lo = max(0, my - nh // 2)
            y_hi = min(work.shape[0], my + nh // 2 + 1)
            work[y_lo:y_hi, x_lo:x_hi] = -1.0

        return matches
