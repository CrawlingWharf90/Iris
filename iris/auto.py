"""Auto mode: turn a YouTube link into a prompt and a theme.

Pipeline
  1. yt-dlp reads the metadata (title, description, tags, chapters) and the
     captions. Videos without captions are transcribed with faster-whisper
     when it is installed (optional).
  2. Long transcripts (up to 10 h) are split into chunks and each chunk is
     summarised by a local Qwen model (map step).
  3. The notes are condensed into the prompt, then into the theme.
Each stage reports progress with an ETA through the ProgressHub.
"""
from __future__ import annotations

import json
import re
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .config import Settings
from .progress import ProgressHub, TaskHandle

YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be|youtube-nocookie\.com)", re.I)


@dataclass
class VideoData:
    url: str
    title: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    chapters: list[str] = field(default_factory=list)
    channel: str = ""
    duration: float = 0.0
    transcript: str = ""
    transcript_source: str = "none"
    info: dict = field(default_factory=dict, repr=False)     # raw yt-dlp info (formats for snapshots)


@dataclass
class AutoResult:
    prompt: str
    theme: str
    video: VideoData
    warnings: list[str] = field(default_factory=list)
    snapshots: list[str] = field(default_factory=list)       # best frames first
    source: str = "transcript"                               # transcript | metadata


# ================================================================ fetching
def _ydl(extra: dict | None = None):
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("Auto mode needs yt-dlp: pip install yt-dlp") from exc
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    opts.update(extra or {})
    return yt_dlp.YoutubeDL(opts)


def _pick_track(tracks: dict, prefs: list[str]) -> Optional[tuple[str, list]]:
    if not tracks:
        return None
    for pref in prefs:
        for lang, formats in tracks.items():
            if lang == pref or lang.startswith(pref + "-"):
                return lang, formats
    lang = next(iter(tracks))
    return lang, tracks[lang]


def _parse_json3(raw: bytes) -> str:
    data = json.loads(raw.decode("utf-8", "replace"))
    parts = []
    for event in data.get("events", []):
        for seg in event.get("segs", []) or []:
            text = seg.get("utf8", "")
            if text and text != "\n":
                parts.append(text)
    return _dedupe_words(" ".join(parts))


def _parse_vtt(raw: bytes) -> str:
    lines = []
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or "-->" in line or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
            continue
        line = re.sub(r"<[^>]+>", "", line)
        if not lines or lines[-1] != line:   # auto captions repeat rolling lines
            lines.append(line)
    return _dedupe_words(" ".join(lines))


