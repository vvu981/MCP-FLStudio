#!/usr/bin/env python3
"""Manual Phase 2 GUI smoke test for plugin/preset workflows.

Examples:
  python scripts/manual_phase2_gui.py --plugin Vital
  python scripts/manual_phase2_gui.py --plugin Vital --confirmed
  python scripts/manual_phase2_gui.py --plugin Serum --preset "Bright Pluck" --confirmed
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fl_studio_mcp.engines.gui import create_gui_engine
from fl_studio_mcp.engines.gui.workflows.plugin_loader import load_plugin_from_picker
from fl_studio_mcp.engines.gui.workflows.preset_loader import load_preset_from_plugin
from fl_studio_mcp.music.plugin_library import list_installed
from fl_studio_mcp.music.preset_library import list_presets


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin", required=True, help="Exact installed plugin name.")
    parser.add_argument("--preset", help="Exact cataloged preset name.")
    parser.add_argument("--effect", action="store_true", help="Treat plugin as mixer effect.")
    parser.add_argument("--confirmed", action="store_true", help="Allow project state to change.")
    args = parser.parse_args()

    engine = create_gui_engine()
    if not engine.window_manager.is_running():
        print(json.dumps({
            "ok": False,
            "status": "WINDOW_NOT_FOUND",
            "errors": ["Open FL Studio on Windows before running this smoke test."],
        }, indent=2))
        return 1

    if args.preset:
        catalog = list_presets(plugin_filter=args.plugin)
        names = [
            name
            for values in catalog.get("presets", {}).values()
            for name in values
        ]
        if not any(name.lower() == args.preset.lower() for name in names):
            print(json.dumps({
                "ok": False,
                "status": "PRESET_NOT_IN_CATALOG",
                "errors": [f"Preset {args.preset!r} was not found for {args.plugin!r}."],
            }, indent=2))
            return 1
        result = load_preset_from_plugin(
            engine,
            plugin_name=args.plugin,
            preset_name=args.preset,
            confirmed=args.confirmed,
            dry_run=not args.confirmed,
        )
    else:
        catalog = list_installed()
        category = "effects" if args.effect else "generators"
        names = catalog.get(category, [])
        if not any(name.lower() == args.plugin.lower() for name in names):
            print(json.dumps({
                "ok": False,
                "status": "PLUGIN_NOT_INSTALLED",
                "errors": [f"Plugin {args.plugin!r} was not found in the installed database."],
            }, indent=2))
            return 1
        canonical = next(name for name in names if name.lower() == args.plugin.lower())
        result = load_plugin_from_picker(
            engine,
            name=canonical,
            as_generator=not args.effect,
            confirmed=args.confirmed,
            dry_run=not args.confirmed,
        )

    output = result if isinstance(result, dict) else result.to_dict()
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
