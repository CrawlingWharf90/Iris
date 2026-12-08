"""Front-end independent progress tracking with ETAs.

The engine reports progress to a ProgressHub; the CLI/TUI render it with
rich, the GUI turns the same updates into Qt signals.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional


class Cancelled(Exception):
    """Raised inside the engine when the user cancels a job."""


@dataclass
class TaskInfo:
    key: str
    label: str
    total: float
    completed: float = 0.0
    status: str = ""
    started: float = field(default_factory=time.monotonic)
    finished: bool = False
    eta: Optional[float] = None        # seconds remaining, None = unknown yet
    # rate is measured from the first real progress point so a slow model
    # load does not inflate the estimate
    _t0: Optional[float] = None
    _c0: float = 0.0
    seconds_per_unit_hint: Optional[float] = None

    @property
    def fraction(self) -> float:
        return 0.0 if self.total <= 0 else max(0.0, min(1.0, self.completed / self.total))

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started


def format_eta(seconds: Optional[float]) -> str:
    if seconds is None:
        return "--:--"
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


Listener = Callable[[TaskInfo], None]


class ProgressHub:
    def __init__(self, listener: Optional[Listener] = None) -> None:
        self._listeners: list[Listener] = [listener] if listener else []
        self._lock = threading.Lock()
        self.tasks: dict[str, TaskInfo] = {}
        self._cancel = threading.Event()

    # -- listeners ---------------------------------------------------------
    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def _emit(self, info: TaskInfo) -> None:
        for listener in list(self._listeners):
            try:
                listener(info)
            except Exception:  # a UI glitch must never kill a generation run
                pass

    # -- cancellation ------------------------------------------------------
    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    # -- tasks -------------------------------------------------------------
    def add(self, key: str, label: str, total: float, seconds_per_unit_hint: float | None = None) -> "TaskHandle":
        with self._lock:
            info = TaskInfo(key=key, label=label, total=float(total),
                            seconds_per_unit_hint=seconds_per_unit_hint)
            self.tasks[key] = info
        self._emit(info)
        return TaskHandle(self, info)

    def _update(self, info: TaskInfo, completed: float | None, advance: float | None,
                status: str | None, total: float | None) -> None:
        self.check()
        with self._lock:
            now = time.monotonic()
            if total is not None:
                info.total = float(total)
            if completed is not None:
                info.completed = float(completed)
            if advance:
                info.completed += advance
            info.completed = min(info.completed, info.total)
            if status is not None:
                info.status = status
            if info.completed > 0 and info._t0 is None:
                # first real progress point: start measuring the rate here
                info._t0, info._c0 = now, info.completed
            remaining = info.total - info.completed
            if info._t0 is not None and info.completed > info._c0:
                rate = (now - info._t0) / (info.completed - info._c0)
                info.eta = rate * remaining
            elif info.seconds_per_unit_hint is not None:
                info.eta = info.seconds_per_unit_hint * remaining
        self._emit(info)

    def _finish(self, info: TaskInfo, status: str | None) -> None:
        with self._lock:
            info.completed = info.total
            info.finished = True
            info.eta = 0.0
            if status is not None:
                info.status = status
        self._emit(info)


class TaskHandle:
    def __init__(self, hub: ProgressHub, info: TaskInfo) -> None:
        self.hub = hub
        self.info = info

    def update(self, completed: float | None = None, *, advance: float | None = None,
               status: str | None = None, total: float | None = None) -> None:
        self.hub._update(self.info, completed, advance, status, total)

    def done(self, status: str | None = "done") -> None:
        self.hub._finish(self.info, status)
