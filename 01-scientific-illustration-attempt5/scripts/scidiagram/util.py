"""Shared utilities: JSON IO, hashing, normalisation, logging, small geometry helpers.

No third-party imports.  Everything must run on Windows and Linux with the
standard library only, because the evaluation container is not under our control.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------- #
# JSON / file helpers
# --------------------------------------------------------------------------- #


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def read_text(path):
    """Read text with a small set of plausible encodings (never crashes)."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8/errors=replace"


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def clock():
    return time.perf_counter()


# --------------------------------------------------------------------------- #
# Text normalisation
# --------------------------------------------------------------------------- #

_WS = re.compile(r"[ \t\u00a0]+")
_HYPHEN_BREAK = re.compile(r"(\w)[-\u2010\u2011]\n(\w)")


def norm_ws(text):
    """Collapse whitespace but keep single newlines out of the way."""
    return _WS.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def norm_for_match(text):
    """Aggressive normalisation used for verbatim quote verification.

    Removes line-break hyphenation, collapses whitespace, unifies common
    Unicode variants of micro sign / minus / quotes.  Case is preserved so a
    quote still has to be exact in wording.
    """
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = _HYPHEN_BREAK.sub(r"\1\2", t)
    t = t.replace("\u00ad", "")
    t = t.replace("\u03bc", "\u00b5")  # Greek mu -> micro sign
    t = t.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    t = t.replace("\u2018", "'").replace("\u2019", "'")
    t = t.replace("\u201c", '"').replace("\u201d", '"')
    t = t.replace("\u00a0", " ")
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def sentence_split(text):
    """Deterministic sentence splitter that keeps biomedical abbreviations intact.

    Returns a list of sentences.  Not perfect, but stable and dependency free;
    every returned sentence is a contiguous slice of the input apart from
    whitespace, which is what evidence verification relies on.
    """
    text = norm_ws(text)
    if not text:
        return []
    protected = [
        "et al.", "e.g.", "i.e.", "vs.", "Fig.", "Figs.", "No.", "approx.",
        "ca.", "cf.", "Dr.", "Prof.", "U.S.", "S.D.", "p.", "pp.", "ref.",
    ]
    placeholder = {}
    for i, token in enumerate(protected):
        key = "\u0001%d\u0002" % i
        placeholder[key] = token
        # only protect the abbreviation as a standalone token: "loop." must not
        # be rewritten by the "p." entry.
        text = re.sub(r"(?<![\w])" + re.escape(token), key, text)
    # split after . ! ? ; followed by space + capital/digit/opening bracket/CJK,
    # and after CJK full stops (which need no following space)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"\u201c\u3040-\u9fff])|(?<=[\u3002\uff01\uff1f\uff1b])\s*", text)
    out = []
    for part in parts:
        for key, token in placeholder.items():
            part = part.replace(key, token)
        part = part.strip()
        if part:
            out.append(part)
    return out


def slugify(text, maxlen=48):
    text = unicodedata.normalize("NFKD", str(text))
    text = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    if not text:
        text = "item"
    return text[:maxlen].strip("-").lower()


def safe_id(text, prefix="id"):
    s = slugify(text).replace("-", "_")
    if not s or not re.match(r"[A-Za-z_]", s):
        s = "%s_%s" % (prefix, s or "x")
    return s


def rel_posix(path, start):
    try:
        return Path(path).resolve().relative_to(Path(start).resolve()).as_posix()
    except Exception:
        return Path(path).as_posix()


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #


def bbox_intersect(a, b, pad=0.0):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ax -= pad
    ay -= pad
    aw += 2 * pad
    ah += 2 * pad
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)


def bbox_overlap_area(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    y = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    return x * y


def point_in_bbox(px, py, box, pad=0.0):
    x, y, w, h = box
    return (x - pad) <= px <= (x + w + pad) and (y - pad) <= py <= (y + h + pad)


def segment_intersects_bbox(p1, p2, box, pad=0.0):
    """Liang-Barsky clipping test."""
    x, y, w, h = box
    xmin, ymin, xmax, ymax = x - pad, y - pad, x + w + pad, y + h + pad
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    p = [-dx, dx, -dy, dy]
    q = [x1 - xmin, xmax - x1, y1 - ymin, ymax - y1]
    u1, u2 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) < 1e-12:
            if qi < 0:
                return False
            continue
        t = qi / pi
        if pi < 0:
            u1 = max(u1, t)
        else:
            u2 = min(u2, t)
        if u1 > u2:
            return False
    return True


def lerp(a, b, t):
    return a + (b - a) * t


def nice_ceil(value):
    """Round up to a 1/2/5 x 10^k step (axis maxima, spacing)."""
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    frac = value / (10 ** exp)
    for step in (1, 2, 2.5, 5, 10):
        if frac <= step:
            return step * (10 ** exp)
    return 10 * (10 ** exp)


def fmt_number(value, sig=None):
    """Format a measured value without inventing precision."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if float(value).is_integer():
        return str(int(value))
    if sig is None:
        return ("%.6g" % value)
    return ("%.*g" % (sig, value))


# --------------------------------------------------------------------------- #
# Logging (JSONL events + console lines) and file staging
# --------------------------------------------------------------------------- #


class RunLog:
    def __init__(self, path=None, echo=True):
        self.path = Path(path) if path else None
        self.echo = echo
        self.events = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("", encoding="utf-8")

    def event(self, stage, message, **data):
        rec = {"ts": now_iso(), "stage": stage, "message": message}
        rec.update(data)
        self.events.append(rec)
        if self.path:
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if self.echo:
            extra = ""
            if "severity" in data:
                extra = " [%s]" % data["severity"]
            print("[%s] %s%s" % (stage, message, extra), flush=True)

    def summary(self):
        return {"events": len(self.events), "path": str(self.path) if self.path else None}


def tmp_dir(prefix="scidiagram-"):
    return Path(tempfile.mkdtemp(prefix=prefix))


def human_bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)
        n /= 1024.0


def ascii_staged(path):
    """Return (path, cleanup_dir). Some native tools (Chrome, poppler on Windows)
    fail on non-ASCII paths, so the file is copied into an ASCII temp folder."""
    p = Path(path)
    try:
        str(p.resolve()).encode("ascii")
        return p, None
    except (UnicodeEncodeError, OSError):
        d = Path(tempfile.mkdtemp(prefix="scidiagram-ascii-"))
        q = d / ("staged" + p.suffix.lower())
        shutil.copyfile(p, q)
        return q, d


def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)
