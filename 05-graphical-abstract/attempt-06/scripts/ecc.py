#!/usr/bin/env python3
"""M4 - Evidence-Constrained Compression (ECC).

Decides what earns scarce canvas space and what moves to the caption or is
dropped, while refusing to drop a condition that a retained conclusion depends
on.

The classification is rule based and auditable. Every decision is written into
``compression.json`` with a reason, so a reviewer can disagree with a specific
line rather than with the figure as a whole.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

CORE_ROLES = ["question", "method", "mechanism", "result", "conclusion"]


def _ablate(name: str) -> bool:
    """Experimental control switch for this project's ablation runs only
    (SGAB_ABLATE=ecc keeps every claim on the canvas). Not a production option.
    """
    return name in (os.environ.get("SGAB_ABLATE") or "").lower()


def _approx_capacity(canvas_w, canvas_h, panels, body_size=11.5):
    """Rough text capacity per panel, in characters. Used only to warn."""
    out = {}
    for p in panels:
        b = p.get("box") or {}
        w = b.get("w", canvas_w / max(1, len(panels)))
        h = b.get("h", canvas_h * 0.4)
        usable_w = max(40.0, w - 36)
        line_h = body_size * 1.32
        usable_h = max(line_h, h - 74)
        chars_per_line = max(8, int(usable_w / (body_size * 0.52)))
        lines = int(usable_h / line_h)
        out[p["id"]] = chars_per_line * lines
    return out


def compress(graph: dict, canvas: dict, panel_boxes: dict | None = None):
    claims = graph.get("claims", [])
    measurements = graph.get("measurements", [])
    panels = graph.get("panels", [])
    decisions, errors, warnings = [], [], []

    keep_claims, caption_claims, drop_claims = [], [], []
    placed = {}
    for p in panels:
        for cid in (p.get("points") or []):
            placed.setdefault(cid, []).append(p["id"])
    if _ablate("ecc"):
        keep_claims = [c["id"] for c in claims]
        for c in claims:
            decisions.append({"item": c["id"], "class": "essential", "decision": "keep",
                              "reason": "ECC ablated: every claim stays on the canvas"})
    else:
        by_id = {c["id"]: c for c in claims}
        keep_set, cap_set, drop_set = set(), set(), set()

        def _decide(cid, cls, decision, reason):
            rec = {"item": cid, "class": cls, "decision": decision, "reason": reason}
            decisions.append(rec)
            if decision == "keep":
                keep_set.add(cid)
            elif decision == "caption":
                cap_set.add(cid)
            else:
                drop_set.add(cid)

        # 1) claims that a panel actually places: the first supported one is drawn
        #    in the panel, later supported ones move to the caption line
        for p in panels:
            kept_here = 0
            for cid in (p.get("points") or []):
                c = by_id.get(cid)
                if not c:
                    continue
                supported = c.get("verification_status") == "supported"
                role = c.get("role", "supporting")
                if not supported:
                    if cid not in drop_set and cid not in keep_set and cid not in cap_set:
                        _decide(cid, "unverified", "drop",
                                "no bound evidence: the statement is not printed")
                        if role in CORE_ROLES:
                            warnings.append({"type": "essential_without_evidence", "claim": cid,
                                             "detail": "core narrative element dropped because no "
                                                       "source supports it"})
                elif role == "constraint":
                    if cid not in cap_set:
                        _decide(cid, "constraint", "caption",
                                "condition that qualifies a result; kept in the caption line")
                elif kept_here == 0:
                    if cid not in keep_set:
                        _decide(cid, "essential", "keep",
                                "first supported statement of panel %s (%s)" % (p["id"], role))
                    kept_here += 1
                elif cid not in keep_set and cid not in cap_set:
                    _decide(cid, "supporting", "caption",
                            "second supported statement of panel %s; shown in the caption line" % p["id"])
        # 2) claims no panel places
        for c in claims:
            cid = c["id"]
            if cid in keep_set or cid in cap_set or cid in drop_set:
                continue
            supported = c.get("verification_status") == "supported"
            role = c.get("role", "supporting")
            if not supported:
                _decide(cid, "unverified", "drop",
                        "no bound evidence and not placed in any panel")
            elif role == "constraint":
                _decide(cid, "constraint", "caption",
                        "condition the conclusion depends on; kept in the caption line")
            elif role == "conclusion":
                _decide(cid, "essential", "keep",
                        "conclusion carried by the headline; not tied to one panel")
            else:
                _decide(cid, "supporting", "caption",
                        "supported statement not placed in any panel; kept in the caption line")
        keep_claims = [c["id"] for c in claims if c["id"] in keep_set]
        caption_claims = [c["id"] for c in claims if c["id"] in cap_set]
        drop_claims = [c["id"] for c in claims if c["id"] in drop_set]

    # constraints that a kept claim depends on must not be dropped
    kept_set = set(keep_claims)
    for c in claims:
        if c["id"] not in kept_set:
            continue
        scope = c.get("scope") or ""
        if scope and not any(m.get("condition") and scope[:12] in (m.get("condition") or "")
                             for m in measurements):
            warnings.append({"type": "claim_scope_not_traced_to_measurement", "claim": c["id"],
                             "scope": scope[:60]})
    for cid in drop_claims:
        c = next(x for x in claims if x["id"] == cid)
        if c.get("role") == "constraint":
            errors.append({"type": "dropped_required_constraint", "claim": cid})

    mm_keep, mm_caption = [], []
    for m in measurements:
        val = str(m.get("value", ""))
        central = any(p.get("measurements") and m["id"] in p["measurements"] for p in panels)
        numeric = re.match(r"^[-+]?\d+(?:\.\d+)?$", val.strip())
        verified = m.get("verification_status") == "verified_in_source"
        if central and numeric and not verified:
            # a number that the material does not contain is never drawn, however central
            mm_caption.append(m["id"])
            decisions.append({"item": m["id"], "class": "essential", "decision": "drop",
                              "reason": "value not found in the cited material; a chart mark would "
                                        "turn an unverified number into a visual fact"})
            warnings.append({"type": "unverified_measurement_not_plotted", "measurement": m["id"],
                             "value": val})
        elif central and numeric:
            mm_keep.append(m["id"])
            decisions.append({"item": m["id"], "class": "essential", "decision": "plot",
                              "reason": "numeric value named by a panel and verified in the source"})
        elif numeric:
            mm_caption.append(m["id"])
            decisions.append({"item": m["id"], "class": "supporting", "decision": "caption",
                              "reason": "numeric value not required by any panel"})
        else:
            mm_caption.append(m["id"])
            decisions.append({"item": m["id"], "class": "supporting", "decision": "caption",
                              "reason": "non-numeric measurement; cannot be plotted as a chart mark"})
        if not m.get("unit"):
            warnings.append({"type": "value_without_unit", "measurement": m["id"]})

    capacity = {}
    over = []
    if panel_boxes:
        capacity = _approx_capacity(canvas.get("width", 1200), canvas.get("height", 750), panel_boxes)
        for pid, cap in capacity.items():
            panel = next((p for p in panels if p["id"] == pid), None)
            if not panel:
                continue
            need = sum(len(next((c["text"] for c in claims if c["id"] == cid), ""))
                       for cid in panel.get("points", []))
            panel["text_need_chars"] = need
            panel["capacity_chars"] = cap
            if need > cap:
                over.append({"panel": pid, "need": need, "capacity": cap})
                warnings.append({"type": "panel_text_over_capacity", "panel": pid,
                                 "need": need, "capacity": cap})

    record = {
        "schema": "scigraph.compression/1",
        "keep_claims": keep_claims, "caption_claims": caption_claims, "drop_claims": drop_claims,
        "plot_measurements": mm_keep, "caption_measurements": mm_caption,
        "decisions": decisions,
        "constraints_retained": [c["id"] for c in claims if c.get("role") == "constraint"],
        "capacity": capacity, "over_capacity": over,
        "errors": errors, "warnings": warnings,
        "policy": {
            "essential": "research question, core method, main result, conclusion",
            "constraint": "experimental condition the conclusion depends on",
            "supporting": "secondary data, kept as caption text",
            "redundant": "duplicates and decoration, dropped",
        },
        "ok": not errors,
    }
    return record


def run(graph_path, out_dir, panel_boxes=None, canvas=None):
    graph = core.load_json(graph_path)
    if not graph:
        return {"ok": False, "error": "narrative_graph.json not found"}
    canvas = canvas or {"width": 1200, "height": 750}
    rec = compress(graph, canvas, panel_boxes)
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, "compression.json"), rec)
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(description="M4 evidence-constrained compression")
    ap.add_argument("--graph", default="/app/work/narrative_graph.json")
    ap.add_argument("--out", "--work", dest="out", default="/app/work")
    a = ap.parse_args(argv)
    rec = run(a.graph, a.out)
    print(json.dumps({"ok": rec.get("ok"), "keep": len(rec.get("keep_claims", [])),
                      "caption": len(rec.get("caption_claims", [])),
                      "plot": len(rec.get("plot_measurements", [])),
                      "errors": rec.get("errors", [])}, ensure_ascii=False, indent=2))
    return 0 if rec.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