def _dedupe_words(text: str) -> str:
    text = re.sub(r"\[(music|applause|laughter|musica)\]", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def fetch_video(url: str, settings: Settings, task: TaskHandle) -> tuple[VideoData, list[str]]:
    warnings: list[str] = []
    if not YOUTUBE_RE.search(url or ""):
        raise ValueError("That does not look like a YouTube link.")
    task.update(1, status="Reading video metadata")
    with _ydl() as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("_type") == "playlist":
            raise ValueError("Please paste a link to a single video, not a playlist.")
        duration = float(info.get("duration") or 0)
        max_hours = float(settings.get("auto", "max_hours") or 10)
        if duration > max_hours * 3600:
            raise ValueError(f"The video is {duration / 3600:.1f} h long; the limit is {max_hours:g} h.")
        video = VideoData(
            url=url,
            title=info.get("title") or "",
            description=(info.get("description") or "")[:4000],
            tags=list(info.get("tags") or [])[:40],
            categories=list(info.get("categories") or []),
            chapters=[c.get("title", "") for c in (info.get("chapters") or []) if c.get("title")][:60],
            channel=info.get("channel") or info.get("uploader") or "",
            duration=duration,
            info=info,
        )
        task.update(10, status="Looking for captions")
        prefs = [settings.get("auto", "language") or "en"]
        if info.get("language"):
            prefs.append(info["language"])
        prefs.append("en")
        for source, tracks in (("captions", info.get("subtitles") or {}),
                               ("auto-captions", info.get("automatic_captions") or {})):
            if source == "auto-captions":
                # original-language auto captions are tagged "<lang>-orig"
                orig = {k: v for k, v in tracks.items() if k.endswith("-orig")}
                tracks = orig or tracks
            picked = _pick_track({k: v for k, v in tracks.items() if k != "live_chat"}, prefs)
            if not picked:
                continue
            lang, formats = picked
            fmt = next((f for f in formats if f.get("ext") == "json3"), None) or \
                next((f for f in formats if f.get("ext") == "vtt"), None)
            if not fmt or not fmt.get("url"):
                continue
            task.update(30, status=f"Downloading {source} ({lang})")
            try:
                raw = ydl.urlopen(fmt["url"]).read()
                text = _parse_json3(raw) if fmt.get("ext") == "json3" else _parse_vtt(raw)
            except Exception as exc:  # network hiccup: try next source
                warnings.append(f"Could not download {source}: {exc}")
                continue
            if text:
                video.transcript, video.transcript_source = text, f"{source} ({lang})"
                break

    if not video.transcript and settings.get("auto", "whisper"):
        try:
            video.transcript = _whisper_transcribe(url, video.duration, settings, task)
            video.transcript_source = "whisper"
        except ImportError:
            warnings.append("No captions found and faster-whisper is not installed; "
                            "using title, description and tags only.")
        except Exception as exc:
            warnings.append(f"Transcription failed ({exc}); using metadata only.")
    elif not video.transcript:
        warnings.append("No captions found; using title, description and tags only.")
    task.done(f"Transcript: {video.transcript_source}, {len(video.transcript.split()):,} words")
    return video, warnings


def _whisper_transcribe(url: str, duration: float, settings: Settings, task: TaskHandle) -> str:
    import faster_whisper  # noqa: F401  optional dependency, raises ImportError if missing

    tmp = Path(tempfile.mkdtemp(prefix="iris_audio_"))

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                task.update(30 + 30 * d.get("downloaded_bytes", 0) / total, status="Downloading audio")

    with _ydl({"skip_download": False, "format": "bestaudio/best",
               "outtmpl": str(tmp / "audio.%(ext)s"), "progress_hooks": [hook]}) as ydl:
        ydl.download([url])
    audio = next(tmp.glob("audio.*"))
    task.update(60, status="Loading Whisper")
    from .speech import whisper_model
    model = whisper_model(settings.get("auto", "whisper_model") or "small")
    segments, info = model.transcribe(str(audio), vad_filter=True)
    total = duration or getattr(info, "duration", 0) or 1
    parts = []
    for seg in segments:
        parts.append(seg.text)
        task.update(60 + 39 * min(1.0, seg.end / total), status="Transcribing audio")
    try:
        audio.unlink()
        tmp.rmdir()
    except OSError:
        pass
    return " ".join(p.strip() for p in parts)


# ================================================================ LLMs
TokenCallback = Callable[[float], None]   # fraction of max tokens produced


class TransformersLLM:
    _cache: dict[str, tuple] = {}

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id

    def load(self, status: Callable[[str], None]) -> None:
        if self.model_id in self._cache:
            return
        try:
            import torch  # noqa: F401
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise RuntimeError("The Qwen LLM needs torch and transformers (pip install -r requirements-ai.txt), "
                               "or use Ollama: iris -set auto llm ollama") from exc
        status(f"Loading {self.model_id} (first run downloads the weights)")
        from .config import record_model
        record_model(self.model_id)
        tok = AutoTokenizer.from_pretrained(self.model_id)
        model = AutoModelForCausalLM.from_pretrained(self.model_id, torch_dtype="auto", device_map="auto")
        self._cache.clear()
        self._cache[self.model_id] = (tok, model)

    def chat(self, system: str, user: str, max_tokens: int, on_token: TokenCallback,
             check: Callable[[], None]) -> str:
        import torch
        from transformers import StoppingCriteria, StoppingCriteriaList

        tok, model = self._cache[self.model_id]
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        text = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tok([text], return_tensors="pt").to(model.device)

        class Counter(StoppingCriteria):
            n = 0

            def __call__(self, input_ids, scores, **kwargs):
                check()
                Counter.n += 1
                on_token(min(1.0, Counter.n / max_tokens))
                return torch.zeros(input_ids.shape[0], dtype=torch.bool, device=input_ids.device)

        with torch.inference_mode():
            out = model.generate(**inputs, max_new_tokens=max_tokens, do_sample=False,
                                 stopping_criteria=StoppingCriteriaList([Counter()]))
        reply = tok.decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        return _clean_reply(reply)


class OllamaLLM:
    def __init__(self, url: str, model: str) -> None:
        self.url = url.rstrip("/")
        self.model = model

    def load(self, status: Callable[[str], None]) -> None:
        status(f"Connecting to Ollama ({self.model})")
        try:
            urllib.request.urlopen(self.url + "/api/tags", timeout=5).read()
        except Exception as exc:
            raise RuntimeError(f"Ollama is not reachable at {self.url}. Is it running?") from exc

    def chat(self, system: str, user: str, max_tokens: int, on_token: TokenCallback,
             check: Callable[[], None]) -> str:
        body = json.dumps({
            "model": self.model, "stream": True, "think": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"num_predict": max_tokens, "temperature": 0.2, "num_ctx": 16384},
        }).encode()
        req = urllib.request.Request(self.url + "/api/chat", data=body,
                                     headers={"Content-Type": "application/json"})
        parts, n = [], 0
        with urllib.request.urlopen(req, timeout=600) as resp:
            for line in resp:
                check()
                if not line.strip():
                    continue
                chunk = json.loads(line)
                piece = chunk.get("message", {}).get("content", "")
                if piece:
                    parts.append(piece)
                    n += 1
                    on_token(min(1.0, n / max_tokens))
                if chunk.get("done"):
                    break
        return _clean_reply("".join(parts))


