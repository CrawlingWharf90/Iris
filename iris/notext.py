"""'No text in images': find lettering in a generated image and get rid of it.

Prompts alone cannot guarantee text-free images (FLUX models ignore negative
prompts), so with `general.no_text` on every image is checked with a small
OCR model (RapidOCR, ONNX, runs on the CPU):

  1. text found  -> the image is generated again with a new seed (up to RETRIES)
  2. still text  -> the text regions are painted out (OpenCV inpainting)

Optional module: `iris -om` -> No-text check
"""
from __future__ import annotations

from importlib.util import find_spec
from typing import Optional

from PIL import Image

RETRIES = 2
_ENGINE = None


def available() -> bool:
    return find_spec("rapidocr_onnxruntime") is not None and find_spec("cv2") is not None


def _engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    return _ENGINE


def find_text(image: Image.Image, min_score: float = 0.5) -> list:
    """Return the polygons of words, numbers or single characters found in the image.

    Single characters need a higher confidence, to avoid flagging shapes that look like an "o" or "l".
    """
    import numpy as np
    w, h = image.size
    scale = min(1.0, 1280 / max(w, h))               # OCR at up to 1280 px is plenty and fast
    probe = image.convert("RGB")
    if scale < 1:
        probe = probe.resize((int(w * scale), int(h * scale)))
    result, _elapsed = _engine()(np.array(probe))
    boxes = []
    for box, text, score in result or []:
        chars = sum(ch.isalnum() for ch in str(text))
        if (chars >= 2 and float(score) >= min_score) or (chars == 1 and float(score) >= 0.8):
            boxes.append([(x / scale, y / scale) for x, y in box])
    return boxes


def erase(image: Image.Image, boxes: list, pad: int = 8) -> Image.Image:
    """Paint the text regions out with OpenCV inpainting."""
    import cv2
    import numpy as np
    arr = np.array(image.convert("RGB"))
    mask = np.zeros(arr.shape[:2], dtype=np.uint8)
    for box in boxes:
        cv2.fillPoly(mask, [np.array(box, dtype=np.int32)], 255)
    mask = cv2.dilate(mask, np.ones((pad * 2 + 1, pad * 2 + 1), np.uint8))
    radius = max(5, int(min(arr.shape[:2]) * 0.01))
    out = cv2.inpaint(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), mask, radius, cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))


def check(image: Image.Image) -> Optional[list]:
    """Boxes of text found, [] if clean, None if the checker is not installed."""
    if not available():
        return None
    return find_text(image)
