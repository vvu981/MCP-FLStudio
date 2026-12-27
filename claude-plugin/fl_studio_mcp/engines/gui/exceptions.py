"""Typed exception hierarchy for the GUI Automation Engine."""

from __future__ import annotations


class GUIError(RuntimeError):
    """Base error for all GUI automation operations."""

    code: str = "GUI_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class UnsupportedPlatformError(GUIError):
    """Raised when a Windows-only GUI capability runs on another OS."""

    code = "UNSUPPORTED_PLATFORM"


class DependencyMissingError(GUIError):
    """Raised when an optional GUI dependency (e.g., OpenCV, OCR, pywinauto) is absent."""

    code = "DEPENDENCY_MISSING"


class WindowNotFoundError(GUIError):
    """Raised when FL Studio or a target window cannot be located."""

    code = "WINDOW_NOT_FOUND"


class WindowMinimizedError(GUIError):
    """Raised when an operation requires a visible window but FL Studio is minimized."""

    code = "WINDOW_MINIMIZED"


class FocusError(GUIError):
    """Raised when FL Studio could not be brought to or kept in the foreground."""

    code = "FOCUS_FAILED"


class UnexpectedWindowError(GUIError):
    """Raised when an unexpected modal dialog or foreign window blocks interaction."""

    code = "UNEXPECTED_WINDOW"


class InputGuardError(GUIError):
    """Raised when a safety precondition blocks keyboard or mouse input."""

    code = "INPUT_GUARD_BLOCKED"


class DestructiveActionBlockedError(InputGuardError):
    """Raised when a destructive GUI action lacks explicit confirmation."""

    code = "CONFIRMATION_REQUIRED"


class OperationCancelledError(GUIError):
    """Raised when a running GUI operation or workflow is cancelled."""

    code = "OPERATION_CANCELLED"


class OperationTimeoutError(GUIError):
    """Raised when a wait condition or workflow exceeds its timeout."""

    code = "OPERATION_TIMEOUT"


class VisionError(GUIError):
    """Raised on screenshot capture, image processing, or template matching failures."""

    code = "VISION_ERROR"


class OCRError(GUIError):
    """Raised when text extraction fails or cannot initialize an OCR backend."""

    code = "OCR_ERROR"


class VerificationError(GUIError):
    """Raised when post-action verification confirms no expected state/visual change."""

    code = "VERIFICATION_FAILED"
