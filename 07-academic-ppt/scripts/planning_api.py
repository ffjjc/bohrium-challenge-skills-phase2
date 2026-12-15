"""Agent-callable planning interface.

The deterministic planner stays the default. This module gives an agent running in the
official harness three real entry points so that it can plan from the evidence itself:

    prepare  -- read the case, build the evidence ledger, the template inventory and the
                object index, and write planning-brief.json (what may be said, on which
                layout, with which evidence ids)
    revise   -- validate a revised slide plan (faithful summaries, translations and
                reordering are allowed when every sentence stays traceable) and store it
                where run.py will pick it up
    execute  -- prepare, apply a supplied plan, and run the native pipeline end to end

Faithfulness rules enforced by validate_plan:
  * every slide cites evidence ids that exist in the ledger;
  * a verbatim claim must occur in the cited text; a summarised/translated claim must
    record its transform and its evidence ids, and every number in it must appear in the
    cited evidence;
  * the requested slide count and language are respected;
  * generation-only facts (nothing beyond the material) are rejected.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import contract_adapter  # noqa: E402
import evidence_ledger  # noqa: E402
import pptx_inspect  # noqa: E402
import slide_planner  # noqa: E402

TRANSFORMS = ("verbatim", "summarize", "translate", "restructure")


def _jread(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _jwrite(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path


def prepare(case_path, work_dir):
    case = contract_adapter.load_case(case_path)
    os.makedirs(work_dir, exist_ok=True)
    paths = []
    for key in ("paper", "figure", "data", "table", "slides", "template", "deck"):
        paths.extend(case.materials.get(key) or [])
    ledger = evidence_ledger.build(paths, max_pages=60)
    records = [dict(r) for r in ledger.records]
    _jwrite(os.path.join(work_dir, "evidence-ledger.json"),
            {"schema": "scislideguard/evidence-ledger/v1", "records": records})
    inventory = None
    template = case.materials.get("template") or case.materials.get("deck") or []
    if template:
        inventory = pptx_inspect.inspect_template(template[0])
        _jwrite(os.path.join(work_dir, "template-inventory.json"), inventory)
    brief = {
        "schema": "scislideguard/planning-brief/v1",
        "case_id": case.case_id,
        "mode": "edit" if (case.materials.get("deck") or case.materials.get("slides")) and not template else "create",
        "instruction": case.instruction,
        "requirements": case.requirements,
        "language": case.requirements.get("language"),
        "duration_minutes": case.requirements.get("duration_minutes"),
        "evidence": [{"evidence_id": r["evidence_id"], "kind": r.get("kind"), "page": r.get("page"),
                      "section": (r.get("locator") or {}).get("section"),
                      "quote": r.get("quote"), "values": r.get("values")} for r in records],
        "layouts": [{"name": l.get("name"), "index": l.get("layout_index"), "placeholders": l.get("placeholders")}
                    for l in ((inventory or {}).get("layouts") or [])][:20],
        "plan_schema": {
            "mode": "create",
            "language": "string (the requested language)",
            "slides": [{"index": "int", "role": "title|question|approach|result|limitations|conclusion|supporting",
                        "title": "string", "claim": "string", "bullets": ["string"],
                        "evidence_ids": ["EV-0001"], "transform": "verbatim|summarize|translate|restructure",
                        "notes": "string"}],
            "rules": ["cite only evidence ids present in this brief",
                      "verbatim claims must occur in the cited text",
                      "summarised or translated claims must keep every number traceable",
                      "respect slide count and language"],
        },
    }
    path = _jwrite(os.path.join(work_dir, "planning-brief.json"), brief)
    return {"brief": path, "evidence": len(ledger.records), "layouts": len(brief["layouts"])}


def validate_plan(plan, records, requirements):
    """Problems that stop a plan from being used; empty list means the plan is faithful."""
    problems = []
    by_id = {r["evidence_id"]: r for r in records}
    slides = plan.get("slides")
    if not isinstance(slides, list) or not slides:
        return [{"problem": "no_slides"}]
    want = requirements.get("slide_count") or requirements.get("slides")
    if want and len(slides) != int(want):
        problems.append({"problem": "slide_count_mismatch", "expected": int(want), "actual": len(slides)})
    lang = (requirements.get("language") or "").lower()
    if lang and str(plan.get("language") or "").lower()[:2] != lang[:2]:
        problems.append({"problem": "language_mismatch", "expected": lang, "actual": plan.get("language")})
    for s in slides:
        idx = s.get("index")
        ev = s.get("evidence_ids") or []
        tr = s.get("transform") or "verbatim"
        if tr not in TRANSFORMS:
            problems.append({"problem": "unknown_transform", "slide_index": idx, "transform": tr})
        known = [e for e in ev if e in by_id]
        for e in ev:
            if e not in by_id:
                problems.append({"problem": "unknown_evidence_id", "slide_index": idx, "evidence_id": e})
        claim = s.get("claim") or ""
        cjk = bool(re.search(r"[\u4e00-\u9fff]", claim))
        if len(claim.strip()) < (4 if cjk else 12):
            problems.append({"problem": "claim_too_short", "slide_index": idx})
        if not known:
            problems.append({"problem": "slide_without_evidence", "slide_index": idx})
            continue
        cited = " ".join((by_id[e].get("quote") or "") for e in known)
        norm = lambda t: " ".join((t or "").split()).lower()
        if tr == "verbatim" and norm(claim) not in norm(cited):
            problems.append({"problem": "verbatim_claim_not_in_evidence", "slide_index": idx})
        allowed = []
        for e in known:
            allowed.extend({"value": v["value"], "unit": v.get("unit")} for v in (by_id[e].get("values") or []))
        for item in evidence_ledger.extract_numbers(claim):
            ok, _ = (False, None)
            from validate import _supported
            ok, _ = _supported(item["value"], item["unit"], allowed, [])
            if not ok:
                problems.append({"problem": "claim_number_not_in_cited_evidence", "slide_index": idx,
                                 "raw": item["raw"]})
    return problems


def revise(work_dir, plan_path):
    plan = _jread(plan_path)
    brief = _jread(os.path.join(work_dir, "planning-brief.json"))
    records = [{"evidence_id": e["evidence_id"], "quote": e["quote"], "values": e["values"] or []}
               for e in brief["evidence"]]
    problems = validate_plan(plan, records, brief.get("requirements") or {})
    _jwrite(os.path.join(work_dir, "plan-validation.json"),
            {"ok": not problems, "problems": problems, "source": os.path.abspath(plan_path)})
    if problems:
        return {"ok": False, "problems": problems}
    plan["planned_by"] = "agent_semantic"
    _jwrite(os.path.join(work_dir, "slide-plan.json"), plan)
    return {"ok": True, "slides": len(plan["slides"]), "plan": os.path.join(work_dir, "slide-plan.json")}


def execute(case_path, work_dir, out_dir, plan_path=None, config=None):
    prep = prepare(case_path, work_dir)
    rev = None
    if plan_path:
        rev = revise(work_dir, plan_path)
        if not rev.get("ok"):
            return {"status": "plan_rejected", "problems": rev.get("problems"), "prepared": prep}
    import run as run_mod
    summary = run_mod.run(case_path, None, work_dir, out_dir, config, plan_file=(plan_path if rev else None))
    return {"status": summary.get("status"), "prepared": prep, "revised": rev, "run": summary}


def main(argv=None):
    ap = argparse.ArgumentParser(description="agent-callable planning interface for SciSlideGuard")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("prepare")
    p1.add_argument("--case", required=True)
    p1.add_argument("--work", required=True)
    p2 = sub.add_parser("revise")
    p2.add_argument("--work", required=True)
    p2.add_argument("--plan", required=True)
    p3 = sub.add_parser("execute")
    p3.add_argument("--case", required=True)
    p3.add_argument("--work", required=True)
    p3.add_argument("--out", required=True)
    p3.add_argument("--plan")
    p3.add_argument("--config")
    args = ap.parse_args(argv)
    if args.cmd == "prepare":
        out = prepare(args.case, args.work)
    elif args.cmd == "revise":
        out = revise(args.work, args.plan)
    else:
        out = execute(args.case, args.work, args.out, args.plan, args.config)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if not isinstance(out, dict) or out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
