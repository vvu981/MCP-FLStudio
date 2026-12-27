import json
import runpy
import sys

import pytest

from fl_studio_mcp import diagnostics


def test_diagnose_reports_installed_files_and_missing_ports(tmp_path, monkeypatch):
    settings = tmp_path / "FL Studio" / "Settings"
    hardware = settings / "Hardware" / "FLStudioMCP"
    scripts = settings / "Piano roll scripts"
    hardware.mkdir(parents=True)
    scripts.mkdir(parents=True)
    (hardware / "device_FLStudioMCP.py").write_text("controller", encoding="utf-8")
    (scripts / "MCP_Apply.pyscript").write_text("notes", encoding="utf-8")
    monkeypatch.setattr(diagnostics, "fl_settings_dir", lambda: settings)
    monkeypatch.setattr(
        diagnostics,
        "list_ports",
        lambda: {"outputs": ["FLStudioMCP RX"], "inputs": []},
    )

    report = diagnostics.diagnose()

    assert report["files"] == {"controller": True, "note_script": True}
    assert report["missing_ports"] == ["FLStudioMCP TX"]
    assert report["live_tested"] is False
    assert report["manual_checks"]


def test_diagnose_reports_midi_errors_and_live_connection(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, "fl_settings_dir", lambda: tmp_path)
    monkeypatch.setattr(diagnostics, "list_ports", lambda: (_ for _ in ()).throw(OSError("MIDI")))

    class Bridge:
        def call(self, operation, params):
            assert operation == "get_project_state"
            assert params == {}
            return {"project_token": "project-1", "project_loading": False}

    monkeypatch.setattr(diagnostics, "TCPBridge", Bridge)

    report = diagnostics.diagnose(live=True)

    assert report["midi_error"] == "MIDI"
    assert report["project_guard_ready"] is True
    assert report["live_tested"] is True


def test_diagnose_live_failure_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, "fl_settings_dir", lambda: tmp_path)
    monkeypatch.setattr(
        diagnostics,
        "list_ports",
        lambda: {"outputs": ["other"], "inputs": ["other"]},
    )

    class Bridge:
        def call(self, *_args):
            raise ConnectionError("daemon unavailable")

    monkeypatch.setattr(diagnostics, "TCPBridge", Bridge)

    report = diagnostics.diagnose(live=True)

    assert report["missing_ports"] == ["FLStudioMCP RX", "FLStudioMCP TX"]
    assert report["connection_error"] == "daemon unavailable"
    assert report["live_tested"] is False


@pytest.mark.parametrize("args", [[], ["--live"]])
def test_diagnostics_cli_prints_json_and_forwards_live_flag(monkeypatch, capsys, args):
    calls = []

    def fake_diagnose(*, live=False):
        calls.append(live)
        return {"live": live}

    monkeypatch.setattr(diagnostics, "diagnose", fake_diagnose)
    monkeypatch.setattr(sys, "argv", ["diagnostics.py", *args])

    diagnostics.main()

    live = bool(args)
    assert calls == [live]
    assert json.loads(capsys.readouterr().out) == {"live": live}


def test_diagnostics_module_entrypoint_runs_cli(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("fl_studio_mcp.paths.fl_settings_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "fl_studio_mcp.connection.list_ports",
        lambda: {"outputs": [], "inputs": []},
    )
    monkeypatch.setattr(sys, "argv", ["diagnostics.py"])

    runpy.run_module("fl_studio_mcp.diagnostics", run_name="__main__")

    report = json.loads(capsys.readouterr().out)
    assert report["live_tested"] is False
    assert report["missing_ports"] == ["FLStudioMCP RX", "FLStudioMCP TX"]
