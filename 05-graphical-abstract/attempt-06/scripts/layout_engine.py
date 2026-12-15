#!/usr/bin/env python3
"""M5 - adaptive visual narrative layout.

Chooses one of four layout profiles from the content itself, then places
panels, entity nodes, relations, text and charts on the canvas. All geometry is
deterministic: the same graph always produces the same coordinates and ids.

Profiles
  linear-flow        question -> method -> result, read left to right
  comparison         two conditions side by side over a shared chart
  central-mechanism  one mechanism hub with flanking context panels
  mechanism-chart    mechanism on top, quantitative result below

Entities are drawn as nodes that carry their own icon and label. That keeps
arrows and relation labels in the gaps between nodes instead of on top of the
glyphs, which is what made an earlier version unreadable at small panel widths.

Nothing here invents scientific content: node icons come from the entity
``category`` the Agent read out of the material, and charts are drawn only from
measurements that ECC marked as plottable and NEG verified against the source.
"""

from __future__ import annotations

import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

PALETTE = {
    "ink": "#0F172A", "ink2": "#334155", "muted": "#64748B", "line": "#CBD5E1",
    "bg": "#FFFFFF", "panel": "#FFFFFF", "panel_line": "#E2E8F0",
    "accent": "#1D4ED8", "accent2": "#B91C1C", "accent3": "#047857",
    "node": "#FFFFFF", "node_line": "#CBD5E1", "node_fill_soft": "#F8FAFC",
    "panel_soft": "#FCFDFF",
    "membrane": "#DBEAFE", "membrane_line": "#2563EB", "nucleus": "#93C5FD",
    "molecule": "#FDE68A", "molecule_line": "#B45309", "particle": "#E5E7EB",
    "device": "#E0E7FF", "device_line": "#4338CA",
    "chart1": "#1D4ED8", "chart2": "#B91C1C", "chart3": "#047857", "grid": "#EEF2F7",
}

REL_COLORS = {"inhibition": "accent2", "activation": "accent3", "transport": "accent",
              "causal": "accent", "association": "muted", "sequence": "ink2",
              "hypothesis": "muted", "containment": "ink2", "comparison": "ink2",
              "adjacency": "muted"}
REL_MARKERS = {"inhibition": "bar", "association": "dot", "hypothesis": "dot",
               "adjacency": "dot"}
REL_LEGEND_ORDER = ["arrow-solid", "bar-solid", "dot-dashed", "dot-solid"]
REL_LEGEND_LABELS = {"arrow-solid": "Causal / directional", "bar-solid": "Inhibition",
                     "dot-dashed": "Association / hypothesis", "dot-solid": "Adjacency"}


def relation_legend_style(rtype):
    """Style key for a relation type; matches draw_relation's marker and dash."""
    marker = REL_MARKERS.get(rtype, "arrow")
    dash = rtype in ("hypothesis", "association")
    return "%s-%s" % (marker, "dashed" if dash else "solid")

_RES = None


def resources():
    """Style and layout configuration from resources/ (in-code values are the fallback)."""
    global _RES
    if _RES is None:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources")
        style = core.load_json(os.path.join(base, "style_profiles.json")) or {}
        active = style.get("active") or "journal_light"
        prof = ((style.get("profiles") or {}).get(active) or {})
        _RES = {"style_name": active, "style": prof,
                "layout": core.load_json(os.path.join(base, "layout_profiles.json")) or {}}
        PALETTE.update({k: v for k, v in (prof.get("palette") or {}).items() if k in PALETTE})
    return _RES


TYPE = {"title": 20.0, "takeaway": 11.2, "panel_title": 11.6, "node_label": 9.0,
        "note": 10.2, "note_min": 8.4, "relation_label": 8.2, "tick": 8.2, "footer": 8.8}


# ------------------------------------------------------------------ geometry


def _allocate_widths(total, weights, min_share=0.72):
    """Allocate a row of panel widths by content weight with a legibility floor."""
    n = max(1, len(weights))
    if n == 1:
        return [total]
    ws = [max(0.1, float(w)) for w in weights]
    floor = total * min_share / n
    widths = [max(floor, total * w / sum(ws)) for w in ws]
    # redistribute overshoot proportionally among panels still above the floor
    for _ in range(4):
        excess = sum(widths) - total
        if abs(excess) < 1e-6:
            break
        if excess > 0:
            free = [i for i, w in enumerate(widths) if w > floor + 1e-6]
            if not free:
                widths = [total / n] * n
                break
            pool = sum(widths[i] - floor for i in free)
            for i in free:
                widths[i] -= excess * (widths[i] - floor) / pool
        else:
            pool = sum(ws)
            for i, w in enumerate(ws):
                widths[i] += (-excess) * w / pool
    return widths


def _panel_weight(panel):
    """Content-aware width weight: charts and multi-entity mechanism panels
    need more horizontal space than a short question panel."""
    w = 1.0
    if panel.get("measurements"):
        w += 0.55
    ents = len(panel.get("entities") or [])
    if ents:
        w += min(0.40, 0.11 * ents)
    role = panel.get("role") or ""
    if role in ("question",):
        w = max(0.72, w - 0.18)
    elif role in ("mechanism", "pathway", "interaction"):
        w += 0.22
    return w


def _panel_boxes(canvas, header_h, footer_h, n, profile, weights=None):
    W, H = canvas["width"], canvas["height"]
    frame = (resources()["layout"].get("frame") or {})
    m, gut = float(frame.get("margin", 26.0)), float(frame.get("gutter", 16.0))
    x0, y0 = m, m + header_h
    cw = W - 2 * m
    ch = H - 2 * m - header_h - footer_h
    boxes = []
    if profile == "mechanism-chart" and n >= 2:
        top_h = ch * float(((resources()["layout"].get("profiles") or {}).get("mechanism-chart") or {}).get("top_ratio", 0.50))
        bottom_h = ch - top_h - gut
        top_n = n - 1
        avail = cw - gut * (top_n - 1)
        top_weights = (weights or [1.0] * n)[:top_n]
        widths = _allocate_widths(avail, top_weights)
        xcur = x0
        for i in range(top_n):
            boxes.append(core.rect(xcur, y0, widths[i], top_h))
            xcur += widths[i] + gut
        boxes.append(core.rect(x0, y0 + top_h + gut, cw, bottom_h))
        return boxes
    if profile == "central-mechanism" and n >= 3:
        side = cw * 0.24
        mid = cw - 2 * side - 2 * gut
        ch2 = ch * 0.82          # a diagram without a chart keeps a tighter band
        y1 = y0 + (ch - ch2) * 0.5
        boxes.append(core.rect(x0, y1, side, ch2))
        boxes.append(core.rect(x0 + side + gut, y1, mid, ch2))
        boxes.append(core.rect(x0 + side + gut + mid + gut, y1, side, ch2))
        return boxes[:3]
    if profile == "comparison" and n >= 3:
        top_h = ch * 0.34
        half = (cw - gut) / 2.0
        boxes.append(core.rect(x0, y0, half, top_h))
        boxes.append(core.rect(x0 + half + gut, y0, half, top_h))
        boxes.append(core.rect(x0, y0 + top_h + gut, cw, ch - top_h - gut))
        return boxes
    avail = cw - gut * (n - 1)
    widths = _allocate_widths(avail, weights or [1.0] * n)
    xcur = x0
    for i in range(n):
        boxes.append(core.rect(xcur, y0, widths[i], ch))
        xcur += widths[i] + gut
    return boxes


