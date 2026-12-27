from pathlib import Path

from fl_studio_mcp.music import plugin_library, preset_library


def _touch(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def test_plugin_database_override_scan_categorization_and_roles(monkeypatch, tmp_path):
    installed = tmp_path / "Installed"
    _touch(installed / "Effects" / "VST" / "Fruity Reverb.fst")
    _touch(installed / "Effects" / "VST3" / "Fruity Reverb.FST")
    _touch(installed / "Effects" / "VST" / "Pro-Q 3.fst")
    _touch(installed / "Generators" / "VST" / "Vital.fst")
    monkeypatch.setenv("FLSTUDIO_MCP_PLUGIN_DB", str(installed))

    assert plugin_library.find_plugin_db() == str(installed)
    result = plugin_library.list_installed()
    assert result["found"] is True
    assert result["effects"] == ["Fruity Reverb", "Pro-Q 3"]
    assert result["generators"] == ["Vital"]
    assert result["counts"] == {"effects": 2, "generators": 1}
    assert plugin_library.list_installed(str(tmp_path / "missing"))["found"] is False

    roles = plugin_library.effects_by_role([
        "Parametric EQ", "Pro-Q 3", "Fruity Reverb", "Delay", "Auto-Tune",
        "Stereo Imager", "Noise Gate", "Frequency",
    ])
    assert roles["eq"] == ["Parametric EQ", "Pro-Q 3"]
    assert roles["reverb"] == ["Fruity Reverb"]
    assert roles["delay"] == ["Delay"]
    assert roles["pitch"] == ["Auto-Tune"]
    assert roles["width"] == ["Stereo Imager"]
    assert roles["gate"] == ["Noise Gate"]
    assert "Frequency" not in roles.get("eq", [])


def test_plugin_database_discovery_and_missing_paths(monkeypatch, tmp_path):
    monkeypatch.delenv("FLSTUDIO_MCP_PLUGIN_DB", raising=False)
    root = tmp_path / "Documents" / "Image-Line"
    installed = root / "FL Studio 24" / "Presets" / "Plugin database" / "Installed"
    installed.mkdir(parents=True)
    monkeypatch.setattr(plugin_library, "image_line_dirs", lambda: [root])
    assert plugin_library.find_plugin_db() == str(installed)
    assert plugin_library.list_installed()["found"] is True
    monkeypatch.setattr(plugin_library, "image_line_dirs", lambda: [])
    assert plugin_library.find_plugin_db() is None
    monkeypatch.setattr(plugin_library, "image_line_dirs", lambda: [tmp_path / "missing"])
    assert plugin_library.find_plugin_db() is None
    monkeypatch.setenv("FLSTUDIO_MCP_PLUGIN_DB", str(tmp_path / "missing-db"))
    assert plugin_library.list_installed()["found"] is False


def test_preset_directory_discovery_and_filtered_listing(monkeypatch, tmp_path):
    fl_home = tmp_path / "Image-Line"
    fl_presets = fl_home / "FL Studio 2026" / "Presets"
    _touch(fl_presets / "Plugin presets" / "Synth" / "Init.fst")
    _touch(fl_presets / "Plugin presets" / "Synth" / "Bright.FST")
    _touch(fl_presets / "Plugin presets" / "Empty" / "ignored.txt")
    _touch(fl_presets / "Channel presets" / "Kick.fst")
    _touch(fl_presets / "Mixer presets" / "Master.fst")
    serum_dir = tmp_path / "Documents" / "Xfer" / "Serum 2 Presets"
    _touch(serum_dir / "Bass" / "BA Warm.serumpreset")
    monkeypatch.delenv("FLSTUDIO_MCP_PRESETS", raising=False)
    monkeypatch.delenv("FLSTUDIO_MCP_SERUM_PRESETS", raising=False)
    monkeypatch.setattr(preset_library, "image_line_dirs", lambda: [fl_home])
    monkeypatch.setattr(preset_library, "documents_dir", lambda: tmp_path / "Documents")

    assert preset_library.find_fl_presets() == str(fl_presets)
    assert preset_library.find_serum_presets() == str(serum_dir)
    assert preset_library.plugin_presets(str(fl_presets)) == {
        "Synth": ["Bright", "Init"],
    }
    filtered = preset_library.list_presets("synth")
    assert filtered["count"] == 2 and list(filtered["presets"]) == ["Synth"]
    serum = preset_library.list_presets("Serum")
    assert serum["presets"]["Serum 2 (Xfer)"] == ["BA Warm"]
    summary = preset_library.list_presets()
    assert summary["plugins_with_presets"] == {"Synth": 2}
    assert summary["channel_presets"] == {"count": 1, "sample": ["Kick"]}
    assert summary["mixer_presets"] == {"count": 1, "sample": ["Master"]}
    assert summary["serum_preset_count"] == 1


def test_preset_overrides_missing_roots_and_name_scoring(monkeypatch, tmp_path):
    fl_override = tmp_path / "override"
    serum_override = tmp_path / "serum"
    fl_override.mkdir()
    serum_override.mkdir()
    monkeypatch.setenv("FLSTUDIO_MCP_PRESETS", str(fl_override))
    monkeypatch.setenv("FLSTUDIO_MCP_SERUM_PRESETS", str(serum_override))
    assert preset_library.find_fl_presets() == str(fl_override)
    assert preset_library.find_serum_presets() == str(serum_override)
    assert preset_library.serum_presets() == []

    monkeypatch.setenv("FLSTUDIO_MCP_PRESETS", str(tmp_path / "missing"))
    monkeypatch.setenv("FLSTUDIO_MCP_SERUM_PRESETS", str(tmp_path / "missing-serum"))
    monkeypatch.setattr(preset_library, "image_line_dirs", lambda: [])
    monkeypatch.setattr(preset_library, "documents_dir", lambda: tmp_path)
    assert preset_library.list_presets()["found"] is False
    assert preset_library.plugin_presets(str(tmp_path / "missing")) == {}
    assert preset_library.score_presets(
        ["BA Warm Bass", "Bright Lead", "Noise Sweep"], "vintage bass", top=2
    ) == ["BA Warm Bass"]
    assert preset_library.score_presets(["Random"], "unmatched") == []
