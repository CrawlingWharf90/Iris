"""Random snapshots from a YouTube video, used as starting images for generation.

The number of snapshots follows the video length: one per `auto.snapshot_interval`
seconds (capped by `auto.max_snapshots`). Each snapshot is taken at a random moment
inside its slice of the video, so they spread over the whole video without being
evenly spaced. Frames are grabbed by seeking into the stream with ffmpeg, so the
video is never downloaded in full.

ffmpeg comes from the imageio-ffmpeg package (installed with Iris), or from PATH.
"""
from __future__ import annotations

import math
import random
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Optional

from PIL import Image, ImageFilter, ImageStat

from .progress import TaskHandle

_TMP_ROOT: Optional[Path] = None


def snapshot_dir() -> Path:
    """Temporary folder for this session's snapshots (removed when Iris exits)."""
    global _TMP_ROOT
    if _TMP_ROOT is None:
        import atexit
        _TMP_ROOT = Path(tempfile.mkdtemp(prefix="iris_snapshots_"))
        atexit.register(shutil.rmtree, _TMP_ROOT, True)
    return _TMP_ROOT


def ffmpeg_exe() -> Optional[str]:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def pick_stream(info: dict) -> Optional[tuple[str, dict]]:
    """Choose a progressive or video-only HTTP stream, ideally around 720p."""
    candidates = []
    for f in info.get("formats") or []:
        if not f.get("url") or (f.get("vcodec") in (None, "none")):
            continue
        if f.get("protocol") not in ("https", "http"):
            continue                          # skip HLS / DASH manifests: slow to seek
        height = f.get("height") or 0
        candidates.append((abs(min(height, 900) - 720), -height, f))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))
    best = candidates[0][2]
    return best["url"], dict(best.get("http_headers") or {})


def plan_times(duration: float, interval: float, maximum: int, rng: random.Random) -> list[float]:
    """One random timestamp per `interval` seconds, skipping the first/last 3 %."""
    if duration <= 0 or interval <= 0:
        return []
    start, end = duration * 0.03, duration * 0.97
    count = max(1, min(int(maximum), math.ceil(duration / interval)))
    span = (end - start) / count
    return [start + i * span + rng.random() * span for i in range(count)]


def _grab(ffmpeg: str, url: str, headers: dict, t: float, out: Path) -> Optional[Path]:
    header_blob = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}"]
    if header_blob and url.startswith("http"):
        cmd += ["-headers", header_blob]
    cmd += ["-i", url, "-frames:v", "1", "-q:v", "2", "-y", str(out)]
    flags = 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW: no console pop-ups
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90,
                       creationflags=flags)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return out if out.is_file() and out.stat().st_size > 0 else None


def _score(path: Path) -> tuple[float, int]:
    """Higher = better starting image (sharp, colourful, not black/white). Also a tiny hash."""
    with Image.open(path) as im:
        small = im.convert("RGB").resize((160, 90))
    gray = small.convert("L")
    brightness = ImageStat.Stat(gray).mean[0]
    if brightness < 25 or brightness > 235:
        return -1.0, 0
    sharpness = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).var[0]
    colourfulness = sum(ImageStat.Stat(small).stddev) / 3
    tiny = gray.resize((8, 8))
    avg = sum(tiny.getdata()) / 64
    ahash = sum(1 << i for i, v in enumerate(tiny.getdata()) if v > avg)
    return sharpness ** 0.5 + colourfulness, ahash


def rank(paths: list[Path]) -> list[str]:
    """Best distinct frames first, then near-duplicates; black/blank frames dropped."""
    scored = []
    for p in paths:
        try:
            score, ahash = _score(p)
        except OSError:
            continue
        if score >= 0:
            scored.append((score, ahash, p))
    scored.sort(key=lambda x: -x[0])
    kept: list[tuple[int, Path]] = []
    similar: list[Path] = []
    for score, ahash, p in scored:
        if all(bin(ahash ^ other).count("1") > 6 for other, _ in kept):
            kept.append((ahash, p))
        else:
            similar.append(p)      # still usable, just less varied: used after the distinct ones
    return [str(p) for _, p in kept] + [str(p) for p in similar]


def extract(info: dict, settings, task: TaskHandle, check) -> tuple[list[str], list[str]]:
    """Return (ranked snapshot paths, warnings)."""
    interval = float(settings.get("auto", "snapshot_interval") or 0)
    if interval <= 0:
        task.done("off")
        return [], []
    duration = float(info.get("duration") or 0)
    times = plan_times(duration, interval, settings.get("auto", "max_snapshots") or 40, random.Random())
    if not times:
        task.done("skipped (unknown length)")
        return [], ["Snapshots skipped: the video length is unknown (live stream?)."]
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        task.done("ffmpeg missing")
        return [], ["Snapshots skipped: ffmpeg not found (pip install imageio-ffmpeg)."]
    stream = pick_stream(info)
    if not stream:
        task.done("no stream")
        return [], ["Snapshots skipped: no seekable video stream was offered for this video."]
    url, headers = stream
    folder = Path(tempfile.mkdtemp(prefix=f"{info.get('id', 'video')}_", dir=snapshot_dir()))
    task.update(0, total=len(times), status=f"Grabbing {len(times)} frames")
    got: list[Path] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_grab, ffmpeg, url, headers, t, folder / f"snap_{i:03d}_{int(t)}s.jpg")
                   for i, t in enumerate(times)]
        done = 0
        try:
            for fut in as_completed(futures):
                check()
                done += 1
                if fut.result():
                    got.append(fut.result())
                task.update(done, status=f"{len(got)} of {len(times)} frames")
        except BaseException:
            for f in futures:
                f.cancel()
            raise
    ranked = rank(got)
    warnings = []
    if not ranked:
        warnings.append("No usable snapshots could be taken; generating from the prompt only.")
    task.done(f"{len(ranked)} usable snapshots")
    return ranked, warnings
