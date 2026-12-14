"""Map-first desktop UI. Compatible with the Tk shipped with macOS Python."""
from __future__ import annotations

from functools import partial
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .desktop_map import Plane, terrain_name

PROJECT = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT.parent.parent
SCHOOLS = ("conj", "alt", "evo", "cons", "enc", "thau", "blood")
TERRAIN_LABELS = {"平原": "plains", "森林": "forest", "山地": "mountains",
                  "沼泽": "swamp", "荒地": "waste", "农田": "farm", "海洋": "sea"}
SIDE_LABELS = {"player": "我方", "enemy": "敌方"}
SELECTION = {"player": "#55bdb7", "enemy": "#ef9479"}


def backend_python():
    if value := os.getenv("DOM6_DESKTOP_PYTHON"):
        return value
    for candidate in (shutil.which("python3"), "/opt/homebrew/bin/python3", sys.executable):
        if candidate and Path(candidate).is_file():
            check = subprocess.run([candidate, "-c", "import sys; sys.exit(sys.version_info < (3, 10))"])
            if check.returncode == 0:
                return candidate
    raise RuntimeError("测试后端需要 Python 3.10 或更新版本")


def default_engine():
    name = "dom6_mac" if sys.platform == "darwin" else "dominions6.exe"
    root = Path.home() / "Library/Application Support/Steam/steamapps/common/Dominions6"
    folders = (WORKSPACE / "Dominions6", root)
    for path in [*(folder / name for folder in folders), *root.glob("*.app/Contents/MacOS/*")]:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return ""


