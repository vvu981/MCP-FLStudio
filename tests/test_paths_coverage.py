import types
from pathlib import Path

import pytest

from fl_studio_mcp import paths


def test_documents_dir_windows_success_and_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(paths.sys, "platform", "win32")
    shell32 = types.SimpleNamespace(
        SHGetFolderPathW=lambda _hwnd, _folder, _token, _flags, buffer: setattr(
            buffer, "value", str(tmp_path)
        ) or 0
    )
    monkeypatch.setattr(
        paths.ctypes, "windll", types.SimpleNamespace(shell32=shell32), raising=False
    )
    assert paths.documents_dir() == tmp_path

    def fail(*_args):
        raise OSError("shell unavailable")

    shell32.SHGetFolderPathW = fail
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert paths.documents_dir() == tmp_path / "Documents"


def test_registry_and_macos_user_data_discovery(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "winreg", None)
    assert paths._registry_user_data_dir() is None

    shared = tmp_path / "Shared"
    shared.mkdir()

    class WinReg:
        HKEY_CURRENT_USER = object()

        def OpenKey(self, *_args):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def QueryValueEx(self, *_args):
            return str(shared), 0

    monkeypatch.setattr(paths, "winreg", WinReg())
    assert paths._registry_user_data_dir() == shared
    monkeypatch.setattr(paths, "winreg", types.SimpleNamespace(
        HKEY_CURRENT_USER=object(),
        OpenKey=lambda *_args: (_ for _ in ()).throw(OSError("missing registry key")),
    ))
    assert paths._registry_user_data_dir() is None

    monkeypatch.setattr(paths.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    reg = tmp_path / "Library" / "Preferences" / "Image-Line" / "reg.xml"
    reg.parent.mkdir(parents=True)
    reg.write_text(
        f'<Root><Value Name="Other">skip</Value><Value Name="Shared data">{shared}</Value></Root>',
        encoding="utf-8",
    )
    assert paths._macos_user_data_dir() == shared
    reg.write_text("<not-xml", encoding="utf-8")
    assert paths._macos_user_data_dir() is None
    monkeypatch.setattr(paths.sys, "platform", "linux")
    assert paths._macos_user_data_dir() is None


def test_image_line_settings_and_controller_paths(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    docs = tmp_path / "Documents"
    monkeypatch.setattr(paths, "documents_dir", lambda: docs)
    first = tmp_path / "first"
    monkeypatch.setattr(paths, "_registry_user_data_dir", lambda: first)
    monkeypatch.setattr(paths, "_macos_user_data_dir", lambda: first)
    roots = paths.image_line_dirs()
    assert roots == [
        first,
        docs / "Image-Line",
        home / "Documents" / "Image-Line",
        home / "Image-Line",
    ]

    settings = first / "FL Studio" / "Settings"
    settings.mkdir(parents=True)
    monkeypatch.delenv("FL_SETTINGS", raising=False)
    assert paths.fl_settings_dir() == settings
    override = tmp_path / "override"
    monkeypatch.setenv("FL_SETTINGS", str(override))
    assert paths.fl_settings_dir() == override
    assert paths.installed_controller() == (
        override / "Hardware" / "FLStudioMCP" / "device_FLStudioMCP.py"
    )
    monkeypatch.delenv("FL_SETTINGS")
    monkeypatch.setattr(paths, "image_line_dirs", lambda: [])
    assert paths.fl_settings_dir() == docs / "Image-Line" / "FL Studio" / "Settings"

    fake_file = tmp_path / "pkg" / "sub" / "paths.py"
    monkeypatch.setattr(paths, "__file__", str(fake_file))
    controller = fake_file.parents[2] / "fl_controller" / "FLStudioMCP" / "device_FLStudioMCP.py"
    controller.parent.mkdir(parents=True)
    controller.write_text("", encoding="utf-8")
    assert paths.bundled_controller() == controller
    controller.unlink()
    with pytest.raises(FileNotFoundError, match="controller script is missing"):
        paths.bundled_controller()

    monkeypatch.setenv("FLSTUDIO_MCP_PIANO_ROLL_SCRIPTS", str(tmp_path / "scripts"))
    assert paths.find_piano_roll_scripts_dir() == str(tmp_path / "scripts")
    monkeypatch.delenv("FLSTUDIO_MCP_PIANO_ROLL_SCRIPTS")
    assert paths.find_piano_roll_scripts_dir().endswith("Piano roll scripts")
