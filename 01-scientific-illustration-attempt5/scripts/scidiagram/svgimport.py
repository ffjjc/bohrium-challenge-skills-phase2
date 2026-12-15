"""Minimal SVG importer: SVG -> scene, so edited files can be re-rendered without
a browser or cairosvg.

It covers the subset this Skill emits (rect / circle / ellipse / polygon /
polyline / path / text, flat groups, presentation attributes) plus the common
constructs found in hand-authored schematics (translate transforms, inline
``style``, ``tspan`` line breaks).  Unsupported constructs are reported, not
silently dropped.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from . import util

_CMD = re.compile(r"([MmZzLlHhVvCcSsQqTtAa])|(-?\d*\.?\d+(?:[eE][-+]?\d+)?)")


def _tokens(d):
    out = []
    for m in _CMD.finditer(d or ""):
        if m.group(1):
            out.append(m.group(1))
        else:
            out.append(float(m.group(2)))
    return out


def parse_path(d):
    """Return a list of scene path commands (M/L/C/Q/Z), abs coords."""
    tk = _tokens(d)
    cmds = []
    i = 0
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    last_ctrl = None
    last_q = None
    op = None
    while i < len(tk):
        if isinstance(tk[i], str):
            op = tk[i]
            i += 1
            if op in "Zz":
                cmds.append(("Z",))
                cur = start
                continue
        rel = op.islower()
        o = op.upper()
        try:
            if o == "M":
                x, y = tk[i], tk[i + 1]; i += 2
                if rel:
                    x += cur[0]; y += cur[1]
                cmds.append(("M", x, y)); cur = (x, y); start = cur; op = "l" if rel else "L"
            elif o == "L":
                x, y = tk[i], tk[i + 1]; i += 2
                if rel:
                    x += cur[0]; y += cur[1]
                cmds.append(("L", x, y)); cur = (x, y)
            elif o == "H":
                x = tk[i]; i += 1
                if rel:
                    x += cur[0]
                cmds.append(("L", x, cur[1])); cur = (x, cur[1])
            elif o == "V":
                y = tk[i]; i += 1
                if rel:
                    y += cur[1]
                cmds.append(("L", cur[0], y)); cur = (cur[0], y)
            elif o == "C":
                x1, y1, x2, y2, x, y = tk[i:i + 6]; i += 6
                if rel:
                    x1 += cur[0]; y1 += cur[1]; x2 += cur[0]; y2 += cur[1]; x += cur[0]; y += cur[1]
                cmds.append(("C", x1, y1, x2, y2, x, y)); cur = (x, y); last_ctrl = (x2, y2)
            elif o == "S":
                x2, y2, x, y = tk[i:i + 4]; i += 4
                if rel:
                    x2 += cur[0]; y2 += cur[1]; x += cur[0]; y += cur[1]
                x1, y1 = (2 * cur[0] - last_ctrl[0], 2 * cur[1] - last_ctrl[1]) if last_ctrl else cur
                cmds.append(("C", x1, y1, x2, y2, x, y)); cur = (x, y); last_ctrl = (x2, y2)
            elif o == "Q":
                x1, y1, x, y = tk[i:i + 4]; i += 4
                if rel:
                    x1 += cur[0]; y1 += cur[1]; x += cur[0]; y += cur[1]
                cmds.append(("Q", x1, y1, x, y)); cur = (x, y); last_q = (x1, y1)
            elif o == "T":
                x, y = tk[i:i + 2]; i += 2
                if rel:
                    x += cur[0]; y += cur[1]
                x1, y1 = (2 * cur[0] - last_q[0], 2 * cur[1] - last_q[1]) if last_q else cur
                cmds.append(("Q", x1, y1, x, y)); cur = (x, y); last_q = (x1, y1)
            else:
                i += 1
        except (IndexError, TypeError):
            break
    return cmds


def _num(v, default=0.0):
    if v is None:
        return default
    m = re.match(r"^\s*(-?[\d.]+)", str(v))
    return float(m.group(1)) if m else default


def _style(el):
    st = {}
    for k in ("fill", "stroke", "stroke-width", "stroke-dasharray", "opacity",
              "font-size", "font-weight", "font-style", "text-anchor", "stroke-linejoin",
              "stroke-linecap"):
        v = el.get(k)
        if v is not None:
            st[k] = v
    inline = el.get("style")
    if inline:
        for part in inline.split(";"):
            if ":" in part:
                k, v = part.split(":", 1)
                st[k.strip()] = v.strip()
    return st


def _transform(el):
    dx = dy = 0.0
    t = el.get("transform") or ""
    for m in re.finditer(r"translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)?\s*\)", t):
        dx += float(m.group(1))
        dy += float(m.group(2)) if m.group(2) else 0.0
    if "rotate(" in t or "scale(" in t or "matrix(" in t:
        return dx, dy, False
    return dx, dy, True


_UNITS = {"": 1.0, "px": 1.0, "px.": 1.0, "mm": 96.0 / 25.4, "cm": 96.0 / 2.54,
          "in": 96.0, "pt": 96.0 / 72.0, "pc": 16.0, "q": 96.0 / 101.6}
_DEFAULT_PX = {"width": 300.0, "height": 150.0}


def parse_length(value):
    """Parse an SVG length into CSS pixels.

    Returns (pixels, unit, ok).  Percentages and unknown units are reported as
    not resolved instead of being silently read as numbers.
    """
    if value is None:
        return None, "", False
    raw = str(value).strip()
    m = re.match(r"^([+-]?\d*\.?\d+(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)$", raw)
    if not m:
        return None, "", False
    number, unit = float(m.group(1)), m.group(2).lower()
    if unit == "%":
        return None, "%", False
    if unit not in _UNITS:
        return None, unit, False
    return number * _UNITS[unit], unit, True


def viewport(root):
    """Resolve the drawing geometry of an SVG root.

    Three things are kept apart on purpose: the *viewport* size in CSS pixels
    (what a renderer opens), the *viewBox* in user units (the coordinate system
    the elements are written in), and the transform between them.
    """
    info = {"width_px": None, "height_px": None, "viewBox": None, "scale_x": 1.0,
            "scale_y": 1.0, "origin": [0.0, 0.0], "issues": [], "units": {}}
    for attr in ("width", "height"):
        px, unit, ok = parse_length(root.get(attr))
        info["units"][attr] = {"raw": root.get(attr), "unit": unit, "px": px, "resolved": ok}
        if ok:
            info[attr + "_px"] = px
        elif root.get(attr) is not None:
            info["issues"].append("SVG %s='%s' cannot be resolved without a parent viewport; "
                                  "the viewBox is used instead." % (attr, root.get(attr)))
    vb = re.split(r"[,\s]+", (root.get("viewBox") or "").strip())
    if len(vb) == 4:
        try:
            info["viewBox"] = [float(v) for v in vb]
        except ValueError:
            info["issues"].append("SVG viewBox is not numeric; ignoring it.")
    if info["viewBox"]:
        minx, miny, vbw, vbh = info["viewBox"]
        info["origin"] = [minx, miny]
        base_w = info["width_px"] if info["width_px"] else vbw
        base_h = info["height_px"] if info["height_px"] else vbh
        info["width_px"] = base_w
        info["height_px"] = base_h
        info["scale_x"] = base_w / vbw if vbw else 1.0
        info["scale_y"] = base_h / vbh if vbh else 1.0
        if abs(info["scale_x"] - 1.0) > 1e-6 or abs(info["scale_y"] - 1.0) > 1e-6:
            info["issues"].append("user units are scaled by %.3f x %.3f to reach the viewport size"
                                  % (info["scale_x"], info["scale_y"]))
    else:
        for attr in ("width", "height"):
            if info[attr + "_px"] is None:
                info[attr + "_px"] = _DEFAULT_PX[attr]
                info["issues"].append("SVG has neither a usable %s nor a viewBox; %g px assumed."
                                      % (attr, _DEFAULT_PX[attr]))
    return info


def unsupported_features(svg_text):
    """Features the internal scene reader cannot reproduce faithfully.

    When any of these are present the edited SVG must be rasterised by a real
    SVG engine, not rebuilt from the parsed scene.
    """
    found = []
    checks = [
        ("marker", r"marker-(start|end|mid)"),
        ("transform-rotate", r"transform\s*=\s*\"[^\"]*rotate"),
        ("transform-scale", r"transform\s*=\s*\"[^\"]*scale"),
        ("transform-matrix", r"transform\s*=\s*\"[^\"]*matrix"),
        ("css-style-block", r"<style[\s>]"),
        ("class-selector", r"<[a-zA-Z]+\s[^>]*class\s*="),
        ("use-reference", r"<use[\s>]"),
        ("image-embed", r"<image[\s>]"),
        ("clip-or-mask", r"<(clipPath|mask)[\s>]"),
        ("gradient", r"<(linearGradient|radialGradient)[\s>]"),
        ("filter", r"<filter[\s>]"),
        ("textPath", r"<textPath[\s>]"),
        ("foreignObject", r"<foreignObject[\s>]"),
        ("arc-command", r"d\s*=\s*\"[^\"]*[Aa]\s*-?\d"),
    ]
    for name, pattern in checks:
        if re.search(pattern, svg_text):
            found.append(name)
    return found


def _scale_prim(prim, sx, sy, ox, oy):
    """Map one imported primitive from user units into viewport pixels."""
    if abs(sx - 1) < 1e-9 and abs(sy - 1) < 1e-9 and not any((ox, oy)):
        return prim
    p = dict(prim)

    def fx(v):
        return (v - ox) * sx if isinstance(v, (int, float)) else v

    def fy(v):
        return (v - oy) * sy if isinstance(v, (int, float)) else v

    for k in ("x", "x1", "x2", "cx"):
        if k in p:
            p[k] = fx(p[k])
    for k in ("y", "y1", "y2", "cy"):
        if k in p:
            p[k] = fy(p[k])
    for k in ("w", "rx"):
        if k in p:
            p[k] = p[k] * sx if isinstance(p[k], (int, float)) else p[k]
    for k in ("h", "ry"):
        if k in p:
            p[k] = p[k] * sy if isinstance(p[k], (int, float)) else p[k]
    if p.get("points"):
        p["points"] = [(fx(x), fy(y)) for x, y in p["points"]]
    if p.get("d"):
        cmds = []
        for cmd in p["d"]:
            op = cmd[0]
            vals = list(cmd[1:])
            out = []
            for i, v in enumerate(vals):
                if not isinstance(v, (int, float)):
                    out.append(v)
                elif op in ("H",):
                    out.append(fx(v))
                elif op in ("V",):
                    out.append(fy(v))
                else:
                    out.append(fx(v) if i % 2 == 0 else fy(v))
            cmds.append(tuple([op] + out))
        p["d"] = cmds
    for k in ("size", "width", "height"):
        if k == "size" and isinstance(p.get(k), (int, float)):
            p[k] = p[k] * (sx + sy) / 2.0
    return p


def scene_from_svg(svg_path, max_text=2000):
    from lxml import etree

    text = Path(svg_path).read_text(encoding="utf-8", errors="replace")
    from . import safety
    root = safety.etree_parse(text)
    tag = lambda e: e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
    vp = viewport(root)
    width, height = vp["width_px"], vp["height_px"]
    prims = []
    warnings = []
    scene_origin = list(vp["origin"])
    scene_scale = [vp["scale_x"], vp["scale_y"]]
    for issue in vp["issues"]:
        warnings.append(issue)
    def role_of(el):
        node = el
        while node is not None:
            if isinstance(node.tag, str):
                eid = node.get("id") or ""
                if eid.startswith("layer-"):
                    return eid[len("layer-"):].replace("_", "-")
                cls = node.get("class") or ""
                if "entity" in cls:
                    return "entity"
                if "relation" in cls:
                    return "relation"
            node = node.getparent()
        return "imported"

    def walk(el, dx, dy):
        for child in el:
            if not isinstance(child.tag, str):
                continue
            t = tag(child)
            ox, oy, simple = _transform(child)
            if not simple:
                warnings.append("transform on <%s> ignored (rotate/scale/matrix)" % t)
            x, y = dx + ox, dy + oy
            st = _style(child)
            if t == "defs" or t in ("metadata", "title", "desc", "style"):
                continue
            if t in ("g", "svg", "a", "switch"):
                walk(child, x, y)
                continue
            fill = st.get("fill", "none")
            stroke = st.get("stroke", "none")
            dash = st.get("stroke-dasharray")
            sw = _num(st.get("stroke-width"), 1.0)
            op = _num(st.get("opacity"), 1.0)
            if t == "rect":
                prims.append({"kind": "rect", "role": role_of(child),
                              "x": _num(child.get("x")) + x, "y": _num(child.get("y")) + y,
                              "w": _num(child.get("width")), "h": _num(child.get("height")),
                              "rx": _num(child.get("rx")), "fill": fill, "stroke": stroke,
                              "sw": sw, "dash": dash, "opacity": None if op >= 1 else op,
                              "id": child.get("id")})
            elif t in ("circle", "ellipse"):
                cx = _num(child.get("cx")) + x
                cy = _num(child.get("cy")) + y
                rx = _num(child.get("r")) if t == "circle" else _num(child.get("rx"))
                ry = _num(child.get("r")) if t == "circle" else _num(child.get("ry"))
                prims.append({"kind": "ellipse", "role": role_of(child), "cx": cx, "cy": cy,
                              "rx": rx, "ry": ry, "fill": fill, "stroke": stroke, "sw": sw,
                              "dash": dash, "opacity": None if op >= 1 else op, "id": child.get("id")})
            elif t in ("polygon", "polyline"):
                vals = [float(v) for v in re.findall(r"-?\d*\.?\d+", child.get("points") or "")]
                pts = [(vals[i] + x, vals[i + 1] + y) for i in range(0, len(vals) - 1, 2)]
                if t == "polygon" and pts:
                    prims.append({"kind": "polygon", "role": role_of(child), "points": pts,
                                  "fill": fill, "stroke": stroke, "sw": sw, "dash": dash,
                                  "opacity": None if op >= 1 else op, "id": child.get("id")})
                else:
                    prims.append({"kind": "path", "role": role_of(child),
                                  "d": [("M", pts[0][0], pts[0][1])] + [("L", p[0], p[1]) for p in pts[1:]] if pts else [],
                                  "fill": "none", "stroke": stroke, "sw": sw, "dash": dash,
                                  "linecap": "round", "linejoin": "round",
                                  "opacity": None if op >= 1 else op, "id": child.get("id")})
            elif t == "path":
                cmds = parse_path(child.get("d"))
                cmds = [(c[0],) + tuple(v + (x if i % 2 == 0 else y) for i, v in enumerate(c[1:])) for c in cmds]
                prims.append({"kind": "path", "role": role_of(child), "d": cmds,
                              "fill": fill, "stroke": stroke, "sw": sw, "dash": dash,
                              "linecap": st.get("stroke-linecap", "butt"),
                              "linejoin": st.get("stroke-linejoin", "miter"),
                              "opacity": None if op >= 1 else op, "id": child.get("id")})
            elif t == "text":
                if len(prims) > max_text:
                    continue
                size = _num(st.get("font-size"), 10.0)
                weight = "bold" if str(st.get("font-weight", "")).lower() in ("bold", "700") else "normal"
                anchor = st.get("text-anchor", "start")
                base_x = _num(child.get("x")) + x
                base_y = _num(child.get("y")) + y
                tspans = [c for c in child if isinstance(c.tag, str) and tag(c) == "tspan"]
                if tspans:
                    lines = ["".join(sp.itertext()).strip() for sp in tspans]
                    for sp in tspans:
                        if sp.get("x") is not None:
                            base_x = _num(sp.get("x")) + x
                    tp = next((sp for sp in tspans if sp.get("y") is not None), None)
                    if tp is not None:
                        base_y = _num(tp.get("y")) + y
                else:
                    lines = ["".join(child.itertext()).strip()]
                lines = [l for l in lines if l]
                if lines:
                    prims.append({"kind": "text", "role": role_of(child), "x": base_x, "y": base_y,
                                  "lines": lines, "size": size, "weight": weight, "anchor": anchor,
                                  "fill": fill if fill != "none" else "#1A1A1A",
                                  "family": "sans", "italic": False,
                                  "opacity": None if op >= 1 else op, "id": child.get("id")})

    walk(root, 0, 0)
    sx, sy, ox, oy = scene_scale[0], scene_scale[1], scene_origin[0], scene_origin[1]
    if abs(sx - 1) > 1e-9 or abs(sy - 1) > 1e-9 or ox or oy:
        prims = [_scale_prim(p, sx, sy, ox, oy) for p in prims]
    return {"width": width or 800, "height": height or 600, "background": "#FFFFFF",
            "primitives": prims, "nodes": {}, "edges": {}, "groups": {}, "warnings": warnings,
            "origin": scene_origin, "scale": scene_scale[0], "viewport": vp,
            "mode": "imported"}
