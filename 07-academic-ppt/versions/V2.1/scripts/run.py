"""SciSlideGuard entry point.

Usage:
    python run.py --case /input/case.json [--task-md task.md] --work /app/work --out /app/output

Runs: probe -> contract -> evidence -> template/deck inspection -> plan ->
generate or edit -> render -> validate -> bounded repair -> package result.
Every stage is timed; a soft budget keeps the run inside the official envelope.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import contract_adapter  # noqa: E402
import evidence_ledger  # noqa: E402
import pptx_diff  # noqa: E402
import pptx_edit  # noqa: E402
import pptx_generate  # noqa: E402
import pptx_inspect  # noqa: E402
import pptx_render  # noqa: E402
import runtime_probe  # noqa: E402
import slide_planner  # noqa: E402
from evidence_ledger import extract_numbers  # noqa: E402
import validate as validate_mod  # noqa: E402
import versioning  # noqa: E402


def load_config(path=None):
    candidates = [path, os.path.join(HERE, "..", "config", "defaults.json")]
    for c in candidates:
        if c and os.path.exists(c):
            with open(c, "r", encoding="utf-8") as fh:
                return json.load(fh)
    return {}


def jwrite(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path


class Timer:
    def __init__(self, budget):
        self.t0 = time.time()
        self.budget = budget or {}
        self.stages = {}

    def stage(self, name, fn, *a, **kw):
        t = time.time()
        out = fn(*a, **kw)
        self.stages[name] = round(time.time() - t, 2)
        return out

    def elapsed(self):
        return round(time.time() - self.t0, 2)

    def remaining(self):
        total = float(self.budget.get("wall_clock_target_seconds", 780))
        return max(0.0, total - self.elapsed())


def _repair_overflow(pptx_path, issues, out_path, min_pt=12.0, step=2.0):
    """Shrink only the runs of shapes reported as overflowing; never edits text content."""
    from pptx import Presentation
    from pptx.util import Pt

    targets = {}
    for i in issues:
        if i.get("code") == "text_overflow":
            d = i["detail"]
            targets.setdefault(d["slide_index"], set()).add(d["shape"])
    if not targets:
        return None
    prs = Presentation(pptx_path)
    touched = []
    for si, names in targets.items():
        if si >= len(prs.slides):
            continue
        for sh in prs.slides[si].shapes:
            if sh.name not in names or not getattr(sh, "has_text_frame", False):
                continue
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    cur = r.font.size.pt if r.font.size is not None else 18.0
                    r.font.size = Pt(max(min_pt, cur - step))
                    touched.append({"slide_index": si, "shape": sh.name, "from_pt": cur, "to_pt": max(min_pt, cur - step)})
    if not touched:
        return None
    prs.save(out_path)
    return {"operation": "reduce_font_size_on_overflow", "changes": touched, "output": out_path}


def _deck_numbers(deck_index):
    """Numbers already present in the supplied deck: the deck itself is their source."""
    out = set()
    for slide in (deck_index or {}).get("slides") or []:
        for obj in slide.get("shapes") or []:
            for item in extract_numbers(obj.get("text") or ""):
                out.add((round(item["value"], 9), item["unit"]))
    return out


def run(case_path, task_md_path, work_dir, out_dir, config_path=None, plan_file=None):
    cfg = load_config(config_path)
    budget = cfg.get("budget", {})
    limits = cfg.get("limits", {})
    timer = Timer(budget)
    pptx_render.set_deadline(timer.t0 + float(budget.get("wall_clock_target_seconds", 780)))
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)

    # 1. contract
    case = contract_adapter.load_case(case_path)
    task_text = ""
    if task_md_path and os.path.exists(task_md_path):
        with open(task_md_path, "r", encoding="utf-8", errors="replace") as fh:
            task_text = fh.read()
    case.conflicts = contract_adapter.detect_task_conflict(case, task_text)
    mode = case.mode()
    jwrite(os.path.join(work_dir, "case-spec.json"), case.summary())

    # 2. probe
    probe_inputs = {k: (v[0] if v else None) for k, v in case.materials.items()}
    probe = timer.stage("probe", runtime_probe.probe, probe_inputs)
    jwrite(os.path.join(work_dir, "runtime-probe.json"), probe)

    # 3. evidence
    source_paths = []
    for role in ("paper", "data", "figure", "outline", "other"):
        source_paths.extend(case.materials.get(role) or [])
    ledger = timer.stage("evidence", evidence_ledger.build, source_paths, max_pages=60)
    jwrite(os.path.join(work_dir, "evidence-ledger.json"), {"summary": ledger.summary(), "records": ledger.records})

    store = versioning.VersionStore(work_dir)
    change_entries = []
    template_path = case.primary("template")
    deck_path = case.primary("deck")
    working = os.path.join(work_dir, "working.pptx")
    plan = None
    generation_report = None
    edit_result = None
    scope_report = None
    before_index = None
    edit_result = None
    claim_map = {}

    # 4. plan + produce
    if mode == "edit" and deck_path:
        template_path = template_path or deck_path
        inventory = timer.stage("inspect_template", pptx_inspect.inspect_template, template_path)
        jwrite(os.path.join(work_dir, "template-inventory.json"), inventory)
        before_index = timer.stage("inspect_deck", pptx_inspect.inspect_deck, deck_path)
        jwrite(os.path.join(work_dir, "object-index-before.json"), before_index)
        store.snapshot("original-input", deck_path, "input", "reference",
                       notes="untouched user deck; edits are applied to a copy")
        plan = timer.stage("plan", slide_planner.plan_edit, case, before_index, ledger, limits)
        jwrite(os.path.join(work_dir, "slide-plan.json"), plan)
        edit_result = timer.stage("edit", pptx_edit.apply_operations, deck_path, plan, working,
                                  os.path.join(work_dir, "snapshots", "pre-edit.pptx"))
        jwrite(os.path.join(work_dir, "edit-result.json"), edit_result)
        change_entries.append({"round": 0, "kind": "edit", "operations": edit_result["operations"]})
        if not edit_result["all_ok"]:
            rb = store.rollback(working)
            change_entries.append({"round": 0, "kind": "rollback", "detail": rb})
        store.snapshot("edited", working, "edit", "candidate",
                       notes="object-level edit with protected non-target objects")
    else:
        if not template_path:
            raise SystemExit("case provides no template and no deck; cannot build a presentation")
        inventory = timer.stage("inspect_template", pptx_inspect.inspect_template, template_path)
        jwrite(os.path.join(work_dir, "template-inventory.json"), inventory)
        assets = pptx_generate.build_assets(ledger, sum((case.materials.get(r) or [] for r in ("figure", "data")), []))
        jwrite(os.path.join(work_dir, "assets.json"), assets)
        plan = timer.stage("plan", slide_planner.plan_create, ledger, case.requirements, inventory, limits, assets)
        if plan_file and os.path.exists(plan_file):
            plan = _apply_agent_plan(plan, json.load(open(plan_file, encoding="utf-8")), ledger.records)
        jwrite(os.path.join(work_dir, "slide-plan.json"), plan)
        generation_report = timer.stage("generate", pptx_generate.generate, template_path, plan, working, assets)
        jwrite(os.path.join(work_dir, "generation-report.json"), generation_report)
        change_entries.append({"round": 0, "kind": "generate",
                               "slides": len(plan["slides"]),
                               "layouts": [s["layout"] for s in generation_report["slides"]]})
        store.snapshot("generated", working, "generate", "candidate", notes="native generation on the supplied template")

    for s in (plan.get("slides") or []):
        claim_map[str(s.get("index"))] = s.get("evidence_ids") or []

    # 5. render + validate (+ bounded repair)
    conversions = cfg.get("science", {}).get("allowed_unit_conversions", [])
    baseline_numbers = _deck_numbers(before_index) if before_index is not None else None
    render_rep = None
    validation = None
    repair_log = []
    max_rounds = int(limits.get("max_repair_rounds", 2))
    for rnd in range(max_rounds + 1):
        render_rep = timer.stage("render%d" % rnd, pptx_render.render, working, os.path.join(work_dir, "render%d" % rnd),
                                 int(cfg.get("render", {}).get("png_dpi", 110)))
        after_index = timer.stage("inspect%d" % rnd, pptx_inspect.inspect_deck, working)
        if before_index is not None:
            auth_fields = []
            for o in (plan.get("operations") or []):
                if o.get("op") in ("replace_text", "set_text"):
                    auth_fields.append({"slide_index": o.get("slide_index"), "shape_id": o.get("shape_id"),
                                        "fields": ["text", "equation"] if o.get("op") == "set_text" else ["text"]})
                elif o.get("op") == "replace_image":
                    auth_fields.append({"slide_index": o.get("slide_index"), "shape_id": o.get("shape_id"),
                                        "fields": ["image"]})
            auth_notes = [o.get("slide_index") for o in (plan.get("operations") or []) if o.get("op") == "set_notes"]
            scope_report = pptx_diff.report(before_index, after_index, authorised=auth_fields,
                                            authorised_notes=auth_notes)
            scope_report["status"] = "PASS" if scope_report.get("clean") else "FAIL"
        validation = timer.stage("validate%d" % rnd, validate_mod.validate, working, after_index,
                                 ledger.records, conversions, render_rep, limits, claim_map, scope_report,
                                 {str(s.get("index")): s.get("role") for s in (plan.get("slides") or [])},
                                 baseline_numbers,
                                 (assets if mode != "edit" else None), _claim_texts(plan),
                                 generation_report)
        jwrite(os.path.join(work_dir, "validation-round%d.json" % rnd), validation)
        if validation["ok"] or rnd == max_rounds or timer.remaining() < 60:
            break
        repaired = _repair_overflow(working, validation["visual"].get("issues", []), working)
        if not repaired:
            break
        repaired["round"] = rnd + 1
        repair_log.append(repaired)
        change_entries.append({"round": rnd + 1, "kind": "repair", "detail": repaired["operation"],
                               "changes": len(repaired["changes"])})
        store.snapshot("repaired-%d" % (rnd + 1), working, "repair", "candidate",
                       notes="deterministic font-size reduction on overflowing shapes only")

    final_index = pptx_inspect.inspect_deck(working)
    jwrite(os.path.join(work_dir, "object-index-after.json"), final_index)

    # 6. publish artifacts
    pptx_out = os.path.join(out_dir, "presentation.pptx")
    _copy(working, pptx_out)
    pdf_src = render_rep.get("pdf") if render_rep else None
    if pdf_src and os.path.exists(pdf_src):
        _copy(pdf_src, os.path.join(out_dir, "presentation.pdf"))
    prev_src = render_rep.get("preview_dir") if render_rep else None
    if prev_src and os.path.isdir(prev_src):
        pdst = os.path.join(out_dir, "previews")
        os.makedirs(pdst, exist_ok=True)
        for f in sorted(os.listdir(prev_src)):
            if f.lower().endswith(".png"):
                _copy(os.path.join(prev_src, f), os.path.join(pdst, f))

    jwrite(os.path.join(out_dir, "slide-plan.json"), plan)
    jwrite(os.path.join(out_dir, "evidence-map.json"), _evidence_map(plan, ledger))
    jwrite(os.path.join(out_dir, "validation-report.json"), validation)
    versioning.append_change_log(os.path.join(out_dir, "change-log.json"), change_entries)
    store.record(work_dir)
    _copy(os.path.join(work_dir, "version-record.json"), os.path.join(out_dir, "version-record.json"))

    # 7. result.json
    issues_p0 = validation["counts"]["P0"]
    scope_status = (scope_report or {}).get("status", "NOT_RUN")
    visual_status = validation["visual"].get("status")
    visual_ok = visual_status == "PASS"
    edit_ok = True
    if before_index is not None:
        ops_ok = all(o.get("status") == "done" for o in ((edit_result or {}).get("operations") or []))
        target_ok = bool((scope_report or {}).get("target_completed"))
        edit_ok = ops_ok and target_ok and bool(plan.get("operations"))
    if issues_p0 or scope_status == "FAIL" or (before_index is not None and not edit_ok):
        status = "failed"
    elif not visual_ok or validation["science"]["number_support_rate"] not in (None, 1.0):
        status = "partial"
    else:
        status = "success"
    uncertainty = _uncertainty(validation, render_rep, case, ledger, probe)
    links = contract_adapter.artifact_links(out_dir)
    payload = {
        "case_id": case.case_id,
        "status": status,
        "mode": mode,
        "summary": _summary(plan, mode, validation),
        "slides": [{"index": s.get("index"), "role": s.get("role"), "claim": s.get("claim"),
                    "evidence_ids": s.get("evidence_ids"), "layout": (s.get("layout") or {}).get("name")}
                   for s in (plan.get("slides") or [])]
        or ([{"index": s.get("index"), "title": s.get("title_text"),
              "objects": len(s.get("shapes") or []), "notes": bool(s.get("notes"))}
             for s in ((after_index or {}).get("slides") or [])] if mode == "edit" else []),
        "edit_plan": ({"instruction": plan.get("instruction"), "target": plan.get("target"),
                       "operations": plan.get("operations"), "ambiguities": plan.get("ambiguities"),
                       "protected_objects": len(plan.get("protected_objects") or [])}
                      if mode == "edit" else None),
        "notes": [{"index": s.get("index"), "notes": s.get("notes")} for s in (plan.get("slides") or [])],
        "evidence": _evidence_map(plan, ledger),
        "changes": change_entries,
        "uncertainty": uncertainty,
        "validation": {"ok": validation["ok"], "counts": validation["counts"],
                       "structure": validation["structure"]["facts"],
                       "science": {k: v for k, v in validation["science"].items() if k not in ("issues", "slides")},
                       "visual": {k: v for k, v in validation["visual"].items() if k not in ("issues",)},
                       "equations": validation.get("equations"),
                       "scope_status": scope_status,
                       "scope": _scope_digest(scope_report)},
        "artifacts": links,
        # official public interface names (interface-example): same artifacts, mapped explicitly
        "editable_source": _editable_source(out_dir, links),
        "export_artifact": _export_artifact(out_dir, links, render_rep),
        "content_map": _content_map(plan, ledger, mode, after_index),
        "compliance_checks": _compliance_checks(validation, scope_status, scope_report, inventory, render_rep),
        "exceptions": _exceptions(validation, render_rep, plan, build_info_hint=None),
        "renderer": {"backend": render_rep.get("backend") if render_rep else None,
                     "version": render_rep.get("backend_version") if render_rep else None,
                     "pdf_pages": render_rep.get("pdf_pages") if render_rep else None},
        "version": {"record": "version-record.json", "head": (store.versions[-1] if store.versions else None)},
        "template": {"path": os.path.abspath(template_path) if template_path else None,
                     "fingerprint": (inventory.get("template_fingerprint") if inventory else None),
                     "masters": (inventory.get("master_count") if inventory else None),
                     "layouts": (inventory.get("layout_count") if inventory else None)},
        "metrics": {"wall_clock_seconds": timer.elapsed(), "stage_seconds": timer.stages,
                    "evidence_records": len(ledger.records), "slides": len(plan.get("slides") or []),
                    "repair_rounds": len(repair_log)},
    }
    result, build_info = contract_adapter.build_result(case, payload, extra_meta={        "case_path": case.case_path,
        "run": {
            "status": status,
            "mode": mode,
            "validation_counts": validation["counts"],
            "visual_status": validation["visual"].get("status"),
            "number_support_rate": validation["science"].get("number_support_rate"),
            "scope_status": scope_status,
            "edit_target_completed": (scope_report or {}).get("target_completed") if before_index is not None else None,
            "ambiguities": plan.get("ambiguities") or [],
            "result_slide_count": len([s for s in ((after_index or {}).get("slides") or [])]) or None,
        },
        "metrics": {
            "wall_clock_seconds": round(timer.elapsed(), 3),
            "stage_seconds": timer.stages,
            "evidence_records": len(ledger.records),
            "slides": len(plan.get("slides") or []),
            "repair_rounds": len(repair_log),
            "renderer_backend": render_rep.get("backend") if render_rep else None,
        },
    })
    result_check = contract_adapter.validate_result(result, case)
    unfilled = build_info.get("unresolved_required") or result_check.get("unresolved_required") or []
    if unfilled and result.get("status") == "success":
        # a declared required field we cannot fill means the result is not fully conformant
        result["status"] = "partial"
        status = "partial"
        if isinstance(result.get("_meta"), dict):
            result["_meta"].setdefault("run", {})["status"] = "partial"
            result["_meta"]["run"]["downgraded_because"] = (
                "declared required fields could not be filled: %s" % ", ".join(unfilled))
    jwrite(os.path.join(out_dir, "result.json"), result)
    # re-validate what was actually written: the published file is the artifact a reviewer reads
    published = json.load(open(os.path.join(out_dir, "result.json"), encoding="utf-8"))
    post_check = contract_adapter.validate_result(published, case)
    if not post_check["ok"]:
        if published.get("status") == "success":
            published["status"] = "partial"
            status = "partial"
            if isinstance(published.get("_meta"), dict):
                published["_meta"].setdefault("run", {})["status"] = "partial"
                published["_meta"]["run"]["downgraded_because"] = (
                    "published result failed contract re-validation: %s"
                    % ", ".join(sorted({p.get("problem") for p in post_check["problems"] if p.get("problem")})))
        if isinstance(published.get("_meta"), dict):
            published["_meta"].setdefault("run", {})["contract_problems"] = post_check["problems"][:20]
        jwrite(os.path.join(out_dir, "result.json"), published)
    jwrite(os.path.join(work_dir, "contract-build.json"), {"build": build_info, "validation": result_check,
                                                          "post_publish_validation": post_check,
                                                          "conflicts": case.conflicts})
    return {"status": status, "result_path": os.path.join(out_dir, "result.json"),
            "validation": validation["counts"], "contract": result_check,
            "wall_clock_seconds": timer.elapsed(), "stage_seconds": timer.stages}


ZH_NOTES = {"title": "\u4ecb\u7ecd\u672c\u6b21\u62a5\u544a\u7684\u4e3b\u9898\u4e0e\u4e3b\u8981\u7ed3\u8bba\uff1b\u8bf4\u660e\u9898\u76ee\u7684\u7814\u7a76\u80cc\u666f\u3002",
            "question": "\u7528\u4e00\u53e5\u8bdd\u8bf4\u660e\u672c\u6b21\u62a5\u544a\u8981\u56de\u7b54\u7684\u7814\u7a76\u95ee\u9898\uff0c\u5f3a\u8c03\u5176\u91cd\u8981\u6027\u3002",
            "approach": "\u8bf4\u660e\u7814\u7a76\u65b9\u6cd5\u4e0e\u5b9e\u9a8c\u6761\u4ef6\uff0c\u4fdd\u7559\u539f\u6587\u4e2d\u7684\u6570\u503c\u4e0e\u5355\u4f4d\u3002",
            "result": "\u8bb2\u89e3\u672c\u9875\u7684\u4e3b\u8981\u53d1\u73b0\uff0c\u9010\u4e00\u8bf4\u660e\u6570\u636e\u3001\u5355\u4f4d\u4e0e\u5b9e\u9a8c\u6761\u4ef6\u4e4b\u95f4\u7684\u5bf9\u5e94\u5173\u7cfb\u3002",
            "limitations": "\u8bf4\u660e\u7ed3\u8bba\u7684\u9002\u7528\u8303\u56f4\u4e0e\u4e0d\u786e\u5b9a\u6027\uff0c\u4e0d\u5c06\u63a8\u65ad\u8bf4\u6210\u8bc1\u636e\u3002",
            "conclusion": "\u7528\u4e00\u53e5\u8bdd\u6982\u62ec\u542c\u4f17\u6700\u9700\u8981\u5e26\u8d70\u7684\u7ed3\u8bba\u3002",
            "supporting": "\u8865\u5145\u8bc1\u636e\u7ec6\u8282\uff0c\u6307\u660e\u5176\u6765\u6e90\u4e0e\u5c40\u9650\u3002"}
EN_NOTES = {"title": "Introduce the topic and the main claim; state why the question matters.",
            "question": "State the research question this deck answers and why it matters.",
            "approach": "Explain how the study was done; keep units and conditions verbatim.",
            "result": "Present the finding; state the quantity, its unit and the condition it holds under.",
            "limitations": "State what the evidence does not establish; do not upgrade a correlation to a mechanism.",
            "conclusion": "One sentence the audience should remember.",
            "supporting": "Supporting detail, kept because the source states it directly."}


def _locators_from_ledger(evidence_ids, records_by_id):
    out = []
    for ev in evidence_ids or []:
        r = records_by_id.get(ev)
        if not r:
            out.append({"evidence_id": ev, "resolved": False})
            continue
        out.append({"evidence_id": ev, "page": r.get("page"),
                    "section": (r.get("locator") or {}).get("section"),
                    "label": (r.get("figure") or {}).get("label") if r.get("figure") else None,
                    "resolved": True})
    return out


def _apply_agent_plan(plan, agent, records=None):
    """Use an agent-authored plan, keeping template-derived layout and figure bindings by role.

    Source locators are recomputed from the agent's own evidence_ids; the rule-based plan's
    locators are never inherited, so a page citing EV-0009 cannot keep EV-0005's locator.
    """
    det = plan.get("slides") or []
    by_id = {r["evidence_id"]: r for r in (records or [])}
    lang = str(agent.get("language") or plan.get("language") or "en").lower()[:2]
    slides = []
    for i, s in enumerate(agent.get("slides") or []):
        d = det[i] if i < len(det) else {}
        same_role = (s.get("role") or d.get("role")) == d.get("role")
        role = s.get("role") or d.get("role") or "result"
        ev = s.get("evidence_ids") or []
        notes = s.get("notes")
        if not notes:
            notes = (ZH_NOTES if lang == "zh" else EN_NOTES).get(role, "")
        item = {"index": i, "role": role,
                "title": s.get("title") or d.get("title") or "Key finding",
                "claim": s.get("claim") or "", "bullets": (s.get("bullets") or ([s["claim"]] if s.get("claim") else [])),
                "evidence_ids": ev,
                "source_locator": _locators_from_ledger(ev, by_id),
                "notes": notes,
                "figure": d.get("figure") if (same_role and d.get("figure")) else None,
                "needs": d.get("needs") if same_role else {"body": True},
                "layout": d.get("layout") or (plan.get("slides") or [{}])[0].get("layout"),
                "transform": s.get("transform") or "verbatim"}
        slides.append(item)
    out = dict(plan)
    out["slides"] = slides
    out["language"] = lang
    out["planned_by"] = "agent_semantic"
    out["agent_plan_note"] = "slide text authored by an agent through planning_api.revise and validated against the ledger"
    return out


def _claim_texts(plan):
    """Text of each slide's own claims, used to scope number checks to the cited evidence."""
    out = {}
    for s in plan.get("slides") or []:
        parts = []
        if s.get("claim"):
            parts.append(str(s["claim"]))
        parts.extend(str(b) for b in (s.get("bullets") or []))
        out[str(s.get("index"))] = " ".join(parts)
    return out


