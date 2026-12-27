"""Workflow runner combining window checks, input, capture, and verification."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..config import GUIConfig
from ..exceptions import GUIError, OperationTimeoutError, VerificationError
from ..input_controller import InputController
from ..models import GUIActionResult, VerificationResult, WindowRect
from ..ocr import OCREngine
from ..vision import VisionEngine
from ..window_manager import WindowManager


class WorkflowEngine:
    """Executes GUI actions with pre-checks, waiting, and post-action verification."""

    def __init__(
        self,
        window_manager: WindowManager,
        input_controller: InputController,
        vision: VisionEngine,
        ocr: OCREngine,
        config: GUIConfig | None = None,
    ) -> None:
        self.window_manager = window_manager
        self.input = input_controller
        self.vision = vision
        self.ocr = ocr
        self.config = config or window_manager.config

    def run_verified_action(
        self,
        action_name: str,
        act_fn: Callable[[], dict[str, Any]],
        *,
        auto_focus: bool = True,
        verify_visual: bool = True,
        verify_fn: Callable[[], VerificationResult] | None = None,
        roi: WindowRect | None = None,
        timeout_s: float | None = None,
        settle_s: float = 0.15,
        save_evidence: bool = False,
        require_change: bool = False,
        dry_run: bool = False,
    ) -> GUIActionResult:
        """Run one GUI interaction wrapped in before/after state & visual checks."""
        started = time.monotonic()
        try:
            win = self.input.ensure_safe_target(auto_focus=auto_focus)
            if dry_run:
                plan = act_fn()
                return GUIActionResult(
                    ok=True,
                    status="DRY_RUN",
                    action=action_name,
                    target_window=win.to_dict(),
                    result=plan,
                    verification=VerificationResult(
                        verified=False,
                        method="dry_run",
                        details={"planned": True},
                    ),
                    duration_ms=int((time.monotonic() - started) * 1000),
                )

            before = self.vision.capture(region=roi, save=save_evidence, window=win)
            action_result = act_fn()
            if settle_s > 0:
                time.sleep(settle_s)

            verification = self._verify(
                before=before,
                win_hwnd=win.hwnd,
                roi=roi,
                verify_visual=verify_visual,
                verify_fn=verify_fn,
                timeout_s=timeout_s,
                save_evidence=save_evidence,
            )
            if require_change and not verification.verified:
                raise VerificationError(
                    f"Action {action_name!r} completed but verification failed "
                    f"({verification.method}: {verification.details})."
                )

            after_win = self.window_manager.get_window_by_hwnd(win.hwnd)
            return GUIActionResult(
                ok=True,
                status="OK",
                action=action_name,
                target_window=after_win.to_dict(),
                result=action_result,
                verification=verification,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except GUIError as exc:
            return GUIActionResult(
                ok=False,
                status=exc.code,
                action=action_name,
                target_window=self._safe_window_dict(),
                errors=[str(exc)],
                duration_ms=int((time.monotonic() - started) * 1000),
            )

    def _verify(
        self,
        *,
        before: Any,
        win_hwnd: int,
        roi: WindowRect | None,
        verify_visual: bool,
        verify_fn: Callable[[], VerificationResult] | None,
        timeout_s: float | None,
        save_evidence: bool,
    ) -> VerificationResult:
        if verify_fn is not None:
            return verify_fn()
        if not verify_visual:
            return VerificationResult(
                verified=True,
                method="none",
                details={"note": "visual verification disabled by caller"},
            )

        limit = self.config.default_timeout_s if timeout_s is None else float(timeout_s)
        deadline = time.monotonic() + max(0.0, limit)
        last_diff = None

        while True:
            self.input._check_cancelled()
            win = self.window_manager.get_window_by_hwnd(win_hwnd)
            after = self.vision.capture(region=roi, save=False, window=win)
            diff = self.vision.compare(before, after, roi=roi)
            last_diff = diff
            if diff.changed:
                saved_after = None
                if save_evidence:
                    saved_after = self.vision.capture(
                        region=roi, save=True, window=win
                    ).path
                return VerificationResult(
                    verified=True,
                    method="visual_diff",
                    details={
                        **diff.to_dict(),
                        "before_path": before.path,
                        "after_path": saved_after,
                    },
                )
            if time.monotonic() >= deadline:
                break
            time.sleep(min(self.config.poll_interval_s, max(0.02, deadline - time.monotonic())))

        saved_after = (
            self.vision.capture(
                region=roi,
                save=True,
                window=self.window_manager.get_window_by_hwnd(win_hwnd),
            ).path
            if save_evidence
            else None
        )
        return VerificationResult(
            verified=False,
            method="visual_diff",
            details={
                **(last_diff.to_dict() if last_diff else {}),
                "before_path": before.path,
                "after_path": saved_after,
            },
        )

    def wait_for_text(
        self,
        query: str,
        *,
        timeout_s: float | None = None,
        region: WindowRect | None = None,
    ) -> dict[str, Any]:
        """Poll OCR until ``query`` becomes visible inside FL Studio."""
        matches_box: list[Any] = []

        def _found() -> bool:
            cap = self.vision.capture(region=region, save=False)
            hits = self.ocr.find_text(cap, query, region=region)
            if hits:
                matches_box.clear()
                matches_box.extend(hits)
                return True
            return False

        try:
            self.input.wait_until(
                _found,
                timeout_s=timeout_s,
                description=f"text {query!r}",
            )
            return {
                "found": True,
                "matches": [m.to_dict() for m in matches_box],
            }
        except OperationTimeoutError:
            return {"found": False, "matches": []}

    def _safe_window_dict(self) -> dict[str, Any] | None:
        try:
            return self.window_manager.get_main_window().to_dict()
        except GUIError:
            return None
