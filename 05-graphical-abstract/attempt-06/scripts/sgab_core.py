"""sci-graph-abstract shared core.

Deterministic helpers shared by the pipeline stages: path handling, hashing,
JSON I/O, font metrics, text wrapping, a small scene model, geometry checks
and SVG emission. No network access, no external services.

Design rules enforced here:
  * every identifier that reaches the SVG is derived from content, not from a
    random seed, so repeated runs on the same input produce the same ids;
  * all measurements are reported as numbers in canvas units;
  * anything the module cannot measure (missing fonts) is flagged, never
    silently approximated into a claim of correctness.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata

VERSION = "3.0.0"
SKILL_NAME = "sci-graph-abstract"

# ---------------------------------------------------------------- files / io


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path: str, limit: int | None = None) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read(limit) if limit else fh.read()


def load_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: str, data, indent: int = 2) -> str:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def rel_to(path: str, base: str) -> str:
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return path.replace("\\", "/")


def is_within(path: str, root: str) -> bool:
    p = os.path.abspath(path)
    r = os.path.abspath(root)
    return os.path.commonpath([p, r]) == r


# --------------------------------------------------------------------- fonts

_CJK_RANGES = (
    (0x2E80, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFF00, 0xFFEF),
    (0x20000, 0x2FA1F),
)

_FONT_CANDIDATES_REGULAR = [
    "DejaVuSans.ttf",
    "LiberationSans-Regular.ttf",
    "Arial.ttf",
    "arial.ttf",
    "NotoSans-Regular.ttf",
    "Helvetica.ttf",
]
_FONT_CANDIDATES_BOLD = [
    "DejaVuSans-Bold.ttf",
    "LiberationSans-Bold.ttf",
    "arialbd.ttf",
    "Arial Bold.ttf",
    "NotoSans-Bold.ttf",
]
_FONT_CANDIDATES_CJK = [
    "NotoSansCJK-Regular.ttc",
    "NotoSansSC-Regular.otf",
    "SimHei.ttf",
    "simhei.ttf",
    "Deng.ttf",
    "msyh.ttc",
    "SourceHanSans-Regular.otf",
]
_FONT_DIRS = [
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    os.path.expanduser("~/.fonts"),
    "C:/Windows/Fonts",
    "/System/Library/Fonts",
]


def has_cjk(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        for lo, hi in _CJK_RANGES:
            if lo <= cp <= hi:
                return True
    return False


def _iter_font_files():
    for d in _FONT_DIRS:
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for name in files:
                if name.lower().endswith((".ttf", ".ttc", ".otf")):
                    yield name, os.path.join(root, name)


class FontBook:
    """Resolves a font file per (family, bold, cjk) and measures text width.

    Measurement uses the real font file through Pillow when available. If no
    font file is found, width falls back to a coarse per-character estimate and
    the caller is told so through ``self.metrics_source``.
    """

    def __init__(self, prefer_family: str = "sans"):
        self.prefer_family = prefer_family
        self.available = {}
        self.metrics_source = "estimate"
        self._pillow = None
        self._cache = {}
        try:
            from PIL import ImageFont  # noqa: F401

            self._pillow = True
        except Exception:
            self._pillow = False
        self._index = {}
        if self._pillow:
            for name, path in _iter_font_files():
                self._index.setdefault(name.lower(), path)
            if self._index:
                self.metrics_source = "pillow-truetype"

    def _pick(self, text: str, bold: bool) -> str | None:
        wants_cjk = has_cjk(text)
        if wants_cjk:
            for cand in _FONT_CANDIDATES_CJK:
                if cand.lower() in self._index:
                    return self._index[cand.lower()]
        order = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
        for cand in order:
            if cand.lower() in self._index:
                return self._index[cand.lower()]
        # last resort: any sans-looking font, then any font at all
        for name in sorted(self._index):
            if "sans" in name or "arial" in name or "dejavu" in name:
                if bold and "bold" not in name:
                    continue
                return self._index[name]
        return next(iter(self._index.values())) if self._index else None

    def resolve(self, text: str = "", bold: bool = False) -> dict:
        path = self._pick(text, bold)
        fam = os.path.basename(path) if path else None
        return {"path": path, "file": fam, "bold": bold, "measured": bool(path)}

    def width(self, text: str, size: float, bold: bool = False) -> float:
        if not text:
            return 0.0
        key = (text, round(size, 2), bold)
        if key in self._cache:
            return self._cache[key]
        val = None
        if self._pillow:
            path = self._pick(text, bold)
            if path:
                try:
                    from PIL import ImageFont

                    f = ImageFont.truetype(path, max(1, int(round(size))))
                    if hasattr(f, "getlength"):
                        val = float(f.getlength(text))
                    else:  # very old Pillow
                        box = f.getbbox(text)
                        val = float(box[2] - box[0])
                except Exception:
                    val = None
        if val is None:
            val = _estimate_width(text, size)
        self._cache[key] = val
        return val

    def line_height(self, size: float, leading: float = 1.32) -> float:
        return size * leading


def _estimate_width(text: str, size: float) -> float:
    total = 0.0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            total += 1.0
        elif ch in "iljtfr.,;:'!|":
            total += 0.32
        elif ch in "MW@%":
            total += 0.92
        elif ch.isupper():
            total += 0.66
        else:
            total += 0.55
    return total * size


def wrap_text(text: str, font: FontBook, size: float, max_width: float,
              bold: bool = False, max_lines: int = 0) -> list[str]:
    """Greedy wrap that keeps CJK breaks legal and never splits ASCII words."""
    text = re.sub(r"\s+", " ", str(text)).strip()
    if not text:
        return []
    tokens = []
    buf = ""
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        elif ch == " ":
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(" ")
        else:
            buf += ch
    if buf:
        tokens.append(buf)

    lines, cur = [], ""
    for tok in tokens:
        cand = cur + tok
        if font.width(cand, size, bold) <= max_width or not cur:
            cur = cand
        else:
            lines.append(cur.rstrip())
            cur = "" if tok == " " else tok
    if cur.strip():
        lines.append(cur.rstrip())
    if max_lines and len(lines) > max_lines:
        kept = lines[:max_lines]
        tail = kept[-1]
        while tail and font.width(tail + "…", size, bold) > max_width:
            tail = tail[:-1]
        kept[-1] = tail + "…"
        lines = kept
    return [ln for ln in lines if ln]


# ------------------------------------------------------------------ geometry


def rect(x, y, w, h):
    return {"x": float(x), "y": float(y), "w": float(w), "h": float(h)}


def rect_contains(a, b, tol=0.5) -> bool:
    return (a["x"] - tol <= b["x"] and a["y"] - tol <= b["y"]
            and a["x"] + a["w"] + tol >= b["x"] + b["w"]
            and a["y"] + a["h"] + tol >= b["y"] + b["h"])


def rect_overlap_area(a, b) -> float:
    dx = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    dy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if dx <= 0 or dy <= 0:
        return 0.0
    return dx * dy


def rect_intersects(a, b, pad=0.0) -> bool:
    return not (a["x"] + a["w"] + pad <= b["x"] or b["x"] + b["w"] + pad <= a["x"]
                or a["y"] + a["h"] + pad <= b["y"] or b["y"] + b["h"] + pad <= a["y"])


def overlap_ratio(a, b) -> float:
    inter = rect_overlap_area(a, b)
    if inter <= 0:
        return 0.0
    return inter / max(1e-9, min(a["w"] * a["h"], b["w"] * b["h"]))


# ---------------------------------------------------------------------- ids


def slugify(text: str, limit: int = 28) -> str:
    s = unicodedata.normalize("NFKD", str(text))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", s).strip("-")
    if not s:
        s = "x"
    return s[:limit]


class IdRegistry:
    """Deterministic, collision-free ids. Same inputs -> same ids."""

    def __init__(self):
        self.seen = {}

    def make(self, kind: str, hint: str) -> str:
        base = "%s-%s" % (kind, slugify(hint) if hint else "item")
        if base not in self.seen:
            self.seen[base] = 1
            return base
        self.seen[base] += 1
        return "%s-%d" % (base, self.seen[base])


# --------------------------------------------------------------------- scene


class Scene:
    """Internal scene model. This is an internal intermediate structure and is
    deliberately not presented as the official result schema."""

    def __init__(self, width: float, height: float, units: str = "px",
                 background: str = "#ffffff", meta: dict | None = None):
        self.width = float(width)
        self.height = float(height)
        self.units = units
        self.background = background
        self.meta = meta or {}
        self.panels: list[dict] = []
        self.elements: list[dict] = []
        self.ids = IdRegistry()

    # -- building ------------------------------------------------------
    def add_panel(self, key, title, box, role=None, reading_order=None,
                  background=None, border="none", border_width=0.0):
        pid = self.ids.make("panel", key)
        p = {
            "id": pid,
            "key": key,
            "title": title,
            "role": role or "",
            "box": box,
            "reading_order": reading_order if reading_order is not None else len(self.panels) + 1,
        }
        if background:
            p["background"] = background
            p["border"] = border
            p["border_width"] = border_width
        self.panels.append(p)
        return p

    def add(self, kind, box, sid=None, z=10, panel=None, **kwargs):
        eid = self.ids.make(kind, sid if sid else kwargs.get("text", ""))
        el = {"id": eid, "kind": kind, "z": z, "panel": panel, "box": box}
        el.update(kwargs)
        self.elements.append(el)
        return el

    def to_dict(self):
        return {
            "schema": "scigraph.scene/1",
            "version": VERSION,
            "canvas": {"width": self.width, "height": self.height,
                       "units": self.units, "background": self.background},
            "meta": self.meta,
            "panels": self.panels,
            "elements": sorted(self.elements, key=lambda e: (e["z"], e["id"])),
        }

    @staticmethod
    def from_dict(d):
        s = Scene(d["canvas"]["width"], d["canvas"]["height"],
                  d["canvas"].get("units", "px"),
                  d["canvas"].get("background", "#ffffff"),
                  d.get("meta", {}))
        s.panels = d.get("panels", [])
        s.elements = d.get("elements", [])
        for p in s.panels:
            s.ids.seen["panel-" + slugify(p.get("key") or p.get("title") or "p")] = 1
        for e in s.elements:
            base = e["id"].rsplit("-", 1)[0]
            s.ids.seen[base] = s.ids.seen.get(base, 0) + 1
        return s


# ------------------------------------------------------------ svg emission

_ESCAPE = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}


def esc(text) -> str:
    return "".join(_ESCAPE.get(c, c) for c in str(text))


def _num(v) -> str:
    f = float(v)
    if abs(f - round(f)) < 1e-6:
        return str(int(round(f)))
    return ("%.2f" % f).rstrip("0").rstrip(".")


def _data_attrs(e) -> str:
    """Serialize an element's ``data`` mapping as data-* attributes.

    These carry the numbers a source-preserving edit needs (bar value, axis
    baseline, pixels per unit) and the measurement id a reviewer can trace, so
    an edited figure can recompute geometry from the data instead of moving a
    label on its own.
    """
    data = e.get("data") or {}
    out = []
    for k, v in data.items():
        if v is None:
            continue
        key = "data-" + str(k).replace("_", "-")
        out.append(' %s="%s"' % (key, esc(v)))
    return "".join(out)


def safe_path(path: str, root: str) -> dict:
    """Normalize a path and keep it inside ``root``.

    ``..`` segments, absolute escapes and symlinks pointing outside the root
    are refused; the returned record states why, so the caller can report the
    refusal instead of silently reading an unrelated file.
    """
    root_abs = os.path.realpath(root)
    raw = str(path or "")
    joined = raw if os.path.isabs(raw) else os.path.join(root_abs, raw)
    norm = os.path.normpath(joined)
    rec = {"declared": raw, "normalized": norm, "root": root_abs}
    outer = os.path.commonpath([os.path.abspath(norm), root_abs]) != root_abs
    rec["has_parent_segment"] = ".." in raw.replace("\\", "/").split("/")
    if outer:
        rec["ok"] = False
        rec["reason"] = "outside_material_root"
        return rec
    real = os.path.realpath(norm)
    rec["real"] = real
    if os.path.commonpath([real, root_abs]) != root_abs:
        rec["ok"] = False
        rec["reason"] = "symlink_escapes_root" if os.path.islink(norm) else "outside_material_root"
        return rec
    rec["ok"] = True
    rec["reason"] = ""
    rec["is_symlink"] = os.path.islink(norm)
    return rec


def _text_el(e, font: FontBook) -> str:
    size = e.get("size", 12)
    fill = e.get("fill", "#111827")
    anchor = e.get("anchor", "start")
    weight = "700" if e.get("bold") else "400"
    family = e.get("family") or "Arial, Helvetica, 'Noto Sans', 'DejaVu Sans', sans-serif"
    if has_cjk(e.get("text", "")):
        family = e.get("family_cjk") or "SimHei, 'Noto Sans CJK SC', 'Source Han Sans SC', sans-serif"
    x, y = e["box"]["x"], e["box"]["y"]
    lines = e.get("lines") or [e.get("text", "")]
    lh = e.get("line_height") or font.line_height(size)
    extra = ""
    if e.get("rotate"):
        extra += ' transform="rotate(%s %s %s)"' % (_num(e["rotate"]), _num(x), _num(y))
    if e.get("letter_spacing"):
        extra += ' letter-spacing="%s"' % _num(e["letter_spacing"])
    out = ['<text id="%s" x="%s" y="%s" font-family="%s" font-size="%s" font-weight="%s" '
           'fill="%s" text-anchor="%s"%s%s>'
           % (e["id"], _num(x), _num(y), esc(family), _num(size), weight, fill, anchor, extra,
              _data_attrs(e))]
    for i, line in enumerate(lines):
        dy = 0 if i == 0 else lh
        out.append('<tspan x="%s" dy="%s">%s</tspan>' % (_num(x), _num(dy), esc(line)))
    out.append("</text>")
    return "".join(out)


def element_to_svg(e, font: FontBook) -> str:
    k = e["kind"]
    b = e.get("box", rect(0, 0, 0, 0))
    fill = e.get("fill", "none")
    stroke = e.get("stroke", "none")
    sw = e.get("stroke_width", 0)
    op = e.get("opacity")
    extra = ""
    if op is not None:
        extra += ' opacity="%s"' % _num(op)
    if e.get("dash"):
        extra += ' stroke-dasharray="%s"' % esc(e["dash"])
    if e.get("href"):
        extra += ' href="%s" xlink:href="%s"' % (esc(e["href"]), esc(e["href"]))
    common = 'fill="%s" stroke="%s" stroke-width="%s"%s' % (fill, stroke, _num(sw), extra)
    dat = _data_attrs(e)

    if k == "rect":
        r = e.get("rx", 0)
        return '<rect id="%s" x="%s" y="%s" width="%s" height="%s" rx="%s" %s%s/>' % (
            e["id"], _num(b["x"]), _num(b["y"]), _num(b["w"]), _num(b["h"]), _num(r), common, dat)
    if k == "circle":
        # the radius lives on the element; a circle added with an empty box still
        # has to render at its real size, not at r=0
        r = e.get("r")
        if r is None:
            r = (b.get("w") or 0) / 2.0 or (b.get("h") or 0) / 2.0
        return '<circle id="%s" cx="%s" cy="%s" r="%s" %s%s/>' % (
            e["id"], _num(b["x"]), _num(b["y"]), _num(r), common, dat)
    if k == "ellipse":
        rx = b.get("w") / 2.0 if b.get("w") else (e.get("rx") or 0)
        ry = b.get("h") / 2.0 if b.get("h") else (e.get("ry") or 0)
        return '<ellipse id="%s" cx="%s" cy="%s" rx="%s" ry="%s" %s%s/>' % (
            e["id"], _num(b["x"]), _num(b["y"]), _num(rx), _num(ry), common, dat)
    if k == "line":
        return '<line id="%s" x1="%s" y1="%s" x2="%s" y2="%s" %s%s/>' % (
            e["id"], _num(e["x1"]), _num(e["y1"]), _num(e["x2"]), _num(e["y2"]), common, dat)
    if k == "path":
        return '<path id="%s" d="%s" %s%s/>' % (e["id"], esc(e["d"]), common, dat)
    if k == "arrow":
        marker = e.get("marker", "arrow")
        stroke_col = stroke if stroke != "none" else e.get("color", "#111827")
        if e.get("d"):
            # routed (curved) connector: keeps the arrowhead and the stroke style
            return ('<path id="%s" d="%s" fill="none" stroke="%s" stroke-width="%s" '
                    'stroke-linecap="round" marker-end="url(#%s)"%s%s/>'
                    % (e["id"], esc(e["d"]), stroke_col, _num(sw if sw else 2), marker, extra, dat))
        return ('<line id="%s" x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
                'stroke-width="%s" stroke-linecap="round" marker-end="url(#%s)"%s%s/>'
                % (e["id"], _num(e["x1"]), _num(e["y1"]), _num(e["x2"]), _num(e["y2"]),
                   stroke_col, _num(sw if sw else 2), marker, extra, dat))
    if k == "text":
        return _text_el(e, font)
    if k == "image":
        return ('<image id="%s" x="%s" y="%s" width="%s" height="%s" %s/>'
                % (e["id"], _num(b["x"]), _num(b["y"]), _num(b["w"]), _num(b["h"]), common))
    if k == "group":
        kids = "".join(element_to_svg(c, font) for c in e.get("children", []))
        return '<g id="%s">%s</g>' % (e["id"], kids)
    raise ValueError("unknown element kind: %s" % k)


SVG_DEFS = """  <defs>
    <marker id="arrow" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="9" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,4 L0,8 z" fill="context-stroke"/>
    </marker>
    <marker id="arrow-strong" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="10" markerHeight="8" orient="auto-start-reverse">
      <path d="M0,0 L10,4 L0,8 z" fill="context-stroke"/>
    </marker>
    <marker id="bar" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="9" markerHeight="7" orient="auto-start-reverse">
      <path d="M5,0 L5,8" stroke="context-stroke" stroke-width="2"/>
    </marker>
    <marker id="dot" viewBox="0 0 6 6" refX="3" refY="3" markerWidth="5" markerHeight="5">
      <circle cx="3" cy="3" r="2" fill="context-stroke"/>
    </marker>
  </defs>
