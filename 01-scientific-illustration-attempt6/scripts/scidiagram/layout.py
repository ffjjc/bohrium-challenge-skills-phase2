"""Deterministic layout: IR -> absolute scene geometry.

The scene is a flat list of primitives (rect / polygon / ellipse / path / text)
in diagram coordinates.  SVG, PDF and PNG renderers all consume this same list,
so a label cannot drift between formats.

Layout modes
------------
layered   rank-and-order DAG layout (mechanism, pathway, structure)
flow      same engine, numbered steps and tighter reading order
panels    one independent layered/flow layout per panel, packed in a grid
chart     data-driven bar chart with axis, ticks and legend from one dataset

Every node carries an id, its source evidence ids and its box, so validation can
check overflow and editing can move a node together with its edges.
"""

from __future__ import annotations

import copy
import math

from . import ir as irmod
from . import util

# --------------------------------------------------------------------------- #
# Scene primitives
# --------------------------------------------------------------------------- #


def S(role, prim):
    prim["role"] = role
    return prim


def rect(role, x, y, w, h, fill="none", stroke="none", sw=1.0, rx=0, dash=None,
         opacity=None, eid=None, cls=None, meta=None):
    return S(role, {"kind": "rect", "x": round(x, 2), "y": round(y, 2), "w": round(w, 2),
                    "h": round(h, 2), "rx": rx, "fill": fill, "stroke": stroke, "sw": sw,
                    "dash": dash, "opacity": opacity, "id": eid, "cls": cls, "meta": meta or {}})


def poly(role, points, fill="none", stroke="none", sw=1.0, dash=None, eid=None, cls=None, meta=None):
    return S(role, {"kind": "polygon", "points": [(round(p[0], 2), round(p[1], 2)) for p in points],
                    "fill": fill, "stroke": stroke, "sw": sw, "dash": dash,
                    "id": eid, "cls": cls, "meta": meta or {}})


def ellipse(role, cx, cy, rx, ry, fill="none", stroke="none", sw=1.0, dash=None,
            eid=None, cls=None, meta=None):
    return S(role, {"kind": "ellipse", "cx": round(cx, 2), "cy": round(cy, 2),
                    "rx": round(rx, 2), "ry": round(ry, 2), "fill": fill, "stroke": stroke,
                    "sw": sw, "dash": dash, "id": eid, "cls": cls, "meta": meta or {}})


def path(role, cmds, fill="none", stroke="none", sw=1.0, dash=None, linecap="butt",
         linejoin="miter", eid=None, cls=None, meta=None):
    return S(role, {"kind": "path", "d": _round_cmds(cmds), "fill": fill, "stroke": stroke,
                    "sw": sw, "dash": dash, "linecap": linecap, "linejoin": linejoin,
                    "id": eid, "cls": cls, "meta": meta or {}})


def line(role, x1, y1, x2, y2, stroke="#000", sw=1.0, dash=None, eid=None, cls=None, meta=None):
    return path(role, [("M", x1, y1), ("L", x2, y2)], stroke=stroke, sw=sw, dash=dash,
                eid=eid, cls=cls, meta=meta)


def text(role, x, y, lines, size, weight="normal", anchor="middle", fill="#1A1A1A",
         eid=None, cls=None, meta=None, family="sans", italic=False, opacity=None):
    if isinstance(lines, str):
        lines = [lines]
    return S(role, {"kind": "text", "x": round(x, 2), "y": round(y, 2),
                    "lines": [l for l in lines], "size": round(size, 2), "weight": weight,
                    "anchor": anchor, "fill": fill, "id": eid, "cls": cls,
                    "meta": meta or {}, "family": family, "italic": italic, "opacity": opacity})


def _round_cmds(cmds):
    out = []
    for c in cmds:
        op = c[0]
        out.append((op,) + tuple(round(v, 2) for v in c[1:]))
    return out


# --------------------------------------------------------------------------- #
# Colour helpers
# --------------------------------------------------------------------------- #


def mix(hex1, hex2, t):
    def rgb(h):
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    a, b = rgb(hex1), rgb(hex2)
    c = tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))
    return "#%02X%02X%02X" % c


def lighten(hex_color, t=0.86):
    return mix(hex_color, "#FFFFFF", t)


def darken(hex_color, t=0.25):
    return mix(hex_color, "#000000", t)


# --------------------------------------------------------------------------- #
# Shape geometry
# --------------------------------------------------------------------------- #


def shape_primitives(role, shape, x, y, w, h, fill, stroke, sw, eid, meta, dash=None):
    """Return primitives for a node shape; ``eid`` is used for stable ids."""
    out = []
    sid = (eid + "-shape") if eid else None
    if shape == "rounded":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=min(10, h / 2), eid=sid, meta=meta))
    elif shape == "box":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=2.5, eid=sid, meta=meta))
    elif shape == "swatch":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=2, eid=sid, meta=meta))
    elif shape == "pill":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=h / 2, eid=sid, meta=meta))
    elif shape == "hexagon":
        c = min(10.0, w * 0.12, h * 0.34)
        pts = [(x + c, y), (x + w - c, y), (x + w, y + h / 2),
               (x + w - c, y + h), (x + c, y + h), (x, y + h / 2)]
        out.append(poly(role, pts, fill, stroke, sw, eid=sid, meta=meta))
    elif shape == "ellipse":
        out.append(ellipse(role, x + w / 2, y + h / 2, w / 2, h / 2, fill, stroke, sw, eid=sid, meta=meta))
    elif shape == "dashed_box":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=10, dash="7 5", eid=sid, meta=meta))
    elif shape == "double_box":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=7, eid=sid + "-outer" if sid else None, meta=meta))
        out.append(rect(role, x + 3.5, y + 3.5, w - 7, h - 7, "none", stroke, sw * 0.8, rx=5,
                        eid=sid + "-inner" if sid else None, meta=meta))
    elif shape == "diamond":
        pts = [(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h), (x, y + h / 2)]
        out.append(poly(role, pts, fill, stroke, sw, eid=sid, meta=meta))
    elif shape == "flag":
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=3, eid=sid, meta=meta))
        out.append(rect(role, x, y, 4.5, h, stroke, "none", 0, rx=1.5, eid=sid + "-accent" if sid else None, meta=meta))
    elif shape == "note":
        fold = min(11.0, w * 0.2, h * 0.35)
        pts = [(x, y), (x + w - fold, y), (x + w, y + fold), (x + w, y + h), (x, y + h)]
        out.append(poly(role, pts, fill, stroke, sw, eid=sid, meta=meta))
        out.append(path(role, [("M", x + w - fold, y), ("L", x + w - fold, y + fold), ("L", x + w, y + fold)],
                        stroke=stroke, sw=sw * 0.8, eid=sid + "-fold" if sid else None, meta=meta))
    elif shape == "none":
        pass
    else:
        out.append(rect(role, x, y, w, h, fill, stroke, sw, rx=4, eid=sid, meta=meta))
    return out


# --------------------------------------------------------------------------- #
# Layout context
# --------------------------------------------------------------------------- #


