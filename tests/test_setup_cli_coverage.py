from pathlib import Path
from types import SimpleNamespace

from fl_studio_mcp import connection, setup_cli


def test_find_fl_app_handles_macos_and_windows_roots(monkeypatch, tmp_path):
    mac_apps = [Path("/Applications/FL Studio 24.app"), Path("/Applications/FL Studio 25.app")]
    monkeypatch.setattr(setup_cli.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "glob", lambda _path, _pattern: mac_apps)
    assert setup_cli.find_fl_app() == str(mac_apps[-1])

    monkeypatch.setattr(setup_cli.sys, "platform", "win32")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "pf86"))
    calls = []

    def windows_glob(path, pattern):
        calls.append((str(path), pattern))
        return [Path(str(path) + "\\FL64.exe")]

    monkeypatch.setattr(Path, "glob", windows_glob)
    assert setup_cli.find_fl_app().endswith("FL64.exe")
    assert len(calls) == 1
    monkeypatch.setenv("ProgramFiles", "")
    monkeypatch.setenv("ProgramFiles(x86)", "")
    assert setup_cli.find_fl_app() is None


def test_fl_is_running_reports_each_platform_and_os_errors(monkeypatch):
    monkeypatch.setattr(setup_cli.sys, "platform", "darwin")
    monkeypatch.setattr(
        setup_cli.subprocess, "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=0),
    )
    assert setup_cli.fl_is_running() is True
    monkeypatch.setattr(
        setup_cli.subprocess, "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=1),
    )
    assert setup_cli.fl_is_running() is False

    monkeypatch.setattr(setup_cli.sys, "platform", "win32")
    monkeypatch.setattr(
        setup_cli.subprocess, "run",
        lambda *_a, **_kw: SimpleNamespace(stdout="FL64.exe 1234"),
    )
    assert setup_cli.fl_is_running() is True
    monkeypatch.setattr(
        setup_cli.subprocess, "run",
        lambda *_a, **_kw: SimpleNamespace(stdout="no match"),
    )
    assert setup_cli.fl_is_running() is False
    monkeypatch.setattr(
        setup_cli.subprocess, "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("not available")),
    )
    assert setup_cli.fl_is_running() is None
    monkeypatch.setattr(setup_cli.sys, "platform", "linux")
    assert setup_cli.fl_is_running() is None


def test_controller_version_and_seed_bridge_error_paths(monkeypatch, tmp_path):
    missing = tmp_path / "missing.py"
    assert setup_cli.controller_version(missing) is None
    plain = tmp_path / "plain.py"
    plain.write_text("OTHER = 1\n", encoding="utf-8")
    assert setup_cli.controller_version(plain) is None

    from fl_studio_mcp import pyscript_gen

    monkeypatch.setattr(pyscript_gen, "PIANO_ROLL_SCRIPTS_DIR", tmp_path / "scripts")
    monkeypatch.setattr(
        pyscript_gen, "write_apply_script", lambda *_a, **_kw: tmp_path / "apply.py"
    )
    assert setup_cli.seed_note_bridge() == str(tmp_path / "apply.py")
    monkeypatch.setattr(
        pyscript_gen, "write_apply_script",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("read-only")),
    )
    assert setup_cli.seed_note_bridge() is None