def _clean_reply(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    return text.strip().strip('"').strip()


def make_llm(settings: Settings):
    kind = settings.get("auto", "llm")
    if kind == "transformers":
        return TransformersLLM(settings.get("auto", "llm_model"))
    if kind == "ollama":
        return OllamaLLM(settings.get("auto", "ollama_url"), settings.get("auto", "ollama_model"))
    return None


# ================================================================ heuristics (no LLM)
THEME_KEYWORDS = {
    "finance": ["stock", "invest", "money", "crypto", "bitcoin", "budget", "finance", "market", "trading", "economy"],
    "gaming": ["gameplay", "game", "minecraft", "fortnite", "speedrun", "playthrough", "gaming", "boss"],
    "technology": ["tech", "iphone", "android", "laptop", "ai ", "software", "coding", "programming", "gpu"],
    "cooking": ["recipe", "cook", "kitchen", "food", "bake", "chef"],
    "fitness": ["workout", "gym", "fitness", "exercise", "training", "muscle"],
    "travel": ["travel", "trip", "vlog", "city tour", "visit", "flight"],
    "education": ["explained", "tutorial", "learn", "lesson", "how to", "history", "science"],
    "music": ["song", "music", "cover", "guitar", "piano", "album"],
}
CATEGORY_THEMES = {
    "Gaming": "gaming", "Music": "music", "Education": "education", "Science & Technology": "technology",
    "Sports": "sports", "Travel & Events": "travel", "Howto & Style": "how-to", "Comedy": "comedy",
    "Film & Animation": "film", "News & Politics": "news", "Autos & Vehicles": "cars",
    "Pets & Animals": "animals", "Entertainment": "entertainment", "People & Blogs": "lifestyle",
}


def heuristic(video: VideoData) -> tuple[str, str]:
    title = re.sub(r"[#|].*$", "", video.title).strip() or video.title
    title = re.sub(r"[^\w\s,.!?'&:-]", "", title).strip()
    desc = re.sub(r"https?://\S+", "", video.description)
    first = next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", desc) if len(s.strip()) > 25), "")
    prompt = title + (f" - {first[:180]}" if first else "")
    blob = " ".join([video.title, video.description[:1500], " ".join(video.tags), video.transcript[:5000]]).lower()
    scores = {theme: sum(blob.count(k) for k in keys) for theme, keys in THEME_KEYWORDS.items()}
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        best = next((CATEGORY_THEMES[c] for c in video.categories if c in CATEGORY_THEMES), "general")
    return prompt, best


# ================================================================ main entry
SYSTEM = ("You help a YouTube creator brief a thumbnail designer. "
          "Be concrete and visual. Never invent facts that are not in the material.")


def _chunks(text: str, max_chunks: int) -> list[str]:
    if not text:
        return []
    size = max(12000, -(-len(text) // max_chunks))     # ceil division
    size = min(size, 48000)                            # keep each chunk within a safe context
    words, chunks, cur, cur_len = text.split(), [], [], 0
    for w in words:
        cur.append(w)
        cur_len += len(w) + 1
        if cur_len >= size:
            chunks.append(" ".join(cur))
            cur, cur_len = [], 0
    if cur:
        chunks.append(" ".join(cur))
    if len(chunks) > max_chunks:                       # very long video: sample evenly
        step = len(chunks) / max_chunks
        chunks = [chunks[int(i * step)] for i in range(max_chunks)]
    return chunks


def _metadata_block(v: VideoData) -> str:
    parts = [f"Title: {v.title}", f"Channel: {v.channel}"]
    if v.categories:
        parts.append("Category: " + ", ".join(v.categories))
    if v.tags:
        parts.append("Tags: " + ", ".join(v.tags[:25]))
    if v.chapters:
        parts.append("Chapters: " + "; ".join(v.chapters[:40]))
    if v.description:
        parts.append("Description: " + v.description[:2000])
    return "\n".join(parts)


def _theme_context(v: VideoData) -> str:
    parts = []
    if v.categories:
        parts.append("YouTube category: " + ", ".join(v.categories))
    if v.tags:
        parts.append("Tags: " + ", ".join(v.tags[:15]))
    return "\n".join(parts)


def analyze(url: str, settings: Settings, hub: Optional[ProgressHub] = None) -> AutoResult:
    """Video -> prompt + theme (+ snapshots).

    With an LLM and a transcript, the prompt is written only from what is said in
    the video: the title and description are deliberately left out so the model
    cannot just rephrase the title. Without a transcript the metadata is used and
    a warning says so.
    """
    from concurrent.futures import ThreadPoolExecutor
    from . import snapshots as snaps

    hub = hub or ProgressHub()
    fetch_task = hub.add("fetch", "Video data", total=100)
    snap_task = hub.add("snapshots", "Snapshots", total=1)
    prompt_task = hub.add("prompt", "Prompt", total=1)
    theme_task = hub.add("theme", "Theme", total=1)

    video, warnings = fetch_video(url.strip(), settings, fetch_task)
    # frames are grabbed in the background while the LLM reads the transcript
    pool = ThreadPoolExecutor(max_workers=1)
    snap_future = pool.submit(snaps.extract, video.info, settings, snap_task, hub.check)
    try:
        result = _write_prompt_and_theme(video, settings, hub, prompt_task, theme_task, warnings)
        try:
            shots, snap_warnings = snap_future.result()
        except Exception as exc:
            if hub.cancelled:
                raise
            shots, snap_warnings = [], [f"Snapshots failed ({exc}); generating from the prompt only."]
            snap_task.done("failed")
        result.snapshots = shots
        result.warnings.extend(snap_warnings)
        return result
    except BaseException:
        hub.cancel()                  # stop the snapshot thread too
        raise
    finally:
        pool.shutdown(wait=True)


def _write_prompt_and_theme(video: VideoData, settings: Settings, hub: ProgressHub,
                            prompt_task, theme_task, warnings: list[str]) -> AutoResult:
    llm = make_llm(settings)
    if llm is None:                   # "none" selected in settings: metadata heuristics
        prompt, theme = heuristic(video)
        prompt_task.done("from metadata (no LLM selected)")
        theme_task.done("from metadata")
        return AutoResult(prompt, theme, video, warnings, source="metadata")
    try:
        llm.load(lambda s: prompt_task.update(status=s))
    except Exception as exc:
        raise RuntimeError(
            f"The selected language model could not be loaded: {exc}\n"
            "Install the AI extras (pip install -r requirements-ai.txt), switch to Ollama "
            "(iris -set llm ollama) or turn the LLM off (iris -set llm none).") from exc

    has_transcript = len(video.transcript.split()) >= 30
    if not has_transcript:
        warnings.append("This video has no captions and could not be transcribed, so the prompt is based on "
                        "its title and description. Add the 'Dictation & audio transcription' module (iris -om) "
                        "to transcribe videos without captions.")

    chunks = _chunks(video.transcript, int(settings.get("auto", "max_chunks") or 24)) if has_transcript else []
    total_units = len(chunks) + 1
    prompt_task.update(0, total=total_units, status="Reading transcript")
    notes: list[str] = []
    started = time.monotonic()
    for i, chunk in enumerate(chunks):
        prompt_task.update(i, status=f"Summarising part {i + 1}/{len(chunks)}")
        note = llm.chat(
            SYSTEM,
            f"Transcript part {i + 1} of {len(chunks)} of a YouTube video:\n{chunk}\n\n"
            "From what is actually said here, list the 3-5 most important concrete topics, objects, "
            "people, places or moments, as short bullet points.",
            max_tokens=160,
            on_token=lambda f, i=i: prompt_task.update(i + f),
            check=hub.check,
        )
        notes.append(note)
    per_call = (time.monotonic() - started) / max(1, len(chunks)) if chunks else None
    prompt_task.update(len(chunks), status="Writing the prompt")

    if has_transcript:
        material = "Notes on what is said in the video, in order:\n" + "\n".join(notes)[:12000]
        task = ("Based only on what is said in the video, describe in one or two sentences (max 40 words) "
                "its main subject and its most visual moment, as a brief for the thumbnail. "
                "Name concrete things a picture can show. Reply with the description only.")
    else:
        material = _metadata_block(video)
        task = ("In one or two sentences (max 40 words), describe what this video is about, focusing on the "
                "concrete subject a thumbnail should show. Do not just repeat the title. "
                "Reply with the description only.")
    prompt = llm.chat(SYSTEM, f"{material}\n\n{task}", max_tokens=90,
                      on_token=lambda f: prompt_task.update(len(chunks) + f), check=hub.check)
    prompt_task.done("from the transcript" if has_transcript else "from title and description")

    if per_call:
        theme_task.info.seconds_per_unit_hint = per_call * 0.3
    theme_task.update(0, status="Choosing the theme")
    theme = llm.chat(
        SYSTEM,
        f"{_theme_context(video)}\n\nWhat the video is about: {prompt}\n\n"
        "What is the general theme of this video in 1 to 3 lowercase words "
        "(for example: finance, gaming, cooking, travel, tech review)? Reply with the theme only.",
        max_tokens=12,
        on_token=lambda f: theme_task.update(f),
        check=hub.check,
    )
    theme = re.sub(r"^(theme\s*:\s*)", "", theme.splitlines()[0] if theme else "", flags=re.I).strip(" .").lower()
    theme_task.done("done")
    if not prompt or not theme:
        h_prompt, h_theme = heuristic(video)
        prompt, theme = prompt or h_prompt, theme or h_theme
    return AutoResult(prompt, theme, video, warnings, source="transcript" if has_transcript else "metadata")


def snapshots_only(url: str, settings: Settings, hub: Optional[ProgressHub] = None) -> tuple[list[str], list[str]]:
    """Just the snapshots (for a video whose prompt was already written)."""
    from . import snapshots as snaps
    hub = hub or ProgressHub()
    task = hub.add("snapshots", "Snapshots", total=1)
    task.update(status="Reading video info")
    with _ydl() as ydl:
        info = ydl.extract_info(url.strip(), download=False)
    return snaps.extract(info, settings, task, hub.check)
