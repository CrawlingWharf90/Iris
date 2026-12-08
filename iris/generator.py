"""Thumbnail generation: model backends, prompt variations and zip export."""
from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import STYLES, Settings, config_dir
from .progress import ProgressHub

# Defaults (the real values come from settings: resolution and count per format)
VIDEO_SIZE = (1280, 720)     # regular video thumbnail, 16:9
SHORT_SIZE = (1080, 1920)    # Shorts cover, 9:16
PER_FORMAT = 5
YOUTUBE_MAX_BYTES = 2 * 1024 * 1024

# One composition idea per thumbnail so the results actually differ (up to 10).
COMPOSITIONS = [
    "extreme close-up of the main subject with an expressive reaction",
    "bold split composition contrasting two ideas side by side",
    "wide shot with a single strong focal point and shallow depth of field",
    "dynamic low-angle hero shot of the subject",
    "one iconic oversized object on a clean bold background",
    "over-the-shoulder view revealing the key moment",
    "symmetrical centered composition with strong leading lines",
    "before-and-after layout showing a clear transformation",
    "top-down flat lay arrangement of the key objects",
    "dramatic silhouette against a bright glowing background",
]
# Used only when the style is "auto" (let the model decide): one look per thumbnail.
AUTO_LOOKS = [
    "dramatic rim lighting, cinematic photo",
    "high-contrast editorial photography",
    "cinematic color grading, moody light",
    "vibrant graphic pop-art look, punchy saturated complementary colors",
    "clean modern studio look",
    "bright natural light, crisp detail",
    "glossy 3D render look",
    "bold illustrated look",
    "soft pastel palette, minimal",
    "neon glow, dark backdrop",
]

MODES = {
    "default": ("video", "short"),
    "video": ("video",),
    "shorts": ("short",),
}


def framing_hint(width: int, height: int) -> str:
    ratio = width / height
    if ratio > 1.15:
        return "wide landscape framing, subject readable even at small size"
    if ratio < 0.87:
        return "tall vertical framing, subject centered in the upper two thirds, calm uncluttered bottom area"
    return "square framing, centered subject"


@dataclass
class ThumbSpec:
    kind: str          # "video" | "short"
    index: int         # 1..count
    prompt: str
    negative: str
    seed: int
    width: int = 1280  # final size
    height: int = 720
    init_image: Optional[str] = None   # video snapshot used as the starting point
    attempt: int = 0                   # > 0 when regenerated because text was found

    @property
    def filename_stem(self) -> str:
        return f"{'video' if self.kind == 'video' else 'shorts'}_{self.index:02d}"


@dataclass
class Thumbnail:
    kind: str
    index: int
    path: str
    prompt: str
    seed: int
    snapshot: Optional[str] = None
    text_check: Optional[str] = None   # no-text mode: clean | clean after N retries | text painted out


# ---------------------------------------------------------------- prompts
def build_specs(prompt: str, theme: str, mode: str, settings: Settings,
                snapshots: Optional[list[str]] = None) -> list[ThumbSpec]:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    base_seed = settings.get("general", "seed")
    if base_seed is None:
        base_seed = random.randint(0, 2**31 - 1)
    no_text = bool(settings.get("general", "no_text"))
    allow_text = bool(settings.get("general", "allow_text")) and not no_text
    style = (settings.get("general", "style") or "auto").strip()
    if no_text:     # strongest wording; the generated images are also checked (see notext.py)
        text_clause = ("absolutely no text anywhere: no letters, words, numbers, captions, signs, labels, "
                       "logos, watermarks or typography, purely visual")
    elif allow_text:
        text_clause = "bold short headline lettering, legible typography"
    else:
        text_clause = "no text, no letters, no watermark, no logos"
    negative = "blurry, low quality, distorted, deformed hands, watermark, jpeg artifacts"
    if not allow_text:
        negative += ", text, letters, words, numbers, captions, signs, typography, logo"

    specs: list[ThumbSpec] = []
    for kind in MODES[mode]:
        width, height = settings.resolution("video" if kind == "video" else "shorts")
        for i in range(1, settings.count("video" if kind == "video" else "shorts") + 1):
            composition = COMPOSITIONS[(i - 1) % len(COMPOSITIONS)]
            if style == "auto":
                lead, look = "YouTube thumbnail", f", {AUTO_LOOKS[(i - 1) % len(AUTO_LOOKS)]}"
            elif style in STYLES:
                label, words = STYLES[style]
                lead, look = f"{label} style YouTube thumbnail", f", {words}"
            else:                                   # "Other": the user's own words
                lead, look = f"{style} style YouTube thumbnail", f", consistent {style} style"
            full = (
                f"{lead} for a {theme.strip()} video. {prompt.strip().rstrip('.')}. "
                f"{composition}{look}. {framing_hint(width, height)}. Eye-catching, high contrast, "
                f"sharp focus, professional quality, {text_clause}."
            )
            seed = (base_seed + i * 7919 + (0 if kind == "video" else 104729)) % (2**31)
            specs.append(ThumbSpec(kind, i, full, negative, seed, width, height))
    if snapshots:                       # best snapshots first, one per thumbnail, cycling if needed
        for j, spec in enumerate(specs):
            spec.init_image = snapshots[j % len(snapshots)]
    return specs