def test_wait_for_fl_success_timeout_interrupt_and_bridge_error(monkeypatch, capsys):
    class Link:
        def __init__(self, alive):
            self.alive = iter(alive)

        def is_alive(self):
            return next(self.alive, False)

    monkeypatch.setattr(connection, "get_bridge", lambda: Link([False, True]))
    monkeypatch.setattr(setup_cli.time, "sleep", lambda _delay: None)
    assert setup_cli.wait_for_fl(timeout=1) is True
    assert "FL Studio answered" in capsys.readouterr().out

    monkeypatch.setattr(connection, "get_bridge", lambda: Link([False]))
    times = iter((0.0, 0.1, 2.0))
    monkeypatch.setattr(setup_cli.time, "monotonic", lambda: next(times, 2.0))
    assert setup_cli.wait_for_fl(timeout=1) is False

    monkeypatch.setattr(setup_cli.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(
        setup_cli.time, "sleep",
        lambda _delay: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    assert setup_cli.wait_for_fl(timeout=1) is False

    monkeypatch.setattr(
        connection, "get_bridge",
        lambda: (_ for _ in ()).throw(connection.FLBridgeError("offline")),
    )
    assert setup_cli.wait_for_fl(timeout=1) is False


def test_print_report_marks_true_false_and_unknown(capsys):
    setup_cli._print_report({
        "checks": [
            {"ok": True, "check": "one", "detail": "yes"},
            {"ok": False, "check": "two", "detail": "no"},
            {"ok": None, "check": "three", "detail": "unknown"},
        ],
        "status": "NO_HEARTBEAT",
        "next": "restart FL",
    })
    output = capsys.readouterr().out
    assert "[ok ] one" in output and "[NO ] two" in output and "[ ? ] three" in output
    assert "Status: NO_HEARTBEAT" in output


def test_diagnose_returns_port_and_bridge_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(setup_cli.sys, "platform", "linux")
    monkeypatch.setattr(setup_cli, "find_fl_app", lambda: None)
    monkeypatch.setattr(setup_cli.paths, "fl_settings_dir", lambda: tmp_path)
    monkeypatch.setattr(
        setup_cli.paths, "installed_controller", lambda: tmp_path / "not-installed.py"
    )
    monkeypatch.setattr(
        connection, "get_bridge",
        lambda: (_ for _ in ()).throw(connection.FLPortMissing("ports missing")),
    )
    assert setup_cli.diagnose(wait=0)["status"] == "PORTS_MISSING"
    monkeypatch.setattr(
        connection, "get_bridge",
        lambda: (_ for _ in ()).throw(connection.FLBridgeError("busy")),
    )
    assert setup_cli.diagnose(wait=0)["status"] == "MIDI_UNAVAILABLE"
    monkeypatch.setattr(
        connection, "get_bridge",
        lambda: (_ for _ in ()).throw(RuntimeError("backend failed")),
    )
    assert setup_cli.diagnose(wait=0)["status"] == "MIDI_UNAVAILABLE"


def test_diagnose_daemon_ping_failures_and_protocol_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(setup_cli.sys, "platform", "linux")
    monkeypatch.setattr(setup_cli, "find_fl_app", lambda: None)
    monkeypatch.setattr(setup_cli.paths, "fl_settings_dir", lambda: tmp_path)
    monkeypatch.setattr(
        setup_cli.paths, "installed_controller", lambda: tmp_path / "missing.py"
    )
    monkeypatch.setattr(setup_cli, "fl_is_running", lambda: True)
    daemon = connection.TCPBridge(host="127.0.0.1", port=9000)
    monkeypatch.setattr(connection, "get_bridge", lambda: daemon)
    monkeypatch.setattr(connection, "_daemon_listening", lambda *_a: False)
    assert setup_cli.diagnose(wait=0)["status"] == "BRIDGE_STOPPED"

    class Link:
        auto = True

        def is_alive(self):
            return True

        def call(self, *_a, **_kw):
            raise connection.FLTimeout("no pong")

    monkeypatch.setattr(connection, "get_bridge", lambda: Link())
    assert setup_cli.diagnose(wait=0)["status"] == "PING_TIMEOUT"

    class WrongVersion(Link):
        def call(self, *_a, **_kw):
            return {"controller_version": "old", "protocol_version": -1}

    monkeypatch.setattr(connection, "get_bridge", lambda: WrongVersion())
    assert setup_cli.diagnose(wait=0)["status"] == "VERSION_MISMATCH"


def test_run_setup_json_and_terminal_wait_paths(monkeypatch, capsys):
    ready = {"status": "READY", "next": "good", "checks": []}
    monkeypatch.setattr(
        setup_cli, "install_controller", lambda: {"ok": True, "action": "installed", "path": "p"}
    )
    monkeypatch.setattr(setup_cli, "seed_note_bridge", lambda: "script")
    monkeypatch.setattr(setup_cli, "diagnose", lambda **_kw: ready.copy())
    assert setup_cli.run(["setup", "--json"]) == 0
    assert '"note_bridge": "script"' in capsys.readouterr().out

    monkeypatch.setattr(
        setup_cli, "install_controller",
        lambda: {"ok": True, "action": "updated", "path": "p", "backup": "old.py"},
    )
    monkeypatch.setattr(setup_cli, "fl_is_running", lambda: True)
    assert setup_cli.run(["setup", "--no-wait"]) == 0
    output = capsys.readouterr().out
    assert "old copy kept" in output and "restart it" in output

    reports = iter([
        {"status": "NO_HEARTBEAT", "next": "restart", "checks": []},
        {"status": "READY", "next": "connected", "checks": []},
    ])
    monkeypatch.setattr(setup_cli, "diagnose", lambda **_kw: next(reports))
    monkeypatch.setattr(setup_cli, "wait_for_fl", lambda **kw: kw["restart"])
    assert setup_cli.run(["setup", "--wait"]) == 0
    assert "Add it to your AI client" in capsys.readouterr().out


def test_run_json_nonready_and_doctor_report(monkeypatch, capsys):
    monkeypatch.setattr(
        setup_cli, "diagnose",
        lambda **_kw: {"status": "FL_CLOSED", "next": "open FL", "checks": []},
    )
    assert setup_cli.run(["doctor", "--json"]) == 1
    assert '"status": "FL_CLOSED"' in capsys.readouterr().out
    assert setup_cli.run(["doctor", "--no-wait"]) == 1
    assert "Status: FL_CLOSED" in capsys.readouterr().out
