"""Filesystem locations for the Web UI, CLI and game installation."""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "assets"
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "output"
GAME_EXECUTABLE: Path | None = None
GAME_WORK_DIR: Path | None = None
CONFIG_PATH = PROJECT_ROOT / "arena_config.json"
RESOURCES_DIR = PROJECT_ROOT / "resources"

EXE_NAME = "dom6_mac" if sys.platform == "darwin" else "dominions6.exe"


_GAME_DIR: Path | None = None


def set_game_dir(path: str | Path | None) -> None:
    """Point the engine lookup at ``path`` (a Dominions 6 folder or the exe).

    ``arena_config.json`` uses this so a non-Steam-standard install (e.g.
    ``D:\\Steam\\...``) needs no ``DOM6_DIR`` environment variable.  Relative
    paths are resolved against the standalone project root. A path without
    ``dominions6.exe`` is reported and then ignored, so a config copied
    between layouts still falls back to auto-detection instead of failing.
    """
    global _GAME_DIR
    _GAME_DIR = None
    if path:
        p = Path(str(path)).expanduser()
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        p = p.resolve()
        folder = p.parent if p.suffix.lower() == ".exe" else p
        if (folder / EXE_NAME).is_file():
            _GAME_DIR = folder
        else:
            print(f"warning: game_dir {p} has no {EXE_NAME}; "
                  f"searching the usual install locations instead",
                  file=sys.stderr)
    game_dir.cache_clear()


def _candidates() -> list[Path]:
    env = os.environ.get("DOM6_DIR")
    candidates = [Path(env)] if env else []
    if _GAME_DIR is not None:
        candidates.insert(0, _GAME_DIR)
    # Also support placing the project inside the game installation.
    here = PROJECT_ROOT
    for _ in range(4):
        candidates.append(here)
        if here.parent == here:
            break
        here = here.parent
    if sys.platform == "darwin":
        candidates.append(Path.home() / "Library/Application Support/Steam/steamapps/common/Dominions6")
        return candidates
    candidates += [
        Path(r"C:\Steam\steamapps\common\Dominions6"),
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Dominions6"),
        Path(r"C:\Program Files\Steam\steamapps\common\Dominions6"),
    ]
    return candidates


@lru_cache(maxsize=1)
def game_dir() -> Path:
    """Directory that holds the engine."""
    if GAME_EXECUTABLE is not None:
        return GAME_EXECUTABLE.parent
    for candidate in _candidates():
        if (candidate / EXE_NAME).is_file():
            return candidate
    raise FileNotFoundError(
        f"Could not find {EXE_NAME}. Set the DOM6_DIR environment "
        "variable or the game_dir entry of arena_config.json."
    )


def game_executable() -> Path:
    return GAME_EXECUTABLE if GAME_EXECUTABLE is not None else game_dir() / EXE_NAME


@lru_cache(maxsize=1)
def appdata_dir() -> Path:
    """Dominions 6 user directory that contains savedgames/ and maps/."""
    env = os.environ.get("DOM6_APPDATA")
    if env:
        return Path(env)
    roaming = os.environ.get("APPDATA")
    if roaming:
        return Path(roaming) / "Dominions6"
    return Path.home() / ".dominions6"


def saved_games_dir() -> Path:
    return appdata_dir() / "savedgames"


def maps_dir() -> Path:
    return appdata_dir() / "maps"


def save_dir(game: str) -> Path:
    return saved_games_dir() / game


def game_work_dir() -> Path:
    """Working directory for engine output, including isolated desktop logs."""
    return GAME_WORK_DIR if GAME_WORK_DIR is not None else game_dir()


def log_path() -> Path:
    return game_work_dir() / "log.txt"


def ensure_output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR


def mods_dir() -> Path:
    return appdata_dir() / "mods"


def workshop_dir(installation: Path | None = None) -> Path:
    """Steam workshop content folder for Dominions 6 (may not exist).

    The engine loads subscribed mods from here directly, so a save that names
    one is reproducible as long as the subscription is present.
    """
    # A portable install can sit directly under a drive root. In that case
    # the optional workshop lookup must still let local mod discovery run.
    install = (installation or game_dir()).resolve()
    steamapps = next((folder for folder in install.parents if folder.name.casefold() == "steamapps"),
                     install.parent.parent)
    return steamapps / "workshop" / "content" / "2511500"


def mod_flags(mods: list[str] | None) -> list[str]:
    """CLI arguments that enable ``mods`` (``dir/file.dm`` entries), else --nomods."""
    if not mods:
        return ["--nomods"]
    flags: list[str] = []
    for mod in mods:
        flags += ["-M", mod]
    return flags
