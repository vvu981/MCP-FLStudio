from fl_studio_mcp import pianoroll, pyscript_gen, pyscript_trigger


def test_apply_notes_writes_notes_without_triggering(monkeypatch):
    calls = []
    monkeypatch.setattr(
        pianoroll,
        "write_apply_script",
        lambda notes, mode: calls.append((notes, mode)) or "apply.pyscript",
    )

    result = pianoroll.apply_notes([{"pitch": 60}], mode="append", trigger=False)

    assert calls == [([{"pitch": 60}], "append")]
    assert result["count"] == 1
    assert result["script"] == "apply.pyscript"
    assert result["triggered"] is False


def test_apply_notes_quantizes_and_triggers_successfully(monkeypatch):
    calls = []
    monkeypatch.setattr(
        pianoroll,
        "write_quantize_script",
        lambda grid, ends: calls.append((grid, ends)) or "quantize.pyscript",
    )
    monkeypatch.setattr(
        pyscript_trigger,
        "trigger_run_last_script",
        lambda: {"sent_hotkey": True, "focused": True, "shortcut": "Ctrl+Alt+Y"},
    )

    result = pianoroll.apply_notes([], quantize=0.125, snap_ends=True)

    assert calls == [(0.125, True)]
    assert result["action"] == "quantize"
    assert result["grid_bars"] == 0.125
    assert result["triggered"] is True
    assert "setup" in result
    assert "hint" not in result


def test_apply_notes_reports_unsupported_and_unfocused_trigger(monkeypatch):
    monkeypatch.setattr(pianoroll, "write_apply_script", lambda *_args: "apply.pyscript")
    results = iter(
        [
            {"sent_hotkey": False, "focused": True, "shortcut": "Ctrl+Alt+Y"},
            {"sent_hotkey": True, "focused": False, "shortcut": "Ctrl+Alt+Y"},
        ]
    )
    monkeypatch.setattr(pyscript_trigger, "trigger_run_last_script", lambda: next(results))

    unsupported = pianoroll.apply_notes([{"pitch": 60}])
    unfocused = pianoroll.apply_notes([{"pitch": 61}])

    assert "unsupported" in unsupported["hint"]
    assert "Could not focus" in unfocused["hint"]


def test_apply_notes_preserves_trigger_error_and_handles_exception(monkeypatch):
    monkeypatch.setattr(pianoroll, "write_apply_script", lambda *_args: "apply.pyscript")
    monkeypatch.setattr(
        pyscript_trigger,
        "trigger_run_last_script",
        lambda: {"sent_hotkey": True, "focused": True, "error": "permission denied"},
    )
    reported = pianoroll.apply_notes([{"pitch": 60}])
    assert reported["error"] == "permission denied"

    def fail_trigger():
        raise OSError("hotkey failure")

    monkeypatch.setattr(pyscript_trigger, "trigger_run_last_script", fail_trigger)
    failed = pianoroll.apply_notes([{"pitch": 60}])
    assert failed["triggered"] is False
    assert failed["error"] == "OSError: hotkey failure"
    assert "auto-trigger failed" in failed["hint"]


def test_pyscript_generation_and_quantization(tmp_path):
    source = pyscript_gen.render_apply_script(
        [
            {"pitch": 60, "time_bars": 0.13, "length_bars": 0.3, "porta": True},
            {"pitch": 62},
        ],
        mode="append",
    )
    path = pyscript_gen.write_apply_script(
        [{"pitch": 60, "porta": True}],
        scripts_dir=str(tmp_path),
    )
    assert "MODE = 'append'" in source
    assert "(60, 0.13, 0.3, 0.7874015748031497, True)" in source
    assert (tmp_path / "MCP_Apply.pyscript").read_text(encoding="ascii").startswith(
        '# Script.Name = "MCP Apply"'
    )

    notes = [{"time_bars": 0.13, "length_bars": 0.09}, {"time_bars": 0.2}]
    unchanged = pyscript_gen.quantize_notes(notes, 0)
    snapped = pyscript_gen.quantize_notes(notes, 0.125, snap_ends=True)
    no_end_snap = pyscript_gen.quantize_notes(notes, 0.125)
    assert unchanged == notes and unchanged[0] is not notes[0]
    assert snapped[0] == {"time_bars": 0.125, "length_bars": 0.125}
    assert no_end_snap[0]["length_bars"] == 0.09
    assert pyscript_gen.render_quantize_script(0.125, True).count("GRID_BARS = 0.125") == 1
    quantize_path = pyscript_gen.write_quantize_script(
        0.125, snap_ends=True, scripts_dir=str(tmp_path)
    )
    assert quantize_path == path
    assert "SNAP_ENDS = True" in (tmp_path / "MCP_Apply.pyscript").read_text(encoding="ascii")