def _scope_digest(scope_report):
    """Compact statement of what changed, for the result payload."""
    if not scope_report:
        return None
    counts = scope_report.get("counts") or {}
    return {
        "status": scope_report.get("status"),
        "clean": scope_report.get("clean"),
        "target_completed": scope_report.get("target_completed"),
        "counts": counts,
        "authorised_changes": scope_report.get("authorised_changes") or [],
        "unauthorised_changes": scope_report.get("unauthorised_changes") or [],
        "master_or_theme_changes": scope_report.get("master_or_theme_changes") or [],
        "part_changes": scope_report.get("part_changes") or [],
        "slide_changes": scope_report.get("slide_changes") or [],
    }


def _copy(src, dst):
    import shutil
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    shutil.copy2(src, dst)


def _evidence_map(plan, ledger):
    by_id = {r["evidence_id"]: r for r in ledger.records}
    out = {"schema": "scislideguard/evidence-map/v1",
           "policy": "each slide cites the evidence records its text was taken from; quotes are verbatim",
           "slides": []}
    for s in plan.get("slides") or []:
        refs = []
        for ev in s.get("evidence_ids") or []:
            r = by_id.get(ev)
            if not r:
                refs.append({"evidence_id": ev, "resolved": False})
                continue
            refs.append({"evidence_id": ev, "resolved": True, "source_file": r.get("source_file"),
                         "source_sha256": r.get("source_sha256"), "page": r.get("page"),
                         "section": r["locator"].get("section"), "label": r["locator"].get("label"),
                         "bbox": r["locator"].get("bbox"), "quote": r.get("quote")})
        out["slides"].append({"index": s.get("index"), "role": s.get("role"), "claim": s.get("claim"),
                              "sources": refs,
                              "figure": s.get("figure")})
    return out


