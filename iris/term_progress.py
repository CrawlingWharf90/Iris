"""Render ProgressHub updates as rich progress bars (CLI and TUI)."""
from __future__ import annotations

from rich.console import Console
from rich.progress import BarColumn, Progress, ProgressColumn, TaskProgressColumn, TextColumn
from rich.text import Text

from .progress import ProgressHub, TaskInfo, format_eta


class EtaColumn(ProgressColumn):
    def render(self, task) -> Text:
        info: TaskInfo | None = task.fields.get("info")
        if info is None:
            return Text("")
        if info.finished:
            return Text(f"done in {format_eta(info.elapsed)}", style="green")
        return Text(f"ETA {format_eta(info.eta)}", style="cyan")


class RichProgress:
    """Context manager: `with RichProgress(console) as hub: engine(..., hub)`."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()
        self.hub = ProgressHub()
        self.progress = Progress(
            TextColumn("[bold]{task.description:<12}"),
            BarColumn(bar_width=34),
            TaskProgressColumn(),
            EtaColumn(),
            TextColumn("[dim]{task.fields[status]}"),
            console=self.console,
            refresh_per_second=8,
        )
        self._ids: dict[str, int] = {}
        self.hub.subscribe(self._on_update)

    def _on_update(self, info: TaskInfo) -> None:
        if info.key not in self._ids:
            self._ids[info.key] = self.progress.add_task(
                info.label, total=info.total, status=info.status, info=info)
        self.progress.update(self._ids[info.key], total=info.total, completed=info.completed,
                             status=info.status[:60], info=info)

    def __enter__(self) -> ProgressHub:
        self.progress.start()
        return self.hub

    def __exit__(self, *exc) -> None:
        self.progress.stop()