def generation_size(width: int, height: int, base_pixels: int, multiple: int = 16) -> tuple[int, int]:
    """Size to render at: the target's aspect ratio at the model's preferred pixel count.

    Larger targets (e.g. 4K) are rendered at the model's size and upscaled.
    """
    ratio = width / height
    w = (base_pixels * ratio) ** 0.5
    h = w / ratio
    return max(multiple, int(round(w / multiple)) * multiple), max(multiple, int(round(h / multiple)) * multiple)


# ---------------------------------------------------------------- backends
StepCallback = Callable[[int, int], None]   # (step_done, total_steps)

BACKEND_INFO = {
    "flux2-klein": dict(
        repo="black-forest-labs/FLUX.2-klein-4B", cls="Flux2KleinPipeline", steps=4,
        call=dict(guidance_scale=1.0), pixels=1360 * 768, img2img="reference",
        label="FLUX.2 [klein] 4B (fast, ~13 GB VRAM, Apache 2.0)"),
    "flux1-schnell": dict(
        repo="black-forest-labs/FLUX.1-schnell", cls="FluxPipeline", steps=4,
        call=dict(guidance_scale=0.0, max_sequence_length=256), pixels=1360 * 768, img2img="FluxImg2ImgPipeline",
        label="FLUX.1 [schnell] (fast, needs CPU offload on <24 GB VRAM)"),
    "qwen-image": dict(
        repo="Qwen/Qwen-Image", cls="QwenImagePipeline", steps=50,
        call=dict(true_cfg_scale=4.0), negative=True, pixels=1664 * 928, img2img="QwenImageImg2ImgPipeline",
        label="Qwen-Image (best text rendering, heavy: 20B)"),
    "diffusers": dict(
        repo=None, cls="DiffusionPipeline", steps=28, call={}, pixels=1344 * 768, img2img="auto",
        label="Any diffusers text-to-image repo (set general.model_id)"),
    "mock": dict(
        repo=None, cls=None, steps=8, call={}, pixels=None,
        label="Mock (no AI, placeholder images for testing)"),
}

_PIPE_CACHE: dict[tuple, object] = {}
_ACTIVE: dict[tuple, object] = {}       # which pipeline currently owns the CPU-offload hooks


def _pick_device(pref: str) -> str:
    import torch
    if pref != "auto":
        return pref
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