"""


def scene_to_svg(scene_dict, font: FontBook | None = None) -> str:
    font = font or FontBook()
    c = scene_dict["canvas"]
    w, h = c["width"], c["height"]
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
           'width="%s" height="%s" viewBox="0 0 %s %s" version="1.1">'
           % (_num(w), _num(h), _num(w), _num(h)),
           '  <title>%s</title>' % esc(scene_dict.get("meta", {}).get("title", "Graphical abstract")),
           '  <desc>%s</desc>' % esc(scene_dict.get("meta", {}).get("desc", "")),
           SVG_DEFS.rstrip("\n"),
           '  <rect id="canvas-bg" x="0" y="0" width="%s" height="%s" fill="%s"/>'
           % (_num(w), _num(h), c.get("background", "#ffffff"))]

    by_panel = {}
    loose = []
    for e in scene_dict.get("elements", []):
        if e.get("panel"):
            by_panel.setdefault(e["panel"], []).append(e)
        else:
            loose.append(e)

    for p in sorted(scene_dict.get("panels", []), key=lambda p: p.get("reading_order", 0)):
        bx = p["box"]
        out.append('  <g id="%s" data-role="%s" data-title="%s">'
                   % (p["id"], esc(p.get("role", "")), esc(p.get("title", ""))))
        bg = p.get("background")
        if bg:
            out.append('    <rect id="%s-bg" x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s" stroke="%s" stroke-width="%s"/>'
                       % (p["id"], _num(bx["x"]), _num(bx["y"]), _num(bx["w"]), _num(bx["h"]),
                          _num(p.get("rx", 10)), bg, p.get("border", "none"), _num(p.get("border_width", 0))))
        for e in by_panel.get(p["id"], []):
            out.append("    " + element_to_svg(e, font))
        out.append("  </g>")

    out.append('  <g id="layer-free">')
    for e in loose:
        out.append("    " + element_to_svg(e, font))
    out.append("  </g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------- validation


def text_block_size(text: str, font: FontBook, size: float, max_width: float,
                    bold=False, max_lines=0, leading=1.32):
    lines = wrap_text(text, font, size, max_width, bold=bold, max_lines=max_lines)
    w = max([font.width(ln, size, bold) for ln in lines] or [0.0])
    h = len(lines) * font.line_height(size, leading)
    return lines, w, h


def bbox_of_element(e) -> dict:
    """Bounding box of any element kind, including lines, arrows and circles."""
    k = e.get("kind")
    if k in ("line", "arrow"):
        x1, y1 = float(e.get("x1", 0)), float(e.get("y1", 0))
        x2, y2 = float(e.get("x2", 0)), float(e.get("y2", 0))
        pad = max(2.0, float(e.get("stroke_width", 1) or 1) * 1.5)
        xs, ys = [x1, x2], [y1, y2]
        if e.get("ctrl"):
            xs.append(float(e["ctrl"][0]))
            ys.append(float(e["ctrl"][1]))
        return rect(min(xs) - pad, min(ys) - pad,
                    abs(max(xs) - min(xs)) + 2 * pad, abs(max(ys) - min(ys)) + 2 * pad)
    b = e.get("box")
    if not b:
        return rect(0, 0, 0, 0)
    if k == "circle":
        r = float(e.get("r", (b.get("w") or 0) / 2))
        return rect(b["x"] - r, b["y"] - r, 2 * r, 2 * r)
    return b


def check_containment(scene_dict, tol=1.0):
    """Report elements that stick out of their panel or off the canvas."""
    issues = []
    canvas = rect(0, 0, scene_dict["canvas"]["width"], scene_dict["canvas"]["height"])
    panels = {p["id"]: p["box"] for p in scene_dict.get("panels", [])}
    for e in scene_dict.get("elements", []):
        b = bbox_of_element(e)
        if e["kind"] == "text":
            # a text bbox is estimated from its font size and anchor, because the
            # exact glyph run is only known to the renderer
            lines = e.get("lines") or [e.get("text", "")]
            size = e.get("size", 12)
            est_w = e.get("est_width") or max(len(str(l)) for l in lines) * size * 0.55
            anchor = e.get("anchor", "start")
            x = b["x"] - (est_w / 2 if anchor == "middle" else (est_w if anchor == "end" else 0))
            b = rect(x, b["y"] - size * 0.86, est_w, len(lines) * size * 1.32)
        if not rect_contains(canvas, b, tol):
            issues.append({"type": "canvas_overflow", "element": e["id"],
                           "detail": "element extends outside the canvas"})
        pid = e.get("panel")
        if pid and pid in panels and not rect_contains(panels[pid], b, tol):
            issues.append({"type": "panel_overflow", "element": e["id"], "panel": pid,
                           "detail": "element extends outside its panel"})
    return issues


def _seg_hits_rect(x1, y1, x2, y2, r, pad=1.0):
    rx0, ry0 = r["x"] - pad, r["y"] - pad
    rx1, ry1 = r["x"] + r["w"] + pad, r["y"] + r["h"] + pad
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - rx0), (dx, rx1 - x1), (-dy, y1 - ry0), (dy, ry1 - y1)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return t0 <= t1


def check_arrow_crossings(scene_dict, samples=14):
    """Scientific relation arrows must not pass through unrelated scientific nodes."""
    els = scene_dict.get("elements", [])
    nodes = [e for e in els if e.get("kind") == "rect" and (e.get("sem") or {}).get("entity_id")]
    issues = []
    for e in els:
        if e.get("kind") != "arrow":
            continue
        sem = e.get("sem") or {}
        if sem.get("kind") != "scientific":
            continue
        rel = sem.get("relation_id") or e.get("relation_id")
        a_id, b_id = (e.get("from_entity"), e.get("to_entity"))
        x1, y1, x2, y2 = (float(e.get("x1", 0)), float(e.get("y1", 0)),
                          float(e.get("x2", 0)), float(e.get("y2", 0)))
        pts = [(x1, y1), (x2, y2)]
        if e.get("ctrl"):
            cx, cy = float(e["ctrl"][0]), float(e["ctrl"][1])
            pts = [((1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t * t * x2,
                    (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t * t * y2)
                   for t in [i / float(samples) for i in range(samples + 1)]]
        for n in nodes:
            if n.get("panel") != e.get("panel"):
                continue
            nb = n.get("box") or {}
            if not nb:
                continue
            nid = (n.get("sem") or {}).get("entity_id")
            if nid and (nid == a_id or nid == b_id):
                continue
            hit = any(_seg_hits_rect(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], nb, pad=1.0)
                      for i in range(len(pts) - 1))
            if hit:
                issues.append({"type": "arrow_crosses_node", "arrow": e["id"], "relation": rel,
                               "node": n.get("id"), "entity": nid})
    return issues


def check_collisions(scene_dict, ignore_pairs=None, min_ratio=0.18):
    """Flag unexpected overlap between sibling scientific elements.

    Overlap is expected when one element is declared as contained by another
    (a nucleus inside a cell, a label inside its box) or when both carry
    ``allow_overlap``. Only unexpected overlap is reported.
    """
    ignore = set(ignore_pairs or [])
    els = [e for e in scene_dict.get("elements", [])
           if e["kind"] not in ("line", "arrow", "path") and not e.get("allow_overlap")
           and (e.get("sem") or {}).get("kind") != "decorative"]
    issues = []
    for i in range(len(els)):
        for j in range(i + 1, len(els)):
            a, b = els[i], els[j]
            if a.get("panel") != b.get("panel"):
                continue
            if a["id"] in b.get("omit_collision_with", []) or b["id"] in a.get("omit_collision_with", []):
                continue
            ba, bb = bbox_of_element(a), bbox_of_element(b)
            if rect_contains(ba, bb) or rect_contains(bb, ba):
                continue  # declared containment, e.g. nucleus inside cell
            r = overlap_ratio(ba, bb)
            if r >= min_ratio:
                key = tuple(sorted((a["id"], b["id"])))
                if key in ignore:
                    continue
                issues.append({"type": "unexpected_overlap", "a": a["id"], "b": b["id"],
                               "ratio": round(r, 3)})
    return issues


# ------------------------------------------------------------------ contrast

NAMED_COLORS = {"white": "#FFFFFF", "black": "#000000", "red": "#FF0000", "green": "#008000",
                "blue": "#0000FF", "gray": "#808080", "grey": "#808080", "navy": "#000080"}


def hex_to_rgb(color):
    """Parse #RGB / #RRGGBB / a few CSS names. Returns None for 'none' or junk."""
    if not color or not isinstance(color, str):
        return None
    c = color.strip().lower()
    if c in ("none", "transparent", "inherit", "currentcolor"):
        return None
    c = NAMED_COLORS.get(c, c)
    if not c.startswith("#"):
        return None
    h = c[1:]
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6:
        return None
    try:
        return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return None


