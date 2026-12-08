"""Command line entry point: `iris ...`"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

from . import __version__
from .config import (CHOICES, RESOLUTION_PRESETS, SECTIONS, STYLES, Settings, State,
                     style_label,
                     resolve_text)

USE_DEFAULT = "\0default"     # marker: option given without a value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="iris", allow_abbrev=False,
        description="Iris - generate YouTube thumbnails (5 video + 5 Shorts) from a prompt and a theme.",
        epilog=(
            "examples:\n"
            '  iris -p "I tried every budget app for a month" -n finance -r\n'
            "  iris -r prompt.txt theme.txt -m shorts\n"
            "  iris -ar https://youtu.be/VIDEO_ID\n"
            "  iris -set prompt path C:\\notes\\prompt.txt\n"
            "  iris -set backend qwen-image\n"
            "  iris -set video_resolution 1920x1080   iris -set style cartoon\n"
            "  iris -set remember                     (toggles on/off)\n"
            "  iris -mod                              (models: green installed, red missing)\n"
            "  iris -mod uninstall qwen-image         iris -mod install flux2-klein\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("-s", "--start", action="store_true", help="start the GUI")
    p.add_argument("-t", "--tui", action="store_true", help="start the TUI")
    p.add_argument("-p", "--prompt", nargs="?", const=USE_DEFAULT, metavar="TEXT|FILE",
                   help="set the prompt (no value: use the default prompt file/text)")
    p.add_argument("-n", "--theme", nargs="?", const=USE_DEFAULT, metavar="TEXT|FILE",
                   help="set the theme (no value: use the default theme file/text)")
    p.add_argument("-a", "--auto", metavar="LINK", help="derive prompt and theme from a YouTube video and print them")
    p.add_argument("-r", "--run", nargs="*", metavar="TEXT|FILE",
                   help="generate thumbnails; optional PROMPT and THEME override the stored ones")
    p.add_argument("-e", "--edit", nargs="+", metavar=("prompt|theme", "VALUE"),
                   help="edit the stored prompt or theme; without VALUE an edit window opens")
    p.add_argument("-set", "--settings", nargs="*", metavar="ARG",
                   help="-set <setting> toggles an on/off setting (or shows a value); "
                        "-set <setting> <value> sets it; -set alone lists everything. "
                        "<setting> is a key (video_count) or <section> <key> (prompt path)")
    p.add_argument("-ar", dest="auto_run", metavar="LINK", help="auto mode, then generate")
    p.add_argument("-ggd", action="store_true", help="ask for the prompt, then the theme, then generate")
    p.add_argument("-init", "--init", action="store_true",
                   help="set up the environment: pip install, PyTorch, AI libraries, optional modules")
    p.add_argument("-om", "--opt-mods", action="store_true", help="install optional modules")
    p.add_argument("--launch", action="store_true", help="open the Iris folder with its environment active")
    p.add_argument("--update", nargs="?", const="ask", metavar="latest",
                   help="update from GitHub releases; `--update latest` picks the newest without asking")
    p.add_argument("--uninstall", action="store_true",
                   help="remove Iris completely (add --keep-models to keep the AI models)")
    p.add_argument("--keep-models", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--pre", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-mod", "--models", nargs="*", metavar="ACTION",
                   help="list supported models (green = installed, red = missing); "
                        "-mod install <model> downloads, -mod uninstall <model> deletes the weights")
    p.add_argument("-y", "--yes", action="store_true", help="answer yes to confirmation questions")
    p.add_argument("-m", "--mode", choices=("default", "shorts", "video"),
                   help="which thumbnails to generate (default: the saved mode setting)")
    p.add_argument("-o", "--output", metavar="DIR", help="folder for the zip (default: saved output_dir)")
    p.add_argument("-V", "--version", action="version", version=f"Iris {__version__}")
    return p


# ------------------------------------------------------------------ helpers
def run_generation(prompt: str, theme: str, mode: str, settings: Settings, console: Console,
                   output: str | None = None, snapshots: list[str] | None = None) -> Path:
    from .generator import default_zip_name, export_zip, generate, unique_path
    from .term_progress import RichProgress

    console.print(Panel(f"[bold]Prompt[/]  {prompt}\n[bold]Theme[/]   {theme}\n[bold]Mode[/]    {mode}"
                        f"   [dim]backend: {settings.get('general', 'backend')}"
                        f"   style: {style_label(settings.get('general', 'style'))}"
                        + (f"   starting from {len(snapshots)} video snapshots" if snapshots else "") + "[/]",
                        title="Iris", border_style="magenta"))
    if settings.get("general", "no_text"):
        from . import notext
        if not notext.available():
            console.print("[yellow]No-text check not installed (add it with: iris -om): "
                          "text is only discouraged through the prompt.[/]")
    with RichProgress(console) as hub:
        thumbs = generate(prompt, theme, mode, settings, hub, snapshots=snapshots)
    out_dir = Path(output or settings.get("general", "output_dir")).expanduser()
    zip_path = export_zip(thumbs, unique_path(out_dir / default_zip_name(prompt)), prompt, theme)
    state = State()
    state.last_zip = str(zip_path)
    state.save()
    console.print(f"\n[green]Saved {len(thumbs)} thumbnails to[/] {zip_path}")
    return zip_path


def run_auto(link: str, settings: Settings, state: State, console: Console):
    from .auto import analyze
    from .term_progress import RichProgress

    console.print(f"[bold]Analysing[/] {link}")
    with RichProgress(console) as hub:
        result = analyze(link, settings, hub)
    for w in result.warnings:
        console.print(f"[yellow]! {w}[/]")
    state.set("prompt", result.prompt)
    state.set("theme", result.theme)
    state.set("link", link)
    console.print(f"[bold]Prompt:[/] {result.prompt}")
    console.print(f"[bold]Theme:[/] {result.theme}")
    if result.snapshots:
        console.print(f"[dim]{len(result.snapshots)} snapshots taken "
                      f"(used as starting images with -ar, in the GUI and in the TUI).[/]")
    return result


def _show(settings: Settings, section: str, key: str, console: Console) -> None:
    value = settings.get(section, key)
    extra = ""
    if (section, key) in CHOICES:
        extra = f"   [dim]options: {', '.join(CHOICES[(section, key)])}[/]"
    elif settings.is_bool(section, key):
        extra = f"   [dim]run `iris -set {key}` again to toggle[/]"
    elif key == "style":
        extra = (f"   [dim]({style_label(value)})  options: {', '.join(STYLES)}, "
                 f"or any other text for a custom style[/]")
    elif key.endswith("_resolution"):
        kind = "video" if key.startswith("video") else "shorts"
        extra = f"   [dim]presets: {', '.join(RESOLUTION_PRESETS[kind])} (or any WxH)[/]"
    elif key.endswith("_count"):
        extra = "   [dim]1 to 10[/]"
    console.print(f"{section}.{key} = [cyan]{value}[/]{extra}")


def handle_settings(args: list[str], settings: Settings, console: Console) -> None:
    """-set                          list everything
    -set <section>                   list a section
    -set <key>                       toggle an on/off setting, or show the value
    -set <key> <value>               set a value
    <key> may also be written as `<section> <key>` or `<section>.<key>`."""
    if not args:
        for section in SECTIONS:
            console.print(f"[bold]{section}[/]")
            for key, value in settings[section].items():
                console.print(f"  {key:<20} [cyan]{value}[/]")
        return
    if args[0] in SECTIONS and (len(args) == 1 or args[1] in settings[args[0]]):
        section = args[0]
        if len(args) == 1:
            for key in settings[section]:
                _show(settings, section, key, console)
            return
        key, rest = args[1], args[2:]
    else:
        section, key = settings.resolve_key(args[0])
        rest = args[1:]

    if not rest:
        if settings.is_bool(section, key):
            value = settings.toggle(section, key)
            _after_change(section, key, settings, console)
            console.print(f"[green]{section}.{key} = {value}[/]")
        else:
            _show(settings, section, key, console)
        return
    raw = " ".join(rest)
    if key == "path" and raw and not Path(raw).expanduser().is_file():
        console.print(f"[yellow]Warning: {raw} does not exist yet.[/]")
    settings.set(section, key, raw)
    _after_change(section, key, settings, console)
    label = f"  ({style_label(settings.get(section, key))})" if key == "style" else ""
    console.print(f"[green]{section}.{key} = {settings.get(section, key)}{label}[/]")


def _after_change(section: str, key: str, settings: Settings, console: Console) -> None:
    if (section, key) == ("auto", "remember"):
        State().save()          # switching it off forgets the stored link and auto prompts right away
    other = Settings.EXCLUSIVE.get((section, key))
    if other and settings.get(section, key):
        console.print(f"[dim]({other[0]}.{other[1]} is off: the two settings exclude each other)[/]")
    if (section, key) == ("general", "no_text") and settings.get(section, key):
        from . import notext
        if not notext.available():
            console.print("[yellow]The text check isn't installed, so only the prompt asks for no text. "
                          "Add it with: iris -om  (No-text check)[/]")


def run_manager(args) -> int:
    import subprocess
    manager = Path(__file__).resolve().parent.parent / "iris_manager.py"
    if not manager.exists():
        print("This copy of Iris wasn't installed with the installer, so --launch/--update/--uninstall "
              "are not available.")
        return 1
    if args.launch:
        cmd = ["--launch"]
    elif args.update:
        cmd = ["--update"] + (["latest"] if args.update == "latest" else []) + (["--pre"] if args.pre else [])
    else:
        cmd = ["--uninstall"] + (["--keep-models"] if args.keep_models else [])
    if args.yes:
        cmd.append("--yes")
    return subprocess.call([sys.executable, str(manager), *cmd])


def ask(field: str, state: State, settings: Settings):
    from . import keyinput
    value = keyinput.read_text(f"Define {field.title()}  [text or path to a .txt file]", getattr(state, field))
    if value is keyinput.CANCEL:
        return None
    return resolve_text(value or None, field, settings)


# ------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        parser.print_help()
        return 0
    args = parser.parse_args(argv)
    console = Console()
    settings = Settings()
    state = State()
    if args.run is not None and len(args.run) > 2:
        parser.error("--run takes at most two values: PROMPT THEME")

    # installation commands: handled by the manager in the install folder
    if args.init or args.opt_mods:
        from . import setup_env
        return setup_env.main(["init" if args.init else "optmods"])
    if args.launch or args.update or args.uninstall:
        return run_manager(args)

    mode = args.mode or settings.get("general", "mode")
    try:
        if args.models is not None:
            from . import models
            action, names = (args.models[0].lower(), args.models[1:]) if args.models else ("list", [])
            if action in ("list", "ls"):
                models.list_models(settings, console)
            elif action in ("install", "add", "download"):
                models.install(names, settings, console, args.yes)
            elif action in ("uninstall", "remove", "rm", "delete"):
                models.uninstall(names, settings, console, args.yes)
            else:
                raise ValueError(f"Unknown models action '{action}'. Use: iris -mod, iris -mod install <model> "
                                 "or iris -mod uninstall <model>")

        if args.settings is not None:
            handle_settings(args.settings, settings, console)

        if args.edit:
            field = args.edit[0].lower()
            if field not in ("prompt", "theme"):
                parser.error("--edit expects 'prompt' or 'theme'")
            if len(args.edit) > 1:
                state.set(field, resolve_text(" ".join(args.edit[1:]), field, settings))
                console.print(f"[green]{field.title()} updated.[/]")
            else:
                from .gui.edit_dialog import edit_value
                new = edit_value(field, getattr(state, field))
                if new is None:
                    console.print("[dim]Edit cancelled.[/]")
                else:
                    state.set(field, new)
                    console.print(f"[green]{field.title()} updated.[/]")

        if args.prompt is not None:
            state.set("prompt", resolve_text(None if args.prompt == USE_DEFAULT else args.prompt, "prompt", settings))
            console.print(f"[bold]Prompt set:[/] {state.prompt}")
        if args.theme is not None:
            state.set("theme", resolve_text(None if args.theme == USE_DEFAULT else args.theme, "theme", settings))
            console.print(f"[bold]Theme set:[/] {state.theme}")

        if args.auto:
            run_auto(args.auto, settings, state, console)
        if args.auto_run:
            result = run_auto(args.auto_run, settings, state, console)
            run_generation(state.prompt, state.theme, mode, settings, console, args.output,
                           snapshots=result.snapshots)

        if args.ggd:
            for field in ("prompt", "theme"):
                value = ask(field, state, settings)
                if value is None:
                    console.print("[dim]Cancelled.[/]")
                    return 1
                state.set(field, value)
            run_generation(state.prompt, state.theme, mode, settings, console, args.output)

        if args.run is not None:
            prompt = resolve_text(args.run[0], "prompt", settings) if len(args.run) >= 1 else state.prompt
            theme = resolve_text(args.run[1], "theme", settings) if len(args.run) >= 2 else state.theme
            if not prompt or not theme:
                missing = " and ".join(n for n, v in (("prompt", prompt), ("theme", theme)) if not v)
                raise ValueError(f"No {missing} defined. Use -p / -n, or pass them to -r.")
            if args.run:
                state.set("prompt", prompt)
                state.set("theme", theme)
            run_generation(prompt, theme, mode, settings, console, args.output)
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelled.[/]")
        return 130
    except Exception as exc:   # yt-dlp, model and file errors all end up here
        console.print(f"[red]Error:[/] {exc}")
        return 1

    if args.tui:
        from .tui import main as tui_main
        tui_main()
    if args.start:
        from .gui.app import main as gui_main
        return gui_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
