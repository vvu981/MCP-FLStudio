"""Read-only discovery of installed plugins, presets, and sample files."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ...music import plugin_library, preset_library
from ...paths import image_line_dirs
from .models import LibraryItem

_SAMPLE_EXTENSIONS = {
    ".aif", ".aiff", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".wave",
}
_SAMPLE_ROOTS_ENV = "FLSTUDIO_MCP_SAMPLE_DIRS"


def _stable_id(kind: str, value: str) -> str:
    normalized = os.path.normcase(value).casefold()
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"{kind}:{digest}"


def _walk_files(root: Path, extensions: set[str]):
    def raise_walk_error(error: OSError) -> None:
        raise error

    for current, dirs, names in os.walk(root, onerror=raise_walk_error):
        dirs.sort(key=str.casefold)
        for name in sorted(names, key=str.casefold):
            path = Path(current) / name
            if path.suffix.casefold() in extensions:
                yield path


def _existing_sample_roots() -> tuple[list[Path], list[str]]:
    configured = os.environ.get(_SAMPLE_ROOTS_ENV)
    candidates: list[Path] = []
    missing: list[str] = []
    if configured is not None:
        for value in configured.split(os.pathsep):
            value = value.strip()
            if not value:
                continue
            path = Path(value).expanduser()
            if path.is_dir():
                candidates.append(path)
            else:
                missing.append(str(path))
    else:
        for root in image_line_dirs():
            if not root.is_dir():
                continue
            for fl_dir in sorted(
                root.glob("FL Studio*"), key=lambda path: path.name.casefold(), reverse=True
            ):
                candidates.extend((
                    fl_dir / "Data" / "Patches" / "Packs",
                    fl_dir / "Audio",
                ))
    roots: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        if not path.is_dir():
            continue
        resolved = str(path.resolve())
        key = os.path.normcase(resolved).casefold()
        if key not in seen:
            roots.append(Path(resolved))
            seen.add(key)
    return roots, missing


def _file_metadata(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def scan_library() -> tuple[list[LibraryItem], dict]:
    """Discover local library names and paths without opening file contents."""
    items: dict[str, LibraryItem] = {}
    plugin_root = plugin_library.find_plugin_db()
    fl_root = preset_library.find_fl_presets()
    serum_root = preset_library.find_serum_presets()
    sample_roots, missing_sample_roots = _existing_sample_roots()

    if plugin_root:
        root = Path(plugin_root)
        for folder, category in (("Effects", "effect"), ("Generators", "instrument")):
            base = root / folder
            for path in _walk_files(base, {".fst"}) if base.is_dir() else ():
                relative_categories = path.relative_to(base).parts[:-1]
                vendor = " ".join(relative_categories)
                description = f"Installed FL Studio {category} plugin {vendor}".strip()
                item = LibraryItem(
                    item_id=_stable_id("plugin", f"{category}:{path.stem}"),
                    kind="plugin",
                    name=path.stem,
                    path=str(path),
                    plugin=path.stem,
                    category=category,
                    description=description,
                )
                items.setdefault(item.item_id, item)

    if fl_root:
        root = Path(fl_root)
        plugin_presets_root = root / "Plugin presets"
        if plugin_presets_root.is_dir():
            for plugin_dir in sorted(
                plugin_presets_root.iterdir(), key=lambda p: p.name.casefold()
            ):
                if not plugin_dir.is_dir():
                    continue
                for path in _walk_files(plugin_dir, {".fst"}):
                    modified_ns, size_bytes = _file_metadata(path)
                    item = LibraryItem(
                        item_id=_stable_id("preset", str(path.resolve())),
                        kind="preset",
                        name=path.stem,
                        path=str(path),
                        plugin=plugin_dir.name,
                        category="plugin preset",
                        description=f"{plugin_dir.name} plugin preset {path.stem}",
                        modified_ns=modified_ns,
                        size_bytes=size_bytes,
                    )
                    items[item.item_id] = item
        for folder, category in (
            ("Channel presets", "channel preset"),
            ("Mixer presets", "mixer preset"),
        ):
            base = root / folder
            for path in _walk_files(base, {".fst"}) if base.is_dir() else ():
                modified_ns, size_bytes = _file_metadata(path)
                item = LibraryItem(
                    item_id=_stable_id("preset", str(path.resolve())),
                    kind="preset",
                    name=path.stem,
                    path=str(path),
                    plugin=None,
                    category=category,
                    description=f"FL Studio {category} {path.stem}",
                    modified_ns=modified_ns,
                    size_bytes=size_bytes,
                )
                items[item.item_id] = item

    if serum_root:
        for path in _walk_files(Path(serum_root), {".serumpreset"}):
            modified_ns, size_bytes = _file_metadata(path)
            category = " ".join(path.relative_to(serum_root).parts[:-1]) or "Serum"
            item = LibraryItem(
                item_id=_stable_id("preset", str(path.resolve())),
                kind="preset",
                name=path.stem,
                path=str(path),
                plugin="Serum",
                category=category,
                description=f"Serum preset {category} {path.stem}",
                modified_ns=modified_ns,
                size_bytes=size_bytes,
            )
            items[item.item_id] = item

    for root in sample_roots:
        for path in _walk_files(root, _SAMPLE_EXTENSIONS):
            modified_ns, size_bytes = _file_metadata(path)
            category = " ".join(path.relative_to(root).parts[:-1])
            description = f"audio sample {category} {path.stem} {path.suffix[1:]}"
            item = LibraryItem(
                item_id=_stable_id("sample", str(path.resolve())),
                kind="sample",
                name=path.stem,
                path=str(path),
                plugin=None,
                category=category or None,
                description=description,
                modified_ns=modified_ns,
                size_bytes=size_bytes,
            )
            items[item.item_id] = item

    roots = {
        "plugin_database": plugin_root,
        "fl_presets": fl_root,
        "serum_presets": serum_root,
        "sample_directories": [str(root) for root in sample_roots],
        "missing_sample_directories": missing_sample_roots,
    }
    ordered = sorted(
        items.values(), key=lambda item: (item.kind, item.name.casefold(), item.item_id)
    )
    return ordered, roots
