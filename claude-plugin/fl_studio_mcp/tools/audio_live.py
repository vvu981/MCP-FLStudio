"""MCP tools for explicit, short-lived live audio analysis."""

from __future__ import annotations

from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from ..engines.audio.live import (
    LiveAudioDependencyMissing,
    LiveAudioError,
    LiveAudioUnsupported,
    capture_and_analyze,
    list_loopback_devices,
)


def register(mcp: FastMCP) -> None:
    read_only = {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }

    @mcp.tool(annotations={"title": "List live audio loopback devices", **read_only})
    def fl_audio_list_loopback_devices() -> dict:
        """List available Windows WASAPI speaker loopback devices.

        This only lists device names and ids; it does not capture audio.
        """
        try:
            return {"ok": True, "devices": list_loopback_devices()}
        except LiveAudioUnsupported as exc:
            return {"ok": False, "status": "UNSUPPORTED_PLATFORM", "error": str(exc)}
        except LiveAudioDependencyMissing as exc:
            return {"ok": False, "status": "DEPENDENCY_MISSING", "error": str(exc)}
        except LiveAudioError as exc:
            return {"ok": False, "status": "DEVICE_ENUMERATION_FAILED", "error": str(exc)}

    @mcp.tool(annotations={"title": "Analyze live audio output", **read_only})
    def fl_audio_analyze_live(
        device_id: Annotated[str, Field(
            min_length=1,
            description="Exact id returned by fl_audio_list_loopback_devices.",
        )],
        duration_sec: Annotated[float, Field(
            ge=1,
            le=30,
            description=(
                "Capture duration in seconds (1–30). Audio stays in memory and "
                "is not saved."
            ),
        )] = 5.0,
    ) -> dict:
        """Capture a short sample of the selected system output and measure it.

        Captures only when explicitly called; audio is held in memory for the
        requested duration and discarded after RMS, peak, crest-factor and
        spectral metrics are calculated. It is not saved or sent elsewhere.
        """
        try:
            return {
                "ok": True,
                **capture_and_analyze(device_id, duration_sec=duration_sec),
            }
        except LiveAudioUnsupported as exc:
            return {"ok": False, "status": "UNSUPPORTED_PLATFORM", "error": str(exc)}
        except LiveAudioDependencyMissing as exc:
            return {"ok": False, "status": "DEPENDENCY_MISSING", "error": str(exc)}
        except ValueError as exc:
            return {"ok": False, "status": "INVALID_ARGUMENT", "error": str(exc)}
        except LiveAudioError as exc:
            return {"ok": False, "status": "CAPTURE_FAILED", "error": str(exc)}
