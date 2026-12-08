"""Persistent settings and state for Iris.

Two JSON files live in the user config folder:
  settings.json - preferences (backend, output folder, default .txt paths, ...)
  state.json    - the current prompt / theme and last-used GUI choices

Both are shared by the GUI, TUI and CLI, so a prompt defined in one is
visible in the others.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

from .themes import THEMES

APP_NAME = "Iris"


def config_dir() -> Path:
    override = os.environ.get("IRIS_CONFIG_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "iris"
    base.mkdir(parents=True, exist_ok=True)
    return base


def default_output_dir() -> str:
    downloads = Path.home() / "Downloads"
    return str((downloads if downloads.exists() else Path.home()) / "Iris")


# Every setting Iris understands, grouped by section.  The CLI command
#   iris -set <section> <key> <value>   (or  iris -set <key> <value>)
# writes into this structure; unknown keys are rejected so typos surface.
DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "prompt": {
        "path": None,      # default .txt file used by `iris -p` with no argument
        "default": None,   # default text used when no path is set
    },
    "theme": {
        "path": None,
        "default": None,
    },
    "general": {
        "mode": "default",             # default | shorts | video
        "backend": "flux2-klein",      # flux2-klein | flux1-schnell | qwen-image | diffusers | mock
        "model_id": None,              # override the Hugging Face repo of the backend
        "steps": None,                 # override inference steps (None = backend default)
        "offload": "model",            # none | model | sequential  (VRAM saving)
        "device": "auto",              # auto | cuda | mps | cpu
        "seed": None,                  # fixed base seed, None = random each run
        "output_dir": default_output_dir(),
        "image_format": "jpg",         # jpg (kept under YouTube's 2 MB limit) | png
        "allow_text": False,           # ask the model for headline lettering in thumbnails
        "no_text": False,              # guarantee no text: OCR check, regenerate, paint out (needs .[notext])
        "style": "auto",               # a key of STYLES (auto = let the model decide) or any custom text
        "video_resolution": "1280x720",
        "shorts_resolution": "1080x1920",
        "video_count": 5,              # 1..10 video thumbnails per prompt
        "shorts_count": 5,             # 1..10 Shorts thumbnails per prompt
    },
    "auto": {
        "llm": "transformers",                     # transformers | ollama | none
        "llm_model": "Qwen/Qwen3-4B-Instruct-2507",
        "ollama_url": "http://localhost:11434",
        "ollama_model": "qwen3:4b",
        "language": "en",                          # preferred caption language
        "whisper": True,                           # transcribe audio if a video has no captions
        "whisper_model": "small",
        "max_chunks": 24,                          # cap on transcript chunks summarised
        "max_hours": 10,
        "remember": False,                         # GUI/TUI keep prompts, theme and link after closing
        "snapshot_interval": 60,                   # seconds between video snapshots, 0 = no snapshots
        "max_snapshots": 40,                       # upper limit for long videos
        "snapshot_strength": 0.7,                  # 0.1 = stay close to the snapshot, 1.0 = ignore it
    },
    "speech": {
        "allow_dictation": True,                   # show the Dictate buttons (needs .[speech] installed)
        "dictation_model": "base",                 # faster-whisper model for dictation
        "dictation_language": "auto",              # auto-detect, or a code like en / it
    },
    "gui": {
        "input_mode": "manual",        # manual | auto  (the Mode Toggle)
        "appearance": "light",         # colour theme, see iris/themes.py
    },
}

SECTIONS = tuple(DEFAULT_SETTINGS)

CHOICES: dict[tuple[str, str], tuple[str, ...]] = {
    ("general", "mode"): ("default", "shorts", "video"),
    ("general", "backend"): ("flux2-klein", "flux1-schnell", "qwen-image", "diffusers", "mock"),
    ("general", "offload"): ("none", "model", "sequential"),
    ("general", "device"): ("auto", "cuda", "mps", "cpu"),
    ("general", "image_format"): ("jpg", "png"),
    ("auto", "llm"): ("transformers", "ollama", "none"),
    ("speech", "dictation_model"): ("tiny", "base", "small", "medium", "large-v3", "turbo"),
    ("gui", "input_mode"): ("manual", "auto"),
    ("gui", "appearance"): tuple(THEMES),
}

INT_KEYS = {("general", "steps"), ("general", "seed"), ("general", "video_count"),
            ("general", "shorts_count"), ("auto", "max_chunks"), ("auto", "max_hours"),
            ("auto", "snapshot_interval"), ("auto", "max_snapshots")}
FLOAT_KEYS = {("auto", "snapshot_strength"): (0.1, 1.0)}
NULLABLE = {("general", "steps"), ("general", "seed"), ("general", "model_id"),
            ("prompt", "path"), ("prompt", "default"), ("theme", "path"), ("theme", "default")}
COUNT_RANGE = (1, 10)

# Presets offered in the GUI dropdowns ("Custom" lets you type any WxH).
RESOLUTION_PRESETS = {
    "video": ["1280x720", "1920x1080", "2560x1440", "3840x2160", "854x480"],
    "shorts": ["1080x1920", "720x1280", "1440x2560", "2160x3840"],
}
# Image styles: key -> (label shown in menus, wording added to the image prompt).
# Anything else typed by the user is stored as-is ("Other").
STYLES: dict[str, tuple[str, str]] = {
    "auto": ("Let Model Decide", ""),
    "photorealistic": ("Photorealistic (Realism)",
                       "photorealistic, realistic photography, natural lighting, lifelike detail"),
    "cinematic": ("Cinematic", "cinematic film still, dramatic lighting, anamorphic look, rich color grading"),
    "anime": ("Anime", "anime illustration, clean line art, cel shading, vibrant colors"),
    "scifi": ("Sci-Fi & Cyberpunk", "sci-fi cyberpunk aesthetic, neon lights, futuristic high-tech atmosphere"),
    "concept": ("Digital Painting & Concept Art", "digital painting, concept art, painterly brushwork, epic atmosphere"),
    "fantasy": ("Fantasy Art", "fantasy art, magical atmosphere, epic lighting, rich detail"),
    "cartoon": ("Western Cartoon & Comic Style",
                "western cartoon and comic book style, bold outlines, flat vibrant colors, halftone shading"),
    "cgi": ("CGI & 3D Rendered", "CGI 3D render, glossy materials, soft global illumination, high detail"),
    "pixel": ("Pixel Art & Retro Game", "pixel art, retro 16-bit video game style, limited color palette"),
    "classical": ("Traditional & Classical Art", "traditional classical painting, oil on canvas, fine art brushwork"),
    "surreal": ("Surreal", "surreal dreamlike art, impossible scene, striking juxtapositions"),
    "abstract": ("Abstract & Experimental", "abstract experimental art, bold shapes, expressive color fields"),
}
_STYLE_ALIASES = {
    "let model decide": "auto", "default": "auto", "none": "auto", "": "auto",
    "realism": "photorealistic", "realistic": "photorealistic", "photo": "photorealistic",
    "sci-fi": "scifi", "cyberpunk": "scifi", "sci-fi & cyberpunk": "scifi",
    "concept art": "concept", "digital painting": "concept",
    "comic": "cartoon", "comic book": "cartoon", "western cartoon": "cartoon",
    "3d": "cgi", "3d render": "cgi", "3d rendered": "cgi",
    "pixel art": "pixel", "retro": "pixel", "retro game": "pixel",
    "traditional": "classical", "classical art": "classical", "oil painting": "classical",
    "surrealism": "surreal", "abstract": "abstract", "experimental": "abstract", "fantasy art": "fantasy",
}
for _key, (_label, _) in STYLES.items():
    _STYLE_ALIASES[_key] = _key
    _STYLE_ALIASES[_label.lower()] = _key


def normalize_style(value: Any) -> str:
    """Map a label, key or alias to a STYLES key; other text is a custom style."""
    text = " ".join(str(value or "").split())
    text = re.sub(r"^other\s*[:\-]\s*", "", text, flags=re.I)
    return _STYLE_ALIASES.get(text.lower(), text)


def style_label(value: str) -> str:
    return STYLES[value][0] if value in STYLES else f"Other: {value}"
RES_LIMITS = (256, 4096)
_SHORTHAND = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080),
              "1440p": (2560, 1440), "2k": (2560, 1440), "4k": (3840, 2160), "2160p": (3840, 2160)}


def parse_resolution(value: Any, kind: str = "video") -> tuple[int, int]:
    """'1920x1080', '1920×1080', '1920 1080' or '1080p' -> (w, h)."""
    text = str(value).strip().lower()
    if text in _SHORTHAND:
        w, h = _SHORTHAND[text]
        return (w, h) if kind == "video" else (h, w)
    m = re.fullmatch(r"(\d+)\s*[x×*, ]\s*(\d+)", text)
    if not m:
        raise ValueError(f"Resolution must look like 1920x1080 (got '{value}')")
    w, h = int(m.group(1)), int(m.group(2))
    lo, hi = RES_LIMITS
    if not (lo <= w <= hi and lo <= h <= hi):
        raise ValueError(f"Width and height must be between {lo} and {hi} pixels")
    return w, h


def _settings_path() -> Path:
    return config_dir() / "settings.json"


def _state_path() -> Path:
    return config_dir() / "state.json"


def _read_json(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    low = str(raw).strip().lower()
    if low in ("true", "yes", "on", "1", "t", "y"):
        return True
    if low in ("false", "no", "off", "0", "f", "n"):
        return False
    raise ValueError(f"Expected true or false (got '{raw}')")


def parse_value(raw: str) -> Any:
    """Turn a CLI string into a JSON-ish value (true/false/null/numbers)."""
    low = raw.strip().lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "none", ""):
        return None
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


class Settings:
    """Merged view of defaults + settings.json. Writes go straight to disk."""

    def __init__(self) -> None:
        self.data = copy.deepcopy(DEFAULT_SETTINGS)
        stored = _read_json(_settings_path())
        for section, values in stored.items():
            if section in self.data and isinstance(values, dict):
                for key, value in values.items():
                    if key in self.data[section]:
                        try:
                            self.data[section][key] = self.normalize(section, key, value)
                        except (ValueError, TypeError):
                            pass   # keep the default for a broken stored value

    def get(self, section: str, key: str) -> Any:
        return self.data[section][key]

    # ---------------------------------------------------------------- lookup
    def resolve_key(self, name: str) -> tuple[str, str]:
        """'video_count' or 'general.video_count' -> ('general', 'video_count')."""
        if "." in name:
            section, key = name.split(".", 1)
            self._check(section, key)
            return section, key
        matches = [(sec, name) for sec in SECTIONS if name in self.data[sec]]
        if not matches:
            raise ValueError(f"Unknown setting '{name}'. Run `iris -set` to list them all.")
        if len(matches) > 1:
            options = " or ".join(f"'-set {s} {k}'" for s, k in matches)
            raise ValueError(f"'{name}' exists in several sections, use {options}")
        return matches[0]

    def _check(self, section: str, key: str) -> None:
        if section not in self.data:
            raise ValueError(f"Unknown section '{section}'. Use one of: {', '.join(SECTIONS)}")
        if key not in self.data[section]:
            raise ValueError(
                f"Unknown setting '{key}' in '{section}'. Available: {', '.join(self.data[section])}")

    def is_bool(self, section: str, key: str) -> bool:
        return isinstance(DEFAULT_SETTINGS[section][key], bool)

    # ---------------------------------------------------------------- values
    def normalize(self, section: str, key: str, value: Any) -> Any:
        """Validate and convert a value (strings from the CLI included)."""
        self._check(section, key)
        if isinstance(value, str) and value.strip().lower() in ("", "none", "null") \
                and (section, key) in NULLABLE:
            return None
        if value is None:
            if (section, key) in NULLABLE:
                return None
            raise ValueError(f"{section}.{key} cannot be empty")
        if self.is_bool(section, key):
            return parse_bool(value)
        if (section, key) in INT_KEYS:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{section}.{key} must be a whole number") from None
            if key.endswith("_count"):
                lo, hi = COUNT_RANGE
                if not lo <= value <= hi:
                    raise ValueError(f"{key} must be between {lo} and {hi}")
            elif value < 0 or (key in ("steps", "max_snapshots", "max_chunks", "max_hours") and value < 1):
                raise ValueError(f"{section}.{key} must be positive")
            return value
        if (section, key) in FLOAT_KEYS:
            lo, hi = FLOAT_KEYS[(section, key)]
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number between {lo} and {hi}") from None
            if not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
            return round(value, 2)
        if key.endswith("_resolution"):
            w, h = parse_resolution(value, "video" if key.startswith("video") else "shorts")
            return f"{w}x{h}"
        if key == "style":
            return normalize_style(value)
        value = str(value) if not isinstance(value, str) else value
        if section == "gui" and key == "appearance":
            value = value.lower()
        allowed = CHOICES.get((section, key))
        if allowed and value not in allowed:
            raise ValueError(f"{section}.{key} must be one of: {', '.join(allowed)}")
        if key in ("path", "output_dir"):
            value = str(Path(os.path.expandvars(value)).expanduser())
        return value

    def set(self, section: str, key: str, value: Any) -> None:
        self.data[section][key] = self.normalize(section, key, value)
        self._exclusive(section, key)
        self.save()

    # "text in thumbnails" and "no text in images" contradict each other: the last one switched on wins
    EXCLUSIVE = {("general", "no_text"): ("general", "allow_text"),
                 ("general", "allow_text"): ("general", "no_text")}

    def _exclusive(self, section: str, key: str) -> Optional[tuple[str, str]]:
        other = self.EXCLUSIVE.get((section, key))
        if other and self.data[section][key] and self.data[other[0]][other[1]]:
            self.data[other[0]][other[1]] = False
            return other
        return None

    def toggle(self, section: str, key: str) -> bool:
        if not self.is_bool(section, key):
            raise ValueError(f"{section}.{key} is not an on/off setting")
        self.set(section, key, not self.get(section, key))
        return self.get(section, key)

    def resolution(self, kind: str) -> tuple[int, int]:
        key = "video_resolution" if kind == "video" else "shorts_resolution"
        return parse_resolution(self.get("general", key), kind)

    def count(self, kind: str) -> int:
        return int(self.get("general", "video_count" if kind == "video" else "shorts_count"))

    def save(self) -> None:
        _write_json(_settings_path(), self.data)

    # convenience
    def __getitem__(self, section: str) -> dict:
        return self.data[section]


class State:
    """The current prompt and theme.

    CLI (session=False): the prompt and theme always persist, because each
    command is a separate process (`iris -p ...` then `iris -r` relies on it).

    GUI / TUI (session=True): with `auto.remember` off, nothing typed or
    generated in the app (prompt, theme, link, auto-mode results) is written
    to disk, and the app starts with empty fields. With it on, everything is
    saved and shared with the CLI.
    """

    def __init__(self, session: bool = False) -> None:
        data = _read_json(_state_path())
        self._disk = data
        self.session = session
        self.remember = bool(Settings().get("auto", "remember"))
        keep = self.remember or not session
        self.prompt: str = (data.get("prompt") or "") if keep else ""
        self.theme: str = (data.get("theme") or "") if keep else ""
        self.last_zip: str = data.get("last_zip") or ""
        self.link: str = data.get("link") or ""
        self.auto_prompt: str = data.get("auto_prompt") or ""
        self.auto_theme: str = data.get("auto_theme") or ""
        if not self.remember:          # setting is off: forget anything left from before
            self.link = self.auto_prompt = self.auto_theme = ""

    @property
    def persists_prompts(self) -> bool:
        return self.remember or not self.session

    def save(self) -> None:
        if self.persists_prompts:
            data = {"prompt": self.prompt, "theme": self.theme}
        else:                          # leave the CLI's stored prompt/theme untouched
            data = {"prompt": self._disk.get("prompt") or "", "theme": self._disk.get("theme") or ""}
        data["last_zip"] = self.last_zip
        if self.remember:
            data.update(link=self.link, auto_prompt=self.auto_prompt, auto_theme=self.auto_theme)
        _write_json(_state_path(), data)
        self._disk = data

    def set(self, field: str, value: str) -> None:
        if field not in ("prompt", "theme", "link", "auto_prompt", "auto_theme"):
            raise KeyError(field)
        setattr(self, field, (value or "").strip())
        self.save()

    def set_remember(self, remember: bool) -> None:
        if remember and self.session and not self.remember:
            # switched on mid-session: don't overwrite the stored prompt with empty fields
            self.prompt = self.prompt or self._disk.get("prompt") or ""
            self.theme = self.theme or self._disk.get("theme") or ""
        self.remember = remember
        self.save()

    @property
    def ready(self) -> bool:
        return bool(self.prompt.strip() and self.theme.strip())


def record_model(repo: str) -> None:
    """Remember every model Iris loads, so `iris --uninstall` can remove it (custom repos included)."""
    if not repo:
        return
    path = config_dir() / "models_used.json"
    try:
        used = set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        used = set()
    if repo not in used:
        used.add(repo)
        try:
            _write_json_list(path, sorted(used))
        except OSError:
            pass


def _write_json_list(path: Path, data: list) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def resolve_text(value: str | None, field: str, settings: Settings) -> str:
    """Accept literal text or a path to a .txt file.

    With no value, fall back to the field's default .txt path, then to its
    default text. Raises ValueError when nothing is available.
    """
    if value is None or value == "":
        path = settings.get(field, "path")
        if path:
            return _read_txt(Path(path))
        default = settings.get(field, "default")
        if default:
            return str(default)
        raise ValueError(
            f"No {field} given and no default is defined. "
            f"Set one with: iris -set {field} path <file.txt>"
        )
    candidate = Path(os.path.expandvars(value.strip().strip('"'))).expanduser()
    looks_like_file = candidate.suffix.lower() == ".txt" or (
        len(value) < 260 and candidate.is_file()
    )
    if looks_like_file:
        if not candidate.is_file():
            raise ValueError(f"File not found: {candidate}")
        return _read_txt(candidate)
    return value.strip()


def _read_txt(path: Path) -> str:
    if not path.is_file():
        raise ValueError(f"File not found: {path}")
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return path.read_text(encoding=enc).strip()
        except (UnicodeDecodeError, UnicodeError):
            continue
    return path.read_bytes().decode("utf-8", "replace").strip()
