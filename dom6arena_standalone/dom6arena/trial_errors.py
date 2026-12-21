"""Only explicitly classified failures of a generated world can be replaced."""


from contextlib import contextmanager
from contextvars import ContextVar
import sys


_notices = ContextVar("import_notices", default=None)
_source_notes = ContextVar("source_notes", default=None)


def notice(message):
    """Keep import diagnostics across preparation retries and isolate concurrent jobs."""
    target = _notices.get()
    if target is None:
        print(f"WARNING: {message}", file=sys.stderr)
    else:
        target.setdefault(message, None)


def source_note(message):
    """Describe the selected evidence without marking a verified trial as suspect."""
    target = _source_notes.get()
    if target is not None:
        target.setdefault(message, None)
    elif _notices.get() is None:
        print(f"INFO: {message}", file=sys.stderr)


@contextmanager
def collect_notices(*, notes=None):
    messages = {}
    token = _notices.set(messages)
    note_token = _source_notes.set(notes)
    try:
        yield messages
    finally:
        _source_notes.reset(note_token)
        _notices.reset(token)


REJECTED_TRIAL = 3  # Worker exit code with a structured final diagnostic.


class BatchStopped(RuntimeError):
    """No more attempts may be launched. Accepted reports are on disk."""


class TrialError(ValueError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


class PreparationFailure(RuntimeError):
    """A synthetic world failed to host even after preparation retries."""

    category = "preparation"


class RetryBudget:
    """Bound total discarded trials and stop repeated failures early.

    Compare stable categories, not generated unit IDs or translated messages.
    A valid result breaks a streak. The coordinator drains in-flight workers
    after a stop but never starts a replacement for a fatal error.
    """

    def __init__(self):
        self.remaining = 12
        self.success()

    def success(self):
        self.previous = None
        self.streak = 0

    def stop_reason(self, category):
        self.remaining -= 1
        self.streak = self.streak + 1 if self.previous == category else 1
        self.previous = category
        if self.streak >= 3:
            return "连续 3 次同类错误"
        if self.remaining <= 0:
            return "已排除 12 次试跑"
        return ""
