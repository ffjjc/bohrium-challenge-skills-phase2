#!/usr/bin/env python3
"""layout_engine.py — deterministic layout for apparatus, workflow and roadmap figures.

No randomness, no iterative solver whose result depends on wall-clock time: the
same model always produces the same geometry. Every geometric defect that can be
found on paper (overlap, edge through a box, label collision, canvas overflow,
text wider than its box) is reported in `issues` instead of being hidden.
"""
from __future__ import annotations

import json
import math
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import semantic_model as sm  # noqa: E402

ENTITY_W, ENTITY_H = 156, 66
STEP_W, STEP_H = 178, 56
STEP_GAP = 46
PHASE_PAD = 26
COL_GAP, ROW_GAP = 96, 54
MARGIN = 40
LABEL_FONT = 12
PARAM_FONT = 10
TITLE_FONT = 18
LEGEND_ROW = 20
MAX_PARAM_LINES = 6


def format_params(params) -> str:
    """Render key experimental parameters as a compact, human-readable line (D06)."""
    parts = []
    for k, v in (params or {}).items():
        key = str(k).strip()
        val = str(v).strip()
        if not key and not val:
            continue
        parts.append(f"{key}={val}" if key else val)
    return "；".join(parts)


def param_lines_for(params, width: float) -> list[str]:
    """One parameter per line, wrapped to the node width; no silent truncation."""
    lines = []
    for k, v in (params or {}).items():
        key, val = str(k).strip(), str(v).strip()
        if not key and not val:
            continue
        item = f"{key}={val}" if key else val
        lines.extend(wrap_lines(item, PARAM_FONT, width, max_lines=99))
    return lines