def _summary(plan, mode, validation):
    n = len(plan.get("slides") or [])
    return ("%s deck with %d slides; %d P0 findings; number support %s"
            % (mode, n, validation["counts"]["P0"], validation["science"].get("number_support_rate")))


def _uncertainty(validation, render_rep, case, ledger, probe):
    items = []
    if case.contract_mode != "declared":
        items.append({"kind": "contract", "detail": "no declarative output_contract was available (%s); result.json follows the canonical payload and is not contract-validated" % case.contract_mode})
    if not render_rep or not render_rep.get("ok"):
        items.append({"kind": "render", "detail": "no renderer produced a PDF/PNG; visual acceptance is not established"})
    if validation["science"].get("number_support_rate") not in (None, 1.0):
        items.append({"kind": "science", "detail": "%d of %d numbers in slide text lack a matching ledger value"
                      % (validation["science"]["numbers_checked"] - validation["science"]["numbers_supported"],
                         validation["science"]["numbers_checked"])})
    for w in ledger.warnings:
        items.append({"kind": "source", "detail": w})
    if (probe.get("capabilities") or {}).get("degraded"):
        items.append({"kind": "environment", "detail": "degraded capabilities: %s" % probe["capabilities"]["degraded"]})
    items.append({"kind": "scope", "detail": "animations, embedded media and SmartArt are not supported; such objects are left untouched"})
    return items


