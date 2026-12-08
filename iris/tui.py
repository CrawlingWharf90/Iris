"""Text user interface with a weighted view queue.

The menu accepts several options at once ("12", "1,2", "1 2", "1-2").
Each view has a weight that decides what actually runs:

  * weight >= 99 (EXCLUSIVE): that view runs alone and wins over everything
  * other weights >= 0: only the views with the highest weight in the input
    run, in the order typed
  * negative weights: always run, after the others (-1 before -2)

So "123" and "132" both run only 3, "34" runs 3 then 4, and "04" just quits.
New views only need an entry in VIEWS with a weight.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from . import keyinput
from .config import CHOICES, STYLES, Settings, State, resolve_text, style_label
from .progress import Cancelled

EXCLUSIVE = 99


@dataclass
class View:
    key: str
    label: str
    weight: int
    run: Callable[["TUI"], bool]                  # returns False to cancel the rest of the queue
    available: Callable[["TUI"], bool] = lambda tui: True
    unavailable_hint: str = ""


def parse_selection(text: str, views: dict[str, View]) -> tuple[list[str], list[str]]:
    """Return (queue, invalid_tokens) for a menu input."""
    text = text.strip()
    if not text:
        return [], []
    if text in views:
        tokens = [text]
    elif re.search(r"[\s,;\-]", text):
        tokens = [t for t in re.split(r"[\s,;\-]+", text) if t]
    else:
        tokens = list(text)
    seen, valid, invalid = set(), [], []
    for t in tokens:
        if t not in views:
            invalid.append(t)
        elif t not in seen:
            seen.add(t)
            valid.append(t)
    positives = [k for k in valid if views[k].weight >= 0]
    negatives = [k for k in valid if views[k].weight < 0]
    queue: list[str] = []
    if positives:
        top = max(views[k].weight for k in positives)
        if top >= EXCLUSIVE:
            return [next(k for k in positives if views[k].weight == top)], invalid
        queue = [k for k in positives if views[k].weight == top]
    negatives.sort(key=lambda k: -views[k].weight)        # stable: keeps typed order on ties
    return queue + negatives, invalid


class TUI:
    def __init__(self) -> None:
        self.console = Console()
        self.settings = Settings()
        self.state = State(session=True)
        self.running = True
        self.views: dict[str, View] = {v.key: v for v in [
            View("1", "Define prompt", 0, TUI.view_prompt),
            View("2", "Define theme", 0, TUI.view_theme),
            View("3", "Auto from link", 1, TUI.view_auto),
            View("4", "Generate images", -1, TUI.view_generate,
                 available=lambda t: t.state.ready, unavailable_hint="needs a prompt and a theme"),
            View("5", "Settings", 0, TUI.view_settings),
            View("0", "Quit", EXCLUSIVE, TUI.view_quit),
        ]}

    # ------------------------------------------------------------ menu
    def render_menu(self, message: str = "") -> None:
        c = self.console
        c.clear()
        c.print(Panel.fit("[bold magenta]IRIS[/]  [dim]YouTube thumbnail generator[/]", border_style="magenta"))
        info = Table.grid(padding=(0, 2))
        info.add_row("[dim]Prompt[/]", _short(self.state.prompt) or "[red]not set[/]")
        info.add_row("[dim]Theme[/]", _short(self.state.theme) or "[red]not set[/]")
        info.add_row("[dim]Mode[/]", self.settings.get("general", "mode"))
        info.add_row("[dim]Backend[/]", self.settings.get("general", "backend"))
        c.print(info)
        c.print()
        for key in [k for k in self.views if k != "0"] + ["0"]:
            v = self.views[key]
            if key == "0":
                c.print()
            if v.available(self):
                c.print(f"  [bold]{key}[/]. {v.label}")
            else:
                c.print(f"  [dim]{key}. {v.label} ({v.unavailable_hint})[/]")
        c.print()
        if message:
            c.print(message)
        c.print("[dim]Pick one or more options, e.g. 1, 12, 1,2 or 1 2[/]")

    def run(self) -> None:
        message = ""
        while self.running:
            self.render_menu(message)
            message = ""
            try:
                choice = input("> ")
            except EOFError:
                break
            queue, invalid = parse_selection(choice, self.views)
            if invalid:
                message = f"[yellow]Ignored unknown option(s): {', '.join(invalid)}[/]"
            for key in queue:
                view = self.views[key]
                if not view.available(self):
                    message = f"[yellow]{view.label}: {view.unavailable_hint}.[/]"
                    break
                try:
                    keep_going = view.run(self)
                except KeyboardInterrupt:
                    message = "[yellow]Interrupted.[/]"
                    break
                if not keep_going or not self.running:
                    if self.running and not message:
                        message = "[dim]Cancelled, back to the menu.[/]"
                    break

    # ------------------------------------------------------------ views
    def _text_view(self, title: str, initial: str):
        return keyinput.read_text(title, initial)

    def view_prompt(self) -> bool:
        return self._define("prompt", "Define Prompt")

    def view_theme(self) -> bool:
        return self._define("theme", "Define Theme")

    def _define(self, field: str, title: str) -> bool:
        value = self._text_view(f"{title}  [text or path to a .txt file]", getattr(self.state, field))
        if value is keyinput.CANCEL:
            return False
        try:
            value = resolve_text(value or None, field, self.settings)
        except ValueError as exc:
            self.console.print(f"[red]{exc}[/]")
            keyinput.pause()
            return False
        self.state.set(field, value)
        return True

    def view_auto(self) -> bool:
        link = self._text_view("Paste Link", self.state.link)
        if link is keyinput.CANCEL or not link:
            return False
        from .auto import analyze
        from .term_progress import RichProgress
        self.console.clear()
        self.console.print(f"[bold]Analysing[/] {link}\n")
        try:
            with RichProgress(self.console) as hub:
                result = analyze(link, self.settings, hub)
        except Cancelled:
            return False
        except Exception as exc:
            self.console.print(f"\n[red]Auto mode failed:[/] {exc}")
            keyinput.pause()
            return False
        self.state.set("link", link)
        self.state.set("prompt", result.prompt)
        self.state.set("theme", result.theme)
        # snapshots are used by "Generate images" as long as the prompt and theme stay unchanged
        self.auto_result = result
        for w in result.warnings:
            self.console.print(f"[yellow]! {w}[/]")
        shots = f"\n[dim]{len(result.snapshots)} video snapshots will be used as starting images[/]" \
            if result.snapshots else ""
        self.console.print(Panel(f"[bold]Prompt[/]  {result.prompt}\n[bold]Theme[/]   {result.theme}{shots}",
                                 title=result.video.title[:70], border_style="magenta"))
        keyinput.pause()
        return True

    def view_generate(self) -> bool:
        from .cli import run_generation
        self.console.clear()
        ar = getattr(self, "auto_result", None)
        snapshots = ar.snapshots if ar and (ar.prompt, ar.theme) == (self.state.prompt, self.state.theme) else None
        try:
            run_generation(self.state.prompt, self.state.theme, self.settings.get("general", "mode"),
                           self.settings, self.console, snapshots=snapshots)
        except KeyboardInterrupt:
            self.console.print("[yellow]Generation cancelled.[/]")
        except Exception as exc:
            self.console.print(f"[red]Generation failed:[/] {exc}")
        keyinput.pause()
        return True

    def view_quit(self) -> bool:
        self.running = False
        self.console.clear()
        return False

    # ------------------------------------------------------------ settings
    def view_settings(self) -> bool:
        s = self.settings
        error = ""
        while True:
            self.console.clear()
            self.console.print("[bold]Settings[/]  [dim](saved immediately; options cycle, on/off settings toggle)[/]\n")
            rows = [
                ("1", "Generation mode", ("general", "mode")),
                ("2", "Image backend", ("general", "backend")),
                ("3", "Style", ("general", "style")),
                ("4", "Video resolution", ("general", "video_resolution")),
                ("5", "Shorts resolution", ("general", "shorts_resolution")),
                ("6", "Video thumbnails", ("general", "video_count")),
                ("7", "Shorts thumbnails", ("general", "shorts_count")),
                ("8", "Text in thumbnails", ("general", "allow_text")),
                ("8n", "No text in images (enforced)", ("general", "no_text")),
                ("9", "Output folder", ("general", "output_dir")),
                ("10", "Default prompt .txt", ("prompt", "path")),
                ("11", "Default theme .txt", ("theme", "path")),
                ("12", "Auto-mode LLM", ("auto", "llm")),
                ("13", "Remember prompts & link", ("auto", "remember")),
                ("14", "Snapshot every (seconds, 0=off)", ("auto", "snapshot_interval")),
                ("15", "Max snapshots", ("auto", "max_snapshots")),
                ("16", "Snapshot strength (0.1-1.0)", ("auto", "snapshot_strength")),
                ("17", "GUI theme", ("gui", "appearance")),
            ]
            rows = [(str(n), label, target) for n, (_, label, target) in enumerate(rows, 1)]
            for key, label, (sec, name) in rows:
                value = s.get(sec, name)
                if name == "style":
                    value = style_label(value)
                self.console.print(f"  [bold]{key:>2}[/]. {label:<30} [cyan]{value}[/]")
            self.console.print("\n   [bold]0[/]. Back")
            if error:
                self.console.print(f"\n[red]{error}[/]")
                error = ""
            try:
                choice = input("\n> ").strip()
            except EOFError:
                return True
            row = next((r for r in rows if r[0] == choice), None)
            if choice in ("0", "") or row is None:
                return True
            sec, name = row[2]
            try:
                if (sec, name) in CHOICES:                       # cycle through the options
                    opts = CHOICES[(sec, name)]
                    cur = s.get(sec, name)
                    s.set(sec, name, opts[(opts.index(cur) + 1) % len(opts) if cur in opts else 0])
                elif s.is_bool(sec, name):
                    s.toggle(sec, name)
                    if name == "remember":
                        self.state.set_remember(s.get(sec, name))
                else:
                    hint = {"style": "  [" + ", ".join(label for label, _ in STYLES.values()) +
                                     ", or anything else for a custom style]",
                            "video_count": "  [1-10]", "shorts_count": "  [1-10]",
                            "video_resolution": "  [WxH, e.g. 1920x1080]",
                            "shorts_resolution": "  [WxH, e.g. 1080x1920]"}.get(name, "  [empty to clear]")
                    current = s.get(sec, name)
                    value = keyinput.read_text(f"{row[1]}{hint}", "" if current is None else str(current))
                    if value is keyinput.CANCEL:
                        continue
                    if name == "path" and value and not Path(value).expanduser().is_file():
                        error = f"File not found: {value}"
                        continue
                    if not value and name not in ("path", "style"):
                        continue
                    s.set(sec, name, value or ("auto" if name == "style" else None))
            except (ValueError, KeyError) as exc:
                error = str(exc)


def _short(text: str, n: int = 70) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def main() -> None:
    try:
        TUI().run()
    except KeyboardInterrupt:
        pass
