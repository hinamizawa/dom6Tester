"""Recognize CLI arena outputs without trusting their names or a JSON option."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
import tempfile

MARKER = ".dom6tester.json"


def target(root: Path, game: str) -> Path:
    """Only a direct child of savedgames or maps can be a generated output."""
    if (not game or game.endswith((".", " ")) or set('<>:"/\\|?*') & set(game)
            or Path(game).name != game):
        raise ValueError(f"Invalid arena name: {game!r}")
    path = root / game
    if path.is_symlink() or path.resolve() != root.resolve() / game:
        raise ValueError(f"Linked arena destination: {path}")
    return path


def files(folder):
    """Synthetic save and map directories are flat. Fail closed on links."""
    def linked(info):
        return (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    if linked(folder.lstat()):
        raise ValueError(f"Linked arena folder: {folder}")
    entries = list(folder.iterdir())
    for path in entries:
        info = path.lstat()
        if linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Unexpected file in arena: {path}")
    return entries


def _record(files, kind):
    turns = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in files if p.suffix.lower() == ".trn"}
    if kind == "map" and turns:
        raise ValueError("Turn files found in a map directory")
    return {"schema": 1, "kind": kind, "turns": turns}


def mark(folder: Path, kind="save") -> None:
    """Stamp a freshly generated output, never an imported or legacy save."""
    data = _record(files(folder), kind)
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as handle:
        json.dump(data, handle)
    Path(handle.name).replace(folder / MARKER)


def _checked(folder, kinds):
    marker = folder / MARKER
    # Most campaign folders have no marker. Avoid an inventory per turn on import.
    if marker.is_file():
        entries = files(folder)
        record = json.loads(marker.read_bytes())
        kind = record.get("kind") if isinstance(record, dict) else None
        if kind in kinds and record == _record(entries, kind):
            return kind, entries
    raise ValueError(f"Unrecognized or changed output {folder}. Choose another arena name.")


def checked_files(folder, kinds):
    return _checked(folder, kinds)[1]


def matches(folder: Path, kinds=("save", "clone")) -> bool:
    try:
        checked_files(folder, kinds)
        return True
    except (OSError, ValueError):
        return False


def require_save(folder: Path) -> str:
    return _checked(folder, ("save", "clone"))[0]


def discard(folder: Path, kind="save") -> None:
    """Never recursively remove an existing folder, even a name ending in Arena."""
    if folder.exists():
        for path in checked_files(folder, (kind,)):
            path.unlink()
        folder.rmdir()
