"""Create, clone and host Dominions 6 games, capturing log.txt for each turn."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import battlefield, battlelog, config, generated
from .scenario import ResolvedArena

# --textonly is required: without it the host opens a window and blocks forever
# on modal screens (e.g. "Game Over!") instead of exiting after the turn.
HOST_FLAGS = ["--nosteam", "--nopopups", "--textonly"]
GAME_OVER = "Game Over!"


class RunnerError(RuntimeError):
    pass


@dataclass
class TurnLog:
    turn: int
    text: str
    battles: list[battlelog.Battle]
    game_over: bool


@dataclass
class RunResult:
    run: int
    game: str
    turns: list[TurnLog] = field(default_factory=list)
    error: str | None = None

    @property
    def battles(self) -> list[battlelog.Battle]:
        return [battle for turn in self.turns for battle in turn.battles]


def _exe() -> str:
    return str(config.game_executable())


def _read_log(settle: float = 0.4) -> str:
    path = config.log_path()
    if not path.exists():
        return ""
    size = -1
    text = ""
    for _ in range(10):
        text = path.read_text(encoding="utf-8", errors="replace")
        if len(text) == size:
            break
        size = len(text)
        time.sleep(settle / 4)
    return text


def _ftherlnd(game: str) -> Path:
    return config.save_dir(game) / "ftherlnd"


def read_turn(path: Path) -> bytes:
    """Bind CLI parsing to the exact bytes accepted by the permanent archive."""
    from . import turn_archive

    if path.suffix.lower() != ".trn" or path.is_symlink():
        raise ValueError(f"Expected a .trn source: {path}")
    data = path.read_bytes()
    turn_archive.capture(path, expected=hashlib.sha256(data).hexdigest())
    return data


def order_warnings(text: str, *, omitted_proxy=None):
    """A rejected national snapshot is relevant even when the turn advances."""
    for nation, code in re.findall(r"failed reading 2h file from (\d+), error (-?\d+)", text, re.I):
        # An empty staging nation has no submission after transfer to nation 0.
        if code == "0" and int(nation) == omitted_proxy:
            continue
        yield f"引擎未读取国家 {nation} 的测试局命令 (错误 {code}), 请核对实际参战记录."


def host_failure(text: str) -> str | None:
    """Keep the engine's world-load diagnostic even if the log also has a hostack."""
    error = re.search(r"^[ \t]*(getfather: bad (?:\d+|muh|hde|CHECK))[ \t]*\r?$", text, re.MULTILINE)
    if error:
        return error[1]
    codes = re.findall(r"^[ \t]*hostack[ \t]+(\d+)(?=\s|$)", text, re.MULTILINE)
    if not codes:
        return "missing hostack 1"
    return None if codes[-1] == "1" else f"hostack {codes[-1]}"


def host_turn(game: str, timeout: float = 180.0,
              mods: list[str] | None = None, *, journal=None) -> tuple[str, bool]:
    """Host one turn of ``game``; returns (log text, game_over)."""
    ftherlnd = _ftherlnd(game)
    if not ftherlnd.exists():
        raise RunnerError(f"{game}: no ftherlnd in {config.save_dir(game)}")
    save = generated.target(config.saved_games_dir(), game)
    kind = generated.require_save(save)
    before = ftherlnd.stat().st_mtime

    log_file = config.log_path()
    if log_file.exists():
        log_file.unlink()

    process = subprocess.Popen(
        [_exe(), "-g", game, "-d", *HOST_FLAGS, *config.mod_flags(mods)],
        cwd=config.game_work_dir()
    )
    deadline = time.time() + timeout
    advanced = False
    try:
        # Wait for the host to finish on its own: it rewrites ftherlnd
        # progressively, so killing it as soon as the mtime changes leaves a
        # truncated save behind.
        while time.time() < deadline and process.poll() is None:
            if journal is not None and not journal.error:
                try:
                    journal.sample(process)
                except Exception as exc:  # Optional sampling must never interrupt hosting.
                    journal.error = str(exc) or type(exc).__name__
            time.sleep(0.012 if journal is not None and not journal.error else 0.25)
        advanced = (process.poll() is not None and ftherlnd.exists()
                    and ftherlnd.stat().st_mtime != before)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()

    generated.mark(save, kind)
    text = _read_log()
    return text, (GAME_OVER in text and not advanced)


def clone_game(template: str, target: str, overwrite: bool = True) -> Path:
    source = generated.target(config.saved_games_dir(), template)
    destination = generated.target(config.saved_games_dir(), target)
    if not source.is_dir():
        raise RunnerError(f"template game {template!r} does not exist at {source}")
    if source.resolve() == destination.resolve():
        raise RunnerError("The template cannot be its own clone")
    synthetic = generated.matches(source)
    files = generated.files(source)
    if not synthetic:
        for path in files:
            if path.suffix.lower() == ".trn":
                read_turn(path)
    if destination.exists():
        if not overwrite:
            raise RunnerError(f"{destination} already exists")
        generated.discard(destination, "clone")
    destination.mkdir()
    for path in files:
        # A host regenerates the turns from its world. Live orders and source
        # turns must never become disposable members of a test clone.
        if path.name == generated.MARKER or (not synthetic and path.suffix.lower() in (".trn", ".2h")):
            continue
        shutil.copy2(path, destination / path.name)
    generated.mark(destination, "clone")
    return destination


