"""Build the standalone Windows executable: ``python build_exe.py``.

Produces one single-file program in ``dist/``:

* ``Dom6Arena.exe`` -- windowed GUI.  ``--build`` / ``--cli`` restart the same
  exe in a new console window, so no companion build exe is needed.

Assets are bundled read-only (``data``, ``resources``).  On first run the exe
copies ``arena_config.json``, the arena map and the shipped mods next to
itself / into the Dominions 6 user folder, so the config stays a plain file
the user can edit.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "Dom6Arena"
# One executable: windowed GUI.  The GUI restarts this same file with
# ``--build`` in a new console, so there is no separate console twin.
TARGETS = [(NAME, False)]

# Map folders under resources/maps that are NOT bundled into the exe.  They
# stay usable from %APPDATA%/Dominions6/maps (the GUI dropdown lists them);
# this keeps large texture maps out of the one-file exe.
DEFAULT_EXCLUDED_MAPS = {'ArenaDom6'}
EXCLUDED_MAPS: set[str] = set(DEFAULT_EXCLUDED_MAPS)


def excluded_maps_from_args(argv: list[str]) -> set[str]:
    maps = set(DEFAULT_EXCLUDED_MAPS)
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--exclude-map' and i + 1 < len(argv):
            maps.add(argv[i + 1])
            i += 2
            continue
        if arg.startswith('--exclude-map='):
            maps.add(arg.split('=', 1)[1])
        i += 1
    return {name for name in maps if name}


def resource_data_args() -> list[str]:
    """``--add-data`` entries for resources, minus excluded map folders."""
    resources = ROOT / "resources"
    args: list[str] = []
    if not resources.is_dir():
        return args
    for item in sorted(resources.iterdir()):
        if item.is_dir() and item.name == "maps":
            for map_dir in sorted(item.iterdir()):
                if not map_dir.is_dir() or map_dir.name in EXCLUDED_MAPS:
                    continue
                args += ["--add-data",
                         f"{map_dir};resources/maps/{map_dir.name}"]
        elif item.is_dir():
            args += ["--add-data", f"{item};resources/{item.name}"]
        else:
            args += ["--add-data", f"{item};resources"]
    return args


def pyinstaller_args(name: str, console: bool) -> list[str]:
    return [
        str(ROOT / "dom6arena_exe.py"),
        "--name", name,
        "--onefile",
        "--console" if console else "--windowed",
        "--noconfirm",
        "--clean",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        "--add-data", f"{ROOT / 'data'};data",
        *resource_data_args(),
        "--add-data", f"{ROOT / 'arena_config.json'};.",
        "--exclude-module", "pytest",
    ]


def main() -> int:
    global EXCLUDED_MAPS
    EXCLUDED_MAPS = excluded_maps_from_args(sys.argv[1:])
    deploy = "--deploy" in sys.argv[1:]
    if EXCLUDED_MAPS:
        print(f"not bundled (runtime maps only): "
              f"{', '.join(sorted(EXCLUDED_MAPS))}")
    for name, console in TARGETS:
        code = subprocess.call(
            [sys.executable, "-m", "PyInstaller",
             *pyinstaller_args(name, console)])
        if code:
            return code
        exe = ROOT / "dist" / f"{name}.exe"
        if not exe.is_file():
            print(f"build finished but {exe} is missing", file=sys.stderr)
            return 1
        print(f"built {exe} ({exe.stat().st_size // 1024} KB, "
              f"{'console' if console else 'windowed'})")
    # The config lives next to the exe so it survives rebuilds and is edited
    # by hand or by the GUI; the copy inside the exe is only a template.
    write_config(ROOT / "dist" / "arena_config.json")
    if deploy:
        return deploy_beside_game()
    return 0


def game_folder() -> Path | None:
    """The Dominions 6 install this checkout belongs to, if any."""
    return next((folder for folder in (ROOT.parent, ROOT, ROOT.parent.parent)
                 if (folder / "dominions6.exe").is_file()), None)


def deploy_beside_game() -> int:
    """Copy the exe and the config next to ``dominions6.exe``.

    Run from the game folder the config needs no ``game_dir`` at all: the exe
    is found by the program's own upward search starting at its own folder,
    which also survives the install being moved or copied to another drive.
    """
    game = game_folder()
    if game is None:
        print("--deploy: no dominions6.exe found above this folder", file=sys.stderr)
        return 1
    for name, _console in TARGETS:
        target_exe = game / f"{name}.exe"
        shutil.copyfile(ROOT / "dist" / f"{name}.exe", target_exe)
        print(f"deployed {target_exe}")
    write_config(game / "arena_config.json", bare=True)
    return 0


def write_config(target: Path, bare: bool = False) -> None:
    """Initialize a missing config and retarget ``game_dir`` at this layout.

    The project config says ``../Dominions6.exe`` because the checkout sits
    inside the install; ``dist/`` is one level deeper, so the same relative
    path would miss.  ``bare`` drops the key entirely for a config that sits
    beside ``dominions6.exe``, where auto-detection is exact.
    """
    if target.is_file():
        print(f"keeping existing config {target}")
        return
    game = game_folder()
    cfg = json.loads((ROOT / "arena_config.json").read_text(encoding="utf-8"))
    if bare or game is None:
        cfg.pop("game_dir", None)
    else:
        rel = os.path.relpath(game / "dominions6.exe", target.parent)
        cfg["game_dir"] = rel.replace(os.sep, "/")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(cfg, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"created config {target}")


if __name__ == "__main__":
    raise SystemExit(main())
