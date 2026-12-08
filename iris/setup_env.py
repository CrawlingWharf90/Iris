"""Environment setup: `iris -init` and the optional-module picker (`iris -om`).

Standard library only: `iris -init` runs before any dependency is installed.
Run as a module too:  python -m iris.setup_env init | optmods | refresh
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu128"
TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"

# Optional modules = the pip extras in pyproject.toml. New ones only need a line here.
#   (extra name, title, description, import names that prove it is installed)
OPTIONAL_MODULES = [
    ("speech", "Dictation & audio transcription",
     "Dictate prompts in the GUI; transcribe videos without captions in auto mode", ("sounddevice", "faster_whisper")),
    ("notext", "No-text check",
     "Enforces 'No text in images' (OCR check, regenerate, paint out)", ("rapidocr_onnxruntime",)),
]

if os.name == "nt":
    os.system("")                       # turn on ANSI colours in the Windows console
GREEN, RED, YELLOW, BOLD, DIM, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[2m", "\033[0m"


def say(text: str = "", colour: str = "") -> None:
    print(f"{colour}{text}{RESET}" if colour else text, flush=True)


def in_venv() -> bool:
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def pip(*args: str) -> None:
    cmd = [sys.executable, "-m", "pip", *args]
    say(f"\n> pip {' '.join(args)}", BOLD)
    if subprocess.call(cmd) != 0:
        raise SystemExit(f"{RED}pip failed: pip {' '.join(args)}{RESET}")


def unlock_console_script() -> None:
    """Windows can't overwrite a running iris.exe, but it can rename it: move it aside before pip."""
    if os.name != "nt":
        return
    scripts = Path(sys.executable).parent
    for old in scripts.glob("iris.exe.old-*"):
        try:
            old.unlink()
        except OSError:
            pass
    exe = scripts / "iris.exe"
    if exe.exists():
        try:
            exe.rename(scripts / f"iris.exe.old-{int(time.time())}")
        except OSError:
            pass


def torch_index() -> tuple[list[str], str]:
    if platform.system() == "Darwin":
        return [], "macOS: standard build (Apple GPU via MPS)"
    if shutil.which("nvidia-smi"):
        return ["--index-url", TORCH_CUDA_INDEX], "NVIDIA GPU found: CUDA 12.8 build"
    return ["--index-url", TORCH_CPU_INDEX], "no NVIDIA GPU found: CPU build (generation will be very slow)"


def installed_extras() -> list[str]:
    return [name for name, _t, _d, mods in OPTIONAL_MODULES if all(find_spec(m) for m in mods)]


# ------------------------------------------------------------------ selection (same rules as the TUI)
def parse_choice(text: str, count: int) -> list[int] | None:
    """'12', '1,2', '1 2', '1-2' -> [1, 2]; '0' (anywhere) -> []; None for invalid input."""
    text = text.strip()
    if not text:
        return []
    tokens = re.split(r"[\s,;\-]+", text) if re.search(r"[\s,;\-]", text) else list(text)
    picked: list[int] = []
    for tok in filter(None, tokens):
        if not tok.isdigit() or int(tok) > count:
            return None
        if int(tok) == 0:                 # weight 99: wins over everything
            return []
        if int(tok) not in picked:
            picked.append(int(tok))
    return picked


def optional_menu(ask: bool = True) -> None:
    have = set(installed_extras())
    say("\nOptional modules", BOLD)
    for i, (name, title, desc, _mods) in enumerate(OPTIONAL_MODULES, 1):
        status = f"{GREEN}installed{RESET}" if name in have else f"{RED}not installed{RESET}"
        say(f"  {BOLD}{i}{RESET}. {title:<34} {status}")
        say(f"     {desc}", DIM)
    say(f"\n  {BOLD}0{RESET}. None")
    if not ask:
        return
    while True:
        try:
            answer = input("\nPick one or more (e.g. 1, 12, 1,2 or 1 2), 0 for none: ")
        except EOFError:
            answer = "0"
        picked = parse_choice(answer, len(OPTIONAL_MODULES))
        if picked is not None:
            break
        say("Please type the numbers from the list.", YELLOW)
    if not picked:
        say("No optional modules installed. Run  iris -om  any time to add them.", DIM)
        return
    unlock_console_script()
    failed = []
    for i in picked:                    # one at a time: a module that fails doesn't block the others
        name, title = OPTIONAL_MODULES[i - 1][:2]
        try:
            pip("install", "-e", f"{ROOT}[{name}]")
        except SystemExit:
            failed.append(title)
    if failed:
        say(f"\nCould not install: {', '.join(failed)}. The rest of Iris works without them; "
            "see the pip error above (often a Python version without ready-made packages).", YELLOW)
    else:
        say("Optional modules installed.", GREEN)


# ------------------------------------------------------------------ commands
def init() -> None:
    if not in_venv():
        say("Warning: not running inside a virtual environment; packages go into this Python.", YELLOW)
    say(f"Setting up Iris in {ROOT}", BOLD)
    unlock_console_script()
    pip("install", "--upgrade", "pip")
    pip("install", "-e", str(ROOT))
    index, why = torch_index()
    say(f"\nPyTorch: {why}", DIM)
    pip("install", "torch", *index)
    pip("install", "-r", str(ROOT / "requirements-ai.txt"))
    say("\nCore setup done.", GREEN)
    optional_menu()
    say("\nNext steps:", BOLD)
    say("  iris -mod                      see the AI models (download one with: iris -mod install flux2-klein)")
    say("  iris -s                        start the GUI      iris -t  start the TUI      iris -h  all commands")


def refresh() -> None:
    """After an update: reinstall the package (new dependencies) keeping the chosen extras."""
    extras = installed_extras()
    unlock_console_script()
    target = f"{ROOT}[{','.join(extras)}]" if extras else str(ROOT)
    pip("install", "-e", target)
    if find_spec("torch") is not None:
        pip("install", "-r", str(ROOT / "requirements-ai.txt"))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else "init"
    try:
        {"init": init, "optmods": optional_menu, "refresh": refresh}[command]()
    except KeyError:
        print("usage: python -m iris.setup_env [init|optmods|refresh]")
        return 2
    except KeyboardInterrupt:
        say("\nCancelled.", YELLOW)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
