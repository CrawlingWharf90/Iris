#!/usr/bin/env python3
"""Iris manager: the system-wide `iris` command (bin/iris, bin/iris.cmd) hands these to it.

    iris --launch                 open the Iris folder with its virtual environment active
                                  (creates .venv first if it doesn't exist)
    iris -init                    set up the environment (pip install, PyTorch, AI libraries, optional modules)
    iris -om / --opt-mods         install optional modules
    iris --update [latest]        update from the GitHub releases page; asks which version
                                  when several are newer, `latest` picks the newest
    iris --uninstall [-y]         remove Iris completely (files, settings, models, PATH entry)
                                  --keep-models keeps the downloaded AI models

Internal (used by the installers):  --ensure-venv,  purge [--yes] [--keep-models]

Standard library only, cross-platform. Runs from the install folder.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
WINDOWS = os.name == "nt"
VENV_PY = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
MANIFEST = ROOT / ".install.json"
# Kept when an update replaces the files
PRESERVE = {".venv", ".python", ".install.json", ".update_backup"}
RC_START, RC_END = "# >>> iris >>>", "# <<< iris <<<"
RC_CANDIDATES = (".bashrc", ".bash_profile", ".zshrc", ".profile")

if WINDOWS:
    os.system("")                       # ANSI colours in the Windows console
GREEN, RED, YELLOW, BOLD, DIM, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[2m", "\033[0m"


def say(text: str = "", colour: str = "") -> None:
    print(f"{colour}{text}{RESET}" if colour else text, flush=True)


def ask(question: str, default: bool, yes: bool = False) -> bool:
    if yes:
        return True
    try:
        answer = input(f"{question} {'[Y/n]' if default else '[y/N]'} ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer in ("y", "yes", "s", "si", "sì")


def preserved(name: str) -> bool:
    return name in PRESERVE or name.lower().startswith("unins")      # Inno Setup's uninstaller files


# ------------------------------------------------------------------ info
def current_version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


def repo_name() -> str:
    text = (ROOT / "iris" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__repo__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("No __repo__ set in iris/__init__.py")
    return match.group(1)


def load_manifest() -> dict:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_manifest(data: dict) -> None:
    MANIFEST.write_text(json.dumps(data, indent=2), encoding="utf-8")


def config_dir() -> Path:
    """Same rules as iris/config.py (kept in sync on purpose, no imports needed)."""
    override = os.environ.get("IRIS_CONFIG_DIR")
    if override:
        return Path(override)
    if WINDOWS:
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Iris"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Iris"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "iris"


def hf_cache() -> Path:
    for var in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(var):
            return Path(os.environ[var])
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]) / "hub"
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "huggingface" / "hub"


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def inside_root(path: Path) -> bool:
    try:
        path.resolve().relative_to(ROOT)
        return True
    except ValueError:
        return False


# ------------------------------------------------------------------ venv / launch
def ensure_venv() -> None:
    if VENV_PY.exists():
        return
    say(f"Creating the virtual environment in {VENV} ...", BOLD)
    if subprocess.call([sys.executable, "-m", "venv", str(VENV)]) != 0:
        hint = "" if WINDOWS else " (on Debian/Ubuntu: sudo apt install python3-venv)"
        raise SystemExit(f"{RED}Could not create the virtual environment{hint}.{RESET}")


def launch() -> int:
    """Open a shell in the install folder with the environment active.

    On Windows in cmd, bin/iris.cmd does this inside the current window; this
    path is used from PowerShell, from inside the environment, and on macOS/Linux,
    where a program can't change its parent shell: it opens a subshell instead.
    """
    ensure_venv()
    if os.environ.get("VIRTUAL_ENV") and Path(os.environ["VIRTUAL_ENV"]).resolve() == VENV.resolve():
        say(f"The Iris environment is already active. Install folder: {ROOT}")
        return 0
    say(f"Iris environment active in {ROOT}. Type 'exit' to leave it.", GREEN)
    if WINDOWS:
        return subprocess.call(["cmd", "/k", f'cd /d "{ROOT}" && "{VENV}\\Scripts\\activate.bat"'])
    shell = os.environ.get("SHELL") or "/bin/sh"
    name = Path(shell).name
    env = dict(os.environ)
    os.chdir(ROOT)
    activate = VENV / "bin" / "activate"
    if name == "bash":
        rc = VENV / "iris_bashrc"
        rc.write_text(f'[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"\n. "{activate}"\n', encoding="utf-8")
        os.execvpe(shell, [shell, "--rcfile", str(rc), "-i"], env)
    if name == "zsh":
        zdot = VENV / "iris_zsh"
        zdot.mkdir(exist_ok=True)
        (zdot / ".zshrc").write_text(
            f'ZDOTDIR="$HOME"; [ -f "$HOME/.zshrc" ] && . "$HOME/.zshrc"\n. "{activate}"\n', encoding="utf-8")
        env["ZDOTDIR"] = str(zdot)
        os.execvpe(shell, [shell, "-i"], env)
    if name == "fish":
        os.execvpe(shell, [shell, "-C", f'source "{VENV}/bin/activate.fish"'], env)
    # any other shell: set what `activate` sets
    env["VIRTUAL_ENV"] = str(VENV)
    env["PATH"] = f"{VENV / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    env.pop("PYTHONHOME", None)
    os.execvpe(shell, [shell, "-i"], env)
    return 0


def run_in_venv(*args: str) -> int:
    ensure_venv()
    return subprocess.call([str(VENV_PY), "-m", "iris.setup_env", *args], cwd=ROOT)


# ------------------------------------------------------------------ update
def parse_version(tag: str) -> tuple:
    nums = re.findall(r"\d+", tag)
    return tuple(int(n) for n in nums[:4]) if nums else (0,)


def fetch_json(url: str):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "iris-updater"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def api_base() -> str:
    return os.environ.get("IRIS_GITHUB_API", "https://api.github.com")      # overridable for testing


def download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "iris-updater"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done, start = 0, time.monotonic()
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            speed = done / max(1e-3, time.monotonic() - start)
            if total:
                eta = (total - done) / max(1.0, speed)
                bar = "#" * int(30 * done / total)
                print(f"\r  [{bar:<30}] {done * 100 // total:3d}%  {human(done)}/{human(total)}  "
                      f"ETA {int(eta // 60):02d}:{int(eta % 60):02d}   ", end="", flush=True)
            else:
                print(f"\r  {human(done)} downloaded ({human(speed)}/s)   ", end="", flush=True)
    print()


def update(args: list[str]) -> int:
    pick_latest = "latest" in args
    include_pre = "--pre" in args
    yes = "-y" in args or "--yes" in args
    repo = repo_name()
    current = current_version()
    say(f"Iris {current}: checking https://github.com/{repo}/releases ...")
    try:
        releases = fetch_json(f"{api_base()}/repos/{repo}/releases?per_page=100")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{RED}GitHub answered {exc.code} for {repo}"
                         f"{' (no releases yet, or the repo is private)' if exc.code == 404 else ''}.{RESET}")
    except urllib.error.URLError as exc:
        raise SystemExit(f"{RED}Can't reach GitHub: {exc.reason}{RESET}")
    newer = [r for r in releases
             if not r.get("draft") and (include_pre or not r.get("prerelease"))
             and parse_version(r["tag_name"]) > parse_version(current)]
    newer.sort(key=lambda r: parse_version(r["tag_name"]), reverse=True)
    if not newer:
        say("You have the latest version.", GREEN)
        return 0
    if pick_latest:
        chosen = newer[0]
    elif len(newer) == 1:
        chosen = newer[0]
        say(f"\nNew version: {BOLD}{chosen['tag_name']}{RESET}  {chosen.get('name') or ''}")
        _notes(chosen)
        if not ask("Update now?", True, yes):
            return 0
    else:
        say(f"\n{len(newer)} newer versions are available:", BOLD)
        for i, r in enumerate(newer, 1):
            date = (r.get("published_at") or "")[:10]
            tag = " (pre-release)" if r.get("prerelease") else ""
            say(f"  {BOLD}{i}{RESET}. {r['tag_name']:<10} {date}  {r.get('name') or ''}{tag}"
                + (f"  {GREEN}latest{RESET}" if i == 1 else ""))
        say(f"  {BOLD}0{RESET}. Cancel")
        while True:
            try:
                answer = input("\nWhich version? ").strip()
            except EOFError:
                answer = "0"
            if answer.isdigit() and int(answer) <= len(newer):
                break
            say("Type one of the numbers.", YELLOW)
        if answer == "0":
            return 0
        chosen = newer[int(answer) - 1]
    return apply_update(chosen)


def _notes(release: dict) -> None:
    body = (release.get("body") or "").strip().splitlines()
    for line in body[:8]:
        say(f"  {line}", DIM)


def apply_update(release: dict) -> int:
    tag = release["tag_name"]
    say(f"\nDownloading {tag} ...", BOLD)
    work = Path(tempfile.mkdtemp(prefix="iris_update_"))
    backup = ROOT / ".update_backup"
    moved_new: list[Path] = []
    try:
        archive = work / "release.zip"
        download(release["zipball_url"], archive)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(work / "src")
        tops = [p for p in (work / "src").iterdir() if p.is_dir()]
        src = next((p for p in tops if (p / "pyproject.toml").exists()), None)
        if src is None:
            raise RuntimeError("the release archive doesn't contain Iris")
        if backup.exists():
            shutil.rmtree(backup)
        backup.mkdir()
        for entry in list(ROOT.iterdir()):           # current files -> backup
            if not preserved(entry.name):
                shutil.move(str(entry), str(backup / entry.name))
        for entry in src.iterdir():                  # new files -> install folder
            if not preserved(entry.name):
                target = ROOT / entry.name
                shutil.move(str(entry), str(target))
                moved_new.append(target)
        if not WINDOWS:
            for script in ("bin/iris", "unix_installer.sh", "iris_manager.py"):
                p = ROOT / script
                if p.exists():
                    p.chmod(p.stat().st_mode | 0o111)
        if VENV_PY.exists():
            say("\nUpdating dependencies ...", BOLD)
            if subprocess.call([str(VENV_PY), "-m", "iris.setup_env", "refresh"], cwd=ROOT) != 0:
                raise RuntimeError("installing the new dependencies failed")
    except BaseException as exc:
        say(f"\nUpdate failed: {exc}. Restoring the previous version ...", RED)
        for target in moved_new:
            shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
        if backup.exists():
            for entry in backup.iterdir():
                if not (ROOT / entry.name).exists():
                    shutil.move(str(entry), str(ROOT / entry.name))
            shutil.rmtree(backup, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)
        return 1
    shutil.rmtree(backup, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    data = load_manifest()
    data["version"] = current_version()
    save_manifest(data)
    _windows_display_version(current_version())
    say(f"\nIris updated to {current_version()}.", GREEN)
    return 0


def _windows_display_version(version: str) -> None:
    if not WINDOWS:
        return
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F3C2B1A-6D4E-4F7A-9B1C-2E5D7A9C4F10}_is1"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, version)
    except OSError:
        pass


# ------------------------------------------------------------------ uninstall
def model_repos() -> list[str]:
    """Every model Iris knows or has used: the model registry (grows with the project)
    plus the list of models Iris recorded while running (custom repos included)."""
    repos: set[str] = set()
    if VENV_PY.exists():
        code = "import json; from iris.models import uninstall_repos; print(json.dumps(uninstall_repos()))"
        try:
            out = subprocess.run([str(VENV_PY), "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
            if out.returncode == 0:
                repos.update(json.loads(out.stdout.strip().splitlines()[-1]))
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
    try:   # fallback that needs nothing installed
        repos.update(json.loads((config_dir() / "models_used.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return sorted(repos)


def model_folders() -> list[tuple[str, Path, int]]:
    cache = hf_cache()
    found = []
    for repo in model_repos():
        folder = cache / ("models--" + repo.replace("/", "--"))
        if folder.exists():
            found.append((repo, folder, size_of(folder)))
    return found


def temp_leftovers() -> list[Path]:
    tmp = Path(tempfile.gettempdir())
    return [p for pattern in ("iris_snapshots_*", "iris_audio_*", "iris_update_*") for p in tmp.glob(pattern)]


def rc_files_with_block() -> list[Path]:
    if WINDOWS:
        return []
    home = Path.home()
    files = [home / name for name in RC_CANDIDATES]
    files += [Path(p) for p in load_manifest().get("rc_files", [])]
    seen, out = set(), []
    for f in files:
        if f not in seen and f.exists() and RC_START in f.read_text(encoding="utf-8", errors="ignore"):
            out.append(f)
        seen.add(f)
    return out


def remove_rc_block(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="ignore")
    # the installer appended "\n<block>\n": remove exactly that, so the file is as it was before
    cleaned = re.sub(rf"\n?{re.escape(RC_START)}.*?{re.escape(RC_END)}\n?", "", text, flags=re.S)
    path.write_text(cleaned, encoding="utf-8")


def fish_conf() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "fish" / "conf.d" / "iris.fish"


def remove_path(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    else:
        try:
            p.unlink()
        except OSError:
            pass


def purge(yes: bool, keep_models: bool, quiet: bool = False) -> None:
    """Delete everything Iris created outside its install folder."""
    if not keep_models:
        for repo, folder, size in model_folders():
            remove_path(folder)
            remove_path(hf_cache() / ".locks" / folder.name)
            if not quiet:
                say(f"  removed model {repo} ({human(size)})", DIM)
    remove_path(config_dir())
    for p in temp_leftovers():
        remove_path(p)


def uninstall(args: list[str]) -> int:
    yes = "-y" in args or "--yes" in args
    keep_models = "--keep-models" in args
    if WINDOWS and inside_root(Path.cwd()):
        say("You are inside the Iris folder, which Windows can't delete while it's in use. Run:", YELLOW)
        say("    deactivate\n    cd /d %USERPROFILE%\n    iris --uninstall")
        return 1
    models = [] if keep_models else model_folders()
    cfg = config_dir()
    rc = rc_files_with_block()
    say("This will remove:", BOLD)
    say(f"  - Iris and its environment: {ROOT} ({human(size_of(ROOT))})")
    if cfg.exists():
        say(f"  - settings and recent runs: {cfg} ({human(size_of(cfg))})")
    for f in rc:
        say(f"  - the PATH line in {f}")
    if fish_conf().exists():
        say(f"  - {fish_conf()}")
    if WINDOWS:
        say("  - the `iris` command from your PATH")
    if temp_leftovers():
        say(f"  - {len(temp_leftovers())} temporary Iris folder(s)")
    if not ask("\nUninstall Iris?", False, yes):
        say("Nothing removed.")
        return 0
    if models:
        total = sum(s for _r, _f, s in models)
        say(f"\nDownloaded AI models ({human(total)}):", BOLD)
        for repo, _folder, size in models:
            say(f"  - {repo} ({human(size)})")
        say("They live in the shared Hugging Face cache; other apps using the same models would download them again.",
            DIM)
        if not ask("Delete them too?", True, yes):
            keep_models = True
    purge(yes, keep_models)
    for f in rc:
        remove_rc_block(f)
    remove_path(fish_conf())
    if WINDOWS:
        _windows_remove_root(keep_models)
        say("\nIris is being removed. The folder disappears in a few seconds.", GREEN)
        say("Open a new terminal: the `iris` command is gone from PATH.", DIM)
    else:
        created = [Path(p) for p in load_manifest().get("created_dirs", [])]
        shutil.rmtree(ROOT, ignore_errors=True)
        for folder in sorted(created, key=lambda p: len(p.parts), reverse=True):
            try:
                folder.rmdir()                  # only if empty: other apps may use it by now
            except OSError:
                pass
        say("\nIris has been removed.", GREEN)
        if os.environ.get("VIRTUAL_ENV", "").startswith(str(ROOT)):
            say("Type 'exit' (or 'deactivate') to leave the old environment, and open a new terminal.", DIM)
        else:
            say("Open a new terminal so the PATH change takes effect.", DIM)
    return 0


def _windows_remove_root(keep_models: bool) -> None:
    """The running Python lives in the folder, so the removal runs just after this process exits."""
    flags = 0x00000008 | 0x00000200            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    unins = sorted(ROOT.glob("unins*.exe"))
    if unins:   # installed with the .iss installer: its uninstaller also removes the PATH entry
        cmd = f'ping -n 4 127.0.0.1 >nul & "{unins[-1]}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /IRISPURGED=yes'
    else:       # manual install: remove the folder and the PATH entry ourselves
        _windows_remove_from_path(str(ROOT / "bin"))
        cmd = f'ping -n 4 127.0.0.1 >nul & rmdir /s /q "{ROOT}"'
    subprocess.Popen(["cmd", "/c", cmd], creationflags=flags, close_fds=True, cwd=str(Path.home()))


def _windows_remove_from_path(folder: str) -> None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            value, kind = winreg.QueryValueEx(k, "Path")
            parts = [p for p in value.split(";") if p and p.rstrip("\\").lower() != folder.rstrip("\\").lower()]
            winreg.SetValueEx(k, "Path", 0, kind, ";".join(parts))
    except OSError:
        pass


# ------------------------------------------------------------------ main
USAGE = """usage:
  iris --launch               open the Iris folder with its environment active
  iris -init                  set up the environment (PyTorch, AI libraries, optional modules)
  iris -om                    install optional modules
  iris --update [latest]      update from GitHub releases (--pre includes pre-releases, -y no questions)
  iris --uninstall [-y]       remove Iris completely (--keep-models keeps the AI models)"""


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(USAGE)
        return 0
    cmd, rest = argv[0].lower(), argv[1:]
    try:
        if cmd == "--launch":
            return launch()
        if cmd == "--ensure-venv":
            ensure_venv()
            return 0
        if cmd in ("-init", "--init"):
            return run_in_venv("init")
        if cmd in ("-om", "--opt-mods"):
            return run_in_venv("optmods")
        if cmd == "--update":
            return update(rest)
        if cmd == "--uninstall":
            return uninstall(rest)
        if cmd == "purge":                       # used by the Windows uninstaller
            purge("--yes" in rest, "--keep-models" in rest, quiet=True)
            return 0
    except KeyboardInterrupt:
        say("\nCancelled.", YELLOW)
        return 130
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main())