class Desktop:
    def __init__(self, window):
        self.window = window
        self.python = backend_python()
        self.events = queue.Queue()
        self.info = None
        self.load_id = 0
        self.result_nations = {}
        self.plane = None
        self.planes = {}
        self.pick_options = {}
        self.picks = {"player": [], "enemy": []}
        self.process = None
        self.job = None
        self.render_task = None
        self.picture = None
        self.pan = None
        self.scale = 1.0
        self.origin = (0, 0)
        self.request_file = None
        self.status = tk.StringVar(value="选择一局存档")
        default = Path(os.getenv("DOM6_APPDATA", str(Path.home() / ".dominions6")))
        self.save_root = tk.StringVar(value=str(default / "savedgames"))
        self.output = tk.StringVar(value=os.getenv("DOM6_DESKTOP_OUTPUT", str(WORKSPACE / "arena_runs")))
        self.engine = tk.StringVar(value=default_engine())
        self.game = tk.StringVar()
        self.turn = tk.StringVar()
        self.plane_name = tk.StringVar()
        self.select_side = tk.StringVar(value="player")
        self.province_label = tk.StringVar(value="点选地图上的省份")
        self.pick_label = tk.StringVar()
        self.phase = tk.StringVar(value="战前")
        self.army_nation = {key: tk.StringVar() for key in SIDE_LABELS}
        self.levels = {key: [tk.StringVar() for _ in SCHOOLS] for key in SIDE_LABELS}
        self.terrain = tk.StringVar(value="平原")
        self.attacker = tk.StringVar(value="我方")
        self.mode = tk.StringVar(value="战前存档")
        self.count = tk.StringVar(value="30")
        self.build()
        self.refresh_games()
        self.window.after(60, self.poll)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

    def build(self):
        w = self.window
        w.title("Dom6Tester")
        w.geometry("1280x810")
        w.minsize(980, 720)
        top = ttk.Frame(w, padding=(12, 10, 12, 6))
        top.pack(fill="x")
        ttk.Button(top, text="存档目录…", command=self.choose_root).pack(side="left")
        self.game_box = ttk.Combobox(top, textvariable=self.game, state="readonly", width=24)
        self.game_box.pack(side="left", padx=(8, 6))
        self.game_box.bind("<<ComboboxSelected>>", self.game_changed)
        self.turn_box = ttk.Combobox(top, textvariable=self.turn, state="readonly", width=25)
        self.turn_box.pack(side="left", padx=(0, 7))
        self.turn_box.bind("<<ComboboxSelected>>", self.load_turn)
        ttk.Button(top, text="重新读取", command=self.load_turn).pack(side="left")
        ttk.Button(top, text="游戏程序…", command=self.choose_engine).pack(side="right")
        ttk.Button(top, text="输出目录…", command=self.choose_output).pack(side="right", padx=6)

        body = ttk.Panedwindow(w, orient="horizontal")
        body.pack(fill="both", expand=True, padx=12)
        map_frame = ttk.Frame(body)
        controls = ttk.Frame(body, padding=(10, 0, 0, 0))
        body.add(map_frame, weight=3)
        body.add(controls, weight=1)

        mapbar = ttk.Frame(map_frame)
        mapbar.pack(fill="x", pady=(0, 5))
        self.plane_box = ttk.Combobox(mapbar, textvariable=self.plane_name, state="readonly", width=19)
        self.plane_box.pack(side="left")
        self.plane_box.bind("<<ComboboxSelected>>", self.switch_plane)
        ttk.Button(mapbar, text="适合窗口", command=self.fit).pack(side="left", padx=6)
        for key, label in SIDE_LABELS.items():
            ttk.Radiobutton(mapbar, text="选" + label, variable=self.select_side,
                            value=key, command=self.refresh_options).pack(side="left")
        self.canvas = tk.Canvas(map_frame, background="#222b33", highlightthickness=0, width=730, height=500)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.schedule_paint())
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<MouseWheel>", self.zoom)
        self.canvas.bind("<Double-Button-1>", self.double_click)
        ttk.Label(map_frame, textvariable=self.province_label).pack(anchor="w", pady=(4, 0))

        source = ttk.LabelFrame(controls, text="省份里的部队", padding=8)
        source.pack(fill="x")
        self.pick_box = ttk.Combobox(source, textvariable=self.pick_label, state="readonly", width=40)
        self.pick_box.pack(fill="x")
        choose = ttk.Frame(source)
        choose.pack(fill="x", pady=(5, 0))
        ttk.Combobox(choose, textvariable=self.phase, values=("战前", "战后"), state="readonly",
                     width=6).pack(side="left")
        self.add_button = ttk.Button(choose, text="加入当前一方", command=self.add_pick)
        self.add_button.pack(side="left", padx=5)

        self.army_boxes = {}
        self.army_lists = {}
        for side, label in SIDE_LABELS.items():
            frame = ttk.LabelFrame(controls, text=label, padding=8)
            frame.pack(fill="x", pady=(6, 0))
            top_side = ttk.Frame(frame)
            top_side.pack(fill="x", pady=(0, 4))
            self.army_boxes[side] = ttk.Combobox(top_side, textvariable=self.army_nation[side],
                                                width=25, state="readonly")
            self.army_boxes[side].pack(side="left")
            self.army_boxes[side].bind("<<ComboboxSelected>>", lambda _: self.refresh_options())
            ttk.Button(top_side, text="移除", command=partial(self.remove_pick, side)).pack(side="right")
            army_list = self.army_lists[side] = tk.Listbox(frame, height=2, exportselection=False)
            army_list.pack(fill="x")
            research = ttk.Frame(frame)
            research.pack(fill="x", pady=(3, 0))
            for col, (name, var) in enumerate(zip(SCHOOLS, self.levels[side])):
                ttk.Label(research, text=name).grid(row=0, column=col, padx=2)
                ttk.Spinbox(research, from_=0, to=9, textvariable=var, width=3).grid(row=1, column=col, padx=2)
            ttk.Button(research, text="全 6", command=partial(self.set_levels, side, (6,) * 7)).grid(row=1, column=7, padx=4)

        battle = ttk.LabelFrame(controls, text="测试设置 · 科研留空用新局默认等级", padding=8)
        battle.pack(fill="x", pady=(6, 0))
        for col, (title, var, choices) in enumerate((
            ("地形", self.terrain, tuple(TERRAIN_LABELS)), ("进攻方", self.attacker, ("我方", "敌方")),
            ("模式", self.mode, ("战前存档", "自动结算", "批量结算")))):
            ttk.Label(battle, text=title).grid(row=0, column=col, sticky="w", padx=3)
            ttk.Combobox(battle, textvariable=var, values=choices, state="readonly",
                         width=9).grid(row=1, column=col, padx=3, sticky="w")
        ttk.Label(battle, text="批量场数").grid(row=0, column=3)
        ttk.Spinbox(battle, from_=1, to=500, width=5, textvariable=self.count).grid(row=1, column=3)
        actions = ttk.Frame(controls)
        actions.pack(fill="x", pady=(8, 0))
        self.start = ttk.Button(actions, text="生成测试", command=self.start_job)
        self.start.pack(side="left")
        self.cancel = ttk.Button(actions, text="取消结算", command=self.cancel_job, state="disabled")
        self.cancel.pack(side="left", padx=6)

        result = ttk.LabelFrame(w, text="本批结果", padding=(8, 4))
        result.pack(fill="x", padx=12, pady=(5, 0))
        cols = ("battle", "winner", "player", "enemy", "seed")
        self.results = ttk.Treeview(result, columns=cols, show="headings", height=3, selectmode="browse")
        for col, label, width in zip(cols, ("场次", "胜方 / 状态", "我方损失 · 单位 / 指挥官",
                                              "敌方损失 · 单位 / 指挥官", "回放种子"),
                                     (65, 165, 225, 225, 130)):
            self.results.heading(col, text=label)
            self.results.column(col, width=width, anchor="center")
        self.results.pack(side="left", fill="x", expand=True)
        scrollbar = ttk.Scrollbar(result, orient="vertical", command=self.results.yview)
        scrollbar.pack(side="left", fill="y")
        self.results.configure(yscrollcommand=scrollbar.set)
        self.results.bind("<Double-Button-1>", self.open_selected)
        ttk.Button(result, text="在游戏中打开", command=self.open_selected).pack(side="left", padx=6)
        ttk.Label(w, textvariable=self.status, padding=(12, 5)).pack(fill="x")

    def choose_root(self):
        if value := filedialog.askdirectory(initialdir=self.save_root.get()):
            self.save_root.set(value)
            self.refresh_games()

    def choose_output(self):
        if value := filedialog.askdirectory():
            self.output.set(value)

    def choose_engine(self):
        if value := filedialog.askopenfilename(initialdir=str(Path(self.engine.get()).parent)):
            self.engine.set(value)

    def refresh_games(self):
        root = Path(self.save_root.get()).expanduser()
        games = [folder.name for folder in sorted(root.iterdir()) if folder.is_dir() and any(folder.glob("*.trn"))] if root.is_dir() else []
        self.game_box.configure(values=games)
        self.turn_box.configure(values=())
        self.game.set("")
        self.turn.set("")
        self.status.set(f"在 {root} 找到 {len(games)} 局，选择一局载入地图")

    def game_changed(self, _event=None):
        folder = Path(self.save_root.get()) / self.game.get()
        choices = sorted(folder.glob("*.trn"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        self.turn_box.configure(values=[file.name for file in choices])
        if choices:
            self.turn.set(choices[0].name)
            self.load_turn()

    def command(self, action, *args):
        return [self.python, "-B", "-m", "dom6arena.desktop_backend", action, *(str(arg) for arg in args)]

    def background(self, command, callback):
        process = subprocess.Popen(command, cwd=PROJECT, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        def receive():
            for line in process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    event = {"line": line.rstrip()}
                self.events.put((callback, event))
            self.events.put((callback, {"exit": process.wait()}))
        Thread(target=receive, daemon=True).start()
        return process

    def poll(self):
        while True:
            try:
                callback, event = self.events.get_nowait()
            except queue.Empty:
                break
            callback(event)
        self.window.after(60, self.poll)

    def load_turn(self, _event=None):
        if not self.game.get() or not self.turn.get():
            return
        self.turn_path = Path(self.save_root.get()) / self.game.get() / self.turn.get()
        path = self.turn_path
        self.load_id += 1
        load_id = self.load_id
        self.status.set(f"正在读取 {path.parent.name} · {path.name}")
        self.info = None
        transcript = []
        def arrived(event):
            if load_id != self.load_id:
                return
            if "line" in event:
                transcript.append(event["line"])
            if "planes" in event:
                try:
                    self.apply_info(event)
                except (OSError, ValueError) as error:
                    self.status.set(str(error))
            elif event.get("exit", 0):
                self.status.set(transcript[-1] if transcript else "读取存档失败")
        self.background(self.command("inspect", path), arrived)

    def apply_info(self, info):
        self.info = info
        self.picks = {"player": [], "enemy": []}
        self.picked_province = None
        self.province_label.set("点选地图上的省份")
        self.planes = {}
        self.plane_files = {plane["title"]: plane for plane in sorted(info["planes"], key=lambda p: p["first"])}
        self.plane_box.configure(values=list(self.plane_files))
        self.plane_name.set(next(iter(self.plane_files)))
        self.labels = {f"{nation} · {name}": int(nation) for nation, name in info["nations"].items()}
        for key in SIDE_LABELS:
            self.army_boxes[key].configure(values=list(self.labels))
            self.army_nation[key].set(self.nation_label(info["nation"]) if key == "player" else "")
        self.refresh_picks()
        self.refresh_options()
        self.switch_plane()
        self.status.set(f"{self.game.get()} · 第 {info['turn']} 回合 · {self.nation_label(info['nation'])}")

    def nation_label(self, nation):
        return f"{nation} · {self.info['nations'].get(str(nation), '未知')}"

    def switch_plane(self, _event=None):
        name = self.plane_name.get()
        try:
            if name not in self.planes:
                record = self.plane_files[name]
                self.planes[name] = Plane.read(record["image"], record["first"], record["map"])
            self.plane = self.planes[name]
            self.fit()
        except (OSError, ValueError) as error:
            self.status.set(str(error))

    def fit(self):
        if self.plane:
            w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
            self.scale = max(.01, min(w / self.plane.width, h / self.plane.height))
            self.origin = ((w - self.plane.width * self.scale) / 2, (h - self.plane.height * self.scale) / 2)
            self.schedule_paint()

    def schedule_paint(self):
        if self.render_task is not None:
            self.window.after_cancel(self.render_task)
        self.render_task = self.window.after(28, self.paint)

    def paint(self):
        self.render_task = None
        if not self.plane or not self.info:
            return
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        selection = {p["province"]: SELECTION[side] for side, picks in self.picks.items() for p in picks}
        if w < 10 or h < 10:
            return
        ppm = self.plane.paint(w, h, self.origin, self.scale, self.info["provinces"], selection)
        self.picture = tk.PhotoImage(data=ppm, format="PPM")
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self.picture, anchor="nw")
        for index, (x, y, _) in enumerate(self.plane.anchors):
            province = self.plane.first + index
            if self.scale < .50 and province not in selection and province != self.picked_province:
                continue
            xx, yy = x * self.scale + self.origin[0], y * self.scale + self.origin[1]
            self.canvas.create_text(xx, yy, text=str(province), fill="#131a20", font=("TkDefaultFont", 10, "bold"))

    def press(self, event):
        self.pan = (event.x, event.y, self.origin)

    def drag(self, event):
        if self.pan:
            x, y, origin = self.pan
            self.origin = (origin[0] + event.x - x, origin[1] + event.y - y)
            self.schedule_paint()

    def release(self, event):
        if self.pan and abs(self.pan[0] - event.x) + abs(self.pan[1] - event.y) < 4:
            self.point(event)
        self.pan = None

    def point(self, event):
        if not self.info or not self.plane:
            return
        x, y = ((event.x - self.origin[0]) // self.scale, (event.y - self.origin[1]) // self.scale)
        province = self.plane.at(int(x), int(y))
        if province is None:
            return
        self.picked_province = province
        data = self.info["provinces"].get(str(province), {})
        name, owner = data.get("name", ""), data.get("owner")
        _, _, mask = self.plane.anchors[province - self.plane.first]
        nation = self.nation_label(owner) if owner else "未知或独立"
        self.province_label.set(f"{province} {name}  ·  {terrain_name(mask)}  ·  {nation}")
        self.refresh_options()
        self.schedule_paint()

    def double_click(self, event):
        self.point(event)

    def zoom(self, event):
        if not self.plane:
            return
        factor = 1.16 if event.delta > 0 else 1 / 1.16
        target = max(.08, min(3, self.scale * factor))
        ratio = target / self.scale
        self.origin = tuple(pos - (pos - origin) * ratio for pos, origin in zip((event.x, event.y), self.origin))
        self.scale = target
        self.schedule_paint()

    def refresh_options(self):
        self.pick_options = {}
        if self.info and self.picked_province:
            pid = self.picked_province
            data = self.info["provinces"].get(str(pid), {})
            nation = self.info["nation"]
            if data.get("own_units"):
                self.pick_options[f"{pid} · 本方现军 · {data['own_units']} 单位"] = {
                    "kind": "own", "province": pid, "nation": nation, "copy": "own"}
            for pick in self.info["reports"].get(str(pid), []):
                role = "攻" if pick["copy"] == "attacker" else "守"
                start, after = pick["counts"]
                title = f"{pid} · 战报 {pick['seq'] + 1} · {self.nation_label(pick['nation'])}（{role}，{start}→{after}）"
                self.pick_options[title] = pick
            chosen = self.labels.get(self.army_nation[self.select_side.get()].get(), data.get("owner"))
            if data.get("scout") and chosen and chosen != nation:
                estimate = data["scout"]
                amount = f"约 {estimate} 单位" if type(estimate) is int else "数量未知"
                self.pick_options[f"{pid} · 侦察估计 · {amount}"] = {
                    "kind": "scout", "province": pid, "nation": chosen, "copy": "scout"}
        self.pick_box.configure(values=list(self.pick_options))
        self.pick_label.set(next(iter(self.pick_options), "当前省份没有可用部队记录"))

    def add_pick(self):
        side = self.select_side.get()
        pick = self.pick_options.get(self.pick_label.get())
        if pick is None:
            return
        if self.picks[side] and pick["nation"] != self.picks[side][0]["nation"]:
            self.status.set("同一方的部队须来自同一国家，请先移除原选择")
            return
        self.army_nation[side].set(self.nation_label(pick["nation"]))
        pick = dict(pick)
        if pick["kind"] == "battle":
            pick["phase"] = "before" if self.phase.get() == "战前" else "after"
            if pick["phase"] == "after" and not pick["counts"][1]:
                self.status.set("本方在该战报中没有战后存活部队")
                return
        if any(current["province"] == pick["province"] for current in self.picks[side]):
            self.status.set("这一方已经选择了该省份")
            return
        self.picks[side].append(pick)
        self.refresh_picks()

    def refresh_picks(self):
        for side, picks in self.picks.items():
            widget = self.army_lists[side]
            widget.delete(0, "end")
            for pick in picks:
                text = f"{pick['province']} · {self.nation_label(pick['nation'])}"
                if pick["kind"] == "battle":
                    text += f" · 战报 {pick['seq'] + 1} · " + ("战前" if pick["phase"] == "before" else "战后")
                widget.insert("end", text)
        self.schedule_paint()

    def remove_pick(self, side):
        picked = self.army_lists[side].curselection()
        if picked:
            self.picks[side].pop(picked[0])
            self.refresh_picks()

    def set_levels(self, side, values):
        for var, value in zip(self.levels[side], values):
            var.set(str(value))

    def request(self):
        if not self.info:
            raise ValueError("请先选择存档和回合")
        if not self.engine.get():
            raise ValueError("请选择 Dominions 6 游戏程序")
        mode = self.mode.get()
        request = {"turn": str(self.turn_path), "engine": self.engine.get(), "turn_hash": self.info["turn_hash"],
                   "terrain": TERRAIN_LABELS[self.terrain.get()],
                   "attacker": "player" if self.attacker.get() == "我方" else "enemy",
                   "mode": "prebattle" if mode == "战前存档" else "auto",
                   "count": int(self.count.get()) if mode == "批量结算" else 1}
        for side in SIDE_LABELS:
            nation = self.labels.get(self.army_nation[side].get())
            if not self.picks[side] or any(p["nation"] != nation for p in self.picks[side]):
                raise ValueError(f"{SIDE_LABELS[side]}缺少与所选国家一致的部队")
            levels = {name: int(value.get()) for name, value in zip(SCHOOLS, self.levels[side]) if value.get().strip()}
            if any(not 0 <= v <= 9 for v in levels.values()):
                raise ValueError("科研等级须为 0–9")
            request[side] = {"nation": nation, "picks": self.picks[side], "research": levels}
        return request

    def start_job(self):
        if self.process is not None:
            return
        try:
            request = self.request()
            self.result_nations = dict(self.info["nations"])
            for item in self.results.get_children():
                self.results.delete(item)
            self.job = None
            self.last_error = None
            with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as handle:
                json.dump(request, handle, ensure_ascii=False)
                self.request_file = Path(handle.name)
            self.process = self.background(self.command("run", self.request_file, self.output.get()), self.job_event)
            self.start.configure(state="disabled")
            self.cancel.configure(state="normal")
            self.status.set("正在启动测试")
        except (ValueError, OSError) as error:
            self.status.set(str(error))

    def show_result(self, row):
        game = row["game"]
        if "winner" in row:
            def losses(side):
                data = row["sides"][str(row[side])]
                return f"{data['lost_units']} / {data['lost_commanders']}"
            values = (row.get("battle", len(self.results.get_children()) + 1),
                      self.result_nations.get(str(row["winner"]), row["winner"]),
                      losses("player"), losses("enemy"), row["seed"])
        else:
            values = ("1", "战前存档", "—", "—", "—")
        self.results.insert("", "end", iid=game, values=values)

    def job_event(self, event):
        if path := event.get("job"):
            self.job = Path(path)
        if "message" in event:
            self.status.set(event["message"])
        if "error" in event:
            self.last_error = event["error"]
        if "line" in event:
            self.last_error = event["line"]
        if row := event.get("result"):
            self.show_result(row)
        if event.get("done") and self.job:
            data = json.loads((self.job / "batch_results.json").read_text(encoding="utf-8"))
            rows = next(iter(data["battles"].values()))
            for item in self.results.get_children():
                self.results.delete(item)
            for row in rows:
                self.show_result(row)
            wins = sum(row.get("winner") == row["player"] for row in rows)
            if rows and "winner" in rows[0]:
                self.status.set(f"{len(rows)} 场完成 · 我方胜 {wins} · 敌方胜 {len(rows) - wins} · {self.job.name}")
            else:
                self.status.set(f"战前存档已生成 · {self.job.name}")
            children = self.results.get_children()
            if children:
                self.results.selection_set(children[0])
        if "exit" in event:
            self.process = None
            self.start.configure(state="normal")
            self.cancel.configure(state="disabled")
            if self.request_file:
                self.request_file.unlink(missing_ok=True)
                self.request_file = None
            if event["exit"]:
                self.status.set("已取消，已完成的存档已保留" if event["exit"] < 0 else (self.last_error or "生成失败，请查看输出日志"))

    def open_selected(self, _event=None):
        picks = self.results.selection()
        if not self.job or not picks:
            return
        def opened(event):
            if event.get("exit") == 0:
                self.status.set("存档已交给 Dominions 6 打开")
            elif line := event.get("line"):
                self.status.set(line)
        self.background(self.command("open", self.job, picks[0]), opened)

    def cancel_job(self):
        if self.process is not None and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)

    def close(self):
        self.cancel_job()
        self.window.destroy()


def main():
    root = tk.Tk()
    Desktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