def _editable_source(out_dir, links):
    """Official name: the native editable file, with a verifiable digest."""
    p = os.path.join(out_dir, "presentation.pptx")
    if not os.path.exists(p):
        return None
    return {"path": "presentation.pptx", "format": "pptx", "kind": "native_editable", "bytes": os.path.getsize(p),
            "sha256": _sha256(p), "editable": True}


def _export_artifact(out_dir, links, render_rep):
    """Official name: the rendered export (PDF) plus per-slide previews."""
    pdf = os.path.join(out_dir, "presentation.pdf")
    prev = links.get("previews") or {}
    out = {"pdf": ({"path": "presentation.pdf", "bytes": os.path.getsize(pdf), "sha256": _sha256(pdf),
                    "pages": (render_rep or {}).get("pdf_pages")} if os.path.exists(pdf) else None),
           "previews": {"path": prev.get("path"), "count": prev.get("count")} if prev.get("count") else None,
           "renderer": (render_rep or {}).get("backend"),
           "rendered": bool(os.path.exists(pdf))}
    return out


def _content_map(plan, ledger, mode, after_index):
    """Official name: per-slide mapping from content to its source evidence."""
    by_id = {r["evidence_id"]: r for r in ledger.records}
    rows = []
    for s in plan.get("slides") or []:
        ev = []
        for eid in s.get("evidence_ids") or []:
            r = by_id.get(eid)
            if r:
                ev.append({"evidence_id": eid, "page": r.get("page"),
                           "section": (r.get("locator") or {}).get("section"),
                           "label": (r.get("locator") or {}).get("label"),
                           "quote": r.get("quote")})
            else:
                ev.append({"evidence_id": eid, "resolved": False})
        rows.append({"slide_index": s.get("index"), "role": s.get("role"), "title": s.get("title"),
                     "claims": [s.get("claim")] if s.get("claim") else list(s.get("bullets") or []),
                     "evidence": ev, "figure": s.get("figure")})
    if not rows and after_index:
        for s in after_index.get("slides") or []:
            rows.append({"slide_index": s.get("index"), "role": s.get("role"), "title": s.get("title_text"),
                         "claims": [], "evidence": [], "note": "edit mode: content map covers the supplied deck"})
    return {"schema": "scislideguard/content-map/v1", "mode": mode, "slides": rows}


