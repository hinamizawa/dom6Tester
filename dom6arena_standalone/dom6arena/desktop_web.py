"""Local browser UI for the Windows and macOS desktop runner."""
from __future__ import annotations

from collections import deque
from functools import lru_cache
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
import json
import os
from pathlib import Path
import plistlib
import secrets
import signal
import struct
import subprocess
import sys
import tempfile
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import config, desktop_backup, roster, test_library, turn_archive
from .desktop_backend import checked_output, compatible_sources, load
from .desktop_process import command, start_backend
from .session import RunLog, Tabs, diagnostic

PROJECT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).with_name("desktop_web")
FLAGS = STATIC / "flags"
WORKSPACE = PROJECT.parent.parent
SETTINGS_PATH = PROJECT / "desktop_settings.json"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
    "metrics.js": ("metrics.js", "text/javascript; charset=utf-8"),
    "combat-metrics.js": ("combat-metrics.js", "text/javascript; charset=utf-8"),
    "workbench.css": ("workbench.css", "text/css; charset=utf-8"),
    "library.js": ("library.js", "text/javascript; charset=utf-8"),
    "library.css": ("library.css", "text/css; charset=utf-8"),
    "tests-library.js": ("tests-library.js", "text/javascript; charset=utf-8"),
    "tests-library.css": ("tests-library.css", "text/css; charset=utf-8"),
    "reuse.js": ("reuse.js", "text/javascript; charset=utf-8"),
    "retest.js": ("retest.js", "text/javascript; charset=utf-8"),
    "research-points.js": ("research-points.js", "text/javascript; charset=utf-8"),
    "research.js": ("research.js", "text/javascript; charset=utf-8"),
    "map-tools.js": ("map-tools.js", "text/javascript; charset=utf-8"),
    "research.css": ("research.css", "text/css; charset=utf-8"),
    "roster.css": ("roster.css", "text/css; charset=utf-8"),
    "options.js": ("options.js", "text/javascript; charset=utf-8"),
    "roster.js": ("roster.js", "text/javascript; charset=utf-8"),
    "strategy.js": ("strategy.js", "text/javascript; charset=utf-8"),
    "analysis.js": ("analysis.js", "text/javascript; charset=utf-8"),
    "order-comparison.js": ("order-comparison.js", "text/javascript; charset=utf-8"),
    "analysis.css": ("analysis.css", "text/css; charset=utf-8"),
    "equipment.js": ("equipment.js", "text/javascript; charset=utf-8"),
    "views.js": ("views.js", "text/javascript; charset=utf-8"),
    "forest.jpg": ("forest.jpg", "image/jpeg"),
    "app.css": ("app.css", "text/css; charset=utf-8"),
}
PATH_FIELDS = ("root", "engine", "output")
for asset in ("world.js", "battle-effects.js", "world.css"):
    ASSETS[asset] = (asset, ("text/css" if asset.endswith(".css") else "text/javascript") + "; charset=utf-8")
ASSETS.update({"order-ledger.js": ("order-ledger.js", "text/javascript; charset=utf-8"),
               "turn-orders.js": ("turn-orders.js", "text/javascript; charset=utf-8"),
               "marches.js": ("marches.js", "text/javascript; charset=utf-8"),
               "turn-orders.css": ("turn-orders.css", "text/css; charset=utf-8")})
ASSETS["geography.js"] = ("geography.js", "text/javascript; charset=utf-8")
ASSETS["geography.css"] = ("geography.css", "text/css; charset=utf-8")
ASSETS["map-analysis.js"] = ("map-analysis.js", "text/javascript; charset=utf-8")
ASSETS["navigation.js"] = ("navigation.js", "text/javascript; charset=utf-8")
ASSETS["custom.js"] = ("custom.js", "text/javascript; charset=utf-8")
ASSETS["deployment-board.js"] = ("deployment-board.js", "text/javascript; charset=utf-8")
ASSETS["arena-design"] = ("arena-design.html", "text/html; charset=utf-8")
ASSETS["arena-design.css"] = ("arena-design.css", "text/css; charset=utf-8")
ASSETS["arena-design.js"] = ("arena-design.js", "text/javascript; charset=utf-8")
ASSETS["lab-independents.js"] = ("lab-independents.js", "text/javascript; charset=utf-8")
ASSETS["script-check.js"] = ("script-check.js", "text/javascript; charset=utf-8")
ASSETS["custom.css"] = ("custom.css", "text/css; charset=utf-8")
for filename in ("turn-intel.js", "turn-intel.css", "siege.js", "fort-battle.js", "terrain.js", "cartography.js", "studio.js", "studio.css",
                 "field-guide.css", "independent_rules.js", "independent_scout.js",
                 "independent.json", "guide-filters.js", "field-guide.js", "muster.js", "session.js"):
    mime = {".css": "text/css", ".js": "text/javascript", ".json": "application/json"}
    ASSETS[filename] = (filename, mime[Path(filename).suffix] + "; charset=utf-8")


def entered_path(value):
    return Path(os.path.expandvars(value.strip().strip('"'))).expanduser().resolve()


