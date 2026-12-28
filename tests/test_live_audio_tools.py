import pytest
from fastmcp import Client

from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import audio_live


@pytest.mark.asyncio
async def test_live_audio_tools_list_and_analyze(monkeypatch):
    monkeypatch.setattr(
        audio_live,
        "list_loopback_devices",
        lambda: [{"id": "speaker-1", "name": "Speakers", "channels": 2}],
    )
    monkeypatch.setattr(
        audio_live,
        "capture_and_analyze",
        lambda device_id, duration_sec: {
            "device": {"id": device_id, "name": "Speakers"},
            "duration_sec": duration_sec,
            "assessment": "signal_present",
        },
    )

    async with Client(build_server()) as client:
        devices = (await client.call_tool("fl_audio_list_loopback_devices")).data
        result = (await client.call_tool(
            "fl_audio_analyze_live",
            {"device_id": "speaker-1", "duration_sec": 3},
        )).data

    assert devices["devices"][0]["id"] == "speaker-1"
    assert result["ok"] is True
    assert result["duration_sec"] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exception", "status"),
    [
        (audio_live.LiveAudioUnsupported("Windows only"), "UNSUPPORTED_PLATFORM"),
        (audio_live.LiveAudioDependencyMissing("install extra"), "DEPENDENCY_MISSING"),
        (audio_live.LiveAudioError("WASAPI error"), "DEVICE_ENUMERATION_FAILED"),
    ],
)
async def test_loopback_device_tool_reports_failures(monkeypatch, exception, status):
    def fail():
        raise exception

    monkeypatch.setattr(audio_live, "list_loopback_devices", fail)
    async with Client(build_server()) as client:
        result = (await client.call_tool("fl_audio_list_loopback_devices")).data
    assert result["ok"] is False
    assert result["status"] == status


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exception", "status"),
    [
        (audio_live.LiveAudioUnsupported("Windows only"), "UNSUPPORTED_PLATFORM"),
        (audio_live.LiveAudioDependencyMissing("install extra"), "DEPENDENCY_MISSING"),
        (ValueError("invalid duration"), "INVALID_ARGUMENT"),
        (audio_live.LiveAudioError("capture failed"), "CAPTURE_FAILED"),
    ],
)
async def test_live_audio_analysis_tool_reports_failures(monkeypatch, exception, status):
    def fail(*_args, **_kwargs):
        raise exception

    monkeypatch.setattr(audio_live, "capture_and_analyze", fail)
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_audio_analyze_live",
            {"device_id": "speaker-1"},
        )).data
    assert result["ok"] is False
    assert result["status"] == status