def _compliance_checks(validation, scope_status, scope_report, inventory, render_rep):
    """Official name: the check summary, each entry traceable to a real check result."""
    v = validation
    return {
        "structure": {"ok": bool(v["structure"].get("ok")), "issues": len(v["structure"].get("issues") or []),
                      "native_equations": int(v["structure"].get("facts", {}).get("native_equations") or 0)},
        "science": {"ok": bool(v["science"].get("ok")), "number_support_rate": v["science"].get("number_support_rate"),
                    "p0": v["counts"].get("P0"), "p1": v["counts"].get("P1")},
        "equations": {"ok": bool((v.get("equations") or {}).get("ok")),
                      "expected": (v.get("equations") or {}).get("expected"),
                      "native_in_deck": (v.get("equations") or {}).get("native_in_deck")},
        "visual": {"ok": bool(v["visual"].get("ok")), "status": v["visual"].get("status"),
                   "renderer": (render_rep or {}).get("backend"),
                   "overflow": len(v["visual"].get("overflow") or []),
                   "out_of_page": len(v["visual"].get("out_of_page") or []),
                   "occlusion": len(v["visual"].get("occlusion") or [])},
        "template": {"ok": True if inventory else None,
                     "fingerprint": (inventory or {}).get("template_fingerprint"),
                     "masters": (inventory or {}).get("master_count"),
                     "layouts": (inventory or {}).get("layout_count"),
                     "masters_or_theme_modified": bool((scope_report or {}).get("master_or_theme_changes")),
                     "structural_parts_changed": len((scope_report or {}).get("part_changes") or [])},
        "scope": {"status": scope_status,
                  "unauthorised_changes": len((scope_report or {}).get("unauthorised_changes") or []),
                  "target_completed": (scope_report or {}).get("target_completed")},
    }