def clamp_param_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Keep every declared parameter visible.

    Earlier versions clipped after six lines and appended an ellipsis, which
    silently dropped scientific values. Node heights are derived from the
    returned lines, so all parameters now expand the node instead of being
    truncated. The boolean remains False for API compatibility and records
    that no parameter was dropped.
    """
    return list(lines), False


_SYMBOL_NAMES = None


def symbol_names() -> set:
    """Known symbol keys from resources/symbol_library.json (empty when unavailable)."""
    global _SYMBOL_NAMES
    if _SYMBOL_NAMES is None:
        import json as _json
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "resources", "symbol_library.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                _SYMBOL_NAMES = set((_json.load(fh).get("symbols") or {}).keys())
        except Exception:
            _SYMBOL_NAMES = set()
    return _SYMBOL_NAMES


def text_width(text: str, font_size: float) -> float:
    """Estimate rendered width: CJK/full-width glyphs ≈ 1.0em, others ≈ 0.55em."""
    w = 0.0
    for ch in text or "":
        w += font_size * (1.0 if ord(ch) > 0x2E7F else 0.55)
    return round(w, 1)


def wrap_lines(text: str, font_size: float, max_width: float, max_lines: int = 3) -> list[str]:
    lines, cur = [], ""
    limit = max_width - 18
    for ch in text or "":
        if text_width(cur + ch, font_size) > limit and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…"
    return lines or [""]


def entity_pairs(spec: dict) -> tuple[list[str], list[tuple[str, str]]]:
    """Entity-id level edges, resolving ports back to their component."""
    idx = sm.index(spec)
    port_entity = {p["id"]: p.get("entity") for p in spec["ports"]}
    pairs = []
    for r in spec["relations"]:
        f, t = sm.relation_endpoints(spec, r)
        if not f or not t:
            continue
        ef = port_entity.get(f, f if f in idx["entities"] else None)
        et = port_entity.get(t, t if t in idx["entities"] else None)
        if ef and et and ef != et:
            pairs.append((ef, et))
    return list(idx["entities"].keys()), pairs


def _rank(nodes: list[str], edges: list[tuple[str, str]]) -> dict:
    """Longest-path ranking on a DAG; cycles are broken at their back edges."""
    adj = defaultdict(list)
    indeg = {n: 0 for n in nodes}
    for a, b in edges:
        if a in indeg and b in indeg and a != b:
            adj[a].append(b)
            indeg[b] += 1
    # break cycles: drop edges that would revisit
    order, queue = [], [n for n in nodes if indeg[n] == 0]
    local = dict(indeg)
    while queue:
        n = queue.pop(0)
        order.append(n)
        for m in adj[n]:
            local[m] -= 1
            if local[m] == 0:
                queue.append(m)
    for n in nodes:
        if n not in order:
            order.append(n)
    rank = {n: 0 for n in nodes}
    for n in order:
        for m in adj[n]:
            rank[m] = max(rank[m], rank[n] + 1)
    # cap runaway ranks caused by cycles
    cap = max(1, len({v for v in rank.values()}))
    return {k: min(v, cap) for k, v in rank.items()}


def _edge_pairs(spec: dict, nodes: list[str]) -> list[tuple[str, str, str]]:
    pairs = []
    for r in spec["relations"]:
        f, t = sm.relation_endpoints(spec, r)
        if not f or not t:
            continue
        node_f = "step:" + f if f in {s["id"] for s in spec["steps"]} else None
        pairs.append((f, t, r["id"]))
    step_ids = {s["id"] for s in spec["steps"]}
    for s in spec["steps"]:
        for nxt in s.get("next", []) or []:
            pairs.append((s["id"], nxt, f"NEXT-{s['id']}-{nxt}"))
    return [(a, b, rid) for a, b, rid in pairs if a in nodes and b in nodes]


def _box_overlap(a: dict, b: dict, pad: float = 0.0) -> bool:
    return not (a["x"] + a["w"] + pad <= b["x"] or b["x"] + b["w"] + pad <= a["x"]
                or a["y"] + a["h"] + pad <= b["y"] or b["y"] + b["h"] + pad <= a["y"])


def _seg_hits_box(p1, p2, box, pad=2.0) -> bool:
    x1, y1 = p1
    x2, y2 = p2
    bx1, by1 = box["x"] - pad, box["y"] - pad
    bx2, by2 = box["x"] + box["w"] + pad, box["y"] + box["h"] + pad
    steps = int(max(abs(x2 - x1), abs(y2 - y1)) // 4) + 1
    for i in range(steps + 1):
        t = i / steps
        x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        if bx1 <= x <= bx2 and by1 <= y <= by2:
            return True
    return False


def layout(spec: dict, style: dict | None = None) -> dict:
    style = style or {}
    dtype = spec.get("diagram_type", "auto")
    if dtype == "auto":
        dtype = "workflow" if spec["steps"] else "apparatus"
    issues: list[dict] = []
    nodes, ports, edges, groups = [], [], [], []

    if dtype == "workflow" and spec["steps"]:
        geo = _layout_workflow(spec, style, issues)
    elif dtype == "roadmap" and spec["groups"]:
        geo = _layout_roadmap(spec, style, issues)
    else:
        geo = _layout_apparatus(spec, style, issues)
    nodes, ports, edges, groups = geo["nodes"], geo["ports"], geo["edges"], geo["groups"]
    _place_labels(edges, nodes)

    width = int(geo["width"])
    height = int(geo["height"])
    legend = _legend(spec)
    height += LEGEND_ROW * (len(legend) + 1) if legend else 0

    # global geometric checks
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            if _box_overlap(nodes[i], nodes[j], pad=1):
                issues.append({"code": "node_overlap", "a": nodes[i]["id"], "b": nodes[j]["id"]})
    for e in edges:
        for n in nodes:
            if n["id"] in (e.get("from_node"), e.get("to_node")):
                continue
            for k in range(len(e["points"]) - 1):
                if _seg_hits_box(e["points"][k], e["points"][k + 1], n):
                    issues.append({"code": "edge_through_node", "edge": e["id"], "node": n["id"]})
                    break
    for n in nodes:
        widest = max(text_width(l, n.get("font", LABEL_FONT)) for l in
                     wrap_lines(n.get("label", ""), n.get("font", LABEL_FONT), n["w"]))
        if n.get("param_lines"):
            widest = max(widest, max(text_width(l, n.get("param_font", PARAM_FONT))
                                     for l in n["param_lines"]))
        need = widest + 16
        if need > n["w"]:
            issues.append({"code": "text_overflow", "node": n["id"], "needed": need, "width": n["w"]})
    for n in nodes:
        if n["x"] < 0 or n["y"] < 0 or n["x"] + n["w"] > width or n["y"] + n["h"] > height:
            issues.append({"code": "canvas_overflow", "node": n["id"]})
    labeled = [e for e in edges if e.get("label_box")]
    for i in range(len(labeled)):
        for j in range(i + 1, len(labeled)):
            if _box_overlap(labeled[i]["label_box"], labeled[j]["label_box"]):
                issues.append({"code": "label_overlap", "a": labeled[i]["id"], "b": labeled[j]["id"]})
    for e in labeled:
        for n in nodes:
            if n["id"] in (e.get("from_node"), e.get("to_node")):
                continue
            if _box_overlap(e["label_box"], n):
                issues.append({"code": "label_on_node", "edge": e["id"], "node": n["id"]})
        lb = e["label_box"]
        if lb["x"] < 0 or lb["y"] < 0 or lb["x"] + lb["w"] > width or lb["y"] + lb["h"] > height:
            issues.append({"code": "canvas_overflow", "edge": e["id"]})

    # D15: cross-object conflicts that a reader would notice
    seen_labels = {}
    for n in nodes:
        key = (n.get("label") or "").strip()
        if key:
            seen_labels.setdefault(key, []).append(n["id"])
    for label, ids in sorted(seen_labels.items()):
        if len(ids) > 1:
            issues.append({"code": "label_duplicate", "label": label, "nodes": ids})
    known_symbols = symbol_names()
    for n in nodes:
        sym = n.get("symbol")
        if sym and known_symbols and sym not in known_symbols:
            issues.append({"code": "symbol_unknown", "node": n["id"], "symbol": sym})
        cat = n.get("category")
        if cat and known_symbols and cat in known_symbols and sym and sym != cat and sym != "generic":
            issues.append({"code": "symbol_category_mismatch", "node": n["id"],
                           "category": cat, "symbol": sym})
    for e in edges:
        for other in labeled:
            if other["id"] == e["id"] or not other.get("label_box"):
                continue
            for k in range(len(e["points"]) - 1):
                if _seg_hits_box(e["points"][k], e["points"][k + 1], other["label_box"], pad=0):
                    issues.append({"code": "edge_through_label", "edge": e["id"],
                                   "label_of": other["id"]})
                    break
    types_present = {r.get("type") for r in spec.get("relations", []) if r.get("type")}
    if spec.get("steps"):
        types_present.add("temporal_order")
    legend_types = {item["type"] for item in legend}
    missing_legend = sorted(types_present - legend_types)
    extra_legend = sorted(legend_types - types_present)
    if missing_legend:
        issues.append({"code": "legend_missing", "types": missing_legend})
    if extra_legend:
        issues.append({"code": "legend_extra", "types": extra_legend})

    return {
        "schema": "sciworkflow/layout/v1",
        "diagram_type": dtype if dtype != "edit" else "apparatus",
        "canvas": {"width": width, "height": height},
        "title": spec.get("title") or spec.get("case_id") or "",
        "nodes": nodes, "ports": ports, "edges": edges, "groups": groups,
        "legend": legend,
        "issues": issues,
        "issue_counts": {k: sum(1 for i in issues if i["code"] == k) for k in
                         sorted({i["code"] for i in issues})},
    }


def _edge_label_hits(cand: dict, edges: list, own_id: str) -> int:
    """How many segments of other edges cross this label box."""
    hits = 0
    for o in edges:
        if o.get("id") == own_id:
            continue
        for k in range(len(o.get("points", [])) - 1):
            if _seg_hits_box(o["points"][k], o["points"][k + 1], cand, pad=0):
                hits += 1
    return hits


def _place_labels(edges: list, nodes: list) -> None:
    """Nudge edge labels until they do not sit on a component, another label or an edge."""
    placed = []
    for e in sorted(edges, key=lambda x: x["id"]):
        lb = e.get("label_box")
        if not lb:
            continue
        base_x, base_y = lb["x"], lb["y"]
        offsets = [(0, 0), (0, -14), (0, 14), (-1, 0), (1, 0), (0, -26), (0, 26),
                   (-1, -14), (1, -14), (-1, 14), (1, 14), (0, -40), (0, 40), (-1, -28), (1, -28)]
        chosen, fallback, fallback_hits = None, None, None
        for dx, dy in offsets:
            cand = {"x": base_x + dx * (lb["w"] / 2 + 6), "y": base_y + dy, "w": lb["w"], "h": lb["h"]}
            if any(_box_overlap(cand, n) for n in nodes if n["id"] not in (e.get("from_node"), e.get("to_node"))):
                continue
            if any(_box_overlap(cand, p) for p in placed):
                continue
            hits = _edge_label_hits(cand, edges, e["id"])
            if hits == 0:
                chosen = cand
                break
            if fallback_hits is None or hits < fallback_hits:
                fallback, fallback_hits = cand, hits
        if chosen is None and fallback is not None and fallback_hits == 0:
            chosen = fallback
        if chosen:
            lb.update(chosen)
            e["label_pos"] = [round(chosen["x"] + chosen["w"] / 2, 1), round(chosen["y"] + chosen["h"] - 4, 1)]
        placed.append(lb)


def _layout_apparatus(spec: dict, style: dict, issues: list) -> dict:
    ents = sorted(spec["entities"], key=lambda e: (e.get("group") or "", e["id"]))
    ids, pairs = entity_pairs(spec)
    rank = _rank(ids, pairs)
    max_cols = int((style.get("max_columns") or 6))
    cols = defaultdict(list)
    bands = max(1, (max(rank.values(), default=0) // max_cols) + 1)
    per_band = defaultdict(list)
    for e in ents:
        r = rank.get(e["id"], 0)
        col = r % max_cols
        band = r // max_cols
        cols[col].append((band, e))
        per_band[band].append(e)
    heights, node_lines, param_lines = {}, {}, {}
    for e in ents:
        label = e.get("name", e["id"])
        lines = wrap_lines(label, LABEL_FONT, ENTITY_W, max_lines=99)
        node_lines[e["id"]] = len(lines)
        raw_plines = param_lines_for(e.get("params"), ENTITY_W)
        plines, cut = clamp_param_lines(raw_plines)
        param_lines[e["id"]] = plines
        base_h = max(ENTITY_H, 22 + 15 * min(len(lines), 4))
        heights[e["id"]] = base_h + (len(plines) * (PARAM_FONT + 4) if plines else 0)
        if len(lines) > 4:
            issues.append({"code": "text_truncated", "node": e["id"], "kind": "label",
                           "lines_needed": len(lines), "lines_allowed": 4})
        if cut:
            issues.append({"code": "param_truncated", "node": e["id"],
                           "lines_needed": len(raw_plines), "lines_allowed": MAX_PARAM_LINES})
    band_h = {}
    for b in per_band:
        tallest = 0.0
        for col_items in cols.values():
            members = [e for bb, e in col_items if bb == b]
            if members:
                stack = sum(heights[e["id"]] for e in members) + ROW_GAP * (len(members) - 1)
                tallest = max(tallest, stack)
        band_h[b] = tallest + 56
    band_y, acc = {}, 0.0
    for b in sorted(per_band):
        band_y[b] = MARGIN + 46 + acc
        acc += band_h[b]
    nodes, ports = [], []
    col_w = ENTITY_W + COL_GAP
    x0 = MARGIN
    for col, items in cols.items():
        for band in sorted({b for b, _ in items}):
            members = [e for bb, e in items if bb == band]
            y = band_y[band]
            for e in members:
                x = x0 + col * col_w
                label = e.get("name", e["id"])
                node_h = heights[e["id"]]
                sym = e.get("symbol") or e.get("category") or "generic"
                if symbol_names() and sym not in symbol_names():
                    sym = "generic"
                nodes.append({"id": e["id"], "kind": "entity", "label": label,
                              "category": e.get("category", "generic"),
                              "symbol": sym,
                              "x": round(x, 1), "y": round(y, 1), "w": ENTITY_W, "h": round(node_h, 1),
                              "group": e.get("group"), "font": LABEL_FONT,
                              "params": e.get("params", {}),
                              "param_label": format_params(e.get("params")),
                              "param_lines": param_lines.get(e["id"], []),
                              "param_font": PARAM_FONT})
                eports = sm.ports_of(spec, e["id"])
                side_list = []
                for p in eports:
                    side = "right" if p.get("role") == "out" else ("left" if p.get("role") == "in" else "right")
                    side_list.append((p, side))
                counters = {"left": 0, "right": 0}
                totals = {"left": max(1, sum(1 for _, s in side_list if s == "left")),
                          "right": max(1, sum(1 for _, s in side_list if s == "right"))}
                for p, side in side_list:
                    counters[side] += 1
                    px = x + ENTITY_W if side == "right" else x
                    py = y + node_h * counters[side] / (totals[side] + 1)
                    ports.append({"id": p["id"], "entity": e["id"], "side": side,
                                  "x": round(px, 1), "y": round(py, 1),
                                  "label": p.get("name", "")})
                y += node_h + ROW_GAP
    width = x0 * 2 + min(max_cols, max(cols) + 1) * col_w - COL_GAP + 40
    height = acc + MARGIN
    channels = [x0 + c * col_w + ENTITY_W + COL_GAP / 2 for c in range(max_cols + 1)]
    edges = _route_edges(spec, nodes, ports, orientation="lr", channels=channels)
    groups = _group_boxes(spec, nodes)
    return {"nodes": nodes, "ports": ports, "edges": edges, "groups": groups,
            "width": width, "height": height}


def step_params(s: dict) -> dict:
    """Parameters shown inside a step box: explicit step params plus a condition line."""
    params = dict(s.get("params") or {})
    cond = (s.get("condition") or "").strip()
    if cond and cond not in (s.get("name") or ""):
        params["条件"] = cond
    return params


def _layout_workflow(spec: dict, style: dict, issues: list) -> dict:
    steps = sorted(spec["steps"], key=lambda s: (float(s.get("index") or 0), s["id"]))
    nodes, ports = [], []
    x0, y0 = MARGIN + 70, MARGIN + 46
    branch_cols: dict[str, int] = {}
    row_of: dict[str, int] = {}
    main_row = 0
    for s in steps:
        if not s.get("branch"):
            row_of[s["id"]] = main_row
            main_row += 1
    for s in steps:
        if s.get("branch"):
            parent_row = 0
            for other in steps:
                if s["id"] in (other.get("next") or []):
                    parent_row = row_of.get(other["id"], 0)
                    break
            row_of[s["id"]] = parent_row
    info = {}
    for s in steps:
        label = f"{s.get('index', '')}. {s.get('name', s['id'])}" if s.get("index") else s.get("name", s["id"])
        lines = wrap_lines(label, LABEL_FONT, STEP_W, max_lines=99)
        sparams = step_params(s)
        raw_plines = param_lines_for(sparams, STEP_W)
        plines, cut = clamp_param_lines(raw_plines)
        base_h = max(STEP_H, 22 + 15 * min(len(lines), 4))
        h = base_h + (len(plines) * (PARAM_FONT + 4) if plines else 0)
        if len(lines) > 4:
            issues.append({"code": "text_truncated", "node": s["id"], "kind": "label",
                           "lines_needed": len(lines), "lines_allowed": 4})
        if cut:
            issues.append({"code": "param_truncated", "node": s["id"],
                           "lines_needed": len(raw_plines), "lines_allowed": MAX_PARAM_LINES})
        info[s["id"]] = {"label": label, "h": h, "plines": plines, "params": sparams}
    row_h: dict[int, float] = {}
    for sid, r in row_of.items():
        row_h[r] = max(row_h.get(r, 0.0), info[sid]["h"])
    row_y: dict[int, float] = {}
    cursor = float(y0)
    for r in range(main_row):
        row_y[r] = cursor
        cursor += row_h.get(r, STEP_H) + ROW_GAP
    for s in steps:
        br = s.get("branch") or "main"
        if br not in branch_cols:
            branch_cols[br] = 0 if br == "main" else len(branch_cols)
        col = branch_cols[br]
        x = x0 + col * (STEP_W + STEP_GAP)
        y = row_y[row_of[s["id"]]]
        it = info[s["id"]]
        h = it["h"]
        nodes.append({"id": s["id"], "kind": "step", "label": it["label"], "category": "step",
                      "symbol": "step", "x": round(x, 1), "y": round(y, 1),
                      "w": STEP_W, "h": round(h, 1), "group": s.get("branch"), "font": LABEL_FONT,
                      "terminal": bool(s.get("terminate")),
                      "decision": bool(s.get("condition")) or (len(s.get("next") or []) > 1),
                      "branch": bool(s.get("branch")),
                      "params": it["params"], "param_label": format_params(it["params"]),
                      "param_lines": it["plines"], "param_font": PARAM_FONT})
        ports.append({"id": f"{s['id']}:in", "entity": s["id"], "side": "top",
                      "x": round(x + STEP_W / 2, 1), "y": round(y, 1), "label": ""})
        ports.append({"id": f"{s['id']}:out", "entity": s["id"], "side": "bottom",
                      "x": round(x + STEP_W / 2, 1), "y": round(y + h, 1), "label": ""})
    edges = _route_edges(spec, nodes, ports, orientation="tb")
    width = x0 + max(1, len(branch_cols)) * (STEP_W + STEP_GAP) - STEP_GAP + MARGIN + 18
    height = cursor + MARGIN
    groups = _group_boxes(spec, nodes)
    return {"nodes": nodes, "ports": ports, "edges": edges, "groups": groups,
            "width": max(width, 620), "height": max(height, 460)}


def _layout_roadmap(spec: dict, style: dict, issues: list) -> dict:
    phases = sorted(spec["groups"], key=lambda g: g["id"])
    nodes, ports = [], []
    x0, y0 = MARGIN, MARGIN + 60
    col_w = 260
    node_w = ENTITY_W
    tallest = 0.0
    for gi, g in enumerate(phases):
        members = [e for e in spec["entities"] if e.get("group") == g["id"]]
        members.sort(key=lambda e: e["id"])
        y = y0 + 46
        for k, e in enumerate(members):
            x = x0 + gi * col_w + PHASE_PAD
            raw_plines = param_lines_for(e.get("params"), node_w)
            plines, cut = clamp_param_lines(raw_plines)
            h = ENTITY_H + (len(plines) * (PARAM_FONT + 4) if plines else 0)
            if cut:
                issues.append({"code": "param_truncated", "node": e["id"],
                               "lines_needed": len(raw_plines), "lines_allowed": MAX_PARAM_LINES})
            rsym = e.get("symbol") or e.get("category") or "milestone"
            if symbol_names() and rsym not in symbol_names():
                rsym = "milestone" if rsym == "milestone" else "generic"
            nodes.append({"id": e["id"], "kind": "entity", "label": e.get("name", e["id"]),
                          "category": e.get("category", "milestone"),
                          "symbol": rsym,
                          "x": round(x, 1), "y": round(y, 1), "w": node_w, "h": round(h, 1),
                          "group": g["id"], "font": LABEL_FONT, "params": e.get("params", {}),
                          "param_label": format_params(e.get("params")),
                          "param_lines": plines, "param_font": PARAM_FONT})
            for side, pid in (("left", f"{e['id']}:in"), ("right", f"{e['id']}:out")):
                ports.append({"id": pid, "entity": e["id"], "side": side,
                              "x": round(x if side == "left" else x + node_w, 1),
                              "y": round(y + h / 2, 1), "label": ""})
            y += h + 44
        tallest = max(tallest, y - (y0 + 46))
    gap_centres = [x0 + gi * col_w + PHASE_PAD + node_w +
                   (col_w - PHASE_PAD - node_w) / 2 for gi in range(max(1, len(phases)))]
    edges = _route_edges(spec, nodes, ports, orientation="lr", channels=gap_centres)
    width = x0 * 2 + max(1, len(phases)) * col_w
    height = y0 + 46 + max(tallest, ENTITY_H + 44) + MARGIN
    groups = []
    for gi, g in enumerate(phases):
        groups.append({"id": g["id"], "name": g.get("name", g["id"]), "kind": g.get("kind", "phase"),
                       "x": round(x0 + gi * col_w, 1), "y": round(y0, 1),
                       "w": col_w - 24, "h": round(height - y0 - MARGIN + 10, 1)})
    return {"nodes": nodes, "ports": ports, "edges": edges, "groups": groups,
            "width": max(width, 620), "height": max(height, 420)}


def _endpoint_xy(spec: dict, nodes: list, ports: list, ref: str, want: str, orientation: str):
    port_map = {p["id"]: p for p in ports}
    node_map = {n["id"]: n for n in nodes}
    if ref in port_map:
        p = port_map[ref]
        return p["x"], p["y"], p["entity"]
    if ref in node_map:
        n = node_map[ref]
        if orientation == "tb":
            return n["x"] + n["w"] / 2, (n["y"] if want == "in" else n["y"] + n["h"]), ref
        return (n["x"] if want == "in" else n["x"] + n["w"]), n["y"] + n["h"] / 2, ref
    return None


def _route_edges(spec: dict, nodes: list, ports: list, orientation: str,
                 channels: list | None = None) -> list:
    """Orthogonal routing that prefers a route free of component boxes."""
    edges, used_channels = [], defaultdict(int)
    obstacles = [{"id": n["id"], "x": n["x"], "y": n["y"], "w": n["w"], "h": n["h"]} for n in nodes]
    top_lane = min((o["y"] for o in obstacles), default=40) - 16
    bottom_lane = max((o["y"] + o["h"] for o in obstacles), default=400) + 16
    left_lane = min((o["x"] for o in obstacles), default=40) - 18
    right_lane = max((o["x"] + o["w"] for o in obstacles), default=800) + 18

    def collisions(pts: list, skip: set) -> int:
        n = 0
        for k in range(len(pts) - 1):
            for o in obstacles:
                if o["id"] in skip:
                    continue
                if _seg_hits_box(pts[k], pts[k + 1], o):
                    n += 1
        return n

    def candidates(x1, y1, x2, y2, key):
        cands = []
        if orientation == "tb":
            if abs(x1 - x2) < 1:
                cands.append([[x1, y1], [x2, y2]])
            for lane_y in (top_lane, (y1 + y2) / 2, bottom_lane):
                cands.append([[x1, y1], [x1, lane_y], [x2, lane_y], [x2, y2]])
            for lane_x in (left_lane, right_lane):
                cands.append([[x1, y1], [lane_x, y1], [lane_x, y2], [x2, y2]])
            for dy in (30, -30):
                cands.append([[x1, y1], [x1, y1 + dy], [x2, y1 + dy], [x2, y2]])
        else:
            if abs(y1 - y2) < 1:
                cands.append([[x1, y1], [x2, y2]])
            for cx in (channels or []):
                cands.append([[x1, y1], [cx, y1], [cx, y2], [x2, y2]])
            cands.append([[x1, y1], [(x1 + x2) / 2, y1], [(x1 + x2) / 2, y2], [x2, y2]])
            for lane_x in (left_lane, right_lane):
                cands.append([[x1, y1], [lane_x, y1], [lane_x, y2], [x2, y2]])
            for lane_y in (top_lane, bottom_lane):
                cands.append([[x1, y1], [x1, lane_y], [x2, lane_y], [x2, y2]])
            # approach a box side through a short stub outside its column so the
            # vertical run cannot graze other boxes stacked in the same column
            tgt = next((o for o in obstacles if o["id"] == key[1]), None)
            if tgt is not None:
                off = 0
                if abs(x2 - tgt["x"]) < 1:
                    off = -16
                elif abs(x2 - (tgt["x"] + tgt["w"])) < 1:
                    off = 16
                if off:
                    for pts in list(cands):
                        if len(pts) >= 3 and abs(pts[-1][0] - pts[-2][0]) < 1:
                            ly = pts[-2][1]
                            cands.append([[pts[0][0], pts[0][1]], [pts[0][0], ly],
                                          [x2 + off, ly], [x2 + off, y2], [x2, y2]])
            # double-lane routes: leave sideways, travel along an outer lane, come back
            for lane_x in (left_lane, right_lane):
                for lane_y in (top_lane, bottom_lane):
                    cands.append([[x1, y1], [lane_x, y1], [lane_x, lane_y],
                                  [x2, lane_y], [x2, y2]])
        return cands

    step_ids = {s["id"] for s in spec["steps"]}
    raw = []
    for r in spec["relations"]:
        f, t = sm.relation_endpoints(spec, r)
        if not f or not t:
            continue
        if f in step_ids and t in step_ids:
            f, t = f"{f}:out", f"{t}:in"
        raw.append((r["id"], f, t, r.get("type", "unknown"), r.get("label", ""),
                    r.get("direction", "forward")))
    for s in spec["steps"]:
        for nxt in s.get("next", []) or []:
            typed = any((r.get("from") == s["id"] and r.get("to") == nxt) for r in spec["relations"])
            if typed:
                continue  # the typed relation is already drawn with its own line style
            raw.append((f"NEXT-{s['id']}-{nxt}", f"{s['id']}:out", f"{nxt}:in",
                        "temporal_order", "", "forward"))
    for rid, f, t, rtype, label, direction in raw:
        if direction == "reverse":
            f, t = t, f
        a = _endpoint_xy(spec, nodes, ports, f, "out", orientation)
        b = _endpoint_xy(spec, nodes, ports, t, "in", orientation)
        if not a or not b:
            continue
        x1, y1, nf = a
        x2, y2, nt = b
        best, best_score = None, None
        for pts in candidates(x1, y1, x2, y2, (nf, nt)):
            score = collisions(pts, {nf, nt})
            length = sum(abs(pts[i + 1][0] - pts[i][0]) + abs(pts[i + 1][1] - pts[i][1])
                         for i in range(len(pts) - 1))
            score = score * 1000 + length
            if best_score is None or score < best_score:
                best, best_score = pts, score
        pts = best or [[x1, y1], [x2, y2]]
        lw = text_width(label, 11) if label else 0
        label_pos = None
        if label:
            total = sum(abs(pts[i + 1][0] - pts[i][0]) + abs(pts[i + 1][1] - pts[i][1])
                        for i in range(len(pts) - 1))
            target, acc2, mid = total / 2, 0.0, pts[0]
            for i in range(len(pts) - 1):
                seg = abs(pts[i + 1][0] - pts[i][0]) + abs(pts[i + 1][1] - pts[i][1])
                if acc2 + seg >= target:
                    t = (target - acc2) / seg if seg else 0
                    mid = [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t,
                           pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t]
                    break
                acc2 += seg
            label_pos = [round(mid[0], 1), round(mid[1] - 6, 1)]
        edges.append({"id": rid, "type": rtype, "label": label,
                      "from_node": nf, "to_node": nt,
                      "points": [[round(px, 1), round(py, 1)] for px, py in pts],
                      "label_w": lw, "label_h": 14 if label else 0,
                      "label_pos": label_pos,
                      "label_box": ({"x": round(label_pos[0] - lw / 2 - 2, 1),
                                     "y": round(label_pos[1] - 11, 1),
                                     "w": round(lw + 4, 1), "h": 15} if label_pos else None)})
    return edges


def _group_boxes(spec: dict, nodes: list) -> list:
    boxes = []
    for g in spec["groups"]:
        members = [n for n in nodes if n.get("group") == g["id"]]
        if not members:
            continue
        x1 = min(n["x"] for n in members) - PHASE_PAD
        y1 = min(n["y"] for n in members) - PHASE_PAD - 18
        x2 = max(n["x"] + n["w"] for n in members) + PHASE_PAD
        y2 = max(n["y"] + n["h"] for n in members) + PHASE_PAD
        boxes.append({"id": g["id"], "name": g.get("name", g["id"]), "kind": g.get("kind", "stage"),
                      "x": round(x1, 1), "y": round(y1, 1), "w": round(x2 - x1, 1), "h": round(y2 - y1, 1)})
    return boxes


LEGEND_STYLE = {
    "material_flow": {"stroke": "#1f5fa8", "dash": "", "marker": "arrow"},
    "energy_flow": {"stroke": "#b3541e", "dash": "8 4", "marker": "arrow"},
    "signal_flow": {"stroke": "#2f7d5b", "dash": "2 3", "marker": "arrow"},
    "assembly": {"stroke": "#444444", "dash": "", "marker": "none"},
    "spatial_relation": {"stroke": "#777777", "dash": "6 3", "marker": "none"},
    "temporal_order": {"stroke": "#333333", "dash": "", "marker": "arrow"},
    "dependency": {"stroke": "#6b4c9a", "dash": "6 3", "marker": "arrow"},
    "conditional_branch": {"stroke": "#8a6d1f", "dash": "4 3", "marker": "arrow"},
    "feedback": {"stroke": "#a33b3b", "dash": "10 4", "marker": "arrow"},
    "recycle": {"stroke": "#a33b3b", "dash": "2 3", "marker": "arrow"},
    "undirected_connection": {"stroke": "#555555", "dash": "", "marker": "none"},
    "unknown": {"stroke": "#999999", "dash": "2 4", "marker": "arrow"},
}
LEGEND_LABEL = {
    "material_flow": "物料流", "energy_flow": "能量流", "signal_flow": "信号流",
    "assembly": "装配", "spatial_relation": "空间关系", "temporal_order": "先后顺序",
    "dependency": "依赖", "conditional_branch": "条件分支", "feedback": "反馈",
    "recycle": "回流", "undirected_connection": "无向连接", "unknown": "未定关系",
}


def _legend(spec: dict) -> list:
    types = [t for t in LEGEND_STYLE if any(r.get("type") == t for r in spec["relations"])]
    if spec["steps"] and "temporal_order" not in types:
        types.append("temporal_order")
    return [{"type": t, "label": LEGEND_LABEL.get(t, t), **LEGEND_STYLE[t]} for t in types]


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Lay out a semantic model.")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    spec = sm.normalize(sm.load(args.spec))
    result = layout(spec)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
