#!/usr/bin/env python3
"""Manual integration check for the Phase 1 GUI Automation Engine with live FL Studio.

Run on Windows with FL Studio open (any project loaded, no modal dialogs blocking):

    .venv\\Scripts\\python.exe scripts\\manual_gui_smoke.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fl_studio_mcp.engines.gui import create_gui_engine
from fl_studio_mcp.engines.gui.workflows.health_check import run_basic_fl_verification


def main() -> int:
    engine = create_gui_engine()
    if not engine.window_manager.is_running():
        print("FL Studio main window (TFruityLoopsMainForm) was not found.")
        print("Open FL Studio on Windows and re-run this script.")
        return 1

    result = run_basic_fl_verification(
        engine,
        toggle_key="f6",
        restore=True,
        save_evidence=True,
        ocr_limit=20,
        timeout_s=2.5,
    )
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