def pick_profile(graph, ecc):
    roles = [p.get("role", "") for p in graph.get("panels", [])]
    n = len(roles)
    has_chart = bool(ecc.get("plot_measurements"))
    mech = any(r in ("mechanism", "pathway", "interaction") for r in roles)
    comp = sum(1 for r in roles if r in ("condition_a", "condition_b", "comparison")) >= 2
    if comp and has_chart:
        return "comparison"
    if mech and has_chart and n >= 3:
        return "mechanism-chart"
    if mech and n >= 3:
        return "central-mechanism"
    return "linear-flow"


# --------------------------------------------------------------------- icons


def draw_icon(scene, category, cx, cy, panel_id, size, z=19):
    """Small pictogram for an entity node. Abstract by design: no chemical
    structure is implied unless the material supplies one."""
    s = size
    sem = {"kind": "decorative", "parent_kind": "entity_icon"}
    cat = (category or "entity").lower()
    if cat in ("device", "chip", "electrode"):
        scene.add("rect", core.rect(cx - s * 0.62, cy - s * 0.36, s * 1.24, s * 0.72),
                  sid="ic-body", z=z, panel=panel_id, rx=3, fill=PALETTE["device"],
                  stroke=PALETTE["device_line"], stroke_width=1.0, sem=sem)
        for i in range(2):
            scene.add("line", core.rect(0, 0, 0, 0), sid="ic-layer", z=z, panel=panel_id,
                      x1=cx - s * 0.62, y1=cy - s * 0.12 + i * s * 0.24,
                      x2=cx + s * 0.62, y2=cy - s * 0.12 + i * s * 0.24,
                      stroke=PALETTE["device_line"], stroke_width=0.7, sem=sem)
    elif cat in ("material", "powder", "sample"):
        # layered grains / platelets: a material surface, not a biological vesicle
        for i, (dx, dy) in enumerate(((-0.30, -0.16), (0.02, -0.23), (0.32, -0.12),
                                      (-0.18, 0.18), (0.18, 0.22))):
            scene.add("ellipse", core.rect(cx + dx * s, cy + dy * s, s * 0.34, s * 0.20),
                      sid="ic-grain-%d" % i, z=z, panel=panel_id, fill=PALETTE["particle"],
                      stroke=PALETTE["muted"], stroke_width=0.7, sem=sem)
    elif cat in ("particle", "vesicle", "exosome", "liposome"):
        # membrane-bounded vesicle with visible luminal cargo dots
        scene.add("circle", core.rect(cx, cy, 0, 0), sid="ic-vesicle", z=z, panel=panel_id,
                  r=s * 0.44, fill=PALETTE["particle"], stroke=PALETTE["muted"],
                  stroke_width=1.0, sem=sem)
        scene.add("circle", core.rect(cx, cy, 0, 0), sid="ic-lumen", z=z, panel=panel_id,
                  r=s * 0.30, fill="#FFFFFF", stroke=PALETTE["muted"], stroke_width=0.5, sem=sem)
        for i, (dx, dy) in enumerate(((-0.11, -0.08), (0.10, -0.03), (0.00, 0.11))):
            scene.add("circle", core.rect(cx + dx * s, cy + dy * s, 0, 0),
                      sid="ic-cargo-%d" % i, z=z, panel=panel_id, r=s * 0.055,
                      fill=PALETTE["molecule_line"], stroke="none", stroke_width=0, sem=sem)
    elif cat in ("molecule", "protein", "radical", "ion"):
        pts = [(-0.34, 0.10), (0.0, -0.22), (0.34, 0.12)]
        for i in range(len(pts) - 1):
            scene.add("line", core.rect(0, 0, 0, 0), sid="ic-bond-%d" % i, z=z, panel=panel_id,
                      x1=cx + pts[i][0] * s, y1=cy + pts[i][1] * s,
                      x2=cx + pts[i + 1][0] * s, y2=cy + pts[i + 1][1] * s,
                      stroke=PALETTE["molecule_line"], stroke_width=1.4, sem=sem)
        for i, (dx, dy) in enumerate(pts):
            scene.add("circle", core.rect(cx + dx * s, cy + dy * s, 0, 0), sid="ic-atom-%d" % i,
                      z=z, panel=panel_id, r=s * 0.16, fill=PALETTE["molecule"],
                      stroke=PALETTE["molecule_line"], stroke_width=0.9, sem=sem)
    elif cat in ("cell", "tissue", "organism"):
        # oval cell boundary, offset nucleus and two cytoplasmic organelles
        scene.add("ellipse", core.rect(cx - s * 0.58, cy - s * 0.42, s * 1.16, s * 0.84),
                  sid="ic-cell", z=z, panel=panel_id, fill=PALETTE["membrane"],
                  stroke=PALETTE["membrane_line"], stroke_width=1.1, sem=sem)
        scene.add("ellipse", core.rect(cx - s * 0.23, cy - s * 0.14, s * 0.36, s * 0.30),
                  sid="ic-nucleus", z=z, panel=panel_id, fill=PALETTE["nucleus"],
                  stroke=PALETTE["membrane_line"], stroke_width=0.7, sem=sem)
        for i, (dx, dy) in enumerate(((0.22, 0.16), (0.05, -0.24))):
            scene.add("circle", core.rect(cx + dx * s, cy + dy * s, 0, 0), sid="ic-organelle-%d" % i,
                      z=z, panel=panel_id, r=s * 0.055, fill="#FFFFFF",
                      stroke=PALETTE["membrane_line"], stroke_width=0.6, sem=sem)
    elif cat in ("step", "process", "protocol"):
        scene.add("circle", core.rect(cx, cy, 0, 0), sid="ic-step", z=z, panel=panel_id,
                  r=s * 0.34, fill="#EFF6FF", stroke=PALETTE["accent"], stroke_width=1.2, sem=sem)
        scene.add("line", core.rect(0, 0, 0, 0), sid="ic-head-a", z=z, panel=panel_id,
                  x1=cx - s * 0.16, y1=cy - s * 0.14, x2=cx + s * 0.12, y2=cy,
                  stroke=PALETTE["accent"], stroke_width=1.2, sem=sem)
        scene.add("line", core.rect(0, 0, 0, 0), sid="ic-head-b", z=z, panel=panel_id,
                  x1=cx + s * 0.12, y1=cy, x2=cx - s * 0.16, y2=cy + s * 0.14,
                  stroke=PALETTE["accent"], stroke_width=1.2, sem=sem)
        scene.add("line", core.rect(0, 0, 0, 0), sid="ic-shaft", z=z, panel=panel_id,
                  x1=cx - s * 0.14, y1=cy, x2=cx + s * 0.12, y2=cy,
                  stroke=PALETTE["accent"], stroke_width=1.2, sem=sem)
    else:
        scene.add("circle", core.rect(cx, cy, 0, 0), sid="ic-dot", z=z, panel=panel_id,
                  r=s * 0.30, fill="#F1F5F9", stroke=PALETTE["ink2"], stroke_width=1.0, sem=sem)


