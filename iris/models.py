"""Model manager behind `iris --models` / `iris -mod`.

    iris -mod                         list every supported model (green = installed, red = missing)
    iris -mod install <name> [...]    download the weights
    iris -mod uninstall <name> [...]  delete the weights from disk
    add -y to skip the confirmation questions

Weights live in the Hugging Face cache (HF_HOME / HF_HUB_CACHE, by default
~/.cache/huggingface/hub), the same place diffusers, transformers and
faster-whisper read them from, so a model downloaded on first use shows up
here too and can be removed here.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.table import Table

from .config import Settings
from .generator import BACKEND_INFO

WHISPER_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}

# Rough GPU memory needed with CPU offload "model" (the largest part must fit in VRAM).
# "sequential" offload runs bigger models on less VRAM, but much more slowly.
VRAM_GB = {"flux2-klein": 13, "flux1-schnell": 24, "qwen-image": 41, "llm": 9}


@dataclass
class Entry:
    name: str
    repo: str
    kind: str              # image | llm | speech
    used_for: str
    active: bool = False
    vram: Optional[int] = None


def registry(settings: Settings) -> list[Entry]:
    backend = settings.get("general", "backend")
    override = settings.get("general", "model_id")
    entries: list[Entry] = []
    for key in ("flux2-klein", "flux1-schnell", "qwen-image"):
        repo = override if (backend == key and override) else BACKEND_INFO[key]["repo"]
        entries.append(Entry(key, repo, "image", "thumbnails", backend == key, VRAM_GB[key]))
    if backend == "diffusers" and override:
        entries.append(Entry("diffusers", override, "image", "thumbnails (custom repo)", True))
    llm_active = settings.get("auto", "llm") == "transformers"
    entries.append(Entry("llm", settings.get("auto", "llm_model"), "llm", "auto mode (prompt + theme)",
                         llm_active, VRAM_GB["llm"]))
    try:                                   # use faster-whisper's own table when it is installed
        from faster_whisper.utils import _MODELS as fw_models
        repos = {k: fw_models.get(k, v) for k, v in WHISPER_REPOS.items()}
    except Exception:
        repos = WHISPER_REPOS
    in_use = {settings.get("speech", "dictation_model")}
    if settings.get("auto", "whisper"):
        in_use.add(settings.get("auto", "whisper_model"))
    for size, repo in repos.items():
        entries.append(Entry(f"whisper-{size}", repo, "speech", "dictation / transcription", size in in_use))
    return entries


def uninstall_repos() -> list[str]:
    """Every model repo Iris may have downloaded: the registry (new models are added there,
    so they are covered automatically) plus every repo Iris recorded while running."""
    import json
    from .config import config_dir
    repos = {e.repo for e in registry(Settings())}
    try:
        repos.update(json.loads((config_dir() / "models_used.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return sorted(repos)


# ------------------------------------------------------------------ cache
def _hub():
    if find_spec("huggingface_hub") is None:
        raise RuntimeError("Model management needs huggingface_hub: pip install -U huggingface_hub")
    import huggingface_hub
    return huggingface_hub


def cache_dir() -> Path:
    from huggingface_hub import constants
    return Path(constants.HF_HUB_CACHE)


def scan() -> dict[str, tuple[int, bool, Path]]:
    """repo_id -> (bytes on disk, download incomplete, folder)."""
    hub = _hub()
    try:
        info = hub.scan_cache_dir()
    except hub.CacheNotFound:
        return {}
    out = {}
    for repo in info.repos:
        if repo.repo_type != "model":
            continue
        incomplete = any((Path(repo.repo_path) / "blobs").glob("*.incomplete"))
        out[repo.repo_id] = (repo.size_on_disk, incomplete, Path(repo.repo_path))
    return out


def gpu_memory_gb() -> Optional[float]:
    if find_spec("torch") is None:
        return None
    try:
        import torch
        if torch.cuda.is_available():
            return torch.cuda.get_device_properties(0).total_memory / 1024 ** 3
    except Exception:
        pass
    return None


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# ------------------------------------------------------------------ list
def list_models(settings: Settings, console: Console) -> None:
    cached = scan()
    gpu = gpu_memory_gb()
    table = Table(show_edge=False, header_style="bold", pad_edge=False)
    for col in ("", "Model", "Used for", "Hugging Face repo", "On disk", "VRAM ≈"):
        table.add_column(col)
    for e in registry(settings):
        size, partial, _ = cached.get(e.repo, (0, False, None))
        if e.repo in cached and not partial:
            colour, disk = "green", human(size)
        elif e.repo in cached:
            colour, disk = "yellow", f"{human(size)} (incomplete)"
        else:
            colour, disk = "red", "missing"
        vram = "CPU ok" if e.kind == "speech" else (f"{e.vram} GB" if e.vram else "?")
        if gpu and e.vram and e.vram > gpu:
            vram = f"[red]{vram}[/]"
        table.add_row("[magenta]●[/]" if e.active else "", f"[bold {colour}]{e.name}[/]", e.used_for,
                      f"[dim]{e.repo}[/]", f"[{colour}]{disk}[/]", vram)
    console.print(table)
    known = {e.repo for e in registry(settings)}
    others = {r: v for r, v in cached.items() if r not in known}
    total = sum(v[0] for v in cached.values())
    gpu_txt = f"Your GPU: {gpu:.0f} GB." if gpu else "No CUDA GPU detected (or PyTorch not installed)."
    console.print("\n[magenta]●[/] selected in settings   [green]installed[/]   [yellow]incomplete[/]   "
                  "[red]missing[/]   VRAM in red = more than your GPU has")
    console.print(f"[dim]{gpu_txt} Cache: {cache_dir()} ({human(total)} in total)[/]")
    if others:
        console.print("[dim]Other models in the cache: "
                      + ", ".join(f"{r} ({human(v[0])})" for r, v in sorted(others.items())) + "[/]")
    console.print("[dim]iris -mod install <model>   |   iris -mod uninstall <model>   (add -y to skip questions)[/]")


# ------------------------------------------------------------------ install
def pick_files(files: dict[str, int], kind: str) -> list[str]:
    """Keep only the files the app actually loads (no duplicate single-file checkpoints)."""
    names = set(files)
    skip_ext = (".onnx", ".onnx_data", ".msgpack", ".h5", ".gguf", ".ot", ".tflite")

    def keep(f: str) -> bool:
        low = f.lower()
        if low.endswith(skip_ext) or low.startswith((".git", "onnx/", "flax", "original/")):
            return False
        if kind == "speech":
            return True
        folder = f.rsplit("/", 1)[0] + "/" if "/" in f else ""
        weights = low.endswith((".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".sft"))
        if "model_index.json" in names:                     # diffusers-format repo
            if not folder and (weights or low.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))):
                return False      # root single-file checkpoint / preview images duplicate the folders
        if weights and not low.endswith(".safetensors") and any(
                n.startswith(folder) and "/" not in n[len(folder):] and n.endswith(".safetensors")
                for n in names):
            return False                   # prefer safetensors over .bin in the same folder
        if ".fp16." in low and f.replace(".fp16.", ".") in names:
            return False                   # skip half-precision variants of the same file
        return True

    return [f for f in files if keep(f)]


def _files_to_download(repo: str, kind: str) -> tuple[list[str], int]:
    hub = _hub()
    info = hub.HfApi().model_info(repo, files_metadata=True)
    files = {s.rfilename: (s.size or 0) for s in info.siblings}
    chosen = pick_files(files, kind)
    return chosen, sum(files[f] for f in chosen)


def _confirm(console: Console, question: str, default: bool, yes: bool) -> bool:
    if yes:
        return True
    hint = "[Y/n]" if default else "[y/N]"
    try:
        answer = console.input(f"{question} {hint} ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer in ("y", "yes", "s", "si", "sì")


def resolve(names: list[str], settings: Settings) -> list[Entry]:
    entries = {e.name: e for e in registry(settings)}
    by_repo = {e.repo.lower(): e for e in entries.values()}
    out = []
    for name in names:
        e = entries.get(name.lower()) or by_repo.get(name.lower())
        if e is None and "/" in name:      # any other Hugging Face repo id
            e = Entry(name, name, "image", "custom repo")
        if e is None:
            raise ValueError(f"Unknown model '{name}'. Run `iris -mod` to see the names.")
        out.append(e)
    return out


def install(names: list[str], settings: Settings, console: Console, yes: bool = False) -> None:
    hub = _hub()
    if not names:
        raise ValueError("Which model? e.g. iris -mod install flux2-klein")
    gpu = gpu_memory_gb()
    for e in resolve(names, settings):
        console.print(f"\n[bold]{e.name}[/]  [dim]{e.repo}[/]")
        try:
            files, size = _files_to_download(e.repo, e.kind)
        except hub.errors.GatedRepoError:
            raise RuntimeError(f"{e.repo} is gated: accept its licence on https://huggingface.co/{e.repo} "
                               "and log in with `hf auth login`, then try again.") from None
        except hub.errors.RepositoryNotFoundError:
            raise RuntimeError(f"{e.repo} was not found on Hugging Face.") from None
        cache = cache_dir()
        cache.mkdir(parents=True, exist_ok=True)
        have = scan().get(e.repo, (0, False, None))[0]
        free = shutil.disk_usage(cache).free
        console.print(f"Download about [bold]{human(max(0, size - have))}[/] ({len(files)} files) to {cache}. "
                      f"Free space: {human(free)}.")
        if size - have > free:
            raise RuntimeError("Not enough free disk space.")
        if gpu and e.vram and e.vram > gpu:
            console.print(f"[yellow]Heads-up: this model needs about {e.vram} GB of VRAM and your GPU has "
                          f"{gpu:.0f} GB. It would only run with `iris -set offload sequential`, very slowly.[/]")
            if not _confirm(console, "Download it anyway?", False, yes):
                console.print("[dim]Skipped.[/]")
                continue
        elif not _confirm(console, "Continue?", True, yes):
            console.print("[dim]Skipped.[/]")
            continue
        from .config import record_model
        record_model(e.repo)
        hub.snapshot_download(e.repo, allow_patterns=files)       # shows per-file progress with ETAs
        console.print(f"[green]✓ {e.name} installed[/]")


def uninstall(names: list[str], settings: Settings, console: Console, yes: bool = False) -> None:
    if not names:
        raise ValueError("Which model? e.g. iris -mod uninstall qwen-image")
    cached = scan()
    for e in resolve(names, settings):
        if e.repo not in cached:
            console.print(f"[dim]{e.name} ({e.repo}) is not installed.[/]")
            continue
        size, _partial, folder = cached[e.repo]
        if not _confirm(console, f"Delete [bold]{e.repo}[/] ({human(size)}) from disk?", False, yes):
            console.print("[dim]Kept.[/]")
            continue
        shutil.rmtree(folder, ignore_errors=False)
        console.print(f"[green]✓ Deleted {e.name}, freed {human(size)}[/]")
        if e.active and e.kind == "image":
            console.print("[yellow]This was your selected image model. Pick another one, e.g. "
                          "`iris -set backend flux2-klein`, or it will be downloaded again on the next run.[/]")
        elif e.active and e.kind == "llm":
            console.print("[yellow]This is your auto-mode LLM; it will be downloaded again the next time "
                          "auto mode runs (or use `iris -set llm ollama`).[/]")