class DiffusersBackend:
    def __init__(self, name: str, settings: Settings) -> None:
        self.name = name
        self.info = BACKEND_INFO[name]
        self.repo = settings.get("general", "model_id") or self.info["repo"]
        if not self.repo:
            raise ValueError("The 'diffusers' backend needs a model: iris -set general model_id <hf-repo>")
        self.steps = int(settings.get("general", "steps") or self.info["steps"])
        self.offload = settings.get("general", "offload")
        self.device_pref = settings.get("general", "device")
        self.strength = float(settings.get("auto", "snapshot_strength") or 0.7)
        self.pipe = None
        self.device = "cpu"
        self.key: tuple = ()
        self.notes: list[str] = []

    def load(self, status: Callable[[str], None]) -> None:
        try:
            import torch
            import diffusers
        except ImportError as exc:
            raise RuntimeError(
                "AI backends need PyTorch and diffusers. Install them with:\n"
                "  pip install -r requirements-ai.txt\n"
                "(or switch to the test backend: iris -set general backend mock)"
            ) from exc
        self.device = _pick_device(self.device_pref)
        key = self.key = (self.name, self.repo, self.device, self.offload)
        if key in _PIPE_CACHE:
            self.pipe = _PIPE_CACHE[key]
            return
        _PIPE_CACHE.clear()  # only keep one model in memory
        _ACTIVE.clear()
        status(f"Loading {self.repo} (first run downloads the weights)")
        from .config import record_model
        record_model(self.repo)
        dtype = torch.float32 if self.device == "cpu" else torch.bfloat16
        cls = getattr(diffusers, self.info["cls"], None) or diffusers.DiffusionPipeline
        try:
            pipe = cls.from_pretrained(self.repo, torch_dtype=dtype)
        except AttributeError as exc:
            raise RuntimeError(
                f"Your diffusers version cannot load {self.repo}. Update it with:\n"
                "  pip install -U git+https://github.com/huggingface/diffusers"
            ) from exc
        if self.device == "cuda" and self.offload == "model":
            pipe.enable_model_cpu_offload()
        elif self.device == "cuda" and self.offload == "sequential":
            pipe.enable_sequential_cpu_offload()
        else:
            pipe.to(self.device)
        if hasattr(pipe, "set_progress_bar_config"):
            pipe.set_progress_bar_config(disable=True)
        _PIPE_CACHE[key] = pipe
        _ACTIVE[key] = pipe
        self.pipe = pipe

    # ------------------------------------------------------------ img2img
    def _img2img_pipe(self):
        """Image-to-image twin of the loaded pipeline (shares its weights), or None."""
        import diffusers
        mode = self.info.get("img2img")
        key = self.key + ("img2img",)
        if key in _PIPE_CACHE:
            return _PIPE_CACHE[key]
        try:
            if mode == "auto":
                pipe = diffusers.AutoPipelineForImage2Image.from_pipe(self.pipe)
            else:
                pipe = getattr(diffusers, mode).from_pipe(self.pipe)
        except Exception as exc:
            self.notes.append(f"Image-to-image is not available for this model ({exc}); "
                              "snapshots were not used.")
            _PIPE_CACHE[key] = None
            return None
        if hasattr(pipe, "set_progress_bar_config"):
            pipe.set_progress_bar_config(disable=True)
        _PIPE_CACHE[key] = pipe
        return pipe

    def _activate(self, pipe) -> None:
        """Offload hooks belong to one pipeline at a time; move them when switching."""
        if self.device != "cuda" or self.offload == "none" or _ACTIVE.get(self.key) is pipe:
            return
        if self.offload == "model":
            pipe.enable_model_cpu_offload()
        else:
            pipe.enable_sequential_cpu_offload()
        _ACTIVE[self.key] = pipe

    def generate(self, spec: ThumbSpec, on_step: StepCallback, check: Callable[[], None]) -> Image.Image:
        import inspect
        import torch
        width, height = generation_size(spec.width, spec.height, self.info["pixels"])
        gen_device = "cpu" if self.offload in ("model", "sequential") or self.device == "mps" else self.device
        generator = torch.Generator(device=gen_device).manual_seed(spec.seed)

        pipe, prompt, expected = self.pipe, spec.prompt, self.steps
        kwargs = dict(self.info["call"])
        if self.info.get("negative"):
            kwargs["negative_prompt"] = spec.negative
        if spec.init_image:
            init = ImageOps.fit(Image.open(spec.init_image).convert("RGB"), (width, height), Image.LANCZOS)
            if self.info.get("img2img") == "reference":
                # FLUX.2 takes the frame as a reference image in the same pipeline
                kwargs["image"] = [init]
                prompt = ("Using the reference image (a frame from the video) as the starting point, "
                          "create: " + spec.prompt)
            else:
                i2i = self._img2img_pipe()
                if i2i is not None:
                    pipe = i2i
                    kwargs.update(image=init, strength=self.strength)
                    expected = max(1, int(self.steps * self.strength))
        self._activate(pipe)

        def _cb(_pipe, step, timestep, cb_kwargs):
            check()
            on_step(min(self.steps, round((step + 1) / expected * self.steps)), self.steps)
            return cb_kwargs

        kwargs.update(prompt=prompt, width=width, height=height, num_inference_steps=self.steps,
                      generator=generator, callback_on_step_end=_cb)
        params = inspect.signature(pipe.__call__).parameters
        if not any(p.kind == p.VAR_KEYWORD for p in params.values()):
            kwargs = {k: v for k, v in kwargs.items() if k in params}   # drop what this pipeline lacks
        result = pipe(**kwargs)
        on_step(self.steps, self.steps)
        return result.images[0]


