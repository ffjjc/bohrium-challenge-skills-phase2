"""Deterministic compartment-aware layout for mechanism and pathway diagrams.

The layout is computed from topology first (SCC condensation + longest-path
ranking) and only then optimised geometrically.  Cycles are never broken by
deleting or reversing a biological relation: feedback edges are routed as
arcs outside the node field.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from bioir import BioIR, Interaction

NODE_H = 1.0
COL_GAP = 1.9
BAND_PAD = 0.9
BAND_GAP = 0.85
MARGIN = 0.8
LABEL_FONT = 9.5


# ---------------------------------------------------------------- topology
def tarjan_scc(nodes: List[str], edges: List[Tuple[str, str]]) -> List[List[str]]:
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Dict[str, bool] = {}
    stack: List[str] = []
    result: List[List[str]] = []
    counter = [0]

    adj: Dict[str, List[str]] = {n: [] for n in nodes}
    for a, b in edges:
        if a in adj and b in adj:
            adj[a].append(b)

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack[v] = True
        for w in adj[v]:
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif on_stack.get(w):
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack[w] = False
                comp.append(w)
                if w == v:
                    break
            result.append(comp)

    for n in nodes:
        if n not in index:
            strong(n)
    return result


def analyse_topology(ir: BioIR) -> Dict[str, Any]:
    nodes = [e.id for e in ir.entities]
    edges = [(i.src, i.tgt) for i in ir.interactions if i.directed and i.src != i.tgt]
    sccs = tarjan_scc(nodes, edges)
    scc_of = {n: k for k, comp in enumerate(sccs) for n in comp}
    intra_scc: List[Tuple[str, str, str]] = []
    dag_edges: List[Tuple[int, int]] = []
    for it in ir.interactions:
        if not it.directed or it.src == it.tgt:
            continue
        a, b = scc_of.get(it.src), scc_of.get(it.tgt)
        if a is None or b is None:
            continue
        if a == b:
            intra_scc.append((it.id, it.src, it.tgt))   # cycle-closing candidates
        else:
            dag_edges.append((a, b))
    # longest-path ranking over the condensation DAG, weighted by SCC size so
    # members of a cycle occupy consecutive columns instead of one shared column
    n = len(sccs)
    weight = [max(1, len(c)) for c in sccs]
    indeg = [0] * n
    adj: Dict[int, List[int]] = {k: [] for k in range(n)}
    for a, b in set(dag_edges):
        adj[a].append(b)
        indeg[b] += 1
    rank = [0] * n
    queue = [k for k in range(n) if indeg[k] == 0]
    order: List[int] = []
    while queue:
        cur = queue.pop(0)
        order.append(cur)
        for nxt in adj[cur]:
            rank[nxt] = max(rank[nxt], rank[cur] + weight[cur])
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if len(order) != n:                      # residual cycle safety net
        for k in range(n):
            rank[k] = rank[k] if k < len(rank) else 0
    node_rank: Dict[str, int] = {}
    for k, comp in enumerate(sccs):
        for i, nd in enumerate(sorted(comp)):
            node_rank[nd] = rank[k] + i
    # only edges that run against the chosen ordering are drawn as back edges;
    # the forward edge of the same cycle keeps its normal routing
    feedback: List[str] = [eid for eid, src, tgt in intra_scc
                           if node_rank.get(src, 0) >= node_rank.get(tgt, 0)]
    n_columns = (max(node_rank.values()) + 1) if node_rank else 1
    return {"sccs": sccs, "scc_of": scc_of, "feedback": feedback,
            "rank": node_rank, "n_columns": n_columns}


# ---------------------------------------------------------------- geometry
def _label_width(label: str) -> float:
    cjk = sum(1 for ch in label if ord(ch) > 0x2E80)
    latin = len(label) - cjk
    return max(1.9, 0.18 * latin + 0.30 * cjk + 0.9)


def compute_layout(ir: BioIR, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    options = options or {}
    simple = bool(options.get("simple_grid", False))
    max_label = int(options.get("max_label_chars", 28))

    comps = [c for c in ir.compartments] or []
    if not comps:
        comp_ids = [""]
    else:
        comp_ids = [c.id for c in comps]
    # entities in undeclared compartments are placed in an explicit unknown band
    band_ids: List[str] = []
    for cid in comp_ids:
        band_ids.append(cid)
    for ent in ir.entities:
        if ent.compartment and ent.compartment not in band_ids:
            band_ids.append(ent.compartment)
    if "" not in band_ids:
        band_ids.append("")
    band_ids = list(dict.fromkeys(band_ids))   # one band per compartment, always
    band_name = {c.id: c.name for c in comps}
    band_membrane = {c.id: c.membrane for c in comps}

    topo = analyse_topology(ir)
    rank = topo["rank"]
    n_cols = max(1, topo["n_columns"])
    max_cols = max(2, int(options.get("max_cols", 7)))
    wrap = n_cols > max_cols
    rows = (n_cols + max_cols - 1) // max_cols if wrap else 1
    cols_used = min(n_cols, max_cols) if wrap else n_cols
    ROW_STEP = 2.0

    def slot(r: int) -> Tuple[int, int]:
        return (r % max_cols, r // max_cols) if wrap else (r, 0)

    # column widths from the widest label in each column
    def _full_label(ent: Any) -> str:
        base = ent.name + (f" ({ent.state})" if getattr(ent, "state", "") else "")
        return base[:max_label + 32]

    width_by_rank: Dict[int, float] = {}
    for ent in ir.entities:
        c, _ = slot(rank.get(ent.id, 0))
        width_by_rank[c] = max(width_by_rank.get(c, 0.0), _label_width(_full_label(ent)))

    col_x: Dict[int, float] = {}
    x = MARGIN
    for r in range(cols_used):
        col_x[r] = x
        x += width_by_rank.get(r, 2.2) + COL_GAP

    nodes: List[Dict[str, Any]] = []
    bands: List[Dict[str, Any]] = []
    y = 1.6                              # space for the title
    title_h = 1.6
    for bid in band_ids:
        members = [e for e in ir.entities
                   if (e.compartment or "") == bid or (bid == "" and not e.compartment)]
        if not members:
            continue
        n_mem = max(1, len(members))
        # stack members inside the band: same rank shares a row so chains stay straight
        by_rank: Dict[int, List[Any]] = {}
        for ent in members:
            by_rank.setdefault(rank.get(ent.id, 0), []).append(ent)
        adjacency: Dict[str, set] = {}
        for it in ir.interactions:
            adjacency.setdefault(it.src, set()).add(it.tgt)
            adjacency.setdefault(it.tgt, set()).add(it.src)
        for r, group in by_rank.items():
            # order each rank group by adjacency so linked nodes end up side by side
            remaining = sorted(group, key=lambda e: e.name.lower())
            ordered: List[Any] = []
            while remaining:
                if not ordered:
                    pick = remaining[0]
                else:
                    placed = {o.id for o in ordered}
                    pick = max(remaining, key=lambda e: len(adjacency.get(e.id, set()) & placed))
                remaining.remove(pick)
                ordered.append(pick)
            by_rank[r] = ordered
        # height follows the real row occupancy, not the member count
        row_max: Dict[int, int] = {}
        for r, group in by_rank.items():
            _, row = slot(r)
            row_max[row] = max(row_max.get(row, 0), len(group))
        rows_present = sorted(row_max) or [0]
        row_h: Dict[int, float] = {}
        BAND_HEADER = 0.42          # dedicated strip for the band label, never over nodes
        if band_membrane.get(bid) and n_mem <= 2 and not wrap:
            content_h = 1.6
            h = content_h + BAND_HEADER
        else:
            row_h = {row: max(ROW_STEP if wrap else 1.0, 1.2 * row_max.get(row, 1) + 0.6)
                     for row in rows_present}
            content_h = sum(row_h.values()) + 0.9
            h = content_h + BAND_HEADER
        bands.append({"id": bid or "unspecified", "name": band_name.get(bid, "Unspecified"),
                      "y0": y, "y1": y + h, "membrane": band_membrane.get(bid, False),
                      "header": BAND_HEADER})
        band_top = y
        y += h
        y += BAND_GAP          # routing corridor between compartments
        if band_membrane.get(bid) and n_mem <= 2 and not wrap:
            row_y = {0: band_top + BAND_HEADER + content_h / 2}
        else:
            row_y = {}
            cur = band_top + BAND_HEADER + 0.10
            for row in rows_present:
                row_y[row] = cur + row_h[row] / 2
                cur += row_h[row]
        if simple:
            per_row = max(1, int(math.ceil(math.sqrt(n_mem))))
            for idx, ent in enumerate(members):
                row, col = divmod(idx, per_row)
                cx = MARGIN + 1.4 + col * 3.2
                cy = band_top + BAND_HEADER + 0.55 + row * 1.2
                w = _label_width(_full_label(ent))
                nodes.append({"id": ent.id, "label": ent.name[:max_label], "type": ent.type,
                              "compartment": bid or "unspecified", "x": cx, "y": cy,
                              "w": w, "h": NODE_H, "rank": rank.get(ent.id, 0),
                              "col": 0, "row": row,
                              "uncertain": ent.uncertain, "state": ent.state,
                              "members": list(getattr(ent, "members", []) or []),
                              "membrane_association": getattr(ent, "membrane_association", "")})
            continue
        for r, group in sorted(by_rank.items()):
            col, row = slot(r)
            for k, ent in enumerate(group):
                w = _label_width(_full_label(ent))
                cx = col_x.get(col, MARGIN)
                cy = row_y.get(row, band_top + BAND_HEADER + content_h / 2) + \
                    (k - (len(group) - 1) / 2) * 1.2
                nodes.append({"id": ent.id, "label": ent.name[:max_label], "type": ent.type,
                              "compartment": bid or "unspecified", "x": cx, "y": cy, "w": w,
                              "h": NODE_H, "rank": r, "col": col, "row": row,
                              "uncertain": ent.uncertain, "state": ent.state,
                              "members": list(getattr(ent, "members", []) or []),
                              "membrane_association": getattr(ent, "membrane_association", "")})
    content_bottom = y
    canvas_w = max(x + MARGIN, 8.0)
    grid_total = (len({i.type for i in ir.interactions}) + len({e.type for e in ir.entities}) +
                  (1 if ir.uncertainties or any(i.uncertain for i in ir.interactions) else 0) +
                  (1 if any(i.negated for i in ir.interactions) else 0) +
                  (1 if any(i.effect == "not_required" for i in ir.interactions) else 0) +
                  (1 if any(getattr(e, "membrane_association", "") in
                            ("peripheral", "associated", "recruited") for e in ir.entities) else 0) +
                  (1 if any(getattr(e, "membrane_association", "") == "transmembrane"
                            for e in ir.entities) else 0))
    grid_rows = max(3, math.ceil(grid_total / 3.0))
    per_metric = {(d.channel, d.metric) for d in ir.data_mappings}
    signif_rows = 0
    if any(d.signif for d in ir.data_mappings):
        signif_rows = 0 if any(d.signif for d in ir.data_mappings) else 1
    enc_rows = (len(per_metric) + (1 if any(d.missing for d in ir.data_mappings) else 0)
                + signif_rows)
    condition_rows = 0
    for it in ir.interactions:
        if it.conditions:
            text = f"{it.id} ({it.type}): " + "; ".join(it.conditions)
            per_line = max(40, int((canvas_w - 1.5) / 0.085))
            condition_rows += max(1, math.ceil(len(text) / per_line))
    cond_h = (0.32 + 0.19 * condition_rows) if condition_rows else 0.0
    legend_h = 0.9 + 0.42 * grid_rows + 0.36 * enc_rows + cond_h
    canvas_h = content_bottom + legend_h + MARGIN

    pos = {n["id"]: n for n in nodes}
    if len(bands) == 1 and bands[0]["id"] == "unspecified":
        bands[0]["name"] = "Compartment not specified"
    edges = _route_edges(ir, pos, topo, col_x, width_by_rank, bands, canvas_w, wrap)
    return {
        "canvas": {"w": round(canvas_w, 3), "h": round(canvas_h, 3)},
        "title_area": {"y0": 0.0, "y1": title_h},
        "bands": [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in b.items()} for b in bands],
        "nodes": nodes,
        "edges": edges,
        "legend": {"y0": round(content_bottom + 0.3, 3), "grid_rows": grid_rows,
                   "enc_rows": enc_rows},
        "topology": {"feedback_edges": topo["feedback"],
                     "cycles": [c for c in topo["sccs"] if len(c) > 1],
                     "columns": n_cols},
        "warnings": [],
    }


def _anchor(node: Dict[str, Any], side: str) -> Tuple[float, float]:
    """Anchor points in layout coordinates (y grows downward)."""
    x, y, w, h = node["x"], node["y"], node["w"], node["h"]
    if side == "right":
        return (x + w, y)
    if side == "left":
        return (x, y)
    if side == "top":
        return (x + w / 2, y - h / 2)
    return (x + w / 2, y + h / 2)


def _path_clear(pts: List[List[float]], nodes, skip: set) -> bool:
    """True when no polyline segment passes through a node box other than the endpoints."""
    for k in range(len(pts) - 1):
        (x1, y1), (x2, y2) = pts[k], pts[k + 1]
        for n in nodes:
            if n["id"] in skip:
                continue
            if _segment_hits_box(x1, y1, x2, y2, n["x"], n["y"] - n["h"] / 2, n["w"], n["h"]):
                return False
    return True


def _route_edges(ir: BioIR, pos: Dict[str, Dict[str, Any]], topo: Dict[str, Any],
                 col_x: Dict[int, float], width_by_rank: Dict[int, float],
                 bands: List[Dict[str, Any]], canvas_w: float,
                 wrap: bool = False) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    feedback = set(topo["feedback"])
    long_lane = [0]
    cross_lane = [0]
    drawn_keys = set()
    # parallel edges between the same pair get separated so both stay readable
    groups: Dict[Tuple[str, str], List[str]] = {}
    for it in ir.interactions:
        groups.setdefault((min(it.src, it.tgt), max(it.src, it.tgt)), []).append(it.id)
    lane_of: Dict[str, float] = {}
    for ids in groups.values():
        if len(ids) > 1:
            for i, eid in enumerate(ids):
                lane_of[eid] = (i - (len(ids) - 1) / 2) * 0.26
    for it in ir.interactions:
        if it.src not in pos or it.tgt not in pos:
            continue
        a, b = pos[it.src], pos[it.tgt]
        key = (it.src, it.type, it.tgt, it.effect)
        duplicate = key in drawn_keys
        drawn_keys.add(key)
        pts: List[List[float]]
        route = "orthogonal"
        same_band = a["compartment"] == b["compartment"]
        same_row = a.get("row", 0) == b.get("row", 0)
        adjacent = same_band and same_row and abs(a["rank"] - b["rank"]) <= 1
        if a["rank"] == b["rank"] and not same_row:
            pass        # handled by the row-wrap branch below
        if it.id in feedback and not adjacent and not (wrap and not same_row):
            # long back edge: run in the free corridor above the band and re-enter
            # the target from its top edge
            sx, sy = _anchor(a, "top")
            tx, ty = _anchor(b, "top")
            band = next((x for x in bands if x["id"] == a["compartment"]), None)
            in_band = [n for n in pos.values() if n["compartment"] == a["compartment"]]
            top_edge = min((n["y"] - n["h"] / 2) for n in in_band) if in_band else min(sy, ty)
            yt = top_edge - 0.35
            if band:
                yt = max(yt, band["y0"] + 0.22)
            yt = min(yt, min(sy, ty) - 0.25)
            ty = ty - 0.12          # stop just outside the target box edge
            candidates = [
                [[sx, sy], [sx, yt], [tx, yt], [tx, ty]],                     # top entry
                [[sx, sy], [sx, yt], [max(0.3, b["x"] - 0.45), yt],
                 [max(0.3, b["x"] - 0.45), b["y"]], [b["x"], b["y"]]],        # left entry
            ]
            if band:
                yb = band["y1"] - 0.22
                candidates.append([[sx, b["y"] + 0.5], [sx, yb], [tx, yb],
                                   [tx, b["y"] + 0.5 + 0.12]])                 # bottom entry
            skip = {it.src, it.tgt}
            pts = candidates[0]
            for cand in candidates:
                if _path_clear(cand, pos.values(), skip):
                    pts = cand
                    break
            route = "feedback_arc"
        elif (a.get("row", 0) != b.get("row", 0)) or (wrap and abs(a.get("col", 0) - b.get("col", 0)) > 1):
            # wrapped layout: travel through the corridor between rows instead of
            # cutting across the boxes of intermediate rows
            downwards = a["y"] <= b["y"]
            s = _anchor(a, "bottom" if downwards else "top")
            t = _anchor(b, "top" if downwards else "bottom")
            if a.get("row", 0) == b.get("row", 0):
                ymid = s[1] + 0.30 + 0.12 * (long_lane[0] % 3)
                long_lane[0] += 1
            else:
                ymid = (s[1] + t[1]) / 2
            pts = [list(s), [s[0], ymid], [t[0], ymid], list(t)]
            route = "row_wrap"
        elif a["compartment"] == b["compartment"] and abs(a["rank"] - b["rank"]) > 1 and not wrap:
            # long skip edge: run in the inter-band corridor on its own lane so it
            # does not cross the nodes that sit between its endpoints
            s = _anchor(a, "bottom")
            t = _anchor(b, "bottom")
            band = next((x for x in bands if x["id"] == a["compartment"]), None)
            base = (band["y1"] if band else max(s[1], t[1]) + 0.4)
            yb = base + 0.20 + 0.17 * (long_lane[0] % 5)
            long_lane[0] += 1
            pts = [list(s), [s[0], yb], [t[0], yb], [t[0], t[1] + 0.10]]
            route = "long_edge"
            skip = {it.src, it.tgt}
            if not _path_clear(pts, pos.values(), skip):
                # a stacked neighbour sits directly below the source: leave sideways
                for side in ("left", "right"):
                    edge = _anchor(a, side)
                    margin = MARGIN / 2 if side == "left" else canvas_w - MARGIN / 2
                    cand = [list(edge), [margin, edge[1]], [margin, yb], [t[0], yb],
                            [t[0], t[1] + 0.10]]
                    if _path_clear(cand, pos.values(), skip):
                        pts = cand
                        route = "long_edge_side"
                        break
        elif a["rank"] == b["rank"]:
            # same column, different band: route vertically between the boxes, with a
            # small per-edge lane so two relations do not share the same segment
            lane = ((cross_lane[0] % 3) - 1) * 0.11
            cross_lane[0] += 1
            if a["y"] <= b["y"]:
                s = _anchor(a, "bottom")
                t = _anchor(b, "top")
            else:
                s = _anchor(a, "top")
                t = _anchor(b, "bottom")
            s = [s[0] + lane, s[1]]
            t = [t[0] + lane, t[1]]
            if abs(s[0] - t[0]) < 0.05:
                pts = [list(s), list(t)]
                route = "vertical"
            else:
                mid = (s[1] + t[1]) / 2
                pts = [list(s), [s[0], mid], [t[0], mid], list(t)]
                route = "orthogonal"
        elif abs(a["rank"] - b["rank"]) <= 1 and a["compartment"] == b["compartment"]:
            lane = lane_of.get(it.id, 0.0)
            sx, sy = _anchor(a, "right")
            tx, ty = _anchor(b, "left")
            if tx < sx:
                sx, sy = _anchor(a, "left")
                tx, ty = _anchor(b, "right")
            sy += lane
            ty += lane
            if abs(sy - ty) < 0.05:
                pts = [[sx, sy], [tx, ty]]
                route = "straight"
            else:
                mid = (sx + tx) / 2
                pts = [[sx, sy], [mid, sy], [mid, ty], [tx, ty]]
                skip = {it.src, it.tgt}
                if not _path_clear(pts, pos.values(), skip):
                    top = min(a["y"] - a["h"] / 2, b["y"] - b["h"] / 2) - 0.30
                    bottom = max(a["y"] + a["h"] / 2, b["y"] + b["h"] / 2) + 0.30
                    for detour in ([[sx, sy], [sx, top], [tx, top], [tx, ty]],
                                   [[sx, sy], [sx, bottom], [tx, bottom], [tx, ty]]):
                        if _path_clear(detour, pos.values(), skip):
                            pts = detour
                            route = "orthogonal_detour"
                            break
        else:
            lane = ((cross_lane[0] % 3) - 1) * 0.11
            cross_lane[0] += 1
            if a["rank"] <= b["rank"]:
                sx, sy = _anchor(a, "right")
                tx, ty = _anchor(b, "left")
                gap_x = (col_x.get(a.get("col", a["rank"]), sx + 0.5) +
                         width_by_rank.get(a.get("col", a["rank"]), 2.2) + COL_GAP / 2)
            else:
                sx, sy = _anchor(a, "left")
                tx, ty = _anchor(b, "right")
                gap_x = (col_x.get(b.get("col", b["rank"]), tx - 0.5) +
                         width_by_rank.get(b.get("col", b["rank"]), 2.2) + COL_GAP / 2)
            sy += lane
            ty += lane
            gap_x = max(MARGIN / 2, min(canvas_w - MARGIN / 2, gap_x + lane))
            pts = [[sx, sy], [gap_x, sy], [gap_x, ty], [tx, ty]]
        out.append({
            "id": it.id, "src": it.src, "tgt": it.tgt, "type": it.type,
            "directed": it.directed, "effect": it.effect, "uncertain": it.uncertain,
            "negated": it.negated, "modality": it.modality,
            "conditions": list(it.conditions or []),
            "duplicate": duplicate,
            "route": route, "points": [[round(px, 3), round(py, 3)] for px, py in pts],
            "label": it.mediator or "",
        })
    return out


# ---------------------------------------------------------------- collisions
def find_collisions(scene: Dict[str, Any]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    nodes = scene["nodes"]
    ids = [n["id"] for n in nodes]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        issues.append({"code": "G111", "severity": "P0",
                       "message": f"duplicate node ids in scene: {dupes}"})
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            a, b = nodes[i], nodes[j]
            if (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and
                    a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]):
                issues.append({"code": "G101", "severity": "P1",
                               "message": f"node overlap {a['id']} / {b['id']}"})
    others = {n["id"]: n for n in nodes}
    for e in scene["edges"]:
        if e.get("duplicate"):
            continue
        pts = e["points"]
        for k in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[k], pts[k + 1]
            for nid, n in others.items():
                if nid in (e["src"], e["tgt"]):
                    continue
                if _segment_hits_box(x1, y1, x2, y2, n["x"], n["y"] - n["h"] / 2, n["w"], n["h"]):
                    issues.append({"code": "G102", "severity": "P1",
                                   "message": f"edge {e['id']} crosses node {nid}"})
    for n in nodes:
        if n["x"] < 0 or n["y"] < 0 or n["x"] + n["w"] > scene["canvas"]["w"]:
            issues.append({"code": "G103", "severity": "P1",
                           "message": f"node {n['id']} outside canvas"})
    return issues


def _segment_hits_box(x1: float, y1: float, x2: float, y2: float,
                      bx: float, by: float, bw: float, bh: float) -> bool:
    for t in (i / 20 for i in range(1, 20)):
        px, py = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        if bx < px < bx + bw and by < py < by + bh:
            return True
    return False