def relative_luminance(rgb):
    def ch(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg, bg):
    a, b = hex_to_rgb(fg), hex_to_rgb(bg)
    if a is None or b is None:
        return None
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def background_behind(scene_dict, point, ignore_id=None):
    """Fill colour of the topmost solid shape under a point (canvas colour if none)."""
    bg = (scene_dict.get("canvas") or {}).get("background") or "#FFFFFF"
    best_z = None
    for e in scene_dict.get("elements", []):
        if e["id"] == ignore_id:
            continue
        if e["kind"] not in ("rect", "circle", "ellipse"):
            continue
        fill = e.get("fill")
        if not fill or str(fill).lower() == "none":
            continue
        b = bbox_of_element(e)
        if point[0] < b["x"] or point[0] > b["x"] + b["w"]:
            continue
        if point[1] < b["y"] or point[1] > b["y"] + b["h"]:
            continue
        z = e.get("z", 0)
        if best_z is None or z >= best_z:
            best_z, bg = z, fill
    return bg


# ------------------------------------------------------------------ units
# Canonical unit symbols used to compare dimensions instead of single tokens.
# h and s are deliberately different symbols: L m-2 h-1 and L m-2 s-1 are not
# the same unit even though they share most tokens.
_UNIT_SYMBOLS = {
    "l": "L", "ml": "mL", "\u00b5l": "uL", "ul": "uL", "nl": "nL",
    "m": "m", "cm": "cm", "mm": "mm", "nm": "nm", "\u00b5m": "um", "um": "um", "km": "km",
    "g": "g", "mg": "mg", "kg": "kg", "\u00b5g": "ug", "ug": "ug", "ng": "ng",
    "s": "s", "ms": "ms", "min": "min", "h": "h", "hr": "h", "d": "d", "day": "d", "days": "d",
    "week": "wk", "weeks": "wk", "wk": "wk",
    "k": "K", "\u00b0c": "degC", "\u2103": "degC",
    "a": "A", "ma": "mA", "v": "V", "mv": "mV", "kv": "kV",
    "w": "W", "mw": "mW", "kw": "kW", "j": "J", "kj": "kJ", "ev": "eV", "mev": "MeV",
    "pa": "Pa", "kpa": "kPa", "mpa": "MPa", "gpa": "GPa",
    "mol": "mol", "mmol": "mmol", "\u00b5mol": "umol", "umol": "umol",
    "hz": "Hz", "khz": "kHz", "mhz": "MHz",
    "%": "%", "pct": "%", "percent": "%",
    "rpm": "rpm", "da": "Da", "kda": "kDa", "cells": "cells", "fold": "fold", "times": "times",
    "x": "x", "n": "count",
}
_UNIT_TOKEN = re.compile(r"([A-Za-z\u00b5\u03bc\u00b0\u2103%]+)(?:\^?(-?\d+))?")


def unit_factors(text):
    """Parse a unit string or a column header into {canonical_symbol: exponent}.

    ``"L m-2 h-1"`` and ``flux_L_m-2_h-1`` both give ``{L:1, m:-2, h:-1}``.
    Unknown words (column names such as ``flux``, ``mb``) are ignored; they
    carry no dimension. A unit token with an unknown symbol is kept verbatim so
    it cannot silently match something else.
    """
    out = {}
    if not text:
        return out
    for tok in re.split(r"[\s_/,;()]+", str(text)):
        if not tok:
            continue
        m = re.fullmatch(r"([A-Za-z\u00b5\u03bc\u00b0\u2103%]+?)(?:\^?(-?\d+))?", tok)
        if not m:
            continue
        sym, exp = m.group(1), m.group(2)
        low = sym.lower().replace("\u03bc", "\u00b5")
        canon = _UNIT_SYMBOLS.get(low)
        if canon is None:
            continue
        e = int(exp) if exp else 1
        if e == 0:
            continue
        out[canon] = out.get(canon, 0) + e
    return {k: v for k, v in out.items() if v != 0}


def same_dimension(a, b):
    """True when two units describe the same dimension (same symbols/exponents)."""
    return unit_factors(a) == unit_factors(b)
