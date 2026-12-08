#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Iris installer for macOS and Linux
#
#  From a clone or an extracted release:   ./unix_installer.sh
#  Straight from GitHub:
#     curl -fsSL https://raw.githubusercontent.com/CrawlingWharf90/Iris/main/unix_installer.sh | bash
#
#  Options:  --dir <path>   install folder (default: ~/.local/share/iris, or $IRIS_HOME)
#            --force        reinstall over an existing installation (keeps its environment)
#
#  What it does: copies Iris to the install folder, records which Python to use,
#  and puts the folder's bin/ on PATH through a marked block in your shell
#  start-up files, which `iris --uninstall` removes again.
# ---------------------------------------------------------------------------
set -euo pipefail

REPO="CrawlingWharf90/Iris"
IRIS_HOME="${IRIS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/iris}"
FORCE=0
MARK_START="# >>> iris >>>"
MARK_END="# <<< iris <<<"

while [ $# -gt 0 ]; do
    case "$1" in
        --dir) IRIS_HOME="$2"; shift 2 ;;
        --force) FORCE=1; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
fail() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- Python
PY=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        PY="$("$candidate" -c 'import sys; print(sys.executable)')"
        break
    fi
done
[ -n "$PY" ] || fail "Iris needs Python 3.10 or newer. Install it (e.g. sudo apt install python3, or brew install python) and run this again."
if ! "$PY" -c 'import venv, ensurepip' 2>/dev/null; then
    ver="$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    fail "Python's venv module is missing. On Debian/Ubuntu: sudo apt install python${ver}-venv"
fi
bold "Using $PY"

# ---------------------------------------------------------------- existing install
if [ -f "$IRIS_HOME/.install.json" ] && [ "$FORCE" -ne 1 ]; then
    echo "Iris is already installed in $IRIS_HOME."
    echo "Update it with:  iris --update      (or reinstall with: $0 --force)"
    exit 0
fi

# ---------------------------------------------------------------- source files
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
TMP=""
cleanup() { [ -n "$TMP" ] && rm -rf "$TMP"; }
trap cleanup EXIT

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/pyproject.toml" ] && [ -d "$SCRIPT_DIR/iris" ]; then
    SRC="$SCRIPT_DIR"
else
    TMP="$(mktemp -d)"
    fetch() { if command -v curl >/dev/null 2>&1; then curl -fsSL "$1"; else wget -qO- "$1"; fi; }
    bold "Downloading the latest release of $REPO ..."
    url="$(fetch "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null |
           sed -n 's/.*"tarball_url": *"\([^"]*\)".*/\1/p' | head -n1 || true)"
    [ -n "$url" ] || url="https://github.com/$REPO/archive/refs/heads/main.tar.gz"
    fetch "$url" | tar -xz -C "$TMP"
    SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)"
    [ -f "$SRC/pyproject.toml" ] || fail "The download doesn't look like Iris."
fi

# ---------------------------------------------------------------- copy
bold "Installing Iris in $IRIS_HOME"
created_dirs=()                         # parent folders we create, removed again by `iris --uninstall` if empty
d="$(dirname "$IRIS_HOME")"
while [ ! -d "$d" ]; do created_dirs+=("$d"); d="$(dirname "$d")"; done
mkdir -p "$IRIS_HOME"
if [ "$SRC" != "$IRIS_HOME" ]; then
    (cd "$SRC" && tar --exclude=.git --exclude=.venv --exclude=venv --exclude=__pycache__ --exclude='*.pyc' \
        --exclude=dist --exclude=build --exclude='*.egg-info' --exclude=.update_backup \
        --exclude=.python --exclude=.install.json -cf - .) | (cd "$IRIS_HOME" && tar -xf -)
fi
printf '%s\n' "$PY" > "$IRIS_HOME/.python"
chmod +x "$IRIS_HOME/bin/iris" "$IRIS_HOME/iris_manager.py" "$IRIS_HOME/unix_installer.sh" 2>/dev/null || true

# ---------------------------------------------------------------- PATH
BIN="$IRIS_HOME/bin"
block="$MARK_START
export PATH=\"$BIN:\$PATH\"
$MARK_END"
rc_files=()
add_block() {
    local file="$1"
    touch "$file"
    if ! grep -qF "$MARK_START" "$file"; then
        printf '\n%s\n' "$block" >> "$file"
    fi
    rc_files+=("$file")
}
shell_name="$(basename "${SHELL:-sh}")"
for f in .bashrc .bash_profile .zshrc .profile; do
    [ -f "$HOME/$f" ] && add_block "$HOME/$f"
done
case "$shell_name" in            # make sure the user's own shell is covered even without an rc file yet
    bash) [ -f "$HOME/.bashrc" ] || add_block "$HOME/.bashrc" ;;
    zsh)  [ -f "$HOME/.zshrc" ]  || add_block "$HOME/.zshrc" ;;
esac
[ ${#rc_files[@]} -gt 0 ] || add_block "$HOME/.profile"
if command -v fish >/dev/null 2>&1; then
    fish_dir="${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d"
    mkdir -p "$fish_dir"
    printf '%s\nfish_add_path -g "%s"\n%s\n' "$MARK_START" "$BIN" "$MARK_END" > "$fish_dir/iris.fish"
fi

# ---------------------------------------------------------------- manifest
version="$(cat "$IRIS_HOME/VERSION" 2>/dev/null || echo 0.0.0)"
{
    printf '{\n  "version": "%s",\n  "python": "%s",\n  "installed_at": "%s",\n  "rc_files": [' \
        "$version" "$PY" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    sep=""
    for f in "${rc_files[@]}"; do printf '%s"%s"' "$sep" "$f"; sep=", "; done
    printf '],\n  "created_dirs": ['
    sep=""
    for f in "${created_dirs[@]+"${created_dirs[@]}"}"; do printf '%s"%s"' "$sep" "$f"; sep=", "; done
    printf ']\n}\n'
} > "$IRIS_HOME/.install.json"

green "Iris $version is installed."
echo
echo "Open a new terminal (or run:  export PATH=\"$BIN:\$PATH\"), then:"
echo "    iris --launch      opens the Iris folder with its environment active"
echo "    iris -init         installs PyTorch and the AI libraries (several GB)"
