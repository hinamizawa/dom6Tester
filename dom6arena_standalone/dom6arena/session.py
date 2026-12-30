"""Timing log without order details and voluntary tab shutdown."""
import re
import time
from threading import Lock


STEPS = {"queue": "等待可用进程", "inputs": "准备独立存档", "prepare": "生成战前世界",
         "deploy": "核对编队与部署", "host": "结算战斗", "verify": "复核战报", "save": "保存结果"}


def worker_step(work, step):
    """Small, fixed-vocabulary progress channel independent of the worker's stderr."""
    if step not in STEPS:
        return
    try:
        path = work / "progress.log"
        if path.is_symlink():
            return
        with path.open("ab") as stream:
            stream.write(f"{step} {time.monotonic()}\n".encode("ascii"))
    except OSError:
        pass  # Diagnostics must never affect a trial's outcome.


class WorkerProgress:
    """The coordinator alone relays these events, so stdout stays line-delimited."""
    def __init__(self, work, attempt):
        self.path = work / "progress.log"
        self.attempt = attempt
        self.index = 0
        self.step = "queue"
        self.updated = self.reported = time.monotonic()

    def poll(self, finished=False):
        try:
            # A worker writes at most one short row per step. Ignore an
            # in-progress tail, unknown strings and malformed timestamps.
            if self.path.is_symlink():
                return
            with self.path.open("rb") as stream:
                lines = stream.read(1024).split(b"\n")[:-1]
        except OSError:
            lines = []
        now = time.monotonic()
        for line in lines[self.index:]:
            self.index += 1
            try:
                step, stamp = line.decode("ascii").split()
                changed = float(stamp)
            except ValueError:
                continue
            if step not in STEPS or not self.updated <= changed <= now:
                continue
            self.step, self.updated, self.reported = step, changed, changed
            yield self.event(now)
        if not finished and now - self.reported >= 10:
            self.reported = now
            yield self.event(now, waiting=True)

    def event(self, now, waiting=False):
        return dict(stage="worker", attempt=self.attempt, step=self.step, label=STEPS[self.step],
                    age=round(now - self.updated, 2), waiting=waiting)


def diagnostic(error):
    """Keep a single error heading. Omit paths, arguments, tokens and filenames."""
    text = str(error or "").strip().split("\n", 1)[0].strip()
    # A command, URL or a path may contain spaces, even without quoting.
    text = re.split(r"""[\\/:：'"<>{}\[\]=]|--|[\w.-]{24,}|\S+\.(?:trn|2h|dm|exe|json|py|d6m|map)\b""",
                    text, maxsplit=1, flags=re.I)[0].strip()
    return text[:120] or "请查看本机错误提示"


def description(event):
    """Export selected numbers and known events, never raw command lines."""
    row = event.get("result")
    if row:
        timing = row.get("seconds")
        duration = (f"  准备 {timing['prepare']}s  结算 {timing['host']}s  复核 {timing['verify']}s"
                    if timing else "")
        return (f"试跑 {row['attempt']}  核对完成  种子 {row.get('seed','—')}  "
                f"提示 {len(row.get('warnings') or [])} 条{duration}")
    failure = event.get("failure")
    if failure:
        category = str(failure.get("category", ""))
        code = category if re.fullmatch("[a-z_]{1,40}", category) else "unknown"
        return f"试跑 {failure['attempt']}  {code}  " + ("补跑" if failure.get("retry") else "停止补跑")
    if event.get("cancelled"):
        return "已取消"
    if event.get("done"):
        return f"完成  共试跑 {event.get('attempts')} 次  排除 {event.get('excluded')} 次"
    if event.get("job"):
        return "正在准备输入快照"
    if event.get("ignored_orders"):
        return "命令未匹配，使用回合初记录"
    if event.get("stage") == "snapshot":
        return "输入快照完成"
    if event.get("stage") == "trial":
        return f"安排试跑 {event['attempt']}"
    if event.get("stage") == "worker" and event.get("step") in STEPS:
        waiting = f"  已等待 {int(event['age'])}s" if event.get("waiting") else ""
        return f"试跑 {event['attempt']}  {STEPS[event['step']]}{waiting}"
    if event.get("error") or event.get("exit"):
        return "任务失败 · " + diagnostic(event.get("error"))
    return ""


class RunLog:
    def __init__(self):
        self.start = time.monotonic()
        self.lines = ["0.00s  开始核对输入"]
        self.path = None

    def record(self, event, directory):
        try:
            note = description(event)
            if not note:
                return
            self.lines.append(f"{time.monotonic()-self.start:.2f}s  {note}")
            if directory is None:
                return
            if self.path is None:
                path = directory / "run.log"
                with path.open("x", encoding="utf8") as stream:
                    stream.write("\n".join(self.lines) + "\n")
                self.path = path
            elif not self.path.is_symlink():
                with self.path.open("a", encoding="utf8") as stream:
                    stream.write(self.lines[-1] + "\n")
        except (OSError, KeyError, TypeError, AttributeError):
            pass  # An optional diagnostic cannot stop the process reader.


class Tabs:
    """An explicit pagehide starts the grace period, so background tabs are safe."""
    def __init__(self):
        self.open = set()
        self.since = None
        self.requests = 0
        self.lock = Lock()

    def update(self, token, closed):
        if not isinstance(token, str) or not re.fullmatch("[0-9a-f-]{36}", token):
            raise ValueError("无效页面")
        with self.lock:
            if not closed:
                self.open.add(token)
                self.since = None
            elif token in self.open:
                self.open.remove(token)
                if not self.open:
                    self.since = time.monotonic()

    def ready(self):
        with self.lock:
            return not self.requests and self.since is not None and time.monotonic() - self.since >= 10