def wait_for_game(game: str, timeout: float = 0.0) -> bool:
    """Wait until a save directory exists (the GUI creates it)."""
    path = config.save_dir(game)
    deadline = time.time() + timeout
    while True:
        if (path / "ftherlnd").exists():
            return True
        if timeout and time.time() > deadline:
            return False
        time.sleep(1.0)


def create_game(arena: ResolvedArena, extra_flags: list[str] | None = None,
                timeout: float = 240.0) -> tuple[bool, str]:
    """Try the scripted ``--newgame`` route.

    Dominions 6 needs a human player slot with a pretender for a game to keep
    running, so this route usually only produces a game that ends immediately.
    It is kept for the cases where it does work and to inspect the failure.
    """
    save = generated.target(config.saved_games_dir(), arena.game)
    generated.discard(save)
    log_file = config.log_path()
    if log_file.exists():
        log_file.unlink()

    flags = list(extra_flags or [])
    if '--research' not in flags:
        # Arena games always use very easy research (the engine's 0..4 scale).
        flags[:0] = ['--research', '0']
    args = [
        _exe(), "--newgame", arena.game, "--mapfile", f"{arena.game}.map",
        "--era", str(arena.era), "--startprov", "1", "--indepstr", "0",
        "--magicsites", "0", "--conqall", *HOST_FLAGS, "-d",
    ] + flags
    process = subprocess.Popen(args, cwd=config.game_work_dir())
    deadline = time.time() + timeout
    while time.time() < deadline and process.poll() is None:
        time.sleep(0.25)
    if process.poll() is None:
        process.kill()
    process.wait()

    text = _read_log()
    ok = (save / "ftherlnd").exists()
    if ok:
        generated.mark(save)
    return ok, text


def simulate(arena: ResolvedArena, template: str, runs: int, max_turns: int,
             verbose: bool = True) -> list[RunResult]:
    """Clone ``template`` ``runs`` times and host until a battle happens."""
    results: list[RunResult] = []
    for index in range(1, runs + 1):
        game = f"{template}_{index}"
        result = RunResult(run=index, game=game)
        try:
            clone_game(template, game)
            for turn in range(1, max_turns + 1):
                text, game_over = host_turn(game)
                scan = battlelog.scan(text)
                for battle in scan.battles:
                    if battle.province is not None:
                        battle.province_owner = battlefield.post_owner(config.save_dir(game), battle.province)
                result.turns.append(
                    TurnLog(turn=turn, text=text, battles=scan.battles, game_over=game_over)
                )
                if verbose:
                    status = f"{len(scan.battles)} battle(s)" if scan.battles else "no battle"
                    extra = " | GAME OVER" if game_over else ""
                    print(f"  {game} turn {turn}: {status}{extra}", flush=True)
                if scan.battles or game_over:
                    break
        except (RunnerError, OSError) as error:
            result.error = str(error)
            if verbose:
                print(f"  {game}: {error}", flush=True)
        results.append(result)

    _dump_logs(results)
    return results


def _dump_logs(results: list[RunResult]) -> None:
    logs = config.ensure_output_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for result in results:
        for turn in result.turns:
            path = logs / f"{result.game}_turn{turn.turn}.txt"
            with path.open("w", encoding="utf-8", errors="replace") as handle:
                handle.write(turn.text)
            owners = {b.province: b.province_owner for b in turn.battles if b.province_owner is not None}
            if turn.battles:
                # A log alone cannot establish who held the land after hosting.
                path.with_suffix(".owners.json").write_text(json.dumps({
                    "log_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "owners": owners
                }), encoding="utf-8")


def restore_owners(path, battles):
    """Read only snapshots bound to this exact CLI log. Older logs have none."""
    try:
        data = json.loads(path.with_suffix(".owners.json").read_bytes())
        if data["log_sha256"] != hashlib.sha256(path.read_bytes()).hexdigest():
            return
        for battle in battles:
            owner = data["owners"].get(str(battle.province))
            if battlelog.valid_nation(owner):
                battle.province_owner = owner
    except (OSError, KeyError, TypeError, AttributeError, ValueError):
        return


def clean(game_prefix: str) -> int:
    """Remove only unchanged simulation clones. Prefixes alone prove nothing."""
    removed = 0
    for path in config.saved_games_dir().iterdir():
        if (path.is_dir() and path.name.startswith(game_prefix + "_")
                and generated.matches(path, ("clone",))):
            generated.discard(path, "clone")
            removed += 1
    return removed
