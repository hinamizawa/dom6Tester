"""Local browser UI for the Windows and macOS desktop runner."""
from __future__ import annotations

from collections import deque
from functools import lru_cache
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
import json
import os
from pathlib import Path
import plistlib
import secrets
import signal
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread, Timer
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import config
from .desktop_backend import checked_output, load
from .desktop_process import command, start_backend

PROJECT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).with_name("desktop_web")
FLAGS = STATIC / "flags"
WORKSPACE = PROJECT.parent.parent
SETTINGS_PATH = PROJECT / "desktop_settings.json"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "views.js": ("views.js", "text/javascript; charset=utf-8"),
    "forest.jpg": ("forest.jpg", "image/jpeg"),
    "app.css": ("app.css", "text/css; charset=utf-8"),
}
PATH_FIELDS = ("root", "engine", "output")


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


def native_picker_available():
    return sys.platform == "darwin" or (sys.platform == "win32" and find_spec("tkinter") is not None)


def pick_path(kind, initial):
    if not isinstance(kind, str) or kind not in PATH_FIELDS or not isinstance(initial, str):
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
def read_battle_detail(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


@lru_cache(maxsize=3)
def read_battle_log(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return file.read().split("\n")


class Job:
    def __init__(self, request, output):
        self.events = deque()
        self.lock = Lock()
        self.directory = None
        self.done = False
        self.cancelled = False
        output.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", dir=output, delete=False, encoding="utf-8") as handle:
            json.dump(request, handle, ensure_ascii=False)
            self.path = Path(handle.name)
        try:
            self.process, self.group = start_backend("run", self.path, output, cwd=PROJECT, new_session=True,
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
        code = self.process.wait()
        try:
            self.path.unlink(missing_ok=True)
        finally:
            with self.lock:
                if self.group is not None:
                    self.group.close()
                self.done = True
                self.events.append({"exit": code, "cancelled": self.cancelled})

    def snapshot(self, offset):
        with self.lock:
            return {"events": list(self.events)[offset:], "offset": len(self.events), "done": self.done}

    def stop(self):
        with self.lock:
            active = self.process.poll() is None
            self.cancelled = self.cancelled or active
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
        self.visited = Event()
        self.turns = {}
        self.job = None
        self.state_lock = Lock()
        self.picker_lock = Lock()
        self.settings_path = settings_path
        local = workspace_tools()
        self.default_root = str(default_save_root(local))
        output_root = (WORKSPACE / "build" / "Dom6Tester"
                       if "maxParallelBattleInstances" in local else PROJECT)
        defaults = {"root": self.default_root, "engine": default_engine(local),
                    "output": os.getenv("DOM6_DESKTOP_OUTPUT", str(output_root / "arena_runs")), "preferred": ""}
        try:
            stored = json.loads(load(settings_path))
        except (OSError, ValueError):
            stored = {}
        self.paths = {key: stored[key] if isinstance(stored, dict) and isinstance(stored.get(key), str) else value
                      for key, value in defaults.items()}
        super().__init__(("127.0.0.1", 0), Handler)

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
        result = {"root": str(root), "engine": engine, "output": str(output), "preferred": preferred}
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
        return result

    def engine_args(self):
        return ("--engine", self.paths["engine"]) if self.paths["engine"] else ()


class Handler(BaseHTTPRequestHandler):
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
        self.reply({"error": str(error)}, code=code)

    def route(self):
        parsed = urlsplit(self.path)
        prefix = "/" + self.server.token + "/"
        if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or not parsed.path.startswith(prefix)):
            self.failure("页面已失效，请重新打开启动器。", 404)
            return None, {}
        return parsed.path[len(prefix):], parse_qs(parsed.query)

    def read_battle(self, action, args):
        job = self.server.job
        game = args["game"][0]
        if not job or not job.directory:
            raise ValueError("找不到测试结果")
        directory = job.directory
        trial = game.removeprefix(directory.name + "_")
        if trial == game or not trial.isascii() or not trial.isdecimal():
            raise ValueError("测试场次无效")
        logs = directory / "host_logs" / f"{game}.log.gz"
        if action == "battle-log":
            self.reply(logs.read_bytes(), "application/gzip", attachment=logs.name)
            return
        detail = read_battle_detail(directory / "battle_details" / f"{game}.json.gz")
        if action == "battle-detail":
            participants = []
            for row in detail["participants"]:
                metadata = {key: value for key, value in row.items() if key != "events"}
                participants.append({**metadata, "event_count": len(row["events"])})
            self.reply({**detail, "participants": participants})
            return

        index, offset = int(args["unit"][0]), int(args.get("offset", ["0"])[0])
        if not 0 <= index < len(detail["participants"]) or offset < 0:
            raise ValueError("日志页码或单位无效")
        timeline = detail["participants"][index]["events"]
        page = timeline[offset:offset + 100]
        raw = read_battle_log(logs) if page else []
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
                if not action:
                    self.server.visited.set()
                self.reply((STATIC / name).read_bytes(), kind)
            elif action == "settings":
                paths = self.server.paths
                self.reply({**paths, "preferred": self.server.game or paths["preferred"],
                            "default_root": self.server.default_root, "native_picker": native_picker_available(),
                            "forest": (STATIC / "forest.jpg").is_file(),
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
                if not name.lower().endswith(".trn"):
                    raise ValueError("请选择回合文件")
                path = (root / game / name).resolve()
                child = subprocess.run(command("inspect", path, *self.server.engine_args()), cwd=PROJECT,
                                       encoding="utf-8", errors="replace", capture_output=True, timeout=60)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取存档失败")
                info = json.loads(child.stdout)
                token = secrets.token_urlsafe(12)
                with self.server.state_lock:
                    self.server.turns[token] = (path, info)
                    while len(self.server.turns) > 16:
                        self.server.turns.pop(next(iter(self.server.turns)))
                self.reply({**info, "id": token})
            elif action == "plane":
                from .desktop_map import Plane, TERRAIN, terrain_types

                _, info = self.server.turns[args["id"][0]]
                entry = info["planes"][int(args["index"][0])]
                plane = Plane.read(entry["image"], entry["first"], entry["map"])
                from array import array
                pixels = array("H", plane.pixels)
                if sys.byteorder != "little":
                    pixels.byteswap()
                import struct
                # Counts and offsets come from Plane.read, which validates every anchor.
                header = json.dumps({"width": plane.width, "height": plane.height, "first": plane.first,
                                     "terrain": {kind: (label, color)
                                                 for kind, (_, label, color) in TERRAIN.items()},
                                     "anchors": [(x, y, terrain_types(mask))
                                                 for x, y, mask in plane.anchors]}).encode()
                self.reply(struct.pack("<I", len(header)) + header + pixels.tobytes(),
                           "application/octet-stream")
            elif action == "progress":
                job = self.server.job
                self.reply(job.snapshot(int(args.get("offset", ["0"])[0])) if job
                           else {"events": [], "offset": 0, "done": True})
            elif action in ("battle-detail", "battle-events", "battle-log"):
                self.read_battle(action, args)
            else:
                self.failure("未知操作", 404)
        except (IndexError, KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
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
            if action == "settings":
                self.reply(self.server.apply_paths(data))
            elif action == "pick-path":
                lock = self.server.picker_lock
                if not lock.acquire(blocking=False):
                    raise ValueError("已有一个系统选择器，请先完成选择")
                try:
                    result = pick_path(data["kind"], data["initial"])
                finally:
                    lock.release()
                self.reply(result)
            elif action == "preview":
                path, info = self.server.turns[data["id"]]
                if data["attacker"] not in ("player", "enemy"):
                    raise ValueError("进攻方无效")
                query = {"hash": info["turn_hash"], "attacker": data["attacker"],
                         "planes": [(plane["first"], plane["last"]) for plane in info["planes"]]}
                for side in ("player", "enemy"):
                    picks = data[side]
                    seen = set()
                    for pick in picks:
                        province = pick["province"]
                        if province in seen or not any(a <= province <= b for a, b in query["planes"]):
                            raise ValueError("所选省份无效")
                        seen.add(province)
                        if pick.get("phase") not in ("before", "after"):
                            raise ValueError("战报时间无效")
                    query[side] = picks
                child = subprocess.run(command("preview", path, *self.server.engine_args()), cwd=PROJECT,
                                       encoding="utf-8", errors="replace", input=json.dumps(query),
                                       capture_output=True, timeout=90)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取布阵失败")
                self.reply(json.loads(child.stdout))
            elif action == "run":
                path, info = self.server.turns[data["id"]]
                request = data["request"]
                engine = engine_file(entered_path(request["engine"]))
                output = checked_output(entered_path(data["output"]), path.parent.parent, engine)
                request["engine"] = str(engine)
                request.update(turn=str(path), turn_hash=info["turn_hash"])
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
                job = self.server.job
                game = data["game"]
                if not job or not job.directory or Path(game).name != game or game in (".", ".."):
                    raise ValueError("没有选中的测试存档")
                child = subprocess.run(command("open", job.directory, game), cwd=PROJECT,
                                       encoding="utf-8", errors="replace", capture_output=True, timeout=35)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "打开游戏失败")
                self.reply({"ok": True})
            elif action == "quit":
                if self.server.job and not self.server.job.done:
                    raise ValueError("请先完成或取消正在运行的批次")
                self.reply({"ok": True})
                Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.failure("未知操作", 404)
        except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
            self.failure(error)


def serve(game="", no_browser=False):
    with DesktopServer(game) as server:
        url = f"{server.origin}/{server.token}/"
        print(f"Dom6Tester  {url}", flush=True)
        if not no_browser:
            chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
            if sys.platform == "darwin" and chrome.is_file():
                subprocess.Popen(["/usr/bin/open", "-a", "Google Chrome", "--args", f"--app={url}"])
                # Chrome may already be running, in which case Launch Services can ignore --args.
                # Open the page as a regular tab if this instance never gets a request.
                Timer(2.5, lambda: webbrowser.open(url) if not server.visited.is_set() else None).start()
            else:
                Timer(.1, lambda: webbrowser.open(url)).start()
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