def workspace_tools():
    try:
        value = json.loads((WORKSPACE / "tools.local.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def default_save_root(local):
    standard = config.saved_games_dir()
    candidates = []
    if directory := os.getenv("DOM6_SAVE"):
        candidates.append(entered_path(directory))
    for name in ("DOM6_APPDATA", "DOM6_CONF"):
        if directory := os.getenv(name):
            candidates.append(entered_path(directory) / "savedgames")
    if isinstance(local.get("savedGamesRoot"), str) and local["savedGamesRoot"]:
        candidates.append(entered_path(local["savedGamesRoot"]))
    return next((path for path in candidates if path.is_dir()), standard)


def save_root(path):
    """Accept the savedgames directory, the game data directory, or one game."""
    if not path.is_dir():
        raise ValueError(f"存档目录不存在：{path}")
    if (path / "savedgames").is_dir():
        return path / "savedgames", ""
    if any(file.is_file() for file in path.glob("*.trn")):
        return path.parent, path.name
    return path, ""


def engine_file(path):
    if sys.platform == "darwin" and path.suffix.lower() == ".app" and path.is_dir():
        try:
            with (path / "Contents" / "Info.plist").open("rb") as file:
                name = plistlib.load(file)["CFBundleExecutable"]
        except (OSError, KeyError, plistlib.InvalidFileException):
            raise ValueError(f"无法读取应用程序的可执行文件：{path}") from None
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError(f"找不到应用程序的可执行文件：{path}")
        path = path / "Contents" / "MacOS" / name
    elif path.is_dir():
        path = path / config.EXE_NAME
    if sys.platform == "win32" and path.suffix.lower() != ".exe":
        raise ValueError(f"请选择 Dominions 6 的 .exe 文件或安装目录：{path}")
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"请选择可执行的 Dominions 6 游戏程序：{path}")
    return path


def default_engine(local):
    candidates = [entered_path(value) for value in (os.getenv("DOM6_DIR"), local.get("gameExecutable"))
                  if isinstance(value, str) and value]
    candidates.append(WORKSPACE / "Dominions6")
    try:
        candidates.append(config.game_executable())
    except FileNotFoundError:
        pass
    if sys.platform == "darwin":
        steam = Path.home() / "Library/Application Support/Steam/steamapps/common/Dominions6"
        candidates.extend(steam.glob("*.app"))
    for candidate in candidates:
        try:
            return str(engine_file(candidate))
        except ValueError:
            continue
    return ""


def web_defaults():
    """Expose only the portable Web defaults, without engine or local save paths."""
    try:
        preferences = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8-sig"))
        settings = preferences.get("web_defaults", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(settings, dict):
        return {}
    result = {side: {k: values.get(k) is not False for k in ("xp", "health", "hero")}
              for side in ("player", "enemy") if isinstance(values := settings.get(side), dict)}
    for side in result:
        result[side]["gear_hp"] = settings[side].get("gear_hp") is True
    if settings.get("retention") in ("all", "reports_only", "typical", "representative"):
        result["retention"] = settings["retention"]
    if settings.get("battlefield") in ("manual", "auto"):
        result["battlefield"] = settings["battlefield"]
    result["journal"] = settings.get("journal") is True
    result["script_warnings"] = settings.get("script_warnings") is not False
    if type(settings.get("lab_trials")) is int and 1 <= settings["lab_trials"] <= 500:
        result["lab_trials"] = settings["lab_trials"]
    if settings.get("lab_paths") in ("batch", "trial"):
        result["lab_paths"] = settings["lab_paths"]
    if settings.get("map_wrap") in ("repeat", "map", "single"):
        result["map_wrap"] = settings["map_wrap"]
    if settings.get("model_density") in (4, 8, 16):
        result["model_density"] = settings["model_density"]
    if settings.get("research_view") in ("levels", "queue"):
        result["research_view"] = settings["research_view"]
    result["campaign_home"] = settings.get("campaign_home") is not False
    result["mute_game_windows"] = preferences.get("mute_game_windows") is not False
    result["nation_borders"] = settings.get("nation_borders") is not False
    for key in ("march_arrows", "compact_navigation", "map_statistics", "inherit_thrones"):
        result[key] = settings.get(key) is not False
    if settings.get("global_source") in ("player", "enemy", "none"):
        result["global_source"] = settings["global_source"]
    deadline = settings.get("siege_deadline")
    if type(deadline) is int and 1 <= deadline <= 99999999:
        result["siege_deadline"] = deadline
    if settings.get("storm_retreat") in ("arena", "none"):
        result["storm_retreat"] = settings["storm_retreat"]
    for option in ("keep_opening", "compress_replays"):
        result[option] = settings.get(option) is True
    return result


def native_picker_available():
    return sys.platform == "darwin" or (sys.platform == "win32" and find_spec("tkinter") is not None)


def pick_path(kind, initial):
    if kind not in (*PATH_FIELDS, "turn", "turns", "folder", "library", "destination") or not isinstance(initial, str):
        raise ValueError("无效的路径设置")
    initial = entered_path(initial) if initial else Path.home()
    folder = next((path for path in (initial, *initial.parents) if path.is_dir()), Path.home())
    if sys.platform == "darwin":
        script = Path(__file__).with_name("desktop_pick_path.js")
        argv = ["/usr/bin/osascript", "-l", "JavaScript", str(script), kind, str(folder)]
    elif native_picker_available():
        argv = [sys.executable, "-B", "-X", "utf8", "-m", "dom6arena.desktop_pick_path", kind, str(folder)]
    else:
        raise ValueError("当前平台未提供系统路径选择器")
    process = subprocess.run(argv, cwd=PROJECT, capture_output=True, encoding="utf-8", errors="replace")
    if process.returncode:
        raise ValueError(f"无法打开系统选择器。也可直接填写路径。{process.stderr.strip()}")
    result = process.stdout.removesuffix("\n")
    if kind == "turns":
        return {"paths": json.loads(result) if result else []}
    if not result:
        return {"path": None}
    path = Path(result)
    preferred = ""
    if kind == "root":
        path, preferred = save_root(path)
    elif kind == "engine":
        path = engine_file(path)
    return {"path": str(path), "preferred": preferred}


@lru_cache(maxsize=4)
def read_battle_detail(path, stamp):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


@lru_cache(maxsize=3)
def read_battle_log(path, stamp, expected=None):
    with gzip.open(path, "rb") as file:
        raw = file.read()
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("主机日志与建立索引时的内容不符, 请检查文件")
    return raw.decode("utf-8").split("\n")


class Job:
    def __init__(self, request, output, *, action="run"):
        self.events = deque()
        self.log = RunLog()
        self.lock = Lock()
        self.directory = None
        self.done = False
        self.cancelled = False
        self.lab = action == "lab"
        output.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", dir=output, delete=False, encoding="utf-8") as handle:
            json.dump(request, handle, ensure_ascii=False)
            self.path = Path(handle.name)
        try:
            self.process, self.group = start_backend(action, self.path, output, cwd=PROJECT, new_session=True,
                                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError:
            self.path.unlink()
            raise
        self.reader = Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        with self.process.stdout as stream:
            for raw in stream:
                line = raw.decode("utf-8", errors="replace")
                try:
                    event = json.loads(line)
                except ValueError:
                    event = {"line": line.rstrip()}
                with self.lock:
                    if event.get("job"):
                        self.directory = Path(event["job"])
                    self.events.append(event)
                    self.log.record(event, self.directory)
        code = self.process.wait()
        try:
            self.path.unlink(missing_ok=True)
            if self.lab:
                self.path.with_suffix(".stop").unlink(missing_ok=True)
        finally:
            with self.lock:
                if self.group is not None:
                    self.group.close()
                self.done = True
                self.events.append({"exit": code, "cancelled": self.cancelled})
                self.log.record(self.events[-1], self.directory)

    def snapshot(self, offset):
        with self.lock:
            return {"events": list(self.events)[offset:], "offset": len(self.events), "done": self.done}

    def stop(self):
        with self.lock:
            active = self.process.poll() is None
            self.cancelled = self.cancelled or active
            if self.lab:
                # Let in-flight workers publish and release their isolated worlds.
                if active:
                    self.path.with_suffix(".stop").touch(exist_ok=True)
                return
            if self.group is not None:
                self.group.close()
            elif active:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass


class DesktopServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, default_game, settings_path=SETTINGS_PATH):
        self.token = secrets.token_urlsafe(24)
        self.game = default_game
        self.turns = {}
        self.export_preview = None
        self.default_data = config.appdata_dir().absolute()
        self.job = None
        self.tabs = Tabs()
        self.viewers = []
        self.state_lock = Lock()
        self.picker_lock = Lock()
        self.settings_path = settings_path
        local = workspace_tools()
        self.default_root = str(default_save_root(local))
        output_root = (WORKSPACE / "build" / "Dom6Tester"
                       if "maxParallelBattleInstances" in local else PROJECT)
        defaults = {"root": self.default_root, "engine": default_engine(local),
                    "library": str(turn_archive.default_root()), "close_tabs": "off",
                    "output": os.getenv("DOM6_DESKTOP_OUTPUT", str(output_root / "arena_runs")), "preferred": ""}
        try:
            stored = json.loads(load(settings_path))
        except (OSError, ValueError):
            stored = {}
        self.paths = {key: stored[key] if isinstance(stored, dict) and isinstance(stored.get(key), str) else value
                      for key, value in defaults.items()}
        super().__init__(("127.0.0.1", 0), Handler)

    def busy(self):
        from . import studio
        with self.state_lock:
            self.viewers = [process for process in self.viewers if process.poll() is None]
            return bool(self.viewers or (self.job and not self.job.done) or self.picker_lock.locked() or studio.busy(self))

    def service_actions(self):
        if self.paths.get("close_tabs") == "on" and self.tabs.ready() and not self.busy():
            Thread(target=self.shutdown, daemon=True).start()

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"

    def apply_paths(self, values):
        if any(not isinstance(values.get(key), str) for key in PATH_FIELDS):
            raise ValueError("无效的路径设置")
        root, preferred = save_root(entered_path(values["root"]))
        engine = str(engine_file(entered_path(values["engine"]))) if values["engine"] else ""
        output = entered_path(values["output"])
        if engine:
            output = checked_output(output, root, Path(engine))
        if output.exists() and not output.is_dir():
            raise ValueError(f"请选择输出目录：{output}")
        if not preferred and isinstance(values.get("preferred"), str):
            preferred = values["preferred"]
        archive = values.get("library", self.paths["library"])
        if not isinstance(archive, str) or not archive.strip():
            raise ValueError("请选择回合档案目录，原始回合必须归档")
        library = turn_archive.validate_root(entered_path(archive), saves=root, output=output, engine=engine)
        result = {"root": str(root), "engine": engine, "output": str(output), "preferred": preferred,
                  "library": str(library), "close_tabs": "on" if values.get("close_tabs") == "on" else "off"}
        with self.state_lock:
            pending = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", dir=self.settings_path.parent, delete=False,
                                                 encoding="utf-8") as handle:
                    pending = Path(handle.name)
                    json.dump(result, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                pending.replace(self.settings_path)
            finally:
                if pending is not None:
                    pending.unlink(missing_ok=True)
            self.paths = result
            self.export_preview = None
        return result

    def library(self):
        return turn_archive.validate_root(entered_path(self.paths["library"]), saves=self.paths["root"],
                                          output=self.paths["output"], engine=self.paths["engine"])

    def engine_args(self):
        args = ("--engine", self.paths["engine"]) if self.paths["engine"] else ()
        return (*args, "--library", self.library())


def checked_picks(info, picks):
    seen = set()
    for pick in picks:
        province = pick["province"]
        identity = (province, pick.get("kind"), pick.get("seq"), pick.get("copy"), pick.get("phase"))
        if identity in seen or (pick["kind"] != "custom" and
                                not any(p["first"] <= province <= p["last"] for p in info["planes"])):
            raise ValueError("所选省份无效")
        seen.add(identity)
        if not isinstance(pick.get("excluded", []), list) or not all(isinstance(k, str) for k in pick.get("excluded", [])):
            raise ValueError("移除名单无效")
        if not isinstance(pick.get("rosterHash", ""), str):
            raise ValueError("参战名单无效")
        if pick.get("phase") not in ("before", "after"):
            raise ValueError("战报时间无效")
        land = info["provinces"].get(str(province), {})
        if pick["kind"] == "custom":
            from . import custom_units
            custom_units.validate(pick)
        elif pick["kind"] == "battle":
            matches = [r for r in info["reports"].get(str(province), [])
                       if all(r[k] == pick.get(k) for k in ("seq", "seed", "copy", "nation"))]
            if not matches or (pick["phase"] == "after" and not matches[0]["counts"][1]):
                raise ValueError("所选回合没有匹配的战报或战后部队")
        elif pick["kind"] == "own":
            if pick["nation"] != info["nation"] or not land.get("own_units"):
                raise ValueError("当前回合没有该国部队")
        elif pick["kind"] == "observed":
            if not land.get("observed", {}).get(str(pick["nation"])):
                raise ValueError("该省没有所选国家的当前单位记录")
        elif pick["kind"] != "scout" or not land.get("scout"):
            raise ValueError("当前回合没有该侦察记录")
    return picks


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        tabs = self.server.tabs
        with tabs.lock:
            tabs.requests += 1
        try:
            super().handle()
        finally:
            with tabs.lock:
                tabs.requests -= 1

    def load_turn(self, path, archive=False, keep=None):
        if path.suffix.lower() != ".trn" or not path.is_file():
            raise ValueError("请选择已有的 .trn 回合文件")
        child = subprocess.run(command("inspect", path, *self.server.engine_args()), cwd=PROJECT,
                               encoding="utf-8", errors="replace", capture_output=True, timeout=60)
        if child.returncode:
            raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取存档失败")
        info = dict(json.loads(child.stdout), archive=archive or turn_archive.is_archived(path), filename=path.name)
        token = secrets.token_urlsafe(12)
        with self.server.state_lock:
            self.server.turns[token] = (path, info)
            retained = set((keep or "").split(","))
            while len(self.server.turns) > 24:
                old = next((k for k in self.server.turns if k not in retained and k != token), None)
                if old is None:
                    break  # keep every selected turn until the user removes it
                self.server.turns.pop(old)
        return {**info, "id": token}

    def inspect_turn(self, path, archive=False, keep=None):
        self.reply(self.load_turn(path, archive, keep))

    def batch(self, batch, *, allow_active=False):
        current = self.server.job
        active = current and current.directory
        output = entered_path(self.server.paths["output"])
        if active and (batch is None or (batch == active.name and active.parent == output)):
            if not current.done and not allow_active:
                raise ValueError("请等待本批测试结束")
            return test_library.directory(active.parent, active.name)
        return test_library.directory(output, batch)

    def reuse(self, data, *, latest=False):
        job = self.batch(data["batch"])
        settings = test_library.describe(job)["settings"]
        engine = self.server.paths["engine"]
        paths, warnings = test_library.source_files(job, settings, self.server.library(),
                                                    Path(engine) if engine else None,
                                                    entered_path(self.server.paths["root"]))
        loaded = {}
        keep = data.get("keep", "")
        expected = settings.get("signature")
        for path in dict.fromkeys(paths):
            source = self.load_turn(path, archive=True, keep=keep)
            if source.get("map_error"):
                raise ValueError(f"{path.name} 缺少地图或 Mod，请补齐依赖后重新导入原回合")
            if expected:
                compatible_sources(expected, source["signature"], opponents=path != paths[0])
            keep += "," + source["id"]
            loaded[path] = source
        extra = {}
        if latest:
            from . import retest
            root, _ = save_root(entered_path(self.server.paths["root"]))
            extra["live"] = retest.prepare(self, data, settings, paths, loaded, keep, root)
            # The usual archive-only warning is replaced by a live hash comparison.
            warnings = []
            loaded = {path: {"id": source["id"]} for path, source in loaded.items()}
        # The editor can reuse scenario values, never saved commands, paths or an engine.
        for key in ("engine", "source_turn", "enemy_source_turn", "archives", "library", "additional_sources"):
            settings.pop(key, None)
        self.reply(dict(settings=settings, sources=[loaded[p] for p in paths], warnings=warnings, **extra))

    def export_trial(self, action, data):
        if action == "test-plan":
            with self.server.state_lock:
                self.server.export_preview = None
        job = self.batch(data.get("batch"))
        _, row = test_library.find(job, data["game"], playable=True)
        if data.get("main") is True:
            destination = self.server.default_data
        else:
            destination = Path(data["destination"]).expanduser()
            if destination.resolve() == self.server.default_data.resolve():
                raise ValueError("请明确选择导出到游戏数据目录，再预览将要写入的文件")
        library = self.server.library()
        args = (job, row, destination, data["name"])
        # Bind the confirmation to this server session and the exact preview.
        if action == "test-plan":
            result = desktop_backup.plan(*args, library=library)
            with self.server.state_lock:
                self.server.export_preview = None if result["conflicts"] else result["fingerprint"]
        else:
            with self.server.state_lock:
                fingerprint = self.server.export_preview
                if not fingerprint or fingerprint != data.get("fingerprint"):
                    raise ValueError("请先预览目标目录和文件，再确认导出")
                self.server.export_preview = None
            result = desktop_backup.export(*args, library=library, fingerprint=fingerprint)
        self.reply(result)

    def sources(self, data):
        with self.server.state_lock:
            try:
                left = self.server.turns[data["id"]]
                right = self.server.turns[data.get("enemy_id", data["id"])]
            except KeyError:
                raise ValueError("回合选择已过期，请重新读取") from None
        if left[1].get("map_error") or right[1].get("map_error"):
            raise ValueError("可查看科研和档案战报. 如需取兵, 请补齐地图和 Mod 后重新载入")
        compatible_sources(left[1]["signature"], right[1]["signature"], opponents=True)
        if left[0] == right[0] and left[1]["turn_hash"] != right[1]["turn_hash"]:
            raise ValueError("同一路径的回合已被改写，请重新读取或选择独立的历史文件")
        return {"player": left, "enemy": right}

    def selection(self, data, sides):
        """Resolve browser tokens only. Never accept a staged filename from a pick."""
        primary = self.sources(data)
        sources = list(primary.values())
        for side, (main, info) in primary.items():
            scouts = set()
            groups = {}
            for pick in sides[side]:
                for key in list(pick):
                    if key.startswith("_"):
                        del pick[key]
                token = pick.pop("sourceId", None)
                if token:
                    with self.server.state_lock:
                        if token not in self.server.turns:
                            raise ValueError("选择的历史回合已过期，请重新载入")
                        path, meta = self.server.turns[token]
                else:
                    path, meta = main, info
                if meta.get("map_error"):
                    raise ValueError("缺少地图或 Mod 的历史回合可查看科研和档案战报, 无法取兵")
                compatible_sources(info["signature"], meta["signature"])
                index = next((i for i, (p, _) in enumerate(sources) if p == path), len(sources))
                if index == len(sources):
                    sources.append((path, meta))
                elif sources[index][1]["turn_hash"] != meta["turn_hash"]:
                    raise ValueError("同一路径的回合已被改写，请重新读取或选择独立的历史文件")
                pick.update(file_index=index, turn=meta["turn"], observer=meta["nation"])
                groups.setdefault(index, []).append(pick)
                if pick["kind"] == "scout":
                    if pick["province"] in scouts:
                        raise ValueError("同一省份只能使用一份侦察估计，请先移除旧估计")
                    scouts.add(pick["province"])
            for index, selected in groups.items():
                checked_picks(sources[index][1], selected)
        return sources

    def deployment(self, source, side, picks, attacker, use_orders, describe=False, *, god=None, refresh=False,
                   siege=False, province=None, siege_water=False, ledger=False, ledger_fort=None, custom_catalog=False):
        path, info = source
        query = {"hash": info["turn_hash"], "attacker": attacker, "use_orders": use_orders,
                 "planes": [(p["first"], p["last"]) for p in info["planes"]], "player": [], "enemy": []}
        query[side] = picks
        if custom_catalog:
            query["custom_catalog"] = True
        if ledger:
            query["ledger"] = True
            if ledger_fort is not None:
                land = info["provinces"].get(str(ledger_fort), {})
                if type(ledger_fort) is not int or not land.get("fort") or land.get("hidden"):
                    raise ValueError("请先选择有要塞资料的省份")
                query["ledger_fort"] = ledger_fort
                query["ledger_water"] = bool(int(str(land.get("terrain_bits") or 0), 0) & 4 or
                                             {"sea", "deep"}.intersection((land.get("terrain") or "").split("+")))
        if province is not None:
            land = info["provinces"].get(str(province), {})
            if type(province) is not int or not land.get("fort") or land.get("hidden"):
                raise ValueError("请在地图上选择有要塞记录的省份")
            holder = land["fort"].get("owner")
            capital = next((int(n) for n, p in info["provinces"].items()
                            if holder and p.get("capital", {}).get("nation") == holder), None)
            query["map_siege"] = dict(province=province, land=land, observer=info["nation"],
                                      capital=capital == province if capital else None,
                                      library=str(self.server.library()) if info.get("archived") else None)
        elif refresh:
            query["refresh"] = info["nation"]
        elif god is not None:
            query["god"] = god
            query["side"] = side
        elif describe:
            query["describe"] = picks[0]
        if siege:
            query["siege"] = True
            query["siege_water"] = siege_water
        child = subprocess.run(command("preview", path, *self.server.engine_args()), cwd=PROJECT,
                               encoding="utf-8", errors="replace", input=json.dumps(query),
                               capture_output=True, timeout=90)
        if child.returncode:
            raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取布阵失败")
        return json.loads(child.stdout)

    def check_attack(self, request, sources):
        if request["mode"] == "prebattle":
            return None
        side = request["attacker"]
        if side not in ("player", "enemy"):
            raise ValueError("进攻方无效")
        army = request[side]
        if army.get("pretender"):
            return None
        # Read the same ordered sources as the roster editor. Description
        # checks the original fingerprint, including pending player orders.
        rosters, ordered = [], set()
        for i, pick in enumerate(army["picks"]):
            index = pick["file_index"]
            orders = side == "player" and index == 0 and not sources[0][1]["archive"]
            result = self.deployment(sources[index], side, [pick], side, orders, describe=True)
            if result.get("with_orders"):
                ordered.add(i)
            rosters.append(result["units"])
        return roster.attack_issue(army, rosters, ordered=ordered)

    def preview(self, data):
        if data["attacker"] not in ("player", "enemy"):
            raise ValueError("进攻方无效")
        sources = self.selection(data, data)
        extra = {}
        if data.get("siege") is True:
            extra = {"siege": True, "siege_water": data.get("siege_water") is True}
        result = {"stale_orders": False}
        for side in ("player", "enemy"):
            picks = data[side]
            result[side] = []
            chosen = data.get("pretenders", {}).get(side)
            if chosen is not None:
                if not isinstance(chosen, dict) or type(chosen.get("uid")) is not int:
                    raise ValueError("神明选择无效")
                primary = sources[0 if side == "player" else 1]
                response = self.deployment(primary, side, [], data["attacker"],
                                           side == "player" and not primary[1]["archive"], god=chosen, **extra)
                god_type = response.get("god_type")
                result[side].extend(dict(group, turn=primary[1]["turn"]) for group in response[side])
                result["stale_orders"] |= response["stale_orders"]
            def inspect_group(group, describe=False):
                index = group[0]["file_index"]
                orders = side == "player" and index == 0 and not sources[0][1]["archive"]
                return self.deployment(sources[index], side, group, data["attacker"], orders, describe, **extra)

            if len(picks) > 1:
                descriptions = [inspect_group([p], True) for p in picks]
                rows = [d["units"] for d in descriptions]
                ordered = {i for i, d in enumerate(descriptions) if d.get("with_orders")}
                dropped = roster.exclusions(picks, rows, [p["turn"] for p in picks], ordered=ordered)
                for pick, keys in zip(picks, dropped):
                    pick["excluded"] = sorted(keys)
                for custom in (p for p in picks if p["kind"] == "custom"):
                    from . import custom_units
                    custom["_captains"] = custom_units.preview_captains(
                        picks, rows, dropped, sources,
                        god=(chosen["uid"], god_type) if chosen is not None else None,
                        primary=primary[0] if chosen is not None else None)
            for pick_index, pick in enumerate(picks):
                if chosen is not None:
                    pick["_god_uid"] = chosen["uid"]
                    if god_type is not None:
                        pick["_god_type"] = god_type
                    pick["_god_current"] = (sources[pick["file_index"]][0] == primary[0]
                                            and pick["kind"] != "battle")
                response = inspect_group([pick])
                result[side].extend(dict(group, turn=pick["turn"], pick=pick_index) for group in response[side])
                result["stale_orders"] |= response["stale_orders"]
        return result

    def log_message(self, _format, *_args):
        return

    def reply(self, value, kind="application/json; charset=utf-8", code=200, attachment=None):
        data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def failure(self, error, code=400):
        self.reply({"error": str(error), "diagnostic": diagnostic(error)}, code=code)

    def route(self):
        parsed = urlsplit(self.path)
        prefix = "/" + self.server.token + "/"
        if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or not parsed.path.startswith(prefix)):
            self.failure("页面已失效，请重新打开启动器。", 404)
            return None, {}
        return parsed.path[len(prefix):], parse_qs(parsed.query)

    def read_battle(self, action, args):
        game = args["game"][0]
        directory = self.batch(args.get("batch", [None])[0], allow_active=True)
        settings, trial = test_library.find(directory, game)
        details, logs = test_library.files(directory, game)
        if action == "battle-log":
            self.reply(logs.read_bytes(), "application/gzip", attachment=logs.name)
            return
        detail = read_battle_detail(details, details.stat().st_mtime_ns) if details.is_file() else {}
        from . import combat_review, tracking
        if detail.get("battle") and not tracking.matches_trial(detail, trial):
            raise ValueError("战斗详情与本场不一致")
        if trial.get("retained") is not False and (not detail.get("participants") or any(
                p.get("commander") and p.get("starting") and p.get("script") is None
                for p in detail["participants"])):
            from . import report_recovery
            try:
                log = ("\n".join(read_battle_log(logs, logs.stat().st_mtime_ns, detail.get("log_sha256")))
                       if logs.is_file() else "")
                detail = report_recovery.recover(directory, trial, settings, detail, log)
            except (ValueError, KeyError, IndexError, TypeError, OSError, EOFError, struct.error) as exc:
                if not detail:
                    raise ValueError(f"缺少战斗详情，无法从回放恢复 ({exc})") from exc
        if not detail:
            raise ValueError("没有可恢复的战斗详情")
        if action == "battle-journal":
            journal = combat_review.checked_journal(detail, trial)
            uid = int(args["uid"][0]) if "uid" in args else None
            self.reply(combat_review.journal_page(journal, args.get("q", [""])[0], int(args.get("offset", [0])[0]),
                                                  int(args.get("level", [0])[0]), uid))
            return
        if action in ("battle-search", "battle-metrics") or (action == "battle-detail" and not detail.get("combat") and logs.is_file()):
            try:
                side = settings.get("attacker")
                if side not in ("player", "enemy") or any(k not in trial for k in ("seed", "province", "winner")):
                    raise ValueError("旧战报缺少攻守方、种子、战场或胜方, 无法核对主机原文")
                other = "player" if side == "enemy" else "enemy"
                report = dict(attacker=trial[side], defender=trial[other], seed=trial["seed"], winner=trial["winner"])
                log = "\n".join(read_battle_log(logs, logs.stat().st_mtime_ns, detail.get("log_sha256")))
                if action == "battle-metrics":
                    from . import combat_analysis
                    if detail.get("journal"):
                        journal = combat_review.checked_journal(detail, trial)
                    elif detail.get("log_matched") and tracking.matches_trial(detail, trial):
                        journal = dict(rows=[], truncated=True)
                    else:
                        raise ValueError("无法核对本场的主机记录")
                    lines, first = combat_review.block(log, report, trial["province"])
                    self.reply(combat_analysis.analyze(journal, detail["participants"], lines, first))
                    return
                if action == "battle-search":
                    lines, first = combat_review.block(log, report, trial["province"])
                    self.reply(combat_review.search(lines, first, args.get("q", [""])[0], int(args.get("offset", [0])[0])))
                    return
                # Index old reports in memory without mutating the cache or the archive.
                indexed = dict(detail, participants=[dict(row, casts=[]) for row in detail["participants"]])
                combat_review.enrich(indexed, log, report, trial["province"])
                detail = indexed
            except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError) as exc:
                if action in ("battle-search", "battle-metrics"):
                    raise
                detail = dict(detail, analysis_warning=str(exc))
        if action == "battle-detail":
            participants = []
            for row in detail["participants"]:
                metadata = {key: value for key, value in row.items() if key != "events"}
                participants.append({**metadata, "event_count": len(row["events"])})
            public = {k: v for k, v in detail.items() if k not in ("journal", "tracking", "participants")}
            if detail.get("journal"):
                try:
                    public["journal"] = combat_review.statistics(combat_review.checked_journal(detail, trial), participants)
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    public["analysis_warning"] = str(exc)
            self.reply({**public, "participants": participants})
            return

        index, offset = int(args["unit"][0]), int(args.get("offset", ["0"])[0])
        if not 0 <= index < len(detail["participants"]) or offset < 0:
            raise ValueError("日志页码或单位无效")
        timeline = detail["participants"][index]["events"]
        page = timeline[offset:offset + 100]
        raw = read_battle_log(logs, logs.stat().st_mtime_ns, detail.get("log_sha256")) if page else []
        self.reply({"total": len(timeline), "events": [
            {"line": line, "round": round_number, "kind": kind, "text": raw[line - 1].strip()}
            for line, round_number, kind in page
        ]})

    def do_GET(self):
        action, args = self.route()
        if action is None:
            return
        try:
            if action in ASSETS:
                name, kind = ASSETS[action]
                self.reply((STATIC / name).read_bytes(), kind)
            elif action == "settings":
                from .desktop_map import FORTS
                paths = self.server.paths
                self.reply({**paths, "preferred": self.server.game or paths["preferred"], "requested_game": bool(self.server.game),
                            "default_data": str(self.server.default_data),
                            "default_root": self.server.default_root, "native_picker": native_picker_available(),
                            "forest": (STATIC / "forest.jpg").is_file(), "web_defaults": web_defaults(),
                            "fort_types": {k: v[1] for k, v in FORTS.items()},
                            "setup_required": not Path(paths["root"]).is_dir() or not Path(paths["engine"]).is_file(),
                            "flags": sorted(int(path.stem) for path in FLAGS.glob("*.png")
                                            if path.stem.isascii() and path.stem.isdecimal())})
            elif action.startswith("flags/"):
                filename = action.removeprefix("flags/")
                nation, extension = os.path.splitext(filename)
                if extension != ".png" or not nation.isascii() or not nation.isdecimal():
                    return self.failure("找不到国家旗帜", 404)
                path = FLAGS / filename
                if not path.is_file():
                    return self.failure("找不到国家旗帜", 404)
                self.reply(path.read_bytes(), "image/png")
            elif action in ("tests", "test-batch"):
                job = self.server.job
                active = job.directory if job and not job.done else None
                if action == "tests":
                    result = test_library.catalog(entered_path(self.server.paths["output"]), active)
                    self.reply(dict(result, default_data=str(self.server.default_data)))
                else:
                    directory = self.batch(args["batch"][0], allow_active=True)
                    self.reply(test_library.describe(directory, active=directory == active))
            elif action == "library":
                self.reply(turn_archive.catalog(self.server.library()))
            elif action == "turn-intelligence":
                self.reply(turn_archive.intelligence(self.server.library(), args["id"][0]))
            elif action == "field-guide":
                from . import field_guide
                self.reply(field_guide.catalogue())
            elif action == "portrait":
                from . import field_guide
                self.reply(field_guide.portrait(args["kind"][0], int(args["id"][0])), "image/png")
            elif action == "library-battles":
                self.reply(turn_archive.battle_history(self.server.library(), args["id"][0]))
            elif action == "games":
                root, _ = save_root(entered_path(args["root"][0]))
                games = {}
                for folder in sorted(root.iterdir()):
                    if folder.is_dir():
                        turns = sorted(folder.glob("*.trn"), key=lambda p: (-p.stat().st_mtime, p.name))
                        if turns:
                            games[folder.name] = [p.name for p in turns]
                self.reply(games)
            elif action == "inspect":
                root, _ = save_root(entered_path(args["root"][0]))
                game, name = args["game"][0], args["turn"][0]
                if any(Path(value).name != value or value in (".", "..") for value in (game, name)):
                    raise ValueError("存档名称无效")
                path = (root / game / name).resolve()
                self.inspect_turn(path, keep=args.get("keep", [None])[0])
            elif action == "plane":
                from .desktop_map import Plane, TERRAIN, terrain_types

                _, info = self.server.turns[args["id"][0]]
                entry = info["planes"][int(args["index"][0])]
                relief = args.get("relief") == ["1"]
                plane = Plane.read(entry["image"], entry["first"], entry["map"], relief=relief)
                layers = [plane.pixels]
                if plane.heights is not None:
                    layers.append(plane.heights)
                if sys.byteorder != "little":
                    for layer in layers:
                        layer.byteswap()
                import struct
                # Counts and offsets come from Plane.read, which validates every anchor.
                header = json.dumps({"width": plane.width, "height": plane.height, "first": plane.first,
                                     "wrap": plane.wrap,
                                     "relief": relief, "terrain": {kind: (label, color)
                                                 for kind, (_, label, color) in TERRAIN.items()},
                                     "anchors": [(x, y, terrain_types(mask))
                                                 for x, y, mask in plane.anchors]}).encode()
                self.reply(b"".join([struct.pack("<I", len(header)), header, *layers]),
                           "application/octet-stream")
            elif action == "progress":
                job = self.server.job
                self.reply(job.snapshot(int(args.get("offset", ["0"])[0])) if job
                           else {"events": [], "offset": 0, "done": True})
            elif action == "run-log":
                if "batch" in args:
                    path = self.batch(args["batch"][0], allow_active=True) / "run.log"
                    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
                        raise ValueError("本批没有可用运行日志")
                    self.reply(path.read_text(encoding="utf8").splitlines())
                else:
                    job = self.server.job
                    self.reply(list(job.log.lines) if job else [])
            elif action == "tracking":
                from . import tracking
                self.reply(tracking.summarize(self.batch(args.get("batch", [None])[0], allow_active=True),
                                              commander_fates=args.get("commander_fates") == ["1"]))
            elif action in ("battle-detail", "battle-events", "battle-log", "battle-search", "battle-journal", "battle-metrics"):
                self.read_battle(action, args)
            else:
                self.failure("未知操作", 404)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, EOFError, subprocess.SubprocessError) as error:
            self.failure(error)

    def do_POST(self):
        action, _ = self.route()
        if action is None:
            return
        if (self.headers.get("Origin") != self.server.origin
                or self.headers.get_content_type() != "application/json"):
            self.failure("请求不来自当前 Dom6Tester 窗口", 403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(size))
            if action == "arena-design":
                from . import lab_web
                return lab_web.dispatch(self, data)
            if action == "tab":
                self.server.tabs.update(data["token"], data.get("closed") is True)
                return self.reply({"ok": True})
            if action == "settings":
                self.reply(self.server.apply_paths(data))
            elif action == "world":
                from . import world_intel
                with self.server.state_lock:
                    path, info = self.server.turns[data["id"]]
                self.reply(world_intel.inspect(path, info, self.server.library()))
            elif action == "pending-queue":
                from . import research
                with self.server.state_lock:
                    path, info = self.server.turns[data["id"]]
                if info["archive"]:
                    raise ValueError("历史回合不读取当前命令")
                self.reply(research.pending_queue(path, info["turn_hash"]))
            elif action == "refresh-guide":
                from . import field_guide
                self.reply(field_guide.refresh(self.server.paths.get("engine")))
            elif action == "studio":
                from . import studio
                self.reply(studio.dispatch(self, data))
            elif action == "test-note":
                directory = self.batch(data["batch"])
                self.server.library()  # Reject overlapping output/archive paths, including manually edited settings.
                test_library.annotate(directory, data)
                self.reply({"ok": True})
            elif action in ("plans", "groups"):
                from . import plans
                library = self.server.library()
                with self.server.state_lock:
                    result = (plans.manage if action == "plans" else plans.groups)(library, data)
                self.reply(result)
            elif action == "test-reuse":
                self.reuse(data)
            elif action == "test-latest":
                self.reuse(data, latest=True)
            elif action in ("test-plan", "test-export"):
                self.export_trial(action, data)
            elif action == "library-rebuild":
                self.reply(turn_archive.catalog(self.server.library(), rebuild=True))
            elif action == "library-import":
                engine = self.server.paths["engine"]
                self.reply(turn_archive.import_turns(self.server.library(), folder=data.get("folder"),
                                                     paths=data.get("paths"), engine=Path(engine) if engine else None))
            elif action == "library-note":
                turn_archive.annotate(self.server.library(), data["id"], data["favorite"], data["note"])
                self.reply({"ok": True})
            elif action == "archive":
                path = (turn_archive.resolve(self.server.library(), data["libraryId"])
                        if "libraryId" in data else entered_path(data["path"]))
                self.inspect_turn(path, archive=True, keep=data.get("keep"))
            elif action == "turn-costs":
                with self.server.state_lock:
                    path, info = self.server.turns[data["id"]]
                    companions = [self.server.turns[item] for item in set(data["views"])]
                self.reply(turn_archive.battle_history(self.server.library(), info["turn_hash"],
                                                      selected=path, companions=companions))
            elif action == "research":
                # Only read a previously inspected turn, with its original hash.
                with self.server.state_lock:
                    path, info = self.server.turns[data["id"]]
                child = subprocess.run(command("research", path, info["turn_hash"], *self.server.engine_args()), cwd=PROJECT,
                                       encoding="utf-8", errors="replace", capture_output=True, timeout=60)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取回放科研失败")
                self.reply(json.loads(child.stdout))
            elif action == "pick-path":
                lock = self.server.picker_lock
                if not lock.acquire(blocking=False):
                    raise ValueError("已有一个系统选择器，请先完成选择")
                try:
                    result = pick_path(data["kind"], data["initial"])
                finally:
                    lock.release()
                self.reply(result)
            elif action == "pretender":
                side = data["side"]
                if side not in ("player", "enemy") or type(data.get("nation")) is not int:
                    raise ValueError("请选择阵营和国家")
                source = self.sources({"id": data["id"]})[side]
                self.reply(self.deployment(source, side, [], "player", side == "player"
                                           and not source[1]["archive"], god=data["nation"]))
            elif action == "turn-orders":
                source = self.sources({"id": data["id"]})["player"]
                self.reply(self.deployment(source, "player", [], "player", not source[1]["archive"],
                                           ledger=True, ledger_fort=data.get("province")))
            elif action == "refresh-orders":
                source = self.sources({"id": data["id"]})["player"]
                if source[1]["archive"]:
                    raise ValueError("历史回合不读取当前命令")
                picks = checked_picks(source[1], data["picks"])
                self.reply(self.deployment(source, "player", picks, "player", True, refresh=True,
                                           ledger=data.get("ledger") is True))
            elif action == "custom-catalog":
                source = self.sources({"id": data["id"]})["player"]
                self.reply(self.deployment(source, "player", [], "player", False, custom_catalog=True))
            elif action == "roster":
                side = data["side"]
                if side not in ("player", "enemy"):
                    raise ValueError("无效阵营")
                source = self.sources({"id": data["id"]})[side]
                picks = checked_picks(source[1], [data["pick"]])
                orders = side == "player" and not source[1]["archive"]
                if orders and data.get("primaryId"):
                    primary = self.sources({"id": data["primaryId"]})["player"]
                    orders = source[0] == primary[0] and not primary[1]["archive"]
                self.reply(self.deployment(source, side, picks, "player", orders, describe=True))
            elif action == "siege":
                source = self.sources({"id": data["id"]})["player"]
                if type(data.get("province")) is not int:
                    raise ValueError("请先选择要塞")
                self.reply(self.deployment(source, "player", [], "player", False, province=data["province"]))
            elif action == "preview":
                self.reply(self.preview(data))
            elif action == "order-snapshot":
                from . import order_snapshot
                request = data["request"]
                sources = self.selection(data, {side: request[side]["picks"] for side in ("player", "enemy")})
                query = order_snapshot.query(request, sources)
                child = subprocess.run(command("preview", sources[0][0], *self.server.engine_args()), cwd=PROJECT,
                                       encoding="utf-8", errors="replace", input=json.dumps(query),
                                       capture_output=True, timeout=90)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取命令对比失败")
                self.reply(json.loads(child.stdout))
            elif action == "run":
                request = data["request"]
                request.pop("_arena_plan", None)
                request.pop("_series", None)
                sources = self.selection(data, {side: request[side]["picks"] for side in ("player", "enemy")})
                from . import plan_world
                request.pop("plan_sources", None)
                if borrowed := plan_world.borrowed(request, sources):
                    request["plan_sources"] = borrowed
                # Whether the selected units would march this month does not
                # gate a hypothetical battle. The worker reports actual movers.
                (path, info), (enemy, other) = sources[:2]
                if "retest_orders_hash" in request:
                    from . import retest
                    retest.check_current(sources[0], request["retest_orders_hash"])
                engine = engine_file(entered_path(request["engine"]))
                output = entered_path(data["output"])
                request["library"] = str(turn_archive.validate_root(self.server.library(), output=output, engine=engine))
                for source, meta in sources:
                    output = checked_output(output, source.parent if meta["archive"] else source.parent.parent, engine)
                request["additional_sources"] = [
                    {"path": str(p), "hash": m["turn_hash"], "turn": m["turn"]} for p, m in sources[2:]]
                request["engine"] = str(engine)
                request.update(turn=str(path), turn_hash=info["turn_hash"], signature=info["signature"],
                               use_orders=not info["archive"], enemy_archive=other["archive"],
                               enemy_turn=str(enemy), enemy_turn_hash=other["turn_hash"])
                with self.server.state_lock:
                    if self.server.job and not self.server.job.done:
                        raise ValueError("已有一批正在测试")
                    self.server.job = Job(request, output)
                self.reply({"started": True})
            elif action == "cancel":
                if self.server.job:
                    self.server.job.stop()
                self.reply({"ok": True})
            elif action == "open":
                game = data["game"]
                directory = self.batch(data.get("batch"), allow_active=True)
                _, row = test_library.find(directory, game, playable=True)
                current = self.server.job
                if (current and not current.done and current.directory == directory
                        and row.get("retention_reasons") == ["候选战例"]):
                    raise ValueError("典型战例尚未选定，请等待本批结束")
                engine = engine_file(entered_path(self.server.paths["engine"]))
                from .desktop_backend import open_save
                viewer = open_save(directory, game, engine)
                with self.server.state_lock:
                    self.server.viewers.append(viewer)
                self.reply({"ok": True})
            elif action == "quit":
                if self.server.busy():
                    raise ValueError("请先关闭测试回放、方案编辑或选择窗口，并完成或取消正在运行的批次")
                self.reply({"ok": True})
                Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.failure("未知操作", 404)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
            self.failure(error)


def open_frontend(url):
    if sys.platform != "darwin":
        webbrowser.open(url)
        return
    # A running Chrome can ignore --args. Give the session URL to Safari
    # once, and keep serving the printed URL even if Launch Services fails.
    try:
        subprocess.run(["/usr/bin/open", "-b", "com.apple.Safari", url], check=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        print("无法自动打开 Safari，请在浏览器中打开上面的本机地址。", file=sys.stderr, flush=True)


def serve(game="", no_browser=False):
    with DesktopServer(game) as server:
        url = f"{server.origin}/{server.token}/"
        print(f"Dom6Tester  {url}", flush=True)
        if not no_browser:
            Thread(target=open_frontend, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if server.job:
                server.job.stop()
                server.job.reader.join(timeout=5)


def main():
    # Keep the standalone launchers and the shared CLI on the same options.
    from .cli import main as cli_main
    return cli_main(["web", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