def draw_entity_node(scene, box, ent, panel_id, sem, font):
    scene.add("rect", box, sid="node-" + ent["id"], z=sem.get("z", 20), panel=panel_id,
              rx=6, fill=PALETTE["node"], stroke=PALETTE["node_line"], stroke_width=1.1, sem=sem)
    icx = box["x"] + box["w"] / 2
    icy = box["y"] + min(24.0, box["h"] * 0.32)
    draw_icon(scene, ent.get("category"), icx, icy, panel_id, min(26.0, box["w"] * 0.30),
              z=sem.get("z", 20) + 1)
    label = ent.get("name", ent["id"])
    size = TYPE["node_label"]
    lines = core.wrap_text(label, font, size, box["w"] - 8, max_lines=2)
    lh = size * 1.28
    ty = box["y"] + box["h"] - 7 - (len(lines) - 1) * lh
    scene.add("text", core.rect(icx, ty, 0, 0), sid="elab-" + ent["id"], z=41, panel=panel_id,
              text=label, size=size, fill=PALETTE["ink"], anchor="middle", lines=lines, sem=sem)
    return {"cx": icx, "cy": box["y"] + box["h"] / 2, "box": box}


# ------------------------------------------------------------------- charts


def _fmt(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.2f" % v).rstrip("0").rstrip(".")


def bar_axis(values):
    """Shared data range for bar charts: always includes the zero baseline."""
    vals = list(values)
    vmax = max([0.0] + vals)
    vmin = min([0.0] + vals)
    return vmin, vmax


def bar_geometry(value, vmin, vmax, py, ph):
    """One data-coordinate transform used for drawing, checking and editing.

    Returns ``(y_top, y_bottom, px_per_unit, y_zero)``. Positive bars grow up
    from the zero baseline, negative bars grow down; all-zero data gives
    zero-height bars at the baseline (y_top == y_bottom), not a full-height bar.
    """
    span = vmax - vmin
    y_zero = py + ph - ph * ((0.0 - vmin) / span) if span > 1e-12 else py + ph
    if span <= 1e-12:
        return y_zero, y_zero, 0.0, y_zero
    px_per_unit = ph / span
    yv = py + ph - ph * ((value - vmin) / span)
    return min(yv, y_zero), max(yv, y_zero), px_per_unit, y_zero


def _bar_value(v):
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def draw_bar_chart(scene, box, measurements, panel_id, sem):
    vals = []
    for m in measurements:
        v = _bar_value(m.get("value"))
        if v is None:
            continue          # missing / non-numeric / NaN / Inf: not a zero
        vals.append((m.get("label") or m["id"], v, m.get("unit") or "", m.get("group") or "", m["id"]))
    if not vals:
        return None
    dims = {}
    for _, _, u, _, _ in vals:
        if u:
            dims.setdefault(tuple(sorted(core.unit_factors(u).items())), []).append(u)
    if len(dims) > 1:
        # different dimensions cannot share one axis; the caller reports it
        raise ValueError("mixed dimensions on one axis: %s"
                         % ", ".join(sorted({u for _, _, u, _, _ in vals})))
    pad_l, pad_r, pad_t, pad_b = 54, 16, 24, 34
    px, py = box["x"] + pad_l, box["y"] + pad_t
    pw = max(10, box["w"] - pad_l - pad_r)
    ph = max(10, box["h"] - pad_t - pad_b)
    vmin, vmax = bar_axis([v for _, v, _, _, _ in vals])
    span = vmax - vmin
    zero_span = span <= 1e-12
    display_span = span if not zero_span else 1.0
    _t, _b, _s, y0 = bar_geometry(0.0, vmin, vmax, py, ph)

    scene.add("line", core.rect(0, 0, 0, 0), sid="axis-y", z=sem.get("z", 20), panel=panel_id,
              x1=px, y1=py, x2=px, y2=py + ph, stroke=PALETTE["ink2"], stroke_width=1.0,
              sem={"kind": "decorative"})
    scene.add("line", core.rect(0, 0, 0, 0), sid="axis-x", z=sem.get("z", 20), panel=panel_id,
              x1=px, y1=y0, x2=px + pw, y2=y0, stroke=PALETTE["ink2"], stroke_width=1.0,
              sem={"kind": "decorative"})
    ticks = 4
    for i in range(ticks + 1):
        if zero_span:
            tv, ty = 0.0, y0
        else:
            tv = vmin + display_span * i / ticks
            ty = py + ph - ph * ((tv - vmin) / display_span)
        scene.add("line", core.rect(0, 0, 0, 0), sid="grid", z=sem.get("z", 18), panel=panel_id,
                  x1=px, y1=ty, x2=px + pw, y2=ty, stroke=PALETTE["grid"], stroke_width=1.0,
                  sem={"kind": "decorative"})
        scene.add("text", core.rect(px - 6, ty + 3.2, 0, 0), sid="tick", z=sem.get("z", 21),
                  panel=panel_id, text=_fmt(tv), size=8.2, fill=PALETTE["muted"], anchor="end",
                  lines=[_fmt(tv)], sem={"kind": "decorative"})

    bw = pw / (len(vals) * 1.6)
    px_per_unit = (ph / span) if span > 1e-12 else 0.0
    max_neg = min([0.0] + [v for _, v, _, _, _ in vals]) < -1e-12
    for i, (label, v, unit, grp, mid) in enumerate(vals):
        cx = px + pw * (i + 0.5) / len(vals)
        y_top, y_bot, _ppu, _yz = bar_geometry(v, vmin, vmax, py, ph)
        h = abs(y_bot - y_top)
        color = PALETTE["chart2"] if grp in ("bare", "b", "condition_b") else PALETTE["chart1"]
        scene.add("rect", core.rect(cx - bw / 2, y_top, bw, h),
                  sid="bar-" + str(i), z=sem.get("z", 22), panel=panel_id, rx=1.5,
                  fill=color, stroke="none", stroke_width=0,
                  sem=dict(sem, measurement_id=mid), bar_value=v,
                  data={"bar_value": _fmt(v), "measurement_id": mid, "baseline": "%.2f" % y0,
                        "px_per_unit": "%.6f" % px_per_unit, "bar_index": i,
                        "value_zero": "%.2f" % _yz})
        label_y = (y_top - 5) if v >= 0 else (y_bot + 9)
        scene.add("text", core.rect(cx, label_y, 0, 0), sid="barval-" + str(i),
                  z=sem.get("z", 23), panel=panel_id, text=_fmt(v), size=8.4, fill=PALETTE["ink"],
                  anchor="middle", bold=True, lines=[_fmt(v)],
                  data={"role": "bar_value_label", "bar_id": "rect-bar-%d" % i,
                        "measurement_id": mid, "value": _fmt(v)},
                  sem={"kind": "decorative", "measurement_id": mid,
                       "bar_id": "rect-bar-%d" % i})
        lab = label if len(str(label)) <= 13 else str(label)[:12] + "\u2026"
        scene.add("text", core.rect(cx, (py + ph + 13) if not max_neg else (py + ph + 13), 0, 0),
                  sid="barlab-" + str(i), z=sem.get("z", 23),
                  panel=panel_id, text=lab, size=8.2, fill=PALETTE["ink2"], anchor="middle",
                  lines=[lab], sem={"kind": "decorative"})
    unit = next((u for _, _, u, _, _ in vals if u), "")
    if unit:
        scene.add("text", core.rect(px - 48, py - 7, 0, 0), sid="unit", z=sem.get("z", 22),
                  panel=panel_id, text=unit, size=8.0, fill=PALETTE["muted"], anchor="start",
                  lines=[unit], sem={"kind": "decorative"})
    return {"n": len(vals), "vmax": vmax, "vmin": vmin, "span": span,
            "plot_box": core.rect(px, py, pw, ph), "baseline_y": y0,
            "px_per_unit": px_per_unit}


def draw_line_chart(scene, box, measurements, panel_id, sem):
    """Continuous trend chart: x from the measurement order (or numeric x),
    y from the measurement value. Points of different groups are never joined
    into one curve, and no interpolation or regression is added."""
    pts = []
    for i, m in enumerate(measurements):
        v = _bar_value(m.get("value"))
        if v is None:
            continue
        xv = _bar_value(m.get("x")) if m.get("x") is not None else float(i)
        if xv is None:
            xv = float(i)
        pts.append({"x": xv, "y": v, "label": m.get("label") or m["id"],
                    "group": m.get("group") or "", "id": m["id"],
                    "unit": m.get("unit") or ""})
    if len(pts) < 2:
        return None
    dims = {}
    for q in pts:
        if q["unit"]:
            dims.setdefault(tuple(sorted(core.unit_factors(q["unit"]).items())), []).append(q["unit"])
    if len(dims) > 1:
        raise ValueError("mixed dimensions on one axis: %s"
                         % ", ".join(sorted({q["unit"] for q in pts})))
    pad_l, pad_r, pad_t, pad_b = 54, 16, 24, 34
    px, py = box["x"] + pad_l, box["y"] + pad_t
    pw = max(10, box["w"] - pad_l - pad_r)
    ph = max(10, box["h"] - pad_t - pad_b)
    xs = [q["x"] for q in pts]
    ys = [q["y"] for q in pts]
    xmin, xmax = min(xs), max(xs)
    if xmax - xmin <= 1e-12:
        xmax = xmin + 1.0
    ymin, ymax = min(ys), max(ys)
    if ymax - ymin <= 1e-12:
        pad = abs(ymax) * 0.1 if ymax else 1.0
        ymin, ymax = ymin - pad, ymax + pad
    else:
        pad = (ymax - ymin) * 0.12
        ymin, ymax = ymin - pad, ymax + pad

    def sx(xv):
        return px + pw * (xv - xmin) / (xmax - xmin)

    def sy(yv):
        return py + ph - ph * (yv - ymin) / (ymax - ymin)

    scene.add("line", core.rect(0, 0, 0, 0), sid="axis-y", z=sem.get("z", 20), panel=panel_id,
              x1=px, y1=py, x2=px, y2=py + ph, stroke=PALETTE["ink2"], stroke_width=1.0,
              sem={"kind": "decorative"})
    scene.add("line", core.rect(0, 0, 0, 0), sid="axis-x", z=sem.get("z", 20), panel=panel_id,
              x1=px, y1=py + ph, x2=px + pw, y2=py + ph, stroke=PALETTE["ink2"], stroke_width=1.0,
              sem={"kind": "decorative"})
    for i in range(5):
        tv = ymin + (ymax - ymin) * i / 4
        ty = sy(tv)
        scene.add("line", core.rect(0, 0, 0, 0), sid="grid", z=sem.get("z", 18), panel=panel_id,
                  x1=px, y1=ty, x2=px + pw, y2=ty, stroke=PALETTE["grid"], stroke_width=1.0,
                  sem={"kind": "decorative"})
        scene.add("text", core.rect(px - 6, ty + 3.2, 0, 0), sid="tick", z=sem.get("z", 21),
                  panel=panel_id, text=_fmt(tv), size=8.2, fill=PALETTE["muted"], anchor="end",
                  lines=[_fmt(tv)], sem={"kind": "decorative"})
    # connect points only within one group, in x order
    order = sorted(range(len(pts)), key=lambda i: (pts[i]["group"], pts[i]["x"], i))
    prev = None
    segs = 0
    for idx in order:
        q = pts[idx]
        if prev is not None and prev["group"] == q["group"] and q["x"] >= prev["x"]:
            scene.add("line", core.rect(0, 0, 0, 0), sid="trend-" + str(segs), z=sem.get("z", 21),
                      panel=panel_id, x1=sx(prev["x"]), y1=sy(prev["y"]),
                      x2=sx(q["x"]), y2=sy(q["y"]), stroke=PALETTE["chart1"], stroke_width=2.0,
                      sem={"kind": "decorative"}, data={"group": q["group"], "segment": segs})
            segs += 1
        prev = q
    for idx, q in enumerate(pts):
        cx, cy = sx(q["x"]), sy(q["y"])
        color = PALETTE["chart2"] if q["group"] in ("bare", "b", "condition_b") else PALETTE["chart1"]
        scene.add("circle", core.rect(cx - 3.2, cy - 3.2, 6.4, 6.4), sid="point-" + str(idx),
                  z=sem.get("z", 23), panel=panel_id, r=3.2, fill=color, stroke="white",
                  stroke_width=1.0, sem=dict(sem, measurement_id=q["id"]),
                  data={"x": "%.4f" % q["x"], "y": "%.4f" % q["y"], "measurement_id": q["id"],
                        "group": q["group"], "px_per_x": "%.4f" % (pw / (xmax - xmin)),
                        "px_per_y": "%.4f" % (ph / (ymax - ymin)), "x0": "%.2f" % px,
                        "y0": "%.2f" % (py + ph)})
        scene.add("text", core.rect(cx, cy - 8, 0, 0), sid="pointval-" + str(idx),
                  z=sem.get("z", 24), panel=panel_id, text=_fmt(q["y"]), size=8.0,
                  fill=PALETTE["ink"], anchor="middle", lines=[_fmt(q["y"])],
                  data={"role": "point_value_label", "point_id": "circle-point-%d" % idx,
                        "measurement_id": q["id"], "value": _fmt(q["y"])},
                  sem={"kind": "decorative", "measurement_id": q["id"]})
    unit = next((q["unit"] for q in pts if q["unit"]), "")
    if unit:
        scene.add("text", core.rect(px - 48, py - 7, 0, 0), sid="unit", z=sem.get("z", 22),
                  panel=panel_id, text=unit, size=8.0, fill=PALETTE["muted"], anchor="start",
                  lines=[unit], sem={"kind": "decorative"})
    return {"kind": "line", "n": len(pts), "segments": segs,
            "x_range": [xmin, xmax], "y_range": [ymin, ymax],
            "plot_box": core.rect(px, py, pw, ph)}


def draw_legend(scene, box, entries, panel_id):
    x, y = box["x"], box["y"]
    for i, (label, color) in enumerate(entries):
        yy = y + i * 13
        scene.add("rect", core.rect(x, yy - 6, 9, 9), sid="legend-swatch", z=22,
                  panel=panel_id, rx=2, fill=color, stroke="none", stroke_width=0,
                  sem={"kind": "decorative"})
        scene.add("text", core.rect(x + 14, yy + 2, 0, 0), sid="legend-label", z=22,
                  panel=panel_id, text=label, size=8.6, fill=PALETTE["ink2"], lines=[label],
                  sem={"kind": "decorative"})
    return len(entries)


def draw_relation_legend(scene, box, styles, panel_id=None):
    """Draw the connector key only for relation types actually present.

    Shape carries the semantics together with line style: arrow head for a
    directional/causal claim, flat bar for inhibition, circle for association
    or hypothesis (dashed). This keeps meaning readable when colour is lost.
    """
    x, y = box["x"], box["y"]
    colors = {"arrow": PALETTE["accent"], "bar": PALETTE["accent2"], "dot": PALETTE["muted"]}
    for i, key in enumerate(styles):
        marker, line_style = key.split("-", 1)
        xx = x + i * 158.0
        color = colors[marker]
        dash = "4 3" if line_style == "dashed" else None
        base = "relation-legend-%s" % key
        scene.add("line", core.rect(0, 0, 0, 0), sid=base + "-line", z=60, panel=panel_id,
                  x1=xx, y1=y, x2=xx + 22, y2=y, stroke=color, stroke_width=1.6,
                  dash=dash, sem={"kind": "decorative"})
        if marker == "arrow":
            scene.add("line", core.rect(0, 0, 0, 0), sid=base + "-head1", z=60, panel=panel_id,
                      x1=xx + 22, y1=y, x2=xx + 17, y2=y - 3.2, stroke=color, stroke_width=1.5,
                      sem={"kind": "decorative"})
            scene.add("line", core.rect(0, 0, 0, 0), sid=base + "-head2", z=60, panel=panel_id,
                      x1=xx + 22, y1=y, x2=xx + 17, y2=y + 3.2, stroke=color, stroke_width=1.5,
                      sem={"kind": "decorative"})
        elif marker == "bar":
            scene.add("line", core.rect(0, 0, 0, 0), sid=base + "-bar", z=60, panel=panel_id,
                      x1=xx + 22, y1=y - 4.2, x2=xx + 22, y2=y + 4.2, stroke=color,
                      stroke_width=2.0, sem={"kind": "decorative"})
        else:
            scene.add("circle", core.rect(xx + 22 - 2.8, y - 2.8, 5.6, 5.6),
                      sid=base + "-dot", z=60, panel=panel_id, fill=color, stroke="none",
                      stroke_width=0, sem={"kind": "decorative"})
        label = REL_LEGEND_LABELS.get(key, key)
        scene.add("text", core.rect(xx + 28, y + 2.8, 0, 0), sid=base + "-label", z=60,
                  panel=panel_id, text=label, size=8.2, fill=PALETTE["ink2"],
                  lines=[label], sem={"kind": "decorative"})
    return len(styles)


# ------------------------------------------------------------------ arrows


def _edge_point(box, target):
    cx, cy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
    dx, dy = target[0] - cx, target[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (box["w"] / 2) / abs(dx) if dx else float("inf")
    sy = (box["h"] / 2) / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def _seg_rect(x1, y1, x2, y2, r, pad=1.0):
    """Liang-Barsky: does the segment pass through the rectangle?"""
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


def _crosses(x1, y1, x2, y2, obstacles):
    return any(_seg_rect(x1, y1, x2, y2, ob) for ob in (obstacles or []))


def draw_relation(scene, a_box, b_box, rel, panel_id, sem, font, label_width=92, obstacles=None):
    ac = (a_box["x"] + a_box["w"] / 2, a_box["y"] + a_box["h"] / 2)
    bc = (b_box["x"] + b_box["w"] / 2, b_box["y"] + b_box["h"] / 2)
    sx, sy = _edge_point(a_box, bc)
    tx, ty = _edge_point(b_box, ac)
    rtype = rel.get("type", "association")
    color = PALETTE[REL_COLORS.get(rtype, "ink2")]
    marker = REL_MARKERS.get(rtype, "arrow")
    dash = "4 3" if rtype in ("hypothesis", "association") else None
    others = [o for o in (obstacles or [])
              if o is not a_box and o is not b_box and o != a_box and o != b_box]
    route = {}
    if others and _crosses(sx, sy, tx, ty, others):
        # a straight connector would run across an unrelated scientific object:
        # bulge it clear of the whole row instead. For a quadratic Bezier the
        # apex sits halfway between chord and control point, so the control
        # point is placed twice as far out as the clearance wanted.
        tops = min(o["y"] for o in others + [a_box, b_box])
        bottoms = max(o["y"] + o["h"] for o in others + [a_box, b_box])
        mid_x, mid_y = (sx + tx) / 2.0, (sy + ty) / 2.0
        if abs(tx - sx) >= abs(ty - sy):
            bulge_up = (min(sy, ty) - tops) < (bottoms - max(sy, ty))
            cy_ = 2.0 * ((tops - 14.0) if bulge_up else (bottoms + 14.0)) - mid_y
            cx_ = mid_x
        else:
            lefts = min(o["x"] for o in others + [a_box, b_box])
            rights = max(o["x"] + o["w"] for o in others + [a_box, b_box])
            bulge_left = (min(sx, tx) - lefts) < (rights - max(sx, tx))
            cx_ = 2.0 * ((lefts - 14.0) if bulge_left else (rights + 14.0)) - mid_x
            cy_ = mid_y
        route = {"d": "M %s %s Q %s %s %s %s" % (core._num(sx), core._num(sy), core._num(cx_),
                                                core._num(cy_), core._num(tx), core._num(ty)),
                 "ctrl": (cx_, cy_), "routed": "bulge_clear_of_nodes"}
    scene.add("arrow", core.rect(0, 0, 0, 0), sid="rel-" + rel["id"], z=sem.get("z", 30),
              panel=panel_id, x1=sx, y1=sy, x2=tx, y2=ty, stroke=color, stroke_width=1.8,
              marker=marker, dash=dash, sem=sem,
              relation_id=rel["id"], relation_type=rtype,
              from_entity=rel.get("from"), to_entity=rel.get("to"),
              data={"relation_id": rel["id"], "relation_type": rtype},
              **route)
    label = (rel.get("label") or "").strip()
    if not label:
        return
    horizontal = abs(tx - sx) >= abs(ty - sy)
    size = TYPE["relation_label"]
    lines = core.wrap_text(label, font, size, max(40.0, label_width), max_lines=2)
    w = max([font.width(l, size) for l in lines] or [0]) + 5
    h = len(lines) * size * 1.3
    if route:
        # the connector was routed around nodes: the label follows the curve and
        # sits at its apex, outside the node row, instead of on the straight chord
        cxm, cym = route["ctrl"]
        mid_x, mid_y = (sx + tx) / 2.0, (sy + ty) / 2.0
        apex_x, apex_y = (mid_x + cxm) / 2.0, (mid_y + cym) / 2.0
        if horizontal:
            mx = apex_x
            by = (apex_y + 4) if cym > mid_y else (apex_y - h - 4)
        else:
            my = apex_y
            by = my - h / 2
            mx = (apex_x + w / 2 + 6) if cxm > mid_x else (apex_x - w / 2 - 6)
    elif horizontal:
        mx, my = (sx + tx) / 2, min(sy, ty) - 6
        by = my - h + 3
    else:
        mx, my = max(sx, tx) + 8 + w / 2, (sy + ty) / 2
        by = my - h / 2
    scene.add("rect", core.rect(mx - w / 2, by, w, h), sid="rellab-bg-" + rel["id"],
              z=sem.get("z", 31), panel=panel_id, rx=2, fill="#FFFFFF", stroke="none",
              stroke_width=0, opacity=0.95, sem={"kind": "decorative"})
    scene.add("text", core.rect(mx, by + size * 0.95, 0, 0), sid="rellab-" + rel["id"],
              z=sem.get("z", 32), panel=panel_id, text=label, size=size, fill=color,
              anchor="middle", lines=lines, sem={"kind": "decorative"})


# -------------------------------------------------------------------- build


def _claim_for(graph, role):
    for c in graph.get("claims", []):
        if c.get("role") == role:
            return c["id"]
    return None


def _ablate(name: str) -> bool:
    """Experimental control switch for this project's ablation runs only
    (SGAB_ABLATE=ecc): every claim of a panel role is drawn, with no caption
    transfer and no capacity discipline. Not a production option.
    """
    return name in (os.environ.get("SGAB_ABLATE") or "").lower()


def build(graph, ecc, canvas, font, style=None):
    style = style or {}
    _res = resources()
    TYPE.update(_res["style"].get("type_scale") or {})
    frame = (_res["layout"].get("frame") or {})
    node_cfg = (_res["layout"].get("node") or {})
    W, H = canvas["width"], canvas["height"]
    profile = pick_profile(graph, ecc)
    header_h = float(frame.get("header_height", 92.0))
    panels = sorted(graph.get("panels", []), key=lambda p: p.get("order", 0))
    n = max(1, len(panels))

    claim_by_id = {c["id"]: c for c in graph.get("claims", [])}
    meas_by_id = {m["id"]: m for m in graph.get("measurements", [])}
    keep_ids = set(ecc.get("keep_claims") or [])
    caption_ids = set(ecc.get("caption_claims") or [])
    drop_ids = set(ecc.get("drop_claims") or [])
    if _ablate("ecc"):
        keep_ids = set(claim_by_id)
        caption_ids, drop_ids = set(), set()
    if not keep_ids and not caption_ids and not drop_ids:
        # no compression record yet: fall back to drawing every supported claim
        keep_ids = set(claim_by_id)

    def _supported(c):
        return _ablate("neg") or c.get("verification_status") == "supported"

    cond_claims = [c for c in graph.get("claims", [])
                   if c.get("role") == "constraint" and _supported(c)]
    cap_claims = [c for c in graph.get("claims", [])
                  if c["id"] in caption_ids and c["id"] not in keep_ids
                  and c.get("role") != "constraint" and _supported(c)]

    plot_ids = set(ecc.get("plot_measurements") or [])
    plottable_all = [meas_by_id[m] for p in panels for m in (p.get("measurements") or [])
                     if m in meas_by_id and m in plot_ids]
    groups_all = {m.get("group") or "" for m in plottable_all}
    legend_entries = []
    if len(groups_all) > 1:
        labels = {}
        for m in plottable_all:
            if m.get("group_label"):
                labels.setdefault(m.get("group") or "", m["group_label"])
        legend_entries = [(labels.get(g) or (g or "control"),
                           PALETTE["chart2"] if g in ("bare", "b", "condition_b") else PALETTE["chart1"])
                          for g in sorted(groups_all)]

    relation_legend_entries = []
    if not _ablate("neg"):
        drawn_styles = set()
        panel_entity_sets = [set(p.get("entities") or []) for p in panels]
        for r in graph.get("relations", []):
            if r.get("status", "supported") != "supported":
                continue
            if any(r.get("from") in es and r.get("to") in es for es in panel_entity_sets):
                drawn_styles.add(relation_legend_style(r.get("type", "association")))
        relation_legend_entries = [k for k in REL_LEGEND_ORDER if k in drawn_styles]

    # every necessary condition is printed: the footer grows to fit them instead
    # of truncating the statement a conclusion depends on
    def _join_claims(claims):
        out = ""
        for c in claims:
            t = (c.get("text") or "").strip()
            if not t:
                continue
            if not out:
                out = t
            elif out.endswith((".", "。", "!", "?", "！", "？")):
                out += " " + t          # no stray '.;' between sentences
            else:
                out += "; " + t
        return out

    cond_text = ("Conditions: " + _join_claims(cond_claims)) if cond_claims else ""
    cap_text = ("Also noted: " + _join_claims(cap_claims)) if cap_claims else ""
    foot_w = W - 52
    cond_lines = core.wrap_text(cond_text, font, 8.8, foot_w, max_lines=8) if cond_text else []
    cap_lines = core.wrap_text(cap_text, font, 8.2, foot_w, max_lines=8) if cap_text else []
    footer_h = (30.0 + len(cond_lines) * 11.4 + len(cap_lines) * 10.8
                + (len(legend_entries) * 13 + 8 if legend_entries else 0)
                + (16 if relation_legend_entries else 0))
    footer_h = max(float(frame.get("footer_height", 74.0)), footer_h)
    has_supported_relations = any(r.get("status", "supported") == "supported"
                                  for r in graph.get("relations", []))
    # Weighted widths are used for relation-free narrative rows; relation graphs
    # keep uniform columns so arrow routing clearances stay predictable.
    panel_weights = ([1.0] * n if has_supported_relations
                     else [_panel_weight(p) for p in panels])
    boxes = _panel_boxes(canvas, header_h, footer_h, n, profile, weights=panel_weights)

    scene = core.Scene(W, H, meta={"title": graph.get("title", ""),
                                   "desc": graph.get("takeaway", ""),
                                   "profile": profile,
                                   "note": "internal scene; not the official result schema"})
    for p, box in zip(panels, boxes):
        scene.add_panel(p.get("key", p["id"]), p.get("title", ""), box,
                        role=p.get("role", ""), reading_order=p.get("order", 0),
                        background=PALETTE["panel_soft"], border=PALETTE["panel_line"],
                        border_width=1.0)
    pid_map = {sp["key"]: sp["id"] for sp in scene.panels}

    # header
    title = graph.get("title", "")
    t_lines = core.wrap_text(title, font, TYPE["title"], W - 52, bold=True, max_lines=1)
    scene.add("text", core.rect(26, 42, 0, 0), sid="title", z=60, panel=None, text=title,
              size=TYPE["title"], fill=PALETTE["ink"], bold=True, lines=t_lines, sem={"kind": "decorative"})
    scene.add("line", core.rect(0, 0, 0, 0), sid="title-rule", z=59, panel=None,
              x1=26, y1=54, x2=W - 26, y2=54, stroke=PALETTE["accent"], stroke_width=2.0,
              sem={"kind": "decorative"})
    take = graph.get("takeaway", "")
    if take:
        tl = core.wrap_text(take, font, TYPE["takeaway"], W - 52, max_lines=2)
        scene.add("text", core.rect(26, 72, 0, 0), sid="takeaway", z=60, panel=None, text=take,
                  size=TYPE["takeaway"], fill=PALETTE["ink2"], lines=tl,
                  sem={"kind": "scientific", "claim_id": _claim_for(graph, "conclusion")})

    rel_by_endpoints = {}
    for r in graph.get("relations", []):
        if r.get("status", "supported") != "supported" and not _ablate("neg"):
            continue                     # a relation without located evidence is not drawn
        rel_by_endpoints.setdefault((r.get("from"), r.get("to")), []).append(r)

    legend_drawn = list(legend_entries)   # drawn once, in the footer
    omitted_claims = []
    captionised = []
    chart_warnings = []
    for p, box in zip(panels, boxes):
        pid = pid_map.get(p.get("key", p["id"]))
        inner = core.rect(box["x"] + 14, box["y"] + 12, box["w"] - 28, box["h"] - 24)
        ptitle = p.get("title", "")
        order_val = p.get("order", 0)
        if isinstance(order_val, (int, float)) and order_val > 0:
            badge = str(int(order_val)) if float(order_val).is_integer() else str(order_val)
            scene.add("circle", core.rect(inner["x"] + 9 - 7.5, inner["y"] + 8 - 7.5, 15, 15),
                      sid="porder-" + str(p.get("key")), z=41, panel=pid, r=7.5,
                      fill=PALETTE["membrane"], stroke=PALETTE["membrane_line"], stroke_width=0.8,
                      sem={"kind": "decorative", "reading_order": order_val})
            scene.add("text", core.rect(inner["x"] + 9, inner["y"] + 11.2, 0, 0),
                      sid="porder-num-" + str(p.get("key")), z=42, panel=pid, text=badge,
                      size=8.8, fill=PALETTE["chart1"], bold=True, anchor="middle", lines=[badge],
                      sem={"kind": "decorative", "reading_order": order_val})
        if ptitle:
            tl = core.wrap_text(ptitle, font, TYPE["panel_title"], inner["w"] - 30, bold=True, max_lines=1)
            scene.add("text", core.rect(inner["x"] + 22, inner["y"] + 10, 0, 0), sid="ptitle-" + str(p.get("key")),
                      z=40, panel=pid, text=ptitle, size=TYPE["panel_title"], fill=PALETTE["ink"], bold=True,
                      lines=tl, sem={"kind": "decorative"})
            scene.add("line", core.rect(0, 0, 0, 0), sid="prule-" + str(p.get("key")), z=39, panel=pid,
                      x1=inner["x"] + 22, y1=inner["y"] + 15, x2=inner["x"] + 52, y2=inner["y"] + 15,
                      stroke=PALETTE["accent"], stroke_width=2.0, sem={"kind": "decorative"})
        body = core.rect(inner["x"], inner["y"] + 24, inner["w"], inner["h"] - 24)

        ents = [e for e in graph.get("entities", []) if e["id"] in (p.get("entities") or [])]
        mset = [meas_by_id[m] for m in (p.get("measurements") or []) if m in meas_by_id]
        plottable = [m for m in mset if m["id"] in (ecc.get("plot_measurements") or [])]

        if plottable:
            chart_box = core.rect(body["x"], body["y"] + 2, body["w"], max(90, body["h"] * 0.70))
            sem = {"kind": "scientific", "claim_id": (p.get("points") or [None])[0],
                   "panel": pid, "z": 24}
            try:
                if p.get("chart") == "line":
                    draw_line_chart(scene, chart_box, plottable, pid, sem)
                else:
                    draw_bar_chart(scene, chart_box, plottable, pid, sem)
                note_y = chart_box["y"] + chart_box["h"] + 10
            except ValueError as exc:
                # different dimensions cannot share an axis: no chart, stated reason
                chart_warnings.append({"type": "mixed_dimensions_on_one_axis",
                                       "panel": p.get("id"), "detail": str(exc)})
                note_y = body["y"] + body["h"] + 10
        else:
            if ents:
                k = len(ents)
                gap = ((float(node_cfg.get("gap_many", 52.0)) if k >= 3 else float(node_cfg.get("gap_2", 40.0)))
                       if k > 1 else 0.0)
                cap = float(node_cfg.get("width_cap_2", 168.0) if k <= 2 else node_cfg.get("width_cap_many", 140.0))
                node_w = min(cap, (body["w"] - gap * (k - 1)) / max(1, k))
                node_h = min(float(node_cfg.get("height_max", 96.0)),
                             max(float(node_cfg.get("height_min", 60.0)),
                                 body["h"] * float(node_cfg.get("height_ratio", 0.46))))
                # reserve the space the note needs, then centre the node band in what is left
                est_note = 0.0
                pts_est = [claim_by_id[c] for c in (p.get("points") or []) if c in claim_by_id]
                if pts_est:
                    l0 = core.wrap_text(pts_est[0]["text"], font, TYPE["note"], body["w"], max_lines=4)
                    est_note = len(l0) * TYPE["note"] * 1.32
                free = max(node_h, body["h"] - est_note - 12)
                band_top = body["y"] + max(8.0, (free - node_h) / 2)
                total_w = node_w * k + gap * (k - 1)
                x_start = body["x"] + max(0.0, (body["w"] - total_w) / 2)
                centers = {}
                for i, ent in enumerate(ents):
                    nb = core.rect(x_start + i * (node_w + gap), band_top, node_w, node_h)
                    sem = {"kind": "scientific", "entity_id": ent["id"], "panel": pid, "z": 20}
                    centers[ent["id"]] = draw_entity_node(scene, nb, ent, pid, sem, font)
                for (a, b), rels in rel_by_endpoints.items():
                    if a in centers and b in centers:
                        obstacles = [c["box"] for c in centers.values()]
                        for rel in rels:
                            sem = {"kind": "scientific", "relation_id": rel["id"], "panel": pid, "z": 30}
                            draw_relation(scene, centers[a]["box"], centers[b]["box"], rel, pid, sem,
                                          font, label_width=max(46.0, gap + 12),
                                          obstacles=obstacles)
                note_y = band_top + node_h + 12
            else:
                note_y = body["y"] + 6

        omitted = []
        pts = []
        for cid in (p.get("points") or []):
            c = claim_by_id.get(cid)
            if not c:
                continue
            if not _supported(c) and not _ablate("neg"):
                omitted.append(cid)   # never print a statement the material does not support
                continue
            if cid not in keep_ids and not _ablate("ecc"):
                # the compression decision is binding: caption claims move to the
                # caption line, dropped claims are not drawn anywhere
                omitted.append(cid)
                if cid in caption_ids:
                    captionised.append(cid)
                continue
            pts.append(c)
        if _ablate("ecc"):
            # control condition: no compression, every claim of this panel role is drawn
            role = p.get("role")
            extra = [c for c in graph.get("claims", []) if c.get("role") == role]
            for c in extra:
                if c["id"] not in {x["id"] for x in pts}:
                    pts.append(c)
        for note in pts:
            avail = body["y"] + body["h"] - note_y
            size = TYPE["note"]
            nl = core.wrap_text(note["text"], font, size, body["w"], max_lines=4)
            while len(nl) * size * 1.32 > avail and size > TYPE["note_min"]:
                size -= 0.3
                nl = core.wrap_text(note["text"], font, size, body["w"], max_lines=4)
            if nl and (len(nl) * size * 1.32 <= avail + 4 or _ablate("ecc")):
                scene.add("text", core.rect(body["x"], note_y + size, 0, 0), sid="note-" + note["id"],
                          z=42, panel=pid, text=note["text"], size=size, fill=PALETTE["ink2"],
                          lines=nl, sem={"kind": "scientific", "claim_id": note["id"]})
                note_y += len(nl) * size * 1.32 + 6
        omitted_claims.extend(omitted)

    # footer
    fy = H - footer_h + 4
    scene.add("line", core.rect(0, 0, 0, 0), sid="footer-rule", z=59, panel=None,
              x1=26, y1=fy, x2=W - 26, y2=fy, stroke=PALETTE["line"], stroke_width=1.0,
              sem={"kind": "decorative"})
    ty = fy + 16.0
    if cond_lines:
        scene.add("text", core.rect(26, ty, 0, 0), sid="conditions", z=60, panel=None,
                  text=cond_text, size=8.8, fill=PALETTE["ink2"], lines=cond_lines,
                  sem={"kind": "scientific", "claim_id": cond_claims[0]["id"],
                       "claim_ids": [c["id"] for c in cond_claims]})
        ty += len(cond_lines) * 11.4 + 2
    if cap_lines:
        scene.add("text", core.rect(26, ty, 0, 0), sid="caption-line", z=60, panel=None,
                  text=cap_text, size=8.2, fill=PALETTE["ink2"], lines=cap_lines,
                  sem={"kind": "scientific", "claim_id": cap_claims[0]["id"],
                       "claim_ids": [c["id"] for c in cap_claims]})
        ty += len(cap_lines) * 10.8 + 2
    prov = "Sources: %d located excerpts \u00b7 element map in evidence_map.json" % len(graph.get("sources", []))
    scene.add("text", core.rect(W - 26, fy + 16, 0, 0), sid="provenance", z=60, panel=None,
              text=prov, size=8.2, fill=PALETTE["muted"], anchor="end", lines=[prov],
              sem={"kind": "decorative"})
    if legend_entries:
        draw_legend(scene, core.rect(26, ty + 10, 140, 26), legend_entries[:3], None)
    rel_legend_y = ty + 10 + (len(legend_entries) * 13 + 4 if legend_entries else 0)
    if relation_legend_entries:
        draw_relation_legend(scene, core.rect(26, rel_legend_y, 500, 16), relation_legend_entries, None)
    # a caption claim that no panel asked for still has to appear once, not vanish
    uncaptioned = [c["id"] for c in cap_claims if c["id"] not in captionised]
    captionised.extend(uncaptioned)

    for e in scene.elements:
        if e.get("kind") == "text" and "est_width" not in e:
            lines = e.get("lines") or [e.get("text", "")]
            e["est_width"] = max([font.width(l, e.get("size", 12), e.get("bold", False))
                                  for l in lines] or [0.0])

    return scene.to_dict(), {"profile": profile, "panel_count": n, "canvas": canvas,
                             "panel_weights": panel_weights,
                             "panel_widths": [round(b["w"], 2) for b in boxes],
                             "reading_order_badges": sum(1 for p in panels if p.get("order", 0)),
                             "legend": legend_entries,
                             "relation_legend": relation_legend_entries,
                             "omitted_claims": omitted_claims, "chart_warnings": chart_warnings,
                             "caption_claims_drawn": sorted(set(captionised)),
                             "conditions_printed": [c["id"] for c in cond_claims],
                             "conditions_truncated": False,
                             "footer_height": footer_h}


def run(graph_path, ecc_path, out_dir, canvas=None, style=None):
    graph = core.load_json(graph_path)
    eccd = core.load_json(ecc_path) or {}
    if not graph:
        return {"ok": False, "error": "narrative_graph.json not found"}
    canvas = canvas or {"width": 1200, "height": 750, "units": "px", "background": "#FFFFFF"}
    font = core.FontBook()
    scene, report = build(graph, eccd, canvas, font, style)
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, "scene.json"), scene)
    report["font_metrics_source"] = font.metrics_source
    core.save_json(os.path.join(out_dir, "layout_report.json"), report)
    return {"ok": True, "scene": scene, "report": report}


def main(argv=None):
    ap = argparse.ArgumentParser(description="M5 layout engine")
    ap.add_argument("--graph", default="/app/work/narrative_graph.json")
    ap.add_argument("--ecc", default="/app/work/compression.json")
    ap.add_argument("--out", default="/app/work")
    ap.add_argument("--width", type=float, default=1200)
    ap.add_argument("--height", type=float, default=750)
    a = ap.parse_args(argv)
    r = run(a.graph, a.ecc, a.out, {"width": a.width, "height": a.height})
    if not r.get("ok"):
        print(json.dumps(r, ensure_ascii=False)); return 2
    print(json.dumps({"ok": True, "profile": r["report"]["profile"],
                      "panels": r["report"]["panel_count"],
                      "elements": len(r["scene"]["elements"]),
                      "font_metrics": r["report"]["font_metrics_source"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