class MockBackend:
    """Draws placeholder thumbnails so the whole app can be tried without a GPU."""

    def __init__(self, name: str, settings: Settings) -> None:
        self.name = name
        self.steps = int(settings.get("general", "steps") or BACKEND_INFO["mock"]["steps"])
        self.no_text = bool(settings.get("general", "no_text"))

    def load(self, status: Callable[[str], None]) -> None:
        status("Mock backend ready")

    def generate(self, spec: ThumbSpec, on_step: StepCallback, check: Callable[[], None]) -> Image.Image:
        for step in range(self.steps):
            check()
            time.sleep(0.05)
            on_step(step + 1, self.steps)
        scale = min(1.0, 1400 / max(spec.width, spec.height))   # draw small, upscale like a model would
        w, h = int(spec.width * scale), int(spec.height * scale)
        rng = random.Random(spec.seed)
        c1 = tuple(rng.randint(30, 230) for _ in range(3))
        c2 = tuple(rng.randint(30, 230) for _ in range(3))
        img = Image.new("RGB", (w, h))
        draw = ImageDraw.Draw(img)
        for y in range(h):
            t = y / max(1, h - 1)
            draw.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)))
        if spec.init_image:            # show the snapshot underneath, like img2img would
            frame = ImageOps.fit(Image.open(spec.init_image).convert("RGB"), (w, h), Image.LANCZOS)
            img = Image.blend(frame, img, 0.35)
            draw = ImageDraw.Draw(img)
        for _ in range(6):
            r = rng.randint(min(w, h) // 10, min(w, h) // 3)
            x, y = rng.randint(0, w), rng.randint(0, h)
            draw.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255), width=6)
        big = _font(int(min(w, h) * 0.16))
        small = _font(int(min(w, h) * 0.045))
        theme = re.search(r"for an? (.+?) video", spec.prompt)
        style = re.match(r"(.+?) style YouTube", spec.prompt)
        title = (theme.group(1) if theme else "IRIS").upper()
        # in no-text mode, mimic a real model that sometimes ignores the prompt:
        # #1, #4 obey at once, #2 needs one retry, #3 two, #5 never obeys (gets painted out)
        if self.no_text and (spec.attempt >= (spec.index - 1) % 3 and spec.index != 5):
            return img
        draw.text((w * 0.06, h * 0.08), f"#{spec.index}", font=big, fill=(255, 255, 255),
                  stroke_width=4, stroke_fill=(0, 0, 0))
        draw.text((w * 0.06, h * 0.08 + big.size * 1.2), title[:18], font=big, fill=(255, 240, 120),
                  stroke_width=4, stroke_fill=(0, 0, 0))
        if style:
            draw.text((w * 0.06, h * 0.92), style.group(1)[:30], font=small, fill=(255, 255, 255),
                      stroke_width=2, stroke_fill=(0, 0, 0))
        body = spec.prompt.split(". ", 1)[-1]
        y = h * 0.08 + big.size * 2.6
        for line in _wrap(body, 34 if w > h else 26)[:6]:
            draw.text((w * 0.06, y), line, font=small, fill=(255, 255, 255),
                      stroke_width=2, stroke_fill=(0, 0, 0))
            y += small.size * 1.3
        return img


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap(text: str, width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for word in words:
        if len(cur) + len(word) + 1 > width:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    return lines


def make_backend(settings: Settings):
    name = settings.get("general", "backend")
    if name not in BACKEND_INFO:
        raise ValueError(f"Unknown backend '{name}'")
    return MockBackend(name, settings) if name == "mock" else DiffusersBackend(name, settings)


# ---------------------------------------------------------------- runs
def _new_run_dir() -> Path:
    root = config_dir() / "runs"
    root.mkdir(exist_ok=True)
    runs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in runs[:-5]:                      # keep the last few runs only
        shutil.rmtree(old, ignore_errors=True)
    path = root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path.mkdir()
    return path


def generate(prompt: str, theme: str, mode: str, settings: Settings,
             hub: Optional[ProgressHub] = None, snapshots: Optional[list[str]] = None) -> list[Thumbnail]:
    """Generate the thumbnails for `mode` and return them (saved in a run folder).

    `snapshots` (video frames, best first) become the starting images, one per thumbnail.
    """
    if not prompt.strip() or not theme.strip():
        raise ValueError("Both a prompt and a theme are required.")
    hub = hub or ProgressHub()
    snapshots = [p for p in (snapshots or []) if Path(p).is_file()]
    specs = build_specs(prompt, theme, mode, settings, snapshots)
    backend = make_backend(settings)
    steps = backend.steps
    task = hub.add("thumbs", "Thumbnails", total=len(specs) * steps)
    task.update(0, status="Preparing model")
    backend.load(lambda s: task.update(status=s))

    run_dir = _new_run_dir()
    fmt = settings.get("general", "image_format")
    results: list[Thumbnail] = []
    from . import notext
    checking = bool(settings.get("general", "no_text")) and notext.available()
    total_units, done_units = len(specs) * steps, 0
    for n, spec in enumerate(specs):
        per_kind = sum(1 for x in specs if x.kind == spec.kind)
        label = f"{'Video' if spec.kind == 'video' else 'Shorts'} {spec.index}/{per_kind}"
        base = done_units
        task.update(base, status=f"{label} ({n + 1} of {len(specs)})")
        image = backend.generate(
            spec,
            on_step=lambda s, total, base=base: task.update(base + min(s, steps)),
            check=hub.check,
        )
        done_units += steps
        image = ImageOps.fit(image.convert("RGB"), (spec.width, spec.height), Image.LANCZOS)
        text_check = None
        if checking:
            task.update(status=f"{label}: checking for text")
            boxes = notext.find_text(image)
            while boxes and spec.attempt < notext.RETRIES:
                spec.attempt += 1
                spec.seed = (spec.seed + 1_000_003) % (2 ** 31)
                total_units += steps                       # the extra work shows up in the bar and ETA
                task.update(done_units, total=total_units,
                            status=f"{label}: text found, regenerating ({spec.attempt}/{notext.RETRIES})")
                base = done_units
                image = backend.generate(
                    spec, on_step=lambda s, total, base=base: task.update(base + min(s, steps)), check=hub.check)
                done_units += steps
                image = ImageOps.fit(image.convert("RGB"), (spec.width, spec.height), Image.LANCZOS)
                boxes = notext.find_text(image)
            if boxes:
                image = notext.erase(image, boxes)
                text_check = "text painted out"
            else:
                text_check = f"clean after {spec.attempt} retr{'y' if spec.attempt == 1 else 'ies'}" \
                    if spec.attempt else "clean"
        path = run_dir / f"{spec.filename_stem}.{fmt}"
        save_image(image, path, fmt)
        results.append(Thumbnail(spec.kind, spec.index, str(path), spec.prompt, spec.seed,
                                 Path(spec.init_image).name if spec.init_image else None, text_check))
    note = " from video snapshots" if snapshots and not getattr(backend, "notes", None) else ""
    if checking:
        retried = sum(1 for t in results if t.text_check and t.text_check.startswith("clean after"))
        erased = sum(1 for t in results if t.text_check == "text painted out")
        note += f" · no-text check: {retried} regenerated, {erased} painted out"
    elif settings.get("general", "no_text"):
        note += " · text check not installed (add it with: iris -om)"
    task.done(f"{len(results)} thumbnails ready{note}")
    (run_dir / "iris.json").write_text(json.dumps({
        "prompt": prompt, "theme": theme, "mode": mode,
        "backend": settings.get("general", "backend"),
        "thumbnails": [asdict(t) for t in results],
    }, indent=2), encoding="utf-8")
    return results


def save_image(image: Image.Image, path: Path, fmt: str) -> None:
    """Save; JPEGs are re-encoded at lower quality until they fit YouTube's 2 MB limit."""
    if fmt != "jpg":
        image.save(path, "PNG", optimize=True)
        return
    for quality in (92, 88, 84, 80, 75, 70, 65, 60):
        image.save(path, "JPEG", quality=quality, optimize=True, progressive=True)
        if path.stat().st_size <= YOUTUBE_MAX_BYTES:
            return


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return (slug[:limit].rstrip("-") or "thumbnails")


def default_zip_name(prompt: str) -> str:
    return f"iris_{slugify(prompt)}_{datetime.now():%Y%m%d-%H%M%S}.zip"


def export_zip(thumbs: list[Thumbnail], destination: Path, prompt: str = "", theme: str = "") -> Path:
    """Write the given thumbnails into a zip (videos/ and shorts/ folders)."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for t in thumbs:
            folder = "video" if t.kind == "video" else "shorts"
            zf.write(t.path, f"{folder}/{Path(t.path).name}")
        zf.writestr("iris.json", json.dumps({
            "prompt": prompt, "theme": theme,
            "thumbnails": [{"file": f"{'video' if t.kind == 'video' else 'shorts'}/{Path(t.path).name}",
                            "seed": t.seed, "prompt": t.prompt, "snapshot": t.snapshot,
                            "text_check": t.text_check} for t in thumbs],
        }, indent=2))
    return destination


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem}_{hashlib.md5(str(time.time()).encode()).hexdigest()[:6]}{path.suffix}")
