"""Compose the `data` document that finalize_result.py maps onto the contract.

Derives per-slide claim text, evidence ids and a human-readable source locator
from plan.json, claims.json, the evidence index and the validation reports.
Status is downgraded when a validation failed or the render page count did not
match, so a broken pipeline cannot report success.
"""

import argparse
import json
import os


def load(path, default=None):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--evidence", required=True, action="append")
    ap.add_argument("--build", required=True)
    ap.add_argument("--layout", default=None)
    ap.add_argument("--science", default=None)
    ap.add_argument("--content", default=None)
    ap.add_argument("--integrity", default=None)
    ap.add_argument("--figures", default=None)
    ap.add_argument("--render", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--evidence-map", default=None)
    args = ap.parse_args()

    plan = load(args.plan)
    claims_doc = load(args.claims) or {}
    claims = claims_doc.get("claims", [])
    indexes = [load(p) for p in args.evidence]
    evidence = {}
    for idx in indexes:
        for e in idx.get("evidence", []):
            evidence[e["evidence_id"]] = e
    build = load(args.build, {})
    layout = load(args.layout, {})
    science = load(args.science, {})
    content = load(args.content, {})
    integrity = load(args.integrity, {})
    figures = load(args.figures, {})
    render = load(args.render, {})

    by_slide = {}
    for c in claims:
        for s in c.get("slides", []):
            by_slide.setdefault(s, []).append(c)

    # The built deck is authoritative for slide order and titles, because edit
    # mode keeps pre-existing slides that never appear in plan.json.
    deck_slides = (build or {}).get("slides") or []
    plan_by_no = {s.get("slide_no"): s for s in plan.get("slides", [])}
    if deck_slides:
        order = []
        for i, d in enumerate(deck_slides):
            texts = d.get("texts") or []
            order.append({"slide_no": d.get("index", i + 1), "title": texts[0] if texts else "",
                          "plan": None})
        plan_entries = list(plan.get("slides", []))
        for e in plan.get("edit_existing", []):
            plan_entries.append({"slide_no": e.get("slide"), "title": e.get("title"),
                                 "role": "edited"})
        # 1) stable page identifier (build index vs plan slide_no/slide)
        for p in plan_entries:
            pno = p.get("slide_no")
            for entry in order:
                if entry["plan"] is None and pno is not None and entry["slide_no"] == pno:
                    entry["plan"] = p
                    break
        # 2) fallback by title in order, so duplicated titles map once
        for p in plan_entries:
            for entry in order:
                if entry["plan"] is None and entry["title"].strip() == (p.get("title") or "").strip():
                    entry["plan"] = p
                    try:
                        entry["slide_no"] = p.get("slide_no", entry["slide_no"])
                    except Exception:
                        pass
                    break
    else:
        plan_entries = list(plan.get("slides", []))
        for e in plan.get("edit_existing", []):
            plan_entries.append({"slide_no": e.get("slide"), "title": e.get("title"),
                                 "role": "edited"})
        order = [{"slide_no": s.get("slide_no"), "title": s.get("title") or "", "plan": s}
                 for s in plan_entries]

    slides = []
    for entry in order:
        no = entry["slide_no"]
        p = entry["plan"]
        cs = by_slide.get(p.get("slide_no"), []) if p else []
        eids = []
        for c in cs:
            for e in c.get("evidence_ids", []):
                if e not in eids:
                    eids.append(e)
        locs = []
        for e in eids:
            rec = evidence.get(e)
            if not rec:
                continue
            locs.append("p%d %s (%s)" % (rec["pdf_page"], (rec.get("section") or "")[:24], e))
        role = (p or {}).get("role")
        if cs:
            claim = " ".join(c["text"] for c in cs)
        elif role == "title":
            claim = "标题页，无独立论点"
        elif p is None:
            claim = "保留自原稿，本次未改写"
        else:
            claim = "页面无论点绑定"
        slides.append({
            "slide_no": no,
            "title": entry["title"] or (p.get("title") if p else "") or "",
            "claim": claim,
            "evidence_ids": eids,
            "source_locator": "; ".join(locs) if locs else "n/a",
        })

    problems = []
    if not build or build.get("slide_count") != len(slides):
        problems.append("build manifest missing or slide count mismatch")
    if layout.get("status") != "pass":
        problems.append("layout validation: %s" % layout.get("status"))
    if science.get("status") != "pass":
        problems.append("science validation: %s" % science.get("status"))
    if content.get("status") != "pass":
        problems.append("pptx content validation: %s" % content.get("status"))
    if integrity and integrity.get("status") != "pass":
        problems.append("slide integrity validation: %s" % integrity.get("status"))
    if figures and figures.get("status") != "pass":
        problems.append("figure integrity validation: %s" % figures.get("status"))
    if build and build.get("timing_ok") is False:
        problems.append("speaking time plan does not match target duration")
    if render.get("status") != "success":
        problems.append("render failed: %s" % render.get("status"))
    elif render.get("page_count_match") is not True:
        problems.append("render page count mismatch")
    if not render.get("pdf_sha256"):
        problems.append("render manifest lacks bound PDF SHA-256")
    elif render.get("pptx_sha256") and build.get("deck_sha256") and render.get("pptx_sha256") != build.get("deck_sha256"):
        problems.append("render source PPTX hash differs from build manifest")

    data = {
        "case_id": plan.get("case_id"),
        "status": "success" if not problems else "partial",
        "artifacts": {"deck.pptx": "deck.pptx", "deck.pdf": "deck.pdf"},
        "slides": slides,
        "notes_coverage": round(build.get("notes_parts", 0) / max(1, build.get("slide_count", 1)), 3),
        "uncertainty": [],
        "changes": [],
    }
    data["uncertainty"].extend(problems)
    renderer = (render.get("renderer") or "none")
    data["uncertainty"].append("preview_pdf 由 %s 渲染，仅用于本地核对，不代表官方容器渲染结果" % renderer)
    for ch in build.get("changes", []) or []:
        if isinstance(ch, dict):
            data["changes"].append("%s: %s" % (ch.get("change"), ch.get("detail", "")))
        else:
            data["changes"].append(str(ch))
    figs = [f for idx in indexes for f in idx.get("figures", [])]
    if figs:
        data["changes"].append("figure images cropped from the source PDF (%d figures, no redraw)" % len(figs))
    if not science.get("claims"):
        data["uncertainty"].append("science_validation.json 未包含逐条校验结果")

    data["provenance"] = [{"slide_no": s["slide_no"], "evidence_ids": s["evidence_ids"],
                           "source_locator": s["source_locator"]} for s in slides]
    for sc in claims_doc.get("source_conflicts", []) or []:
        data["uncertainty"].append("source conflict (%s): %s -> %s" % (
            sc.get("claim_id"), sc.get("conflict"), sc.get("resolution")))
    # unresolved scientific caveats travel into the result honestly
    for cl in science.get("claims", []) or []:
        if cl.get("status") in ("partial", "unverifiable"):
            data["uncertainty"].append("claim %s: %s (verdict=%s)" % (
                cl.get("claim_id"), cl.get("status"), cl.get("semantic_verdict")))
        for i in cl.get("issues", []) or []:
            if i.get("level") == "P1" and i.get("code", "").startswith("semantic_"):
                data["uncertainty"].append("claim %s: %s" % (cl.get("claim_id"), i.get("code")))
    for i in (content or {}).get("issues", []) or []:
        data["uncertainty"].append("pptx content: %s" % i.get("code"))
    for i in (integrity or {}).get("issues", []) or []:
        data["uncertainty"].append("slide integrity: %s (%s)" % (i.get("code"), i.get("detail")))
    for i in (figures or {}).get("issues", []) or []:
        data["uncertainty"].append("figure integrity: %s (%s)" % (i.get("code"), i.get("detail")))
    if args.evidence_map:
        emap = {"schema": "paper2deck/slide-evidence-map/v1", "case_id": plan.get("case_id"),
                "source_files": [idx.get("source") for idx in indexes],
                "slides": slides}
        with open(args.evidence_map, "w", encoding="utf-8") as f:
            json.dump(emap, f, ensure_ascii=False, indent=2)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(json.dumps({"slides": len(slides), "status": data["status"],
                      "notes_coverage": data["notes_coverage"], "problems": problems},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
