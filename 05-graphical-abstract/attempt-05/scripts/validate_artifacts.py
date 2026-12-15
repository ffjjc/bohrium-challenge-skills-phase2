#!/usr/bin/env python3
"""M8b - validation of the produced art and its science.

Two families of checks:

  visual/structural - geometry, text fit, chart-to-data mapping, legend,
                     artifact integrity (SVG parses, PNG/PDF open, sizes);
  scientific        - every element that claims to carry a finding points at a
                     claim that exists and is supported, every plotted number
                     points at a measurement that was found in the source.

A check here is not a prediction of the official score. It answers one
question: would a reviewer who reopens these files find what the report says?
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

def _style_rules():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "resources", "style_profiles.json")
    d = core.load_json(p) or {}
    prof = (d.get("profiles") or {}).get(d.get("active"), {}) or {}
    return prof.get("rules") or {}


_RULES = _style_rules()
MIN_TEXT_SIZE = float(_RULES.get("min_text_size", 8.0))   # design floor for rendered text (px at 1x)
MIN_CONTRAST = float(_RULES.get("min_contrast", 4.5))     # WCAG AA for normal text
import render_svg  # noqa: E402
import export_artifacts as ex  # noqa: E402


def _check(cid, name, ok, detail, severity="P0"):
    return {"id": cid, "name": name, "status": "pass" if ok else "fail",
            "severity": severity, "detail": detail}


def validate(scene, graph, ecc, svg_path, png_path, pdf_path, canvas, font, scale=2.0):
    checks = []
    svg_text = core.read_text(svg_path) if os.path.exists(svg_path) else ""
    audit = render_svg.audit(scene, svg_text) if svg_text else {"parse": "missing", "issues": []}
    checks.append(_check("V01", "svg_parses", audit.get("parse") == "ok",
                         {"parse": audit.get("parse"), "ids": audit.get("ids")}))
    checks.append(_check("V02", "svg_ids_unique_and_refs_resolve",
                         not audit.get("issues"), audit.get("issues", [])))

    overflow = core.check_containment(scene)
    checks.append(_check("V03", "no_canvas_or_panel_overflow", not overflow, overflow[:8]))

    collisions = core.check_collisions(scene)
    checks.append(_check("V04", "no_unexpected_element_overlap", not collisions, collisions[:8]))

    # text fit and minimum legible size
    bad_text = []
    panels = {p["id"]: p["box"] for p in scene.get("panels", [])}
    for e in scene.get("elements", []):
        if e["kind"] != "text":
            continue
        size = e.get("size", 12)
        lines = e.get("lines") or [e.get("text", "")]
        width = max([font.width(l, size, e.get("bold", False)) for l in lines] or [0])
        box = e.get("box", {})
        limit = None
        if e.get("panel") and e["panel"] in panels:
            limit = panels[e["panel"]]["w"] - 8
        if limit and width > limit:
            bad_text.append({"element": e["id"], "width": round(width, 1), "limit": round(limit, 1)})
        if size < MIN_TEXT_SIZE:
            bad_text.append({"element": e["id"], "issue": "text_too_small", "size": size,
                             "min": MIN_TEXT_SIZE})
    checks.append(_check("V05", "text_within_panel_width_and_legible", not bad_text, bad_text[:8]))

    # chart <-> data mapping
    bars = [e for e in scene.get("elements", [])
            if e.get("kind") == "rect" and "bar_value" in e]
    meas = {m["id"]: m for m in graph.get("measurements", [])}
    chart_issues = []
    if bars:
        vals = [b["bar_value"] for b in bars]
        vmax, vmin = max(vals + [0.0]), min(vals + [0.0])
        span = (vmax - vmin) or 1.0
        for b in bars:
            mid = (b.get("sem") or {}).get("measurement_id")
            if not mid:
                chart_issues.append({"bar": b["id"], "issue": "bar without measurement id"})
                continue
            m = meas.get(mid)
            if not m:
                chart_issues.append({"bar": b["id"], "issue": "measurement not in graph", "id": mid})
                continue
            try:
                declared = float(str(m["value"]).strip())
            except (TypeError, ValueError):
                chart_issues.append({"bar": b["id"], "issue": "non numeric value", "id": mid})
                continue
            if abs(declared - b["bar_value"]) > 1e-9:
                chart_issues.append({"bar": b["id"], "issue": "bar value differs from measurement",
                                     "bar": b["bar_value"], "measurement": declared})
            if m.get("verification_status") != "verified_in_source":
                chart_issues.append({"bar": b["id"], "issue": "measurement not verified in source",
                                     "id": mid})
            max_h = max(bb["box"]["h"] for bb in bars)
            expect = abs(declared - vmin) / span
            got = (b["box"]["h"] / max_h) if max_h else 0.0
            if abs(expect - got) > 0.08:
                chart_issues.append({"bar": b["id"], "issue": "bar height not proportional to value",
                                     "expected_ratio": round(expect, 3), "got_ratio": round(got, 3)})
    checks.append(_check("V06", "chart_marks_map_to_source_values", not chart_issues, chart_issues[:8]))

    # evidence wiring
    closed = []
    claims = {c["id"]: c for c in graph.get("claims", [])}
    for e in scene.get("elements", []):
        sem = e.get("sem") or {}
        cid = sem.get("claim_id")
        if cid:
            c = claims.get(cid)
            if not c:
                closed.append({"element": e["id"], "issue": "claim id not in graph", "claim": cid})
            elif c.get("verification_status") != "supported":
                closed.append({"element": e["id"], "issue": "claim drawn without bound evidence",
                               "claim": cid})
        mid = sem.get("measurement_id")
        if mid and mid not in meas:
            closed.append({"element": e["id"], "issue": "measurement id not in graph", "id": mid})
    checks.append(_check("V07", "canvas_elements_bound_to_verified_evidence", not closed, closed[:8]))

    # artifacts
    png = ex.verify_png(png_path, int(canvas["width"] * scale), int(canvas["height"] * scale), tol=3) \
        if png_path and os.path.exists(png_path) else {"ok": False, "exists": False}
    checks.append(_check("V08", "png_exists_opens_and_matches_canvas", png.get("ok", False),
                         {k: png.get(k) for k in ("exists", "width", "height", "bytes",
                                                  "distinct_colors_64x40", "size_mismatch")}))
    pdf = ex.verify_pdf(pdf_path) if pdf_path and os.path.exists(pdf_path) else {"ok": False, "exists": False}
    checks.append(_check("V09", "pdf_exists_opens_single_page", pdf.get("ok", False) and pdf.get("pages") == 1,
                         {k: pdf.get(k) for k in ("exists", "pages", "bytes", "header_ok")}))

    missing = [p for p in (svg_path, png_path, pdf_path) if not p or not os.path.exists(p)]
    checks.append(_check("V10", "all_declared_artifacts_exist", not missing, missing))

    # fonts
    cjk_texts = [e for e in scene.get("elements", []) if e["kind"] == "text"
                 and core.has_cjk(e.get("text", ""))]
    font_ok = font.metrics_source == "pillow-truetype"
    checks.append(_check("V11", "font_metrics_resolved_from_real_font", font_ok,
                         {"metrics_source": font.metrics_source, "cjk_text_elements": len(cjk_texts)},
                         severity="P1"))

    # canvas size consistency between scene and svg header
    hdr_ok = ('width="%s"' % core._num(canvas["width"])) in svg_text and \
             ('height="%s"' % core._num(canvas["height"])) in svg_text
    checks.append(_check("V12", "svg_canvas_matches_scene", hdr_ok,
                         {"canvas": [canvas["width"], canvas["height"]]}))

    # compression integrity: a condition a supported conclusion depends on is not
    # silently dropped. A condition with no bound evidence may be dropped, but then
    # the drop has to be recorded as a warning, not hidden.
    dropped_constraints = [c["id"] for c in graph.get("claims", [])
                           if c.get("role") == "constraint" and c["id"] in set(ecc.get("drop_claims", []))
                           and c.get("verification_status") == "supported"]
    warn_types = {}
    for w in (ecc.get("warnings") or []):
        warn_types.setdefault(w.get("type"), set()).add(w.get("claim"))
    silent = [c["id"] for c in graph.get("claims", [])
              if c.get("role") == "constraint" and c["id"] in set(ecc.get("drop_claims", []))
              and c.get("verification_status") != "supported"
              and c["id"] not in (warn_types.get("essential_without_evidence") or set())]
    checks.append(_check("V13", "conclusion_conditions_retained",
                         not dropped_constraints and not silent,
                         {"dropped_supported_constraints": dropped_constraints,
                          "dropped_without_warning": silent}))

    # text/background contrast: keeps text readable and survives grayscale printing
    low_contrast = []
    for e in scene.get("elements", []):
        if e["kind"] != "text":
            continue
        size = e.get("size", 12)
        b = e.get("box") or {}
        pt = (b.get("x", 0), b.get("y", 0) - size * 0.34)
        bg = core.background_behind(scene, pt, ignore_id=e["id"])
        ratio = core.contrast_ratio(e.get("fill"), bg)
        if ratio is not None and ratio < MIN_CONTRAST:
            low_contrast.append({"element": e["id"], "fg": e.get("fill"), "bg": bg,
                                 "ratio": round(ratio, 2), "min": MIN_CONTRAST})
    checks.append(_check("V14", "text_contrast_meets_wcag_aa", not low_contrast,
                         low_contrast[:8], severity="P1"))

    # V15: every drawn relation arrow traces back to a relation that has located evidence
    rels = {r["id"]: r for r in graph.get("relations", [])}
    srcs = {s["id"]: s for s in graph.get("sources", [])}
    bad_rel = []
    for e in scene.get("elements", []):
        if e["kind"] != "arrow":
            continue
        sem = e.get("sem") or {}
        rid = sem.get("relation_id")
        if not rid:
            continue
        r = rels.get(rid) or {}
        located = [sid for sid in r.get("source_ids", [])
                   if (srcs.get(sid) or {}).get("verification_status") in
                   ("excerpt_located", "excerpt_found_elsewhere")]
        okr = r.get("status", "supported") == "supported" and bool(located)
        if not okr:
            bad_rel.append({"arrow": e["id"], "relation": rid,
                            "status": r.get("status"), "located_sources": located})
    checks.append(_check("V15", "drawn_relations_have_located_evidence", not bad_rel, bad_rel[:8]))

    # V16: a relation arrow must not run across an unrelated scientific object
    crossings = core.check_arrow_crossings(scene)
    checks.append(_check("V16", "relation_arrows_clear_of_scientific_nodes", not crossings,
                         crossings[:8]))

    # V17: visible geometry agrees with the data the element carries
    geom_bad = []
    for e in scene.get("elements", []):
        data = e.get("data") or {}
        b = e.get("box") or {}
        if e["kind"] == "rect" and data.get("px-per-unit") and data.get("baseline") is not None:
            try:
                v = float(str(data.get("bar-value")).replace(",", ""))
                pxu = float(data["px-per-unit"])
                base = float(data["baseline"])
                want_h = abs(v) * pxu
                want_y = base - want_h if v >= 0 else base
                if abs(float(b.get("h", 0)) - want_h) > 0.6 or abs(float(b.get("y", 0)) - want_y) > 0.6:
                    geom_bad.append({"element": e["id"], "value": v, "height": b.get("h"),
                                     "expected_height": round(want_h, 2), "y": b.get("y"),
                                     "expected_y": round(want_y, 2)})
            except (TypeError, ValueError):
                geom_bad.append({"element": e["id"], "issue": "bar data unreadable"})
        if e["kind"] == "circle" and (e.get("sem") or {}).get("kind") == "scientific":
            if float(e.get("r", 0) or 0) <= 0.5:
                geom_bad.append({"element": e["id"], "issue": "scientific circle has no radius"})
    checks.append(_check("V17", "geometry_matches_elements_data", not geom_bad, geom_bad[:8]))

    # V18: compression decisions landed on the canvas (kept claims drawn, dropped ones absent)
    keep = set(ecc.get("keep_claims", []))
    drop = set(ecc.get("drop_claims", []))
    drawn_claim_ids = set()
    for e in scene.get("elements", []):
        sem = e.get("sem") or {}
        if sem.get("claim_id"):
            drawn_claim_ids.add(sem["claim_id"])
        for x in (sem.get("claim_ids") or []):
            drawn_claim_ids.add(x)
    ecc_bad = []
    for c in graph.get("claims", []):
        cid = c["id"]
        on_canvas = cid in drawn_claim_ids
        if cid in drop and on_canvas:
            ecc_bad.append({"claim": cid, "issue": "dropped claim still on canvas"})
        if cid in keep and c.get("verification_status") == "supported" and not on_canvas:
            ecc_bad.append({"claim": cid, "issue": "kept claim not drawn"})
    checks.append(_check("V18", "compression_decisions_landed", not ecc_bad, ecc_bad[:8]))

    failed = [c for c in checks if c["status"] == "fail"]
    p0 = [c for c in failed if c.get("severity") == "P0"]
    return {
        "schema": "scigraph.validation/1",
        "checks": checks,
        "summary": {"total": len(checks), "passed": len(checks) - len(failed),
                    "failed": len(failed), "p0_failed": len(p0)},
        "ok": not p0,
        "artifacts": {"svg": svg_path, "png": png_path, "pdf": pdf_path},
        "note": "internal validation only; it is not an official score and not an independent review",
    }


def run(scene_path, graph_path, ecc_path, svg_path, png_path, pdf_path, out_dir, canvas=None, scale=2.0):
    scene = core.load_json(scene_path)
    graph = core.load_json(graph_path) or {}
    ecc = core.load_json(ecc_path) or {}
    if not scene:
        return {"ok": False, "error": "scene.json not found"}
    canvas = canvas or scene["canvas"]
    font = core.FontBook()
    rep = validate(scene, graph, ecc, svg_path, png_path, pdf_path, canvas, font, scale=scale)
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, "validation_report.json"), rep)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description="M8b validate artifacts and science")
    ap.add_argument("--scene", default="/app/work/scene.json")
    ap.add_argument("--graph", default="/app/work/narrative_graph.json")
    ap.add_argument("--ecc", default="/app/work/compression.json")
    ap.add_argument("--svg", default="/app/output/graphical_abstract.svg")
    ap.add_argument("--png", default="/app/output/graphical_abstract.png")
    ap.add_argument("--pdf", default="/app/output/graphical_abstract.pdf")
    ap.add_argument("--out", default="/app/work")
    a = ap.parse_args(argv)
    rep = run(a.scene, a.graph, a.ecc, a.svg, a.png, a.pdf, a.out)
    print(json.dumps({"ok": rep.get("ok"), "summary": rep.get("summary"),
                      "failed": [c["id"] for c in rep.get("checks", []) if c["status"] == "fail"]},
                     ensure_ascii=False, indent=2))
    return 0 if rep.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
