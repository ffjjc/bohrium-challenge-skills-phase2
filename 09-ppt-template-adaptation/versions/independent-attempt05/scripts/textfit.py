"""Text capacity estimation.

A deliberate approximation: without font metrics we cannot know exact line breaks.
The estimator is used to choose layouts and to flag risky pages; the real renderer
remains the authority and the report states both numbers.
"""
from __future__ import annotations

import math
import unicodedata
from typing import Dict, List, Optional

LINE_HEIGHT = 1.22
DEFAULT_PT = 18.0
MIN_PT = 10.0


def char_width_em(ch: str) -> float:
    if ch in ("\n", "\r"):
        return 0.0
    if ch == " ":
        return 0.28
    code = ord(ch)
    if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
        return 1.0
    if 0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFF60:
        return 1.0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch.isdigit():
        return 0.5
    if ch.isupper():
        return 0.62
    if ch.isalpha():
        return 0.52
    return 0.5


def text_width_em(text: str) -> float:
    return sum(char_width_em(c) for c in text)


def _run_size(paragraph: Dict[str, object], default_pt: float) -> float:
    sizes = [r.get("size_pt") for r in paragraph.get("runs", []) if r.get("size_pt")]
    if sizes:
        return float(max(sizes))
    return default_pt


def estimate(paragraphs: List[Dict[str, object]], box_cx: int, box_cy: int,
             default_pt: float = DEFAULT_PT) -> Dict[str, object]:
    if box_cx <= 0 or box_cy <= 0:
        return {"lines": 0, "height_emu": 0, "overflow": None, "reason": "empty box"}
    width_pt = box_cx / 12700.0
    height_pt = box_cy / 12700.0
    total_pt = 0.0
    lines_total = 0
    for para in paragraphs:
        text = str(para.get("text") or "")
        level = int(para.get("level") or 0)
        size = max(MIN_PT, _run_size(para, default_pt))
        indent_pt = 18.0 * level
        usable = max(10.0, width_pt - indent_pt - 7.2)
        width = text_width_em(text) * size
        lines = max(1, int(math.ceil(width / usable))) if text.strip() else 1
        total_pt += lines * size * LINE_HEIGHT + 0.35 * size
        lines_total += lines
    overflow = (total_pt / height_pt) if height_pt else None
    return {
        "lines": lines_total,
        "height_pt": round(total_pt, 1),
        "available_pt": round(height_pt, 1),
        "overflow": round(overflow, 3) if overflow is not None else None,
        "default_pt": default_pt,
    }


def overflow_penalty(ratio: Optional[float]) -> float:
    """Map overflow ratio to [0,1]; 0 means comfortable, 1 means badly over."""
    if ratio is None:
        return 0.0
    if ratio <= 0.85:
        return 0.0
    if ratio >= 1.6:
        return 1.0
    return (ratio - 0.85) / 0.75
