"""SVG reading, geometry extraction, axis calibration and structural editing.

The validator uses this module to read the produced file back. Nothing here
trusts the generator's mapping: geometry is taken from the path data and axis
scaling is recovered from the tick marks that are actually drawn.
"""
from __future__ import annotations

import math
import re
from xml.etree import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

GID_RE = re.compile(r"^p\d+-(bar|stack|line|scatter|err|heat|box|pie)")
NUM_TOKEN = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def q(tag):
    return "{%s}%s" % (SVG_NS, tag)


def parse(path):
    return ET.parse(path).getroot()


def parse_text(text):
    return ET.fromstring(text)


def save(root, path):
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def walk(root):
    for el in root.iter():
        yield el


def index_by_id(root):
    out = {}
    for el in walk(root):
        i = el.get("id")
        if i:
            out[i] = el
    return out


# ---------------------------------------------------------------- geometry

def path_subpaths(d):
    """Split a path into its subpaths (one per moveto)."""
    if not d:
        return []
    parts = re.split(r"(?=[Mm])", d)
    out = []
    for part in parts:
        if not part.strip():
            continue
        pts = path_vertices(part)
        if pts:
            out.append(pts)
    return out

def path_vertices(d):
    """Return the on-path vertices of an SVG path (control points excluded)."""
    if not d:
        return []
    tokens = NUM_TOKEN.findall(d)
    pts = []
    cur = (0.0, 0.0)
    i = 0
    cmd = None
    while i < len(tokens):
        t = tokens[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in ("z", "Z"):
                continue
            continue
        try:
            if cmd in ("M", "L", "T"):
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                cur = (x, y)
                pts.append(cur)
                if cmd == "M":
                    cmd = "L"
            elif cmd in ("m", "l", "t"):
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                cur = (cur[0] + x, cur[1] + y)
                pts.append(cur)
                if cmd == "m":
                    cmd = "l"
            elif cmd in ("C", "c"):
                vals = [float(v) for v in tokens[i:i + 6]]
                i += 6
                if cmd == "c":
                    cur = (cur[0] + vals[4], cur[1] + vals[5])
                else:
                    cur = (vals[4], vals[5])
                pts.append(cur)
            elif cmd in ("S", "s", "Q", "q"):
                vals = [float(v) for v in tokens[i:i + 4]]
                i += 4
                if cmd in ("s", "q"):
                    cur = (cur[0] + vals[2], cur[1] + vals[3])
                else:
                    cur = (vals[2], vals[3])
                pts.append(cur)
            elif cmd in ("A", "a"):
                vals = [float(v) for v in tokens[i:i + 7]]
                i += 7
                if cmd == "a":
                    cur = (cur[0] + vals[5], cur[1] + vals[6])
                else:
                    cur = (vals[5], vals[6])
                pts.append(cur)
            elif cmd in ("H", "h", "V", "v"):
                v = float(tokens[i])
                i += 1
                if cmd == "H":
                    cur = (v, cur[1])
                elif cmd == "h":
                    cur = (cur[0] + v, cur[1])
                elif cmd == "V":
                    cur = (cur[0], v)
                else:
                    cur = (cur[0], cur[1] + v)
                pts.append(cur)
            else:
                i += 1
        except (IndexError, ValueError):
            break
    return pts


def bbox(points):
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _style_prop(el, prop):
    style = el.get("style") or ""
    for part in style.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            if k.strip() == prop:
                return v.strip()
    return el.get(prop)


def geometry(el):
    """Geometry of a group produced by set_gid, in SVG user units."""
    out = {"kind": None, "bbox": None, "points": [], "use": None, "fills": [], "text": None}
    for child in el.iter():
        tag = child.tag.split("}")[-1]
        if tag == "use":
            x = float(child.get("x") or 0.0)
            y = float(child.get("y") or 0.0)
            out["use"] = (x, y)
            out["points"].append((x, y))
        elif tag == "circle":
            cx = float(child.get("cx") or 0.0)
            cy = float(child.get("cy") or 0.0)
            out["points"].append((cx, cy))
        elif tag == "rect":
            x = float(child.get("x") or 0.0)
            y = float(child.get("y") or 0.0)
            w = float(child.get("width") or 0.0)
            h = float(child.get("height") or 0.0)
            out["points"].extend([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
        elif tag == "text":
            out["text"] = "".join(t for t in child.itertext() if t)
            out["points"].append((float(child.get("x") or 0.0), float(child.get("y") or 0.0)))
    # direct path children (not <defs> templates)
    for child in el.findall(q("path")):
        pts = path_vertices(child.get("d"))
        if pts:
            out["points"].extend(pts)
        fill = _style_prop(child, "fill")
        if fill:
            out["fills"].append(fill)
    for child in el.findall(q("g")):
        for sub in child.findall(q("path")):
            pts = path_vertices(sub.get("d"))
            if pts:
                out["points"].extend(pts)
            fill = _style_prop(sub, "fill")
            if fill:
                out["fills"].append(fill)
    out["bbox"] = bbox(out["points"])
    return out


def gid_geometries(root):
    out = {}
    for el in walk(root):
        i = el.get("id") or ""
        if GID_RE.match(i):
            out[i] = geometry(el)
    return out


# ------------------------------------------------------------- calibration

def _text_of(el):
    return "".join(t for t in el.itertext() if t).strip()


def tick_pairs(root, axis):
    """[(position, label)] from matplotlib's xtick_N / ytick_N groups."""
    pairs = []
    for el in walk(root):
        i = el.get("id") or ""
        if not i.startswith(axis + "tick_"):
            continue
        pos = None
        for child in el.iter():
            if child.tag.split("}")[-1] == "use":
                pos = float(child.get("y") if axis == "y" else child.get("x"))
                break
        label = None
        for child in el.iter():
            if child.tag.split("}")[-1] == "text":
                label = _text_of(child)
                break
        if pos is not None and label:
            pairs.append((pos, label))
    pairs.sort(key=lambda p: p[0])
    return pairs


def _to_float(s):
    s = s.replace("\u2212", "-").replace("\u2013", "-").strip()
    s = s.replace(",", "") if re.match(r"^[-+]?[\d,]+(\.\d+)?$", s) else s
    try:
        return float(s)
    except ValueError:
        return None


def fit_linear(pos, val):
    n = len(pos)
    mp = sum(pos) / n
    mv = sum(val) / n
    den = sum((p - mp) ** 2 for p in pos)
    if den == 0:
        return None
    a = sum((p - mp) * (v - mv) for p, v in zip(pos, val)) / den
    b = mv - a * mp
    resid = max(abs(a * p + b - v) for p, v in zip(pos, val))
    return a, b, resid


class Axis:
    def __init__(self, kind, forward, inverse, pairs, residual, span):
        self.kind = kind            # "linear" | "log" | "categorical"
        self.forward = forward      # position -> data value
        self.inverse = inverse      # data value -> position
        self.pairs = pairs
        self.residual = residual
        self.span = span
        self.reliable = residual is not None and span and residual <= max(1e-6, 0.02 * span)

    def to_data(self, pos):
        if self.kind == "categorical":
            best = min(self.pairs, key=lambda p: abs(p[0] - pos))
            return best[1]
        return self.forward(pos)

    def info(self):
        return {"kind": self.kind, "n_ticks": len(self.pairs), "residual": self.residual,
                "span": self.span, "reliable": self.reliable,
                "pairs": [[p, l] for p, l in self.pairs]}


def build_axis(pairs, log):
    if not pairs:
        return None
    vals = [_to_float(l) for _, l in pairs]
    if any(v is None for v in vals):
        labels = [l for _, l in pairs]
        pos = [p for p, _ in pairs]
        span = max(vals_cat_span(pos)) if pos else None

        def fwd(p, pos=pos, labels=labels):
            idx = min(range(len(pos)), key=lambda k: abs(pos[k] - p))
            return labels[idx]

        def inv(v, pos=pos, labels=labels):
            idx = labels.index(v) if v in labels else 0
            return pos[idx]

        return Axis("categorical", fwd, inv, pairs, 0.0, span)
    if log:
        lv = []
        for v in vals:
            if v == 0:
                return None
            if v < 0:
                return None
            lv.append(math.log10(v))
        pos = [p for p, _ in pairs]
        fit = fit_linear(pos, lv)
        if fit is None:
            return None
        a, b, resid = fit
        span = max(lv) - min(lv)
        return Axis("log", lambda p: 10 ** (a * p + b), lambda v: (math.log10(v) - b) / a,
                    pairs, resid * 1.0, span)
    pos = [p for p, _ in pairs]
    fit = fit_linear(pos, vals)
    if fit is None:
        return None
    a, b, resid = fit
    span = max(vals) - min(vals)
    return Axis("linear", lambda p: a * p + b, lambda v: (v - b) / a, pairs, resid, span)


def vals_cat_span(pos):
    if len(pos) < 2:
        return [0.0]
    return [pos[-1] - pos[0]]


def calibration(root, log_x=False, log_y=False, scope=None):
    """Recover both axis mappings from drawn ticks.

    scope restricts the search to one axes subtree, which matters for
    multi-panel figures where every panel has its own ticks.
    """
    node = scope if scope is not None else root
    xp, yp = tick_pairs(node, "x"), tick_pairs(node, "y")
    if scope is not None and (len(xp) < 2 or len(yp) < 2):
        xp2, yp2 = tick_pairs(root, "x"), tick_pairs(root, "y")
        xp = xp if len(xp) >= 2 else xp2
        yp = yp if len(yp) >= 2 else yp2
    return build_axis(xp, log_x), build_axis(yp, log_y)


def axes_scope(root, panel_id):
    """The <g id="pN-axes"> subtree of one panel, or None."""
    for el in walk(root):
        if el.get("id") == "%s-axes" % panel_id:
            return el
    return None


# ------------------------------------------------------------------ editing

def set_style(el, prop, value):
    style = el.get("style") or ""
    parts = [p for p in style.split(";") if p.strip()]
    found = False
    new = []
    for p in parts:
        k = p.split(":", 1)[0].strip()
        if k == prop:
            new.append("%s: %s" % (prop, value))
            found = True
        else:
            new.append(p.strip())
    if not found:
        new.append("%s: %s" % (prop, value))
    el.set("style", "; ".join(new))


def set_text(el, text):
    """Replace the text of the first <text> descendant, keeping its attributes."""
    for child in el.iter():
        if child.tag.split("}")[-1] == "text":
            for sub in list(child):
                child.remove(sub)
            child.text = text
            return True
    return False


def find_text_element(root, content):
    for el in walk(root):
        if el.tag.split("}")[-1] == "text":
            if _text_of(el) == content:
                return el
    return None


def visible_texts(root):
    out = []
    for el in walk(root):
        if el.tag.split("}")[-1] == "text":
            t = _text_of(el)
            if t:
                out.append(t)
    return out