def _exceptions(validation, render_rep, plan, build_info_hint=None):
    """Official name: everything a reviewer must know that is not a clean success."""
    out = []
    for i in validation.get("issues") or []:
        if i.get("severity") == "P1":
            out.append({"kind": i.get("code") or i.get("class"), "detail": i.get("note") or i.get("detail"),
                        "severity": "P1"})
    if not render_rep or not render_rep.get("ok"):
        out.append({"kind": "render_unverified", "severity": "P1",
                    "detail": "no renderer produced a PDF/PNG; visual acceptance is not established"})
    for a in plan.get("ambiguities") or []:
        out.append({"kind": "instruction_ambiguity", "severity": "P1", "detail": a})
    out.append({"kind": "unsupported_objects", "severity": "info",
                "detail": "animations, embedded media and SmartArt are preserved untouched, not edited"})
    return out


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description="SciSlideGuard: evidence-grounded academic deck generation and editing.")
    ap.add_argument("--case", required=True)
    ap.add_argument("--task-md", default=None)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--config", default=None)
    ap.add_argument("--plan", default=None, help="agent-planned slide plan JSON (see planning_api.py)")
    args = ap.parse_args(argv)
    summary = run(args.case, args.task_md, args.work, args.out, args.config, plan_file=args.plan)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