class LayoutEngine:
    def __init__(self, ir, styles=None, fonts=None, options=None):
        self._chart_maps = {}
        self.ir = ir
        self.styles = styles or irmod.load_styles()
        self.fonts = fonts
        self.options = options or {}
        self.profile = ir.get("export_profile", {})
        self.base = float(self.profile.get("base_font_px", 10.4))
        self.min_font = float(self.profile.get("min_font_px", 7.4))
        self.family = self.profile.get("font_family", "sans")
        self.sw = float(self.profile.get("line_width", 1.05))
        self.palette = self.styles["palette"]
        self.nodes = []
        self.node_by_id = {}
        self.scene = None
        self.warnings = []
        self.metrics_source = "font-metrics" if fonts else "heuristic"
        # geometry of the generated figure
        self.pad_x = 11.0
        self.pad_y = 7.5
        self.node_gap = 22.0
        self.rank_gap_base = 44.0
        self.rank_gap = 44.0
        self.margin = 24.0
        self.panel_gap = 26.0
        self.pins = dict(self.options.get("pins") or {})
        # scale the pinned scene was rendered at; when pins were converted back
        # to model units this is the scale the finalize step must reproduce
        self.pin_scale = float(self.options.get("pin_scale", 1.0) or 1.0)
        self.gap_scale = float(self.options.get("gap_scale", 1.0))
        self.label_scale = float(self.options.get("label_scale", 1.0))
        self.node_gap *= self.gap_scale
        self.rank_gap_base *= self.gap_scale
        self.rank_gap *= self.gap_scale

    # -- text ------------------------------------------------------------- #
    def tw(self, s, size, weight="normal"):
        if self.fonts is None:
            return len(s) * size * 0.55
        return self.fonts.measure(s, size, self.family, weight)

    def wrap(self, s, width, size, weight="normal", max_lines=5):
        if self.fonts is None:
            per = max(1, int(width / (size * 0.55)))
            return [s[i:i + per] for i in range(0, len(s), per)][:max_lines]
        return self.fonts.wrap(s, width, size, self.family, weight, max_lines=max_lines)

    def lh(self, size):
        return size * 1.22 + 1.0

    # -- canvas ----------------------------------------------------------- #
    def target_width_px(self):
        p = self.profile
        if p.get("width_px"):
            return float(p["width_px"])
        if p.get("width_mm"):
            return float(p["width_mm"]) / 25.4 * 96.0
        return 680.0

    def target_height_px(self):
        p = self.profile
        if p.get("height_px"):
            return float(p["height_px"])
        if p.get("height_mm"):
            return float(p["height_mm"]) / 25.4 * 96.0
        return None

    # ================================================================== #
    # Public entry
    # ================================================================== #
    def run(self):
        mode = self.ir["layout"].get("mode", "layered")
        if mode == "chart" or (self.ir.get("datasets") and not self.ir["entities"]):
            scene = self.layout_chart()
        elif mode == "panels":
            scene = self.layout_panels()
        else:
            scene = self.layout_single(mode)
            # If the LR layout would shrink print text below ~5.5 pt, try TB once.
            target = self.target_width_px()
            cw = scene.get("metrics", {}).get("content_w", target)
            if cw > target * 1.15 and mode in ("layered", "flow") and len(self.ir["entities"]) > 2:
                alt_dir = "TB" if self.ir["layout"].get("direction", "LR") == "LR" else "LR"
                saved = self.ir["layout"]["direction"]
                self.ir["layout"]["direction"] = alt_dir
                alt = self.layout_single(mode)
                alt_cw = alt.get("metrics", {}).get("content_w", target)
                self.ir["layout"]["direction"] = saved
                if alt_cw < cw:
                    self.warnings.append(
                        "Re-laid out %s (requested width %.0f px) to keep labels legible." % (alt_dir, target))
                    scene = alt
        scene = self.finalize_scene(scene)
        scene["mode"] = mode
        scene["warnings"] = list(dict.fromkeys(self.warnings))
        scene["target_width_px"] = round(self.target_width_px(), 2)
        return scene

    # ------------------------------------------------------------------ #
    def finalize_scene(self, scene):
        """Centre the content and, only if unavoidable, scale it to the target width."""
        target_w = self.target_width_px()
        target_h = self.target_height_px()
        cw = scene.get("metrics", {}).get("content_w", scene["width"])
        ch = scene["height"]
        scale = 1.0
        if cw > target_w + 0.5:
            scale = target_w / cw
            if self.pins and self.pin_scale == 1.0 and scale >= 0.94:
                # during an edit the pinned positions must not move; a small
                # overshoot is preferable to shrinking every glyph and shifting
                # every pinned node.
                self.warnings.append(
                    "Canvas is %.1f%% wider than the %s preset to keep element positions."
                    % ((cw / target_w - 1) * 100, self.profile.get("preset", "requested")))
                scale = 1.0
        if target_h and ch * scale > target_h + 0.5:
            scale = min(scale, target_h / ch)
        if scale < 1.0:
            scale_scene(scene, scale)
            scene["scale"] = round(scale, 10)   # full precision: edits divide by it
            min_font = self.base * scale
            if min_font < self.min_font:
                self.warnings.append(
                    "Content scaled to %.0f%% to fit %.0f px; body text becomes %.1f px (%.1f pt at 96 dpi), "
                    "below the requested minimum of %.1f px. Reduce node count or split into panels."
                    % (scale * 100, target_w, min_font, min_font * 0.75, self.min_font))
            else:
                self.warnings.append("Content scaled to %.0f%% to fit the requested width." % (scale * 100))
        # centre horizontally inside the target width
        dx = max(0.0, (target_w - cw * scale) / 2.0)
        if dx > 0.5:
            shift_scene(scene, dx, 0)
        scene["width"] = round(max(target_w, cw * scale), 2)
        return scene

    # ================================================================== #
    # Single diagram (layered / flow)
    # ================================================================== #
    def layout_single(self, mode, origin=(0.0, 0.0), entities=None, relations=None,
                      title=True, legend=True, center=True):
        ox, oy = origin
        entities = [self._node_from_entity(e) for e in (entities if entities is not None else self.ir["entities"])]
        relations = relations if relations is not None else self.ir["relations"]
        self.node_by_id = {n["id"]: n for n in entities}
        self.nodes = entities

        if not entities:
            return self.empty_scene("No drawable entities")

        width_target = self.target_width_px()
        avail = width_target - 2 * self.margin
        max_label = max(88.0, min(168.0, avail * 0.175)) * self.label_scale
        for n in entities:
            self._measure_node(n, max_label)

        draw_rels = [r for r in relations if r["type"] != "containment" and
                     r["source"] in self.node_by_id and r["target"] in self.node_by_id]

        # widen the horizontal channel when edge labels have to fit between nodes
        self.rank_gap = self.rank_gap_base
        for r in draw_rels:
            if r.get("label"):
                self.rank_gap = max(self.rank_gap, self.tw(r["label"], self.base * 0.78) + 16)

        prims = []
        if self.ir.get("title") and title:
            prims += self._title_block(ox, oy, self.ir["title"], self.ir.get("subtitle", ""))
            oy += self._title_height()

        # Compartment bands: membrane / cytoplasm / nucleus as horizontal lanes,
        # used when the material names compartments and every entity has one.
        self._band_prims, self._band_boxes = None, None
        use_bands = (mode in ("bands", "compartment") or
                     (mode in ("layered", "flow") and self._has_compartments())) \
            and len(entities) <= 18
        if use_bands:
            self._band_positions(entities, draw_rels, avail, ox, oy)
            layer_info = {}
        else:
            # Background containers for groups are drawn before nodes.
            rank_dir = self.ir["layout"].get("direction", "LR")
            positions, layer_info = self._layered_positions(entities, draw_rels, rank_dir, avail, mode)

            # normalise to content origin
            minx = min(n["x"] for n in entities)
            miny = min(n["y"] for n in entities)
            for n in entities:
                n["x"] += ox + self.margin - minx
                n["y"] += oy + self.margin - miny

        # preserve previous positions when this is an edit
        if self.pins:
            moved = 0
            for n in entities:
                p = self.pins.get(n["id"])
                if p and isinstance(p, (list, tuple)) and len(p) == 2:
                    n["x"], n["y"] = float(p[0]), float(p[1])
                    moved += 1
            # pinned positions win only if they do not create overlaps
            clash = 0
            for i in range(len(entities)):
                for j in range(i + 1, len(entities)):
                    a, b = entities[i], entities[j]
                    if util.bbox_overlap_area((a["x"], a["y"], a["w"], a["h"]),
                                              (b["x"], b["y"], b["w"], b["h"])) > 4:
                        clash += 1
            if clash:
                self.warnings.append("Pinned edit positions caused %d overlap(s); fell back to automatic layout." % clash)
                self.pins = {}
            elif moved:
                self.warnings.append("Preserved the position of %d existing node(s) during the edit." % moved)

        # centre the node block inside the requested width (the legend spans full width)
        if center and not self.pins and self._band_boxes is None:
            span = max(n["x"] + n["w"] for n in entities) - min(n["x"] for n in entities)
            avail_w = self.target_width_px() - 2 * self.margin
            dx = max(0.0, (avail_w - span) / 2.0)
            if dx > 1:
                for n in entities:
                    n["x"] += dx

        # group containers
        if self._band_boxes is not None:
            gprims, gboxes = self._band_group_prims(), dict(self._band_boxes)
        else:
            gprims, gboxes = self._group_containers(entities)
        prims += gprims

        # relation paths first so nodes cover them
        eprims, edge_geo = self._relations(entities, draw_rels)
        prims += eprims

        # nodes
        for n in entities:
            prims += self._node_primitives(n)

        # legend + footnote
        legend_prim, legend_box = ([], (0, 0, 0, 0))
        if legend:
            legend_prim, legend_box = self._legend(entities)
        footnote = self._footnote()
        content_w = max(n["x"] + n["w"] for n in entities) + self.margin
        content_h = max(n["y"] + n["h"] for n in entities) + self.margin

        if legend_prim:
            ly = content_h + 8
            legend_prim = self._shift(legend_prim, 0, ly)
            prims += legend_prim
            content_h = ly + legend_box[3] + self.margin
        if footnote[0]:
            fy = content_h + 4
            fprim = self._shift(footnote[0], 0, fy)
            prims += fprim
            content_h = fy + footnote[1] + self.margin

        ex, ey = self._extent(prims)
        content_w = max(content_w, ex + self.margin)
        content_h = max(content_h, ey + 4)
        scene = self._scene(prims, content_w, content_h, origin=(ox, oy))
        scene["edges"] = edge_geo
        scene["nodes"] = {n["id"]: {k: n[k] for k in ("x", "y", "w", "h", "shape")} for n in entities}
        scene["groups"] = gboxes
        return scene

    def _node_from_entity(self, e):
        return {
            "id": e["id"], "label": e["label"], "note": self._note_text(e),
            "category": e["category"], "shape": e["shape"], "fill": e["fill"], "stroke": e["stroke"],
            "evidence": e.get("evidence", []), "confidence": e.get("confidence", "supported"),
            "panel": e.get("panel"), "group": e.get("group"),
            "w": 0.0, "h": 0.0, "x": 0.0, "y": 0.0, "label_lines": [], "note_lines": [],
            "step": e.get("attributes", {}).get("step"),
        }

    def _note_text(self, e):
        note = e.get("note") or ""
        if e.get("value") not in (None, ""):
            val = util.fmt_number(e["value"])
            unit = e.get("unit") or ""
            token = ("%s %s" % (val, unit)).strip()
            if token and token not in note:
                note = (note + " \u00b7 " + token).strip(" \u00b7")
        return note

    def _measure_node(self, n, max_label):
        size = self.base
        lines = self.wrap(n["label"], max_label, size, "bold", max_lines=4)
        n["label_lines"] = lines
        lw = max([self.tw(l, size, "bold") for l in lines] + [0])
        nh = 0.0
        note_size = max(self.min_font * 0.92, size * 0.83)
        if n["note"]:
            n["note_lines"] = self.wrap(n["note"], max_label, note_size, "normal", max_lines=3)
            nh = len(n["note_lines"]) * self.lh(note_size)
        w = max(56.0, lw + 2 * self.pad_x + (6 if n["shape"] in ("hexagon", "diamond") else 0))
        h = max(32.0, len(lines) * self.lh(size) + nh + 2 * self.pad_y)
        if n["shape"] == "diamond":
            w *= 1.18
            h *= 1.12
        n["w"], n["h"] = w, h

    # -- ranks ------------------------------------------------------------ #
    def _layered_positions(self, nodes, rels, direction, avail, mode):
        ids = [n["id"] for n in nodes]
        idx = {v: i for i, v in enumerate(ids)}
        edges = [(r["source"], r["target"], r["type"]) for r in rels]
        back = _find_back_edges(ids, [(s, t) for s, t, _ in edges])
        forward = [(s, t) for s, t, _ in edges if (s, t) not in back]
        rank = _rank_nodes(ids, forward)

        layers = {}
        for i, n in enumerate(nodes):
            layers.setdefault(rank[i], []).append(n)
        order_keys = sorted(layers)

        # barycenter ordering, two sweeps
        pos = {}
        for k in order_keys:
            for j, n in enumerate(layers[k]):
                pos[n["id"]] = (k, j)
        for sweep in range(2):
            seq = order_keys if sweep == 0 else list(reversed(order_keys))
            for k in seq:
                layer = layers[k]
                if len(layer) <= 1:
                    continue
                bary = []
                for n in layer:
                    nb = [pos[s][1] for s, t, _ in edges if t == n["id"] and s in pos and pos[s][0] < k]
                    nb += [pos[t][1] for s, t, _ in edges if s == n["id"] and t in pos and pos[t][0] > k]
                    bary.append((sum(nb) / len(nb)) if nb else pos[n["id"]][1])
                # keep group members adjacent: group centroid as primary key
                groups = {}
                for n in layer:
                    groups.setdefault(n.get("group") or "", []).append(n)
                gorder = {}
                for gi, (g, members) in enumerate(groups.items()):
                    avg = sum(bary[layer.index(m)] for m in members) / len(members)
                    gorder[g] = avg
                paired = sorted(zip(layer, bary), key=lambda nb: (round(gorder.get(nb[0].get("group") or "", 0), 3), nb[1]))
                layers[k] = [p[0] for p in paired]
                for j, n in enumerate(layers[k]):
                    pos[n["id"]] = (k, j)

        # column widths
        col_w = {k: max(n["w"] for n in layers[k]) for k in order_keys}
        col_h = {k: sum(n["h"] for n in layers[k]) + self.node_gap * (len(layers[k]) - 1) for k in order_keys}
        max_cols = max(1, int((avail + self.rank_gap) // (max(col_w.values()) + self.rank_gap)))
        is_path = _is_simple_path(ids, [(s, t) for s, t, _ in edges])

        n_layers = len(order_keys)
        rows = max(1, int(math.ceil(n_layers / max_cols)))
        cols = max(1, int(math.ceil(n_layers / rows)))
        row_h = max(col_h.values()) + 2 * self.node_gap
        row_widths = []
        for r in range(rows):
            chunk = order_keys[r * cols:(r + 1) * cols]
            row_w = sum(col_w[k] for k in chunk) + self.rank_gap * (len(chunk) - 1) if chunk else 0
            row_widths.append(row_w)
            x = 0.0
            for k in chunk:
                y = r * row_h + (row_h - 2 * self.node_gap - col_h[k]) / 2 + self.node_gap / 2
                for n in layers[k]:
                    n["x"] = x + (col_w[k] - n["w"]) / 2
                    n["y"] = y
                    y += n["h"] + self.node_gap
                x += col_w[k] + self.rank_gap
        total_w = max(row_widths) if row_widths else 0
        height = rows * row_h - self.node_gap

        info = {"layers": n_layers, "max_cols": max_cols, "is_simple_path": is_path,
                "rows": rows, "total_w": total_w, "total_h": height, "rank": rank,
                "layer_keys": order_keys, "wrapped": rows > 1}
        if rows > 1:
            self.warnings.append(
                "Diagram wrapped into %d rows (%d columns per row) so labels keep print size." % (rows, cols))
        if direction == "TB" and rows == 1:
            # transpose LR result into a top-to-bottom stack
            for n in nodes:
                n["x"], n["y"] = n["y"], n["x"]
                n["w"], n["h"] = n["h"], n["w"]
            info["transposed"] = True
        return ({n["id"]: (n["x"], n["y"]) for n in nodes}, info)

    def _serpentine_positions(self, nodes, rels, avail, info, mode):
        edges = [(r["source"], r["target"]) for r in rels]
        order_ids = _path_order([n["id"] for n in nodes], edges)
        by_id = {n["id"]: n for n in nodes}
        seq = [by_id[i] for i in order_ids if i in by_id]
        max_node_w = max(n["w"] for n in seq)
        col_gap = self.rank_gap
        cols = max(1, int((avail + col_gap) // (max_node_w + col_gap)))
        cols = min(cols, len(seq))
        rows = int(math.ceil(len(seq) / cols))
        row_h = max(n["h"] for n in seq) + self.node_gap
        for i, n in enumerate(seq):
            r = i // cols
            c = i % cols
            if r % 2 == 1:
                c = cols - 1 - c
            n["x"] = c * (max_node_w + col_gap)
            n["y"] = r * (row_h + 14)
        info.update({"rows": rows, "max_cols": cols})
        return ({n["id"]: (n["x"], n["y"]) for n in nodes}, info)

    # -- panels ----------------------------------------------------------- #
    def layout_panels(self):
        entities = self.ir["entities"]
        panel_ids = [p["id"] for p in self.ir.get("panels", [])]
        for e in entities:
            if e.get("panel") and e["panel"] not in panel_ids:
                panel_ids.append(e["panel"])
        grouped = {pid: [e for e in entities if (e.get("panel") or (panel_ids[0] if panel_ids else None)) == pid]
                   for pid in panel_ids}
        if not panel_ids:
            return self.layout_single(self.ir["layout"].get("mode", "layered"))

        prims, gboxes, edge_geo, node_geo = [], {}, {}, {}
        title_h = self._title_height() if self.ir.get("title") else 0.0
        if self.ir.get("title"):
            prims += self._title_block(0, 0, self.ir["title"], self.ir.get("subtitle", ""))
        x_cursor, y_cursor = 0.0, title_h
        max_w = self.target_width_px() - 2 * self.margin
        columns = int(self.ir["layout"].get("columns") or min(3, max(1, len(panel_ids))))

        metrics = []
        for pid in panel_ids:
            sub_entities = grouped.get(pid, [])
            sub_rels = [r for r in self.ir["relations"]
                        if r["source"] in {e["id"] for e in sub_entities} and r["target"] in {e["id"] for e in sub_entities}]
            sub = self.layout_single("layered", origin=(0, 0), entities=sub_entities,
                                     relations=sub_rels, title=False, legend=False, center=False)
            pinfo = next((p for p in self.ir["panels"] if p["id"] == pid), {"id": pid, "title": ""})
            pw = sub["metrics"]["content_w"] + 8
            ph = sub["metrics"]["content_h"] + 26
            metrics.append((pid, pinfo, sub, pw, ph))

        row_h = max([m[4] for m in metrics] + [0])
        col_w = max([m[3] for m in metrics] + [0])
        for i, (pid, pinfo, sub, pw, ph) in enumerate(metrics):
            r, c = i // columns, i % columns
            if c == 0 and r > 0:
                y_cursor += row_h + self.panel_gap
                x_cursor = 0.0
            ox = self.margin + c * (col_w + self.panel_gap)
            ox = min(ox, max_w - pw) if max_w > pw else ox
            oy = y_cursor
            label = pinfo.get("id") or pid
            cap = pinfo.get("title") or ""
            prims.append(rect("panel", ox, oy, pw, ph, "#FFFFFF", "#BFBFBF", 0.7, rx=4,
                              eid="panel-%s-box" % util.safe_id(pid), meta={"panel": pid}))
            prims.append(text("panel-title", ox + 9, oy + 16, label, self.base * 1.05, "bold",
                              anchor="start", eid="panel-%s-label" % util.safe_id(pid)))
            if cap:
                prims.append(text("panel-title", ox + 9 + self.tw(label, self.base * 1.05, "bold") + 6,
                                  oy + 16, cap, self.base * 0.92, "normal", anchor="start",
                                  fill="#333333", eid="panel-%s-caption" % util.safe_id(pid)))
            prims += self._shift(sub["primitives"], ox + 8, oy + 24)
            for k, v in sub.get("nodes", {}).items():
                node_geo[k] = {"x": v["x"] + ox + 8, "y": v["y"] + oy + 24,
                               "w": v["w"], "h": v["h"], "shape": v["shape"]}
            for k, v in sub.get("edges", {}).items():
                edge_geo[k] = {"src": v["src"], "tgt": v["tgt"],
                               "points": [(p[0] + ox + 8, p[1] + oy + 24) for p in v["points"]],
                               "type": v.get("type")}
            for k, v in sub.get("groups", {}).items():
                gboxes[k] = {"x": v["x"] + ox + 8, "y": v["y"] + oy + 24, "w": v["w"], "h": v["h"],
                             "members": v.get("members", []), "label": v.get("label", "")}
            x_cursor = ox + pw + self.panel_gap

        content_w = max([self.margin] + [g["x"] + g["w"] for g in node_geo.values()] + [24])
        content_h = y_cursor + row_h + self.margin
        # account for legend of the whole figure
        legend_prim, legend_box = self._legend(self.ir["entities"])
        if legend_prim:
            prims += self._shift(legend_prim, 0, content_h + 4)
            content_h += legend_box[3] + 12
        ex, ey = self._extent(prims)
        content_w = max(content_w + self.margin, ex)
        content_h = max(content_h, ey + 4)
        scene = self._scene(prims, content_w, content_h, origin=(0, 0))
        scene["edges"] = edge_geo
        scene["nodes"] = node_geo
        scene["groups"] = gboxes
        return scene

    # ================================================================== #
    # Chart
    # ================================================================== #
    def layout_chart(self):
        datasets = [d for d in self.ir["datasets"] if not d.get("error") and d.get("series")]
        prims = []
        y_cursor = 0.0
        width_target = self.target_width_px()
        if self.ir.get("title"):
            prims += self._title_block(0, 0, self.ir["title"], self.ir.get("subtitle", ""))
            y_cursor += self._title_height()

        if not datasets:
            return self.empty_scene("Dataset could not be loaded; nothing to plot")

        # one horizontal band per dataset
        self._chart_maps = {}
        for di, ds in enumerate(datasets):
            block, h, cmap = self._chart_block(ds, width_target, top=y_cursor)
            prims += block
            y_cursor += h + 12
            if cmap:
                self._chart_maps[ds["id"]] = cmap

        content_h = y_cursor + self._legend_height_for(datasets) + self.margin
        content_w = width_target
        legend_prim, legend_box = self._legend(self.ir["entities"], datasets=datasets)
        if legend_prim:
            prims += self._shift(legend_prim, 0, y_cursor + 2)
            content_h = max(content_h, y_cursor + 2 + legend_box[3] + self.margin)
        foot, fh = self._footnote()
        if foot:
            prims += self._shift(foot, 0, content_h)
            content_h += fh + 6
        ex, ey = self._extent(prims)
        content_w = max(content_w, ex + self.margin)
        content_h = max(content_h, ey + 4)
        scene = self._scene(prims, content_w, content_h, origin=(0, 0))
        scene["edges"] = {}
        scene["nodes"] = {}
        scene["groups"] = {}
        scene["charts"] = [{"dataset": d["id"], "chart": d.get("chart", "bar"),
                            "categories": d["categories"],
                            "series": [s["key"] for s in d["series"]],
                            "values": d["values"],
                            "mapping": self._chart_maps.get(d["id"])} for d in datasets]
        return scene

    def _chart_block(self, ds, width, top=0.0):
        left = self.margin + 46
        right = width - self.margin - 8
        plot_w = max(80.0, right - left)
        cats = ds["categories"]
        series = ds["series"]
        vals = ds["values"]
        chart = (ds.get("chart") or "bar").lower()
        n = max(1, len(cats))
        n_ser = max(1, len(series))
        title_h = 0.0
        prims = []
        if ds.get("title"):
            tlines = self.wrap(ds["title"], width - 2 * self.margin, self.base * 1.02, "bold", max_lines=2)
            prims.append(text("chart-title", self.margin, top + self.base * 1.1, tlines,
                              self.base * 1.02, "bold", anchor="start",
                              eid="chart-%s-title" % ds["id"], meta={"dataset": ds["id"]}))
            title_h = len(tlines) * self.lh(self.base * 1.02) + 4

        finite = [v for s in series for v in vals[s["key"]]
                  if isinstance(v, (int, float)) and math.isfinite(v)]
        vmin = min(finite + [0.0])
        vmax = max(finite + [0.0])
        if abs(vmax - vmin) < 1e-12:
            vmax = vmin + 1.0
        # leave headroom so value labels above the tallest bar stay inside the plot
        head = (vmax - vmin) * 0.08
        lo, hi, step = _nice_range(vmin, vmax + head if vmax > 0 else vmax, 5)

        plot_h = min(320.0, max(150.0, plot_w * 0.46))
        axis_y = top + title_h + 18 + plot_h
        plot_top = axis_y - plot_h

        def y_of(v):
            return axis_y - plot_h * ((v - lo) / (hi - lo))

        zero_y = y_of(0.0)

        # grid + y ticks
        tick = lo
        n_ticks = 0
        while tick <= hi + 1e-9 and n_ticks < 24:
            y = y_of(tick)
            prims.append(line("chart-grid", left, y, right, y, "#E3E3E3", 0.7,
                              dash=None if abs(tick) < 1e-9 else "3 3"))
            prims.append(text("chart-tick", left - 6, y + self.base * 0.32,
                              self._fmt_tick(tick, step), self.base * 0.85, anchor="end",
                              fill="#333333"))
            tick += step
            n_ticks += 1
        prims.append(line("chart-axis", left, plot_top, left, axis_y, "#333333", 1.0))
        ylab = ds.get("y_label") or ""
        if ylab:
            prims.append(text("chart-axis-title", left - 40, plot_top - 5, ylab, self.base * 0.9,
                              anchor="start", fill="#1A1A1A", eid="chart-%s-ytitle" % ds["id"]))

        # numeric x axis when every category parses as a number
        numeric_x = []
        for c in cats:
            try:
                numeric_x.append(float(str(c).replace(",", ".")))
            except ValueError:
                numeric_x = []
                break
        slot = plot_w / n
        if numeric_x and len(numeric_x) > 1 and max(numeric_x) > min(numeric_x):
            xlo, xhi = min(numeric_x), max(numeric_x)

            def x_of(ci):
                return left + plot_w * ((numeric_x[ci] - xlo) / (xhi - xlo))
        else:
            def x_of(ci):
                return left + slot * ci + slot / 2

        # x labels stay inside their own slot, so neighbouring categories cannot
        # run into each other; the font steps down before a third line is added
        for ci, cat in enumerate(cats):
            cx = x_of(ci)
            usable = max(24.0, slot * 0.92)
            size = self.base * 0.85
            lines = self.wrap(cat, usable, size, "normal", max_lines=3)
            for smaller in (self.base * 0.78, self.base * 0.72):
                if max(self.tw(l, size) for l in lines) <= usable:
                    break
                size = smaller
                lines = self.wrap(cat, usable, size, "normal", max_lines=4)
            ty = axis_y + self.base * 1.15
            for li, l in enumerate(lines):
                prims.append(text("chart-tick", cx, ty + li * self.lh(size), l,
                                  size, anchor="middle", fill="#222222",
                                  eid="chart-%s-cat-%d-line%d" % (ds["id"], ci + 1, li + 1),
                                  meta={"dataset": ds["id"], "category": cat, "row": ci + 1,
                                        "column": ds.get("category_column") or ""}))

        group_w = slot * 0.68
        bar_w = max(4.0, (group_w - 2) / n_ser)
        show_vals = ds.get("show_values", True) and (
            (chart == "bar" and n * n_ser <= 18) or (chart != "bar" and ds.get("show_values") and n * n_ser <= 12))

        for si, s in enumerate(series):
            color = self.palette.get(s["color"], s["color"])
            pts = []
            line_prims, point_prims = [], []
            for ci in range(n):
                v = vals[s["key"]][ci] if ci < len(vals[s["key"]]) else None
                if v is None or not isinstance(v, (int, float)) or not math.isfinite(v):
                    pts.append(None)
                    continue
                cx = x_of(ci)
                err = (s.get("errors") or [None] * n)[ci] if s.get("errors") else None
                if chart == "bar":
                    x = cx - group_w / 2 + si * bar_w + bar_w * 0.08
                    w = bar_w * 0.84
                    y_top, y_bot = y_of(v), zero_y
                    y = min(y_top, y_bot)
                    h = max(0.9, abs(y_bot - y_top))
                    prims.append(rect("chart-bar", x, y, w, h, color, darken(color, 0.25), 0.6,
                                      rx=1.2, eid="chart-%s-bar-%d-%d" % (ds["id"], ci + 1, si + 1),
                                      meta={"dataset": ds["id"], "category": cats[ci], "series": s["key"],
                                            "value": v, "row": ci + 1, "column": s["key"],
                                            "unit": s.get("unit", "")}))
                    # a value label clears the error bar, not just the bar top,
                    # and stays inside the plotting area
                    size_v = self.base * 0.72
                    vlabel = self._fmt_val(v, s.get("unit", ""))
                    if v >= 0:
                        ty = (y_of(v + abs(err)) if err else y_top) - 4.0
                    else:
                        ty = (y_of(v - abs(err)) if err else y_top) + self.base * 0.85
                    tx, anchor = x + w / 2, "middle"
                    top_lim, bot_lim = plot_top + 2, plot_top + plot_h - 2
                    if ty > bot_lim or ty < top_lim:
                        tw_v = self.tw(vlabel, size_v)
                        tx = x + w + tw_v / 2 + 4
                        ty = min(max(ty, top_lim + size_v), bot_lim)
                        anchor = "start"
                    if show_vals:
                        prims.append(text("chart-value", tx, ty, vlabel, size_v,
                                          anchor=anchor, fill="#333333",
                                          eid="chart-%s-val-%d-%d" % (ds["id"], ci + 1, si + 1),
                                          meta={"dataset": ds["id"], "category": cats[ci], "series": s["key"],
                                                "value": v, "row": ci + 1, "column": s["key"],
                                                "unit": s.get("unit", "")}))
                    pts.append((x + w / 2, y_top))
                else:
                    # line / scatter share the point geometry
                    y = y_of(v)
                    pts.append((cx, y))
                    point_prims.append(ellipse(
                        "chart-point", cx, y, 3.0, 3.0,
                        "#FFFFFF" if chart == "line" else color, color, 0.9,
                        eid="chart-%s-pt-%d-%d" % (ds["id"], ci + 1, si + 1),
                        meta={"dataset": ds["id"], "category": cats[ci], "series": s["key"],
                              "value": v, "row": ci + 1, "column": s["key"],
                              "unit": s.get("unit", "")}))
                    if show_vals:
                        point_prims.append(text("chart-value", cx, y - 6,
                                                self._fmt_val(v, s.get("unit", "")), self.base * 0.72,
                                                anchor="middle", fill="#333333",
                                                eid="chart-%s-val-%d-%d" % (ds["id"], ci + 1, si + 1),
                                                meta={"dataset": ds["id"], "category": cats[ci],
                                                      "series": s["key"], "value": v, "row": ci + 1,
                                                      "column": s["key"], "unit": s.get("unit", "")}))
                if err:
                    ey1, ey2 = y_of(v - abs(err)), y_of(v + abs(err))
                    target = prims if chart == "bar" else point_prims
                    target.append(line("chart-error", cx, ey1, cx, ey2, "#222222", 0.9,
                                       eid="chart-%s-err-%d-%d" % (ds["id"], ci + 1, si + 1),
                                       meta={"dataset": ds["id"], "category": cats[ci], "series": s["key"],
                                             "error": err, "row": ci + 1, "column": s["key"]}))
                    for k, yy in enumerate((ey1, ey2)):
                        target.append(line("chart-error", cx - 3, yy, cx + 3, yy, "#222222", 0.9,
                                           eid="chart-%s-errcap-%d-%d-%d" % (ds["id"], ci + 1, si + 1, k + 1)))
            if chart == "line":
                run = []
                for p in pts + [None]:
                    if p is None:
                        if len(run) > 1:
                            line_prims.append(path(
                                "chart-line", [("M", run[0][0], run[0][1])] +
                                [("L", px, py) for px, py in run[1:]],
                                stroke=color, sw=1.6, eid="chart-%s-line-%d" % (ds["id"], si + 1),
                                meta={"dataset": ds["id"], "series": s["key"]}))
                        run = []
                    else:
                        run.append(p)
            prims.extend(line_prims)
            prims.extend(point_prims)

        # x axis line at the zero level (falls back to the bottom when the
        # domain is entirely positive, which keeps classic bar charts unchanged)
        axis_line_y = zero_y if lo < 0 < hi or (lo <= 0 <= hi) else axis_y
        prims.append(line("chart-axis", left, axis_line_y, right, axis_line_y, "#333333", 1.0))
        catlab = ds.get("category_column_label") or ""
        if catlab:
            prims.append(text("chart-axis-title", left + plot_w / 2,
                              axis_y + self.base * 1.15 + 3 * self.lh(self.base * 0.85) + 4,
                              catlab, self.base * 0.9, anchor="middle", fill="#1A1A1A"))
        height = title_h + 18 + plot_h + self.base * 1.15 + 3 * self.lh(self.base * 0.85) + 10
        cmap = {"chart": chart, "lo": lo, "hi": hi, "plot_top": round(plot_top, 2),
                "plot_h": round(plot_h, 2), "zero_y": round(zero_y, 2), "axis_y": round(axis_y, 2),
                "left": left, "right": right}
        return prims, height, cmap

    @staticmethod
    def _fmt_tick(v, step):
        if step >= 1:
            return "%d" % round(v)
        digits = max(1, min(4, int(math.ceil(-math.log10(step))) + 1))
        return ("%.*f" % (digits, v)).rstrip("0").rstrip(".")

    def _fmt_val(self, v, unit):
        s = util.fmt_number(v)
        return s

    # ================================================================== #
    # Edges
    # ================================================================== #
    def _relations(self, nodes, rels):
        by_id = {n["id"]: n for n in nodes}
        prims, geo = [], {}
        pair_count = {}
        incoming, outgoing = {}, {}
        for r in rels:
            incoming.setdefault(r["target"], []).append(r["id"])
            outgoing.setdefault(r["source"], []).append(r["id"])

        def offsets(table, node_lookup):
            m = {}
            for nid, ids in table.items():
                node = node_lookup.get(nid)
                if not node:
                    continue
                n = len(ids)
                span = min(node["h"] * 0.5, 9.0 * (n - 1))
                for i, rid in enumerate(ids):
                    m[rid] = (-span / 2 + span * i / (n - 1)) if n > 1 else 0.0
            return m

        off_in = offsets(incoming, by_id)
        off_out = offsets(outgoing, by_id)
        node_boxes = [(nd["x"], nd["y"], nd["w"], nd["h"]) for nd in by_id.values()]
        taken_labels = []

        for r in rels:
            s, t = r["source"], r["target"]
            if s not in by_id or t not in by_id:
                continue
            key = tuple(sorted((s, t)))
            pair_count[key] = pair_count.get(key, 0) + 1
            idx = pair_count[key] - 1
            pol = self.styles["relation_policy"].get(r["type"], irmod.RELATION_POLICY.get(r["type"], {}))
            color = "#333333"
            if r["type"] == "uncertain" or r.get("confidence") in ("unsupported", "unknown"):
                color = "#6E6E6E"
            elif r["type"] == "inhibition":
                color = "#1A1A1A"
            width = self.sw * (1.0 if r["type"] not in ("feedback", "uncertain") else 0.95)
            pts = self._route(by_id[s], by_id[t], r, idx,
                              off_out.get(r["id"], 0.0), off_in.get(r["id"], 0.0))
            dash = pol.get("dash")
            if r.get("confidence") in ("uncertain", "unsupported") and not dash:
                dash = "2 3"
            prims.append(path("relation", [("M", pts[0][0], pts[0][1])] +
                              [("L", p[0], p[1]) for p in pts[1:]],
                              stroke=color, sw=width, dash=dash, linecap="round", linejoin="round",
                              eid="rel-%s-path" % util.safe_id(r["id"]),
                              meta={"relation_id": r["id"], "type": r["type"], "evidence": r.get("evidence", [])}))
            prims += self._arrow_head(pts, pol, color, r, width)
            label = r.get("label") or ""
            if not label and r["type"] in ("activation", "inhibition") and r.get("confidence") == "supported":
                label = ""
            if label:
                placement = self._place_edge_label(
                    pts, label, taken_labels, node_boxes,
                    boxes=((by_id[s]["x"], by_id[s]["y"], by_id[s]["w"], by_id[s]["h"]),
                           (by_id[t]["x"], by_id[t]["y"], by_id[t]["w"], by_id[t]["h"])))
                _score, lines, lx, ly, tw, th, box = placement
                taken_labels.append(box)
                prims.append(rect("edge-label-bg", box[0], box[1], box[2], box[3], "#FFFFFF",
                                  "none", 0, rx=2,
                                  eid="rel-%s-label-bg" % util.safe_id(r["id"])))
                prims.append(text("edge-label", lx, ly + self.base * 0.28, lines, self.base * 0.78,
                                  anchor="middle", fill=color,
                                  eid="rel-%s-label" % util.safe_id(r["id"])))
            geo[r["id"]] = {"src": s, "tgt": t, "points": pts, "type": r["type"]}
        return prims, geo

    def _route(self, a, b, r, idx=0, dy_a=0.0, dy_b=0.0):
        ax, ay = a["x"], a["y"]
        bx, by = b["x"], b["y"]
        aw, ah = a["w"], a["h"]
        bw, bh = b["w"], b["h"]
        acx, acy = ax + aw / 2, ay + ah / 2
        bcx, bcy = bx + bw / 2, by + bh / 2
        acy += dy_a
        bcy += dy_b
        obstacles = [n for n in self.nodes if n["id"] not in (a["id"], b["id"])]
        boxes = [(n["x"], n["y"], n["w"], n["h"]) for n in obstacles]

        def clear(pts):
            for p1, p2 in zip(pts, pts[1:]):
                for box in boxes:
                    if util.segment_intersects_bbox(p1, p2, box, pad=2.0):
                        return False
            return True

        def score(pts):
            n = 0
            for p1, p2 in zip(pts, pts[1:]):
                for box in boxes:
                    if util.segment_intersects_bbox(p1, p2, box, pad=2.0):
                        n += 1
            return n

        if r["source"] == r["target"]:
            return [(acx - 10, ay), (acx - 22, ay - 16), (acx + 22, ay - 16), (acx + 10, ay)]

        candidates = []
        same_row = abs(acy - bcy) < 8
        if same_row and (bx >= ax + aw or bx + bw <= ax):
            if bx >= ax + aw:
                candidates.append([(ax + aw, acy), (bx, bcy)])
            else:
                candidates.append([(ax, acy), (bx + bw, bcy)])

        if by > ay + ah + 4 and (bx + bw <= ax + 2 or abs(acx - bcx) < max(aw, bw) * 0.55):
            gap_y = max(ay + ah + 10, by - 15)
            candidates.append([(acx, ay + ah), (acx, gap_y), (bcx, gap_y), (bcx, by)])

        back = r["type"] in ("feedback",) or (bx + bw <= ax + 1 and r["type"] != "sequence")
        same_col = abs(acx - bcx) < max(aw, bw) * 0.55
        if back:
            top = min(ay, by) - 20 - 6 * idx
            candidates.append([(acx, ay), (acx, top), (bcx, top), (bcx, by)])
            bottom = max(ay + ah, by + bh) + 18 + 6 * idx
            candidates.append([(acx, ay + ah), (acx, bottom), (bcx, bottom), (bcx, by + bh)])
        elif same_col and abs(acy - bcy) > 1:
            if bcy > acy:
                my = (ay + ah + by) / 2
                candidates.append([(acx, ay + ah), (acx, my), (bcx, my), (bcx, by)])
            else:
                my = (ay + by + bh) / 2
                candidates.append([(acx, ay), (acx, my), (bcx, my), (bcx, by + bh)])
        elif bx >= ax + aw - 1:
            sy = acy + (idx % 3 - 1) * 3
            ty = bcy + (idx % 3 - 1) * 3
            x1, y1 = ax + aw, sy
            x2, y2 = bx, ty
            if abs(y1 - y2) < 1.5:
                candidates.append([(x1, y1), (x2, y2)])
            else:
                midx = (x1 + x2) / 2
                candidates.append([(x1, y1), (midx, y1), (midx, y2), (x2, y2)])

        # channel detours: stay inside the free band above/below the source row
        left_to_right = bx > ax
        sx = ax + aw if left_to_right else ax
        tx = bx if left_to_right else bx + bw
        c1 = sx + (9 if left_to_right else -9)
        c2 = tx - (9 if left_to_right else -9)
        band = [n for n in self.nodes if abs((n["y"] + n["h"] / 2) - acy) < 34]
        if band:
            y_low = max(n["y"] + n["h"] for n in band) + 13
            y_high = min(n["y"] for n in band) - 13
            for y_ch in (y_low, y_high):
                candidates.append([(sx, acy), (c1, acy), (c1, y_ch), (c2, y_ch), (c2, bcy), (tx, bcy)])

        # global corridors
        if obstacles:
            y_low = max(n["y"] + n["h"] for n in self.nodes) + 16
            y_high = min(n["y"] for n in self.nodes) - 16
            candidates.append([(acx, ay + ah), (acx, y_low), (bcx, y_low), (bcx, by + bh)])
            candidates.append([(acx, ay), (acx, y_high), (bcx, y_high), (bcx, by)])

        for pts in candidates:
            if clear(pts):
                return pts
        best = min(candidates, key=score) if candidates else [(acx, ay), (acx, by)]
        sc = score(best)
        if sc:
            self.warnings.append("Edge %s-%s crosses %d node(s); no collision-free channel was found."
                                 % (r["source"], r["target"], sc))
        return best

    def _arrow_head(self, pts, pol, color, r, width):
        kind = pol.get("marker") or "none"
        if kind in (None, "none"):
            return []
        (x1, y1), (x2, y2) = pts[-2], pts[-1]
        ang = math.atan2(y2 - y1, x2 - x1)
        ux, uy = math.cos(ang), math.sin(ang)
        px, py = -uy, ux
        out = []
        if kind == "arrow":
            L, W = 8.5, 3.6
            p = [(x2, y2), (x2 - L * ux + W * px, y2 - L * uy + W * py),
                 (x2 - L * ux - W * px, y2 - L * uy - W * py)]
            out.append(poly("arrowhead", p, color, color, 0.6,
                            eid="rel-%s-arrow" % util.safe_id(r["id"])))
        elif kind == "tbar":
            L = 9.0
            cx, cy = x2 - 1.0 * ux, y2 - 1.0 * uy
            out.append(line("arrowhead", cx + L / 2 * px, cy + L / 2 * py,
                            cx - L / 2 * px, cy - L / 2 * py, color, max(1.6, width * 1.5),
                            eid="rel-%s-tbar" % util.safe_id(r["id"])))
        elif kind == "diamond":
            L, W = 9.0, 3.2
            p = [(x2, y2), (x2 - L / 2 * ux + W * px, y2 - L / 2 * uy + W * py),
                 (x2 - L * ux, y2 - L * uy), (x2 - L / 2 * ux - W * px, y2 - L / 2 * uy - W * py)]
            out.append(poly("arrowhead", p, "#FFFFFF", color, 0.9,
                            eid="rel-%s-diamond" % util.safe_id(r["id"])))
        elif kind == "openarrow":
            L, W = 8.0, 4.2
            out.append(path("arrowhead", [("M", x2 - L * ux + W * px, y2 - L * uy + W * py), ("L", x2, y2),
                                          ("L", x2 - L * ux - W * px, y2 - L * uy - W * py)],
                            stroke=color, sw=max(1.0, width), linecap="round",
                            eid="rel-%s-open" % util.safe_id(r["id"])))
        elif kind == "question":
            out.append(text("arrowhead", x2 - 10 * ux, y2 - 8 * uy - 2, "?", self.base * 0.95,
                            "bold", anchor="middle", fill=color,
                            eid="rel-%s-q" % util.safe_id(r["id"])))
        return out

    def _point_along(self, pts, frac):
        """Point at a fraction of the polyline's length."""
        if len(pts) < 2:
            return pts[0]
        segs, total = [], 0.0
        for i in range(len(pts) - 1):
            dx = pts[i + 1][0] - pts[i][0]
            dy = pts[i + 1][1] - pts[i][1]
            L = math.hypot(dx, dy)
            segs.append(L)
            total += L
        want = total * frac
        acc = 0.0
        for i, L in enumerate(segs):
            if acc + L >= want and L > 1e-6:
                t = (want - acc) / L
                return (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t,
                        pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t)
            acc += L
        return pts[len(pts) // 2]

    def _label_cost(self, box, nodes, taken):
        """Penalty for a label box: nodes hurt most, other labels next."""
        x, y, w, h = box
        cost = 0.0
        for nx, ny, nw, nh in nodes:
            if x < nx + nw and x + w > nx and y < ny + nh and y + h > ny:
                cost += 100.0
        for tx, ty, tw2, th2 in taken:
            if x < tx + tw2 and x + w > tx and y < ty + th2 and y + h > ty:
                cost += 60.0
        return cost

    def _place_edge_label(self, pts, label, taken, nodes, boxes=None):
        """Choose a position and wrapping for an edge label.

        The midpoint is tried first; when it collides the label slides along the
        edge and steps off it perpendicular, and wraps to two lines if the text
        itself is too wide for the channel.  If every position on the edge hits a
        node, the label moves just above the row it belongs to.
        """
        options = [[label]]
        if self.tw(label, self.base * 0.78) > 150:
            words = label.split()
            if len(words) > 1:
                mid = len(words) // 2
                options.append([" ".join(words[:mid]), " ".join(words[mid:])])
        best = None
        for lines in options:
            tw = max(self.tw(part, self.base * 0.78) for part in lines)
            th = self.base * 1.05 + (len(lines) - 1) * self.base * 0.95
            for frac in (0.5, 0.42, 0.58, 0.34, 0.66):
                px, py = self._point_along(pts, frac)
                for dy in (0.0, -th * 0.75, th * 0.75, -th * 1.25, th * 1.25):
                    box = (px - tw / 2 - 2.5, py + dy - self.base * 0.62, tw + 5, th)
                    score = self._label_cost(box, nodes, taken) + abs(frac - 0.5) * 3 + abs(dy) * 0.06
                    if best is None or score < best[0]:
                        best = (score, lines, px, py + dy, tw, th, box)
        if best is not None and best[0] >= 100 and boxes:
            score, lines, _px, _py, tw, th, _box = best
            (ax, ay, aw, ah), (bx, by, bw, bh) = boxes
            for level in (0.9, 2.0, 3.1):
                cx = (ax + aw / 2 + bx + bw / 2) / 2
                ty = min(ay, by) - th * level
                box = (cx - tw / 2 - 2.5, ty - self.base * 0.62, tw + 5, th)
                alt = self._label_cost(box, nodes, taken) + 6 + level * 2
                if alt < score:
                    best = (alt, lines, cx, ty, tw, th, box)
                    score = alt
        return best

    def _midpoint(pts):
        if len(pts) < 2:
            return pts[0]
        segs = []
        total = 0.0
        for i in range(len(pts) - 1):
            dx = pts[i + 1][0] - pts[i][0]
            dy = pts[i + 1][1] - pts[i][1]
            L = math.hypot(dx, dy)
            segs.append(L)
            total += L
        half = total / 2
        acc = 0.0
        for i, L in enumerate(segs):
            if acc + L >= half and L > 1e-6:
                t = (half - acc) / L
                return (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t,
                        pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t)
            acc += L
        return pts[len(pts) // 2]

    # ================================================================== #
    # Nodes, groups, title, legend, footnote
    # ================================================================== #
    def _node_primitives(self, n):
        prims = []
        meta = {"entity_id": n["id"], "category": n["category"], "evidence": n.get("evidence", []),
                "confidence": n.get("confidence")}
        eid = "ent-%s" % util.safe_id(n["id"])
        stroke = n["stroke"]
        dash = None
        if n.get("confidence") in ("inferred", "unsupported", "unknown", "conflict"):
            dash = "4 3"
            stroke = darken(stroke, 0.1)
        prims += shape_primitives("entity", n["shape"], n["x"], n["y"], n["w"], n["h"],
                                  n["fill"], stroke, self.sw, eid, meta, dash=dash)
        # label
        size = self.base
        lh = self.lh(size)
        note_size = max(self.min_font * 0.92, size * 0.83)
        nlines = n["note_lines"]
        total_h = len(n["label_lines"]) * lh + len(nlines) * self.lh(note_size)
        top = n["y"] + (n["h"] - total_h) / 2 + size * 0.82
        prims.append(text("entity-label", n["x"] + n["w"] / 2, top, n["label_lines"], size, "bold",
                          anchor="middle", fill="#1A1A1A", eid=eid + "-label", meta=meta))
        if nlines:
            prims.append(text("entity-note", n["x"] + n["w"] / 2,
                              top + len(n["label_lines"]) * lh + note_size * 0.15,
                              nlines, note_size, "normal", anchor="middle", fill="#3A3A3A",
                              eid=eid + "-note", meta=meta))
        if n.get("confidence") in ("inferred", "unsupported", "unknown", "conflict"):
            bx, by = n["x"] + n["w"] - 6, n["y"] + 6
            prims.append(ellipse("badge", bx, by, 6.5, 6.5, "#FFFFFF", "#666666", 0.7,
                                 eid=eid + "-badge"))
            prims.append(text("badge", bx, by + 3.0, "?", size * 0.72, "bold", anchor="middle",
                              fill="#444444", eid=eid + "-badge-text"))
        return prims

    def _has_compartments(self):
        groups = self.ir.get("groups") or []
        comps = [g for g in groups if g.get("type") == "compartment"]
        if len(comps) < 2:
            return False
        ids = {g["id"] for g in comps}
        assigned = [e for e in self.ir.get("entities", []) if e.get("group") in ids]
        return len(assigned) >= max(3, int(0.6 * len(self.ir.get("entities", []))))

    def _band_positions(self, entities, draw_rels, avail, ox, oy):
        """Horizontal compartment lanes, members ordered by the pathway ranking.

        Compartments come from the spec (their order is the reading order), so
        the drawing never invents a membrane or a nucleus that the material does
        not name.  Nodes keep their measured size; a lane wraps into several
        sub-rows when it is too wide.
        """
        ranks = _rank_nodes([n["id"] for n in entities],
                            [(r["source"], r["target"]) for r in draw_rels])
        comps = [g for g in self.ir.get("groups", []) if g.get("type") == "compartment"]
        comp_ids = [g["id"] for g in comps]
        members = {cid: [] for cid in comp_ids}
        loose = []
        index = {n["id"]: i for i, n in enumerate(entities)}
        for n in entities:
            gid = n.get("group")
            if gid in members:
                members[gid].append(n)
            else:
                loose.append(n)

        band_w = avail
        prims, boxes = [], {}
        y = oy + self.margin
        max_h = max(n["h"] for n in entities)
        lane_pad = 12.0
        # keep room for edge labels between neighbours inside a lane
        self.node_gap = max(self.node_gap, 38.0)
        # A node without a declared compartment joins the compartment of most of
        # its neighbours, so it is not exiled to an "Other" lane.
        if loose:
            votes = {}
            for n in loose:
                for r in draw_rels:
                    other = None
                    if r["source"] == n["id"]:
                        other = r["target"]
                    elif r["target"] == n["id"]:
                        other = r["source"]
                    gid = next((m.get("group") for m in entities if m["id"] == other), None)
                    if gid in members:
                        votes[gid] = votes.get(gid, 0) + 1
            if votes:
                best = max(votes, key=lambda k: votes[k])
                members[best].extend(loose)
                for n in loose:
                    n["group"] = best
                loose = []

        bands = [(cid, next(g for g in comps if g["id"] == cid)) for cid in comp_ids]
        if loose:
            bands.append(("__unassigned", {"id": "__unassigned", "label": "Other", "type": "compartment"}))

        for cid, g in bands:
            group_nodes = members.get(cid, []) if cid in members else loose
            if not group_nodes:
                continue
            group_nodes.sort(key=lambda n: (ranks.get(n["id"], 10 ** 6), index[n["id"]]))
            rows, cur, cursor = [], [], self.margin + lane_pad
            for n in group_nodes:
                if cur and cursor + n["w"] > self.margin + band_w - lane_pad:
                    rows.append(cur)
                    cur, cursor = [], self.margin + lane_pad
                cur.append(n)
                cursor += n["w"] + self.node_gap
            if cur:
                rows.append(cur)

            header = self.base * 0.95 + 8
            row_h = max_h + 20
            band_h = header + len(rows) * row_h + 8
            prims.append(rect("group", self.margin, y, band_w, band_h, "#F4F7FA", "#B9C2C9", 0.8,
                              rx=10, dash="7 4", eid="grp-%s-box" % util.safe_id(cid),
                              meta={"group_id": cid, "members": [n["id"] for n in group_nodes]}))
            prims.append(text("group-label", self.margin + 10, y + header - 5, g.get("label") or cid,
                              self.base * 0.9, "bold", anchor="start", fill="#3F4A52",
                              eid="grp-%s-label" % util.safe_id(cid)))
            boxes[cid] = {"x": self.margin, "y": y, "w": band_w, "h": band_h,
                          "members": [n["id"] for n in group_nodes], "label": g.get("label") or cid}
            for ri, row in enumerate(rows):
                row_w = sum(n["w"] for n in row) + self.node_gap * (len(row) - 1)
                x = self.margin + (band_w - row_w) / 2.0
                ry = y + header + ri * row_h + (max_h - max(n["h"] for n in row)) / 2.0
                for n in row:
                    n["x"], n["y"] = x, ry + (max(n["h"] for n in row) - n["h"]) / 2.0
                    x += n["w"] + self.node_gap
            y += band_h + 16
        self._band_prims = prims
        self._band_boxes = boxes
        self._band_bottom = y

    def _band_group_prims(self):
        return list(self._band_prims or [])

    def _group_containers(self, nodes):
        prims, boxes = [], {}
        groups = {g["id"]: g for g in self.ir["groups"]}
        for gid, g in groups.items():
            members = [n for n in nodes if n.get("group") == gid]
            if not members:
                continue
            x = min(n["x"] for n in members) - 12
            y = min(n["y"] for n in members) - 20
            x2 = max(n["x"] + n["w"] for n in members) + 12
            y2 = max(n["y"] + n["h"] for n in members) + 12
            label = g.get("label") or gid
            # A box that would enclose unrelated nodes would assert a false
            # containment.  In that case draw a label chip instead.
            contaminated = False
            for n in nodes:
                if n["id"] in {m["id"] for m in members}:
                    continue
                cx, cy = n["x"] + n["w"] / 2, n["y"] + n["h"] / 2
                if x < cx < x2 and y < cy < y2:
                    contaminated = True
                    break
            if contaminated or (y2 - y) > 170:
                tw = self.tw(label, self.base * 0.82, "bold")
                chip_w = tw + 14
                chip_h = self.base * 0.82 + 8
                x0 = min(n["x"] for n in members)
                y_top = min(n["y"] for n in members)
                y_bot = max(n["y"] + n["h"] for n in members)
                options = [(x0, y_top - chip_h - 4), (x0, y_bot + 5), (x2 + 6, y_top)]
                cx0, cy0 = options[0]
                for ox, oy in options:
                    ox = max(2.0, min(ox, self.target_width_px() - chip_w - 2))
                    oy = max(2.0, oy)
                    clash = False
                    for n in nodes:
                        if n["id"] in {m["id"] for m in members}:
                            continue
                        if util.bbox_overlap_area((ox, oy, chip_w, chip_h),
                                                  (n["x"], n["y"], n["w"], n["h"])) > 1:
                            clash = True
                            break
                    if not clash:
                        cx0, cy0 = ox, oy
                        break
                else:
                    cx0, cy0 = options[0]
                boxes[gid] = {"x": cx0, "y": cy0, "w": chip_w, "h": chip_h,
                              "members": [n["id"] for n in members], "label": label, "chip": True}
                prims.append(rect("group", cx0, cy0, chip_w, chip_h, "#FFFFFF", "#8C8C8C", 0.7,
                                  rx=3, dash="4 3", eid="grp-%s-box" % util.safe_id(gid),
                                  meta={"group_id": gid, "members": boxes[gid]["members"]}))
                prims.append(text("group-label", cx0 + 7, cy0 + chip_h - 4.5, label, self.base * 0.82,
                                  "bold", anchor="start", fill="#4A4A4A",
                                  eid="grp-%s-label" % util.safe_id(gid)))
                self.warnings.append(
                    "Group '%s' spans scattered nodes; drawn as a label chip instead of a box that would "
                    "falsely enclose unrelated elements." % label)
                continue
            boxes[gid] = {"x": x, "y": y, "w": x2 - x, "h": y2 - y,
                          "members": [n["id"] for n in members], "label": label}
            stroke = "#8C8C8C" if g.get("type") != "compartment" else "#9E9E9E"
            dash = "7 5" if g.get("type") == "compartment" else None
            prims.append(rect("group", x, y, x2 - x, y2 - y, "#000000", stroke, 0.9, rx=12,
                              dash=dash, opacity=0.035, eid="grp-%s-box" % util.safe_id(gid),
                              meta={"group_id": gid, "members": boxes[gid]["members"]}))
            prims.append(text("group-label", x + 9, y + 14, label, self.base * 0.82, "bold",
                              anchor="start", fill="#5A5A5A", eid="grp-%s-label" % util.safe_id(gid)))
        return prims, boxes

    def _extent(self, prims):
        """Right/bottom extent of a primitive list (used to size the canvas)."""
        mx = my = 0.0
        for p in prims:
            k = p["kind"]
            if k == "rect":
                mx = max(mx, p["x"] + p["w"]); my = max(my, p["y"] + p["h"])
            elif k == "ellipse":
                mx = max(mx, p["cx"] + p["rx"]); my = max(my, p["cy"] + p["ry"])
            elif k == "polygon":
                for x, y in p["points"]:
                    mx = max(mx, x); my = max(my, y)
            elif k == "path":
                pts = [v for c in p["d"] for v in c[1:]]
                xs = pts[0::2]; ys = pts[1::2]
                if xs:
                    mx = max(mx, max(xs)); my = max(my, max(ys))
            elif k == "text":
                w = max([self.tw(l, p["size"], p.get("weight", "normal")) for l in p.get("lines", [])] + [0])
                anchor = p.get("anchor", "middle")
                right = p["x"] + (w / 2 if anchor == "middle" else (w if anchor == "start" else 0))
                mx = max(mx, right)
                my = max(my, p["y"] + max(0, len(p.get("lines", [])) - 1) * self.lh(p["size"]) + p["size"] * 0.3)
        return mx, my

    def _title_block(self, x, y, title, subtitle):
        prims = []
        size = self.base * 1.28
        lines = self.wrap(title, self.target_width_px() - 2 * self.margin, size, "bold", max_lines=2)
        yy = y + size
        prims.append(text("title", self.margin, yy, lines, size, "bold", anchor="start",
                          fill="#111111", eid="figure-title"))
        yy += (len(lines) - 1) * self.lh(size)
        if subtitle:
            sub = self.wrap(subtitle, self.target_width_px() - 2 * self.margin, self.base * 0.9, max_lines=2)
            yy += self.lh(self.base * 0.9)
            prims.append(text("subtitle", self.margin, yy, sub, self.base * 0.9, "normal",
                              anchor="start", fill="#444444", eid="figure-subtitle"))
        return prims

    def _title_height(self):
        size = self.base * 1.28
        lines = self.wrap(self.ir.get("title") or "", self.target_width_px() - 2 * self.margin, size, "bold", 2)
        h = max(1, len(lines)) * self.lh(size) + 6
        if self.ir.get("subtitle"):
            sub = self.wrap(self.ir["subtitle"], self.target_width_px() - 2 * self.margin, self.base * 0.9, max_lines=2)
            h += max(1, len(sub)) * self.lh(self.base * 0.9) + 2
        return h

    def _legend_height_for(self, datasets):
        items = len(datasets[0]["series"]) if datasets else 0
        return int(math.ceil(max(1, items) / 4.0)) * (self.base * 1.5)

    def _legend(self, nodes, datasets=None):
        legends = self.ir.get("legends") or []
        if not legends or not legends[0].get("show", True):
            return [], (0, 0, 0, 0)
        items = list(legends[0].get("items", []))
        if datasets:
            items = [it for it in items if it["kind"] != "series"] + \
                    [it for d in datasets for it in legends[0]["items"] if it["kind"] == "series" and it["key"] in [s["key"] for s in d["series"]]]
        if not items:
            return [], (0, 0, 0, 0)
        # add the "unverified" encoding once if used
        if any(n.get("confidence") in ("inferred", "unsupported", "unknown", "conflict") for n in nodes):
            items = items + [{"kind": "note", "key": "unverified", "label": "inferred / unverified (? badge, dashed outline)"}]
        size = self.base * 0.84
        avail = self.target_width_px() - 2 * self.margin
        x = self.margin
        y = 0.0
        row_h = size * 1.6
        prims = [text("legend-title", x, y + size, "Legend", size * 1.02, "bold", anchor="start",
                      fill="#1A1A1A", eid="legend-title")]
        y += row_h
        col = 0
        max_rows = 1
        start_x = x
        for it in items:
            label = it.get("label", it.get("key", ""))
            tw = self.tw(label, size)
            need = 30 + tw + 14
            if x + need > start_x + avail and x > start_x:
                x = start_x
                y += row_h
                max_rows += 1
            self._legend_symbol(prims, it, x, y, size)
            prims.append(text("legend-label", x + 28, y + size * 0.78, label, size, "normal",
                              anchor="start", fill="#222222",
                              eid="legend-%s" % util.safe_id(it.get("key", "item"))))
            x += need
            col += 1
        box = (self.margin, 0, avail, y + row_h)
        return prims, box

    def _legend_symbol(self, prims, it, x, y, size):
        cy = y + size * 0.55
        kind = it.get("kind")
        if kind == "relation" or kind == "note":
            dash = it.get("dash")
            marker = it.get("marker")
            prims.append(line("legend-symbol", x, cy, x + 22, cy, "#333333", 1.0, dash=dash))
            if marker == "arrow":
                prims.append(poly("legend-symbol", [(x + 22, cy), (x + 15.5, cy - 3.2), (x + 15.5, cy + 3.2)],
                                  "#333333", "#333333", 0.5))
            elif marker == "tbar":
                prims.append(line("legend-symbol", x + 21, cy - 4.5, x + 21, cy + 4.5, "#333333", 1.8))
            elif marker == "diamond":
                prims.append(poly("legend-symbol", [(x + 22, cy), (x + 18, cy - 3.2), (x + 14, cy), (x + 18, cy + 3.2)],
                                  "#FFFFFF", "#333333", 0.8))
            elif marker == "openarrow":
                prims.append(path("legend-symbol", [("M", x + 15, cy - 3.4), ("L", x + 22, cy), ("L", x + 15, cy + 3.4)],
                                  stroke="#333333", sw=1.0))
            elif marker == "question":
                prims.append(text("legend-symbol", x + 20, cy + 3, "?", size * 0.95, "bold", anchor="middle"))
        elif kind == "category":
            shape = it.get("shape") or "rounded"
            fill = it.get("fill") or "#DDDDDD"
            stroke = it.get("stroke") or "#555555"
            prims += shape_primitives("legend-symbol", shape, x + 4, cy - 6, 15, 12,
                                      fill, stroke, 0.8, "legend-%s-sym" % util.safe_id(it.get("key", "c")), {})
        elif kind == "series":
            prims.append(rect("legend-symbol", x + 4, cy - 6, 15, 12, it.get("fill", "#0072B2"),
                              darken(it.get("fill", "#0072B2"), 0.25), 0.6, rx=1.5))

    def _footnote(self):
        unc = self.ir.get("uncertainties") or []
        if not unc:
            return [], 0
        size = max(self.min_font * 0.86, self.base * 0.74)
        shown = unc[:4]
        lines = []
        for u in shown:
            txt = u.get("statement") or ""
            if txt:
                lines.append("\u2020 " + txt)
        if len(unc) > len(shown):
            lines.append("\u2020 %d further caveat(s) in result.json (uncertainties)." % (len(unc) - len(shown)))
        prims = []
        y = 0.0
        for l in lines:
            wrapped = self.wrap(l, self.target_width_px() - 2 * self.margin, size, max_lines=2)
            prims.append(text("footnote", self.margin, y + size, wrapped, size, "normal",
                              anchor="start", fill="#5A5A5A"))
            y += len(wrapped) * self.lh(size)
        return prims, y

    # ================================================================== #
    # Scene assembly
    # ================================================================== #
    def _scene(self, prims, content_w, content_h, origin=(0, 0)):
        width = max(self.target_width_px(), content_w)
        height = content_h
        return {"width": round(width, 2), "height": round(height, 2),
                "background": self.profile.get("background", "#FFFFFF"),
                "primitives": prims, "nodes": {}, "edges": {}, "groups": {},
                "bars": {}, "metrics": {"content_w": round(content_w, 2), "content_h": round(content_h, 2)}}

    def empty_scene(self, reason):
        scene = self._scene([text("note", self.margin, 60, reason, self.base, anchor="start")],
                            self.target_width_px(), 100)
        scene["error"] = reason
        return scene

    @staticmethod
    def _shift(prims, dx, dy):
        # single implementation of the geometry transform (see _shift_prim)
        out = []
        for p in prims:
            q = copy.deepcopy(p)
            _shift_prim(q, dx, dy)
            out.append(q)
        return out


# --------------------------------------------------------------------------- #
# Graph helpers
# --------------------------------------------------------------------------- #


def _find_back_edges(ids, edges):
    adj = {i: [] for i in ids}
    for s, t in edges:
        if s in adj and t in adj:
            adj[s].append(t)
    color = {}
    back = set()
    for start in ids:
        if color.get(start, 0):
            continue
        color[start] = 1
        stack = [(start, iter(adj[start]))]
        while stack:
            u, it = stack[-1]
            advanced = False
            for v in it:
                c = color.get(v, 0)
                if c == 1:
                    back.add((u, v))
                elif c == 0:
                    color[v] = 1
                    stack.append((v, iter(adj[v])))
                    advanced = True
                    break
            if not advanced:
                color[u] = 2
                stack.pop()
    return back


def _rank_nodes(ids, forward_edges):
    idx = {v: i for i, v in enumerate(ids)}
    indeg = {v: 0 for v in ids}
    adj = {v: [] for v in ids}
    for s, t in forward_edges:
        if s in adj and t in adj:
            adj[s].append(t)
            indeg[t] += 1
    ready = sorted([v for v in ids if indeg[v] == 0], key=lambda v: idx[v])
    rank = {v: 0 for v in ids}
    order = []
    while ready:
        u = ready.pop(0)
        order.append(u)
        for v in adj[u]:
            rank[v] = max(rank[v], rank[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                ready.append(v)
                ready.sort(key=lambda x: idx[x])
    for v in ids:  # nodes in cycles that never became ready
        if v not in order:
            order.append(v)
    return {idx[v]: rank[v] for v in ids}


def _nice_range(vmin, vmax, ticks=5):
    """Tick range that contains zero and the data, with 1/2/2.5/5 x 10^k steps."""
    span = max(vmax - vmin, 1e-9)
    raw = span / max(1, ticks)
    exp = math.floor(math.log10(raw))
    frac = raw / (10 ** exp)
    for s in (1.0, 2.0, 2.5, 5.0, 10.0):
        if frac <= s + 1e-9:
            step = s * (10 ** exp)
            break
    else:
        step = 10 ** (exp + 1)
    lo = math.floor(vmin / step + 1e-9) * step
    hi = math.ceil(vmax / step - 1e-9) * step
    if lo > 0:
        lo = 0.0
    if hi < 0:
        hi = 0.0
    if hi - lo < step * 2:
        hi = lo + step * 2
    return round(lo, 10), round(hi, 10), step


def _nice_axis(vmax, ticks=5):
    """Pick a 1/2/2.5/5 x 10^k tick step so the axis ends just above the data."""
    if vmax <= 0:
        return 1.0, float(ticks)
    raw = vmax / ticks
    exp = math.floor(math.log10(raw))
    frac = raw / (10 ** exp)
    for s in (1.0, 2.0, 2.5, 5.0, 10.0):
        if frac <= s + 1e-9:
            step = s * (10 ** exp)
            break
    else:
        step = 10 ** (exp + 1)
    return step, step * ticks


def _is_simple_path(ids, edges):
    if not ids:
        return False
    indeg = {i: 0 for i in ids}
    outdeg = {i: 0 for i in ids}
    for s, t in edges:
        if s in outdeg and t in indeg:
            outdeg[s] += 1
            indeg[t] += 1
    if any(d > 1 for d in outdeg.values()) or any(d > 1 for d in indeg.values()):
        return False
    return True


def _path_order(ids, edges):
    indeg = {i: 0 for i in ids}
    nxt = {}
    for s, t in edges:
        if s in nxt:
            return ids
        nxt[s] = t
        indeg[t] = indeg.get(t, 0) + 1
    starts = [i for i in ids if indeg.get(i, 0) == 0]
    if len(starts) != 1:
        return ids
    order = []
    cur = starts[0]
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        order.append(cur)
        cur = nxt.get(cur)
    return order if len(order) == len(ids) else ids


# --------------------------------------------------------------------------- #
# Scene transforms (shared by fit, panels and editing)
# --------------------------------------------------------------------------- #


def _scale_prim(p, s):
    k = p["kind"]
    if k == "rect":
        p["x"] *= s; p["y"] *= s; p["w"] *= s; p["h"] *= s; p["rx"] = p.get("rx", 0) * s
        p["sw"] = p.get("sw", 1.0) * s
    elif k == "ellipse":
        p["cx"] *= s; p["cy"] *= s; p["rx"] *= s; p["ry"] *= s; p["sw"] = p.get("sw", 1.0) * s
    elif k == "polygon":
        p["points"] = [(x * s, y * s) for x, y in p["points"]]
        p["sw"] = p.get("sw", 1.0) * s
    elif k == "path":
        p["d"] = [(c[0],) + tuple(v * s for v in c[1:]) for c in p["d"]]
        p["sw"] = p.get("sw", 1.0) * s
    elif k == "text":
        p["x"] *= s; p["y"] *= s; p["size"] *= s


def _shift_prim(p, dx, dy):
    k = p["kind"]
    if k == "rect":
        p["x"] += dx; p["y"] += dy
    elif k == "ellipse":
        p["cx"] += dx; p["cy"] += dy
    elif k == "polygon":
        p["points"] = [(x + dx, y + dy) for x, y in p["points"]]
    elif k == "path":
        # every emitted command (M/L) is a sequence of (x, y) pairs, so the
        # coordinate parity is fixed: even index = x, odd index = y.
        p["d"] = [(c[0],) + tuple(v + (dx if j % 2 == 0 else dy) for j, v in enumerate(c[1:]))
                  for c in p["d"]]
    elif k == "text":
        p["x"] += dx; p["y"] += dy


def scale_scene(scene, s):
    for p in scene["primitives"]:
        _scale_prim(p, s)
    for geo in scene.get("nodes", {}).values():
        for key in ("x", "y", "w", "h"):
            geo[key] *= s
    for geo in scene.get("edges", {}).values():
        geo["points"] = [(x * s, y * s) for x, y in geo["points"]]
    for geo in scene.get("groups", {}).values():
        for key in ("x", "y", "w", "h"):
            geo[key] *= s
    scene["width"] *= s
    scene["height"] *= s
    if "metrics" in scene:
        for key in ("content_w", "content_h"):
            if key in scene["metrics"]:
                scene["metrics"][key] *= s


def shift_scene(scene, dx, dy):
    for p in scene["primitives"]:
        _shift_prim(p, dx, dy)
    for geo in scene.get("nodes", {}).values():
        geo["x"] += dx; geo["y"] += dy
    for geo in scene.get("edges", {}).values():
        geo["points"] = [(x + dx, y + dy) for x, y in geo["points"]]
    for geo in scene.get("groups", {}).values():
        geo["x"] += dx; geo["y"] += dy
