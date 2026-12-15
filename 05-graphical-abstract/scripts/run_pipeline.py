#!/usr/bin/env python3
"""Pipeline driver: preflight -> materials -> NEG -> ECC -> layout -> SVG ->
export -> validate -> finalize.

Every stage is timed and every failure is recorded. A stage that cannot run
does not abort the run silently: the stage status and the reason land in
``run_log.json``, later stages degrade where they can, and ``result.json``
reports the real status instead of a success.

Budget: the numbers below are this Skill's own planning targets, not official
measurements. The Agent's model calls happen outside this script; this script
only counts wall-clock seconds per stage so the Agent can see where time went.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402
import preflight  # noqa: E402
import materials as materials_mod  # noqa: E402
import neg as neg_mod  # noqa: E402
import ecc as ecc_mod  # noqa: E402
import layout_engine  # noqa: E402
import render_svg  # noqa: E402
import export_artifacts  # noqa: E402
import validate_artifacts  # noqa: E402
import validate_evidence  # noqa: E402
import finalize_result  # noqa: E402
import edit_svg  # noqa: E402

STAGE_BUDGET = {"M1": 45, "M2": 150, "M3": 120, "M4": 75, "M5": 75, "M7": 150, "M8": 110, "M8b": 110, "M9": 50}
# Wall-clock budget for the whole scripted pipeline. The Agent's own model calls
# sit outside it; the default leaves room inside the 900 s case budget for them.
TOTAL_BUDGET = float(os.environ.get("SGAB_TIME_BUDGET", "780"))
MIN_STAGE_SECONDS = 3.0
STALE_OUTPUTS = ("graphical_abstract.svg", "graphical_abstract.png", "graphical_abstract.pdf",
                 "result.json", "evidence_map.json", "change_records.json")


def contract_names(contract):
    """Filenames the case contract asks for, by extension."""
    names = {}

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif isinstance(node, str):
            ext = os.path.splitext(node.strip())[1].lower()
            if ext in (".svg", ".png", ".pdf"):
                names.setdefault(ext[1:], os.path.basename(node.strip()))

    walk(contract)
    return names


def _stage(log, key, name, fn, budget=None, deadline=None):
    t0 = time.time()
    rec = {"stage": key, "name": name, "started": t0}
    if deadline is not None:
        remaining = deadline - time.time()
        rec["remaining_seconds"] = round(remaining, 1)
        if remaining < MIN_STAGE_SECONDS:
            rec["status"] = "skipped_budget_exhausted"
            rec["seconds"] = 0.0
            log["stages"].append(rec)
            log["budget_exhausted"] = True
            return {"ok": False, "error": "budget_exhausted", "skipped": True}
    try:
        out = fn()
        rec["status"] = "ok" if (out is None or out.get("ok", True) if isinstance(out, dict) else True) else "warning"
        rec["detail"] = {k: out.get(k) for k in ("ok", "status", "error", "counts", "integrity", "summary")
                         } if isinstance(out, dict) else None
        log["stages"].append(rec)
        return out
    except Exception as exc:
        rec["status"] = "error"
        rec["error"] = "%s: %s" % (type(exc).__name__, exc)
        log["stages"].append(rec)
        return {"ok": False, "error": rec["error"]}
    finally:
        rec["seconds"] = round(time.time() - t0, 2)
        if budget:
            rec["budget_seconds"] = budget
            rec["over_budget"] = rec["seconds"] > budget


def run(case_path, task_md, work, out, spec_path=None, edit_spec=None, canvas=None,
        scale=2.0, skip_export=False, time_budget=None):
    os.makedirs(work, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    # stale intermediate reports must never be mistaken for this run's results
    for stale in ("validation_report.json", "export_report.json", "evidence_check.json",
                  "run_log.json"):
        sp = os.path.join(work, stale)
        if os.path.exists(sp):
            os.remove(sp)
    # nor may an artefact left in the output directory by an earlier run pass as
    # this run's output: the names this Skill writes are cleared first
    removed_stale = []
    for name in STALE_OUTPUTS:
        sp = os.path.join(out, name)
        if os.path.isfile(sp):
            os.remove(sp)
            removed_stale.append(name)
    total_budget = float(time_budget or TOTAL_BUDGET)
    t_start = time.time()
    deadline = t_start + total_budget
    log = {"schema": "scigraph.run_log/1", "skill": {"name": core.SKILL_NAME, "version": core.VERSION},
           "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "stages": [], "budget_plan_seconds": STAGE_BUDGET,
           "total_budget_seconds": total_budget, "removed_stale_outputs": removed_stale,
           "budget_exhausted": False}
    artifacts = {}

    def _close(status):
        log["status"] = status
        log["total_seconds"] = round(time.time() - t_start, 2)
        log["budget"] = {"total_seconds": total_budget,
                         "wall_seconds": round(time.time() - t_start, 2),
                         "exhausted": bool(log.get("budget_exhausted"))}
        core.save_json(os.path.join(work, "run_log.json"), log)
        return log

    ri = _stage(log, "M1", "preflight", lambda: preflight.run(case_path, task_md, work), STAGE_BUDGET["M1"],
                deadline)
    if not ri or ri.get("error"):
        return _close("failed_at_preflight")

    md = _stage(log, "M2", "materials", lambda: materials_mod.run(
        os.path.join(work, "run_inputs.json"), work), STAGE_BUDGET["M2"], deadline)

    task_type = (ri.get("task_type") or {}).get("value")
    edit_target = ri.get("edit_target")

    if task_type in ("edit", "mixed") and edit_target and edit_target.get("editable_vector"):
        spec_file = edit_spec or os.path.join(work, "edit_spec.json")
        ed = _stage(log, "M6", "spe_edit", lambda: edit_svg.run(edit_target["resolved"], spec_file, out),
                    STAGE_BUDGET["M7"], deadline)
        if ed.get("ok"):
            artifacts["svg"] = ed["output_svg"]
            artifacts["change_records"] = os.path.join(out, "change_records.json")
            contract = (ri.get("output_contract") or {}).get("raw")
            names = contract_names(contract) if contract else {}
            if not skip_export:
                ex = _stage(log, "M8", "export", lambda: export_artifacts.run(
                    ed["output_svg"], out,
                    png_name=names.get("png", "graphical_abstract.png"),
                    pdf_name=names.get("pdf", "graphical_abstract.pdf"),
                    scale=scale, canvas=canvas or ri.get("canvas") or
                    {"width": 1200, "height": 750}), STAGE_BUDGET["M7"], deadline)
                if ex.get("ok"):
                    artifacts["png"] = ex["png"]["path"]
                    artifacts["pdf"] = ex["pdf"]["path"]
            # an edited figure still has to land on the filenames the case asked for
            if contract:
                produced = {k: artifacts.get(k) for k in ("svg", "png", "pdf")}
                decisions, unresolved = finalize_result.apply_contract_filenames(contract, produced, out)
                log["contract_mapping"] = decisions
                log["contract_unresolved"] = unresolved
            chg = core.load_json(os.path.join(out, "change_records.json")) or {}
            eres = finalize_result.build_edit_result(ri, artifacts, out, chg)
            log["result_status"] = eres.get("status")
        return _close("edit_" + ("ok" if ed.get("ok") else "failed"))

    # generation path
    graph = _stage(log, "M3", "neg", lambda: neg_mod.run(
        os.path.join(work, "run_inputs.json"), os.path.join(work, "materials.json"),
        spec_path or os.path.join(work, "narrative_spec.json"), work), STAGE_BUDGET["M3"], deadline)
    if not graph or graph.get("error"):
        return _close("failed_at_neg")

    cvs = canvas or ri.get("canvas") or {"width": 1200, "height": 750}
    # give ECC real panel boxes so its capacity warnings are measured, not guessed
    _gpanels = sorted(graph.get("panels", []), key=lambda x: x.get("order", 0))
    _boxes = layout_engine._panel_boxes(cvs, 92.0, 74.0, max(1, len(_gpanels)), "linear-flow")
    _pps = [{"id": gp["id"], "box": bx} for gp, bx in zip(_gpanels, _boxes)]
    _stage(log, "M4", "ecc", lambda: ecc_mod.run(os.path.join(work, "narrative_graph.json"), work,
                                                 panel_boxes=_pps, canvas=cvs), STAGE_BUDGET["M4"], deadline)
    lay = _stage(log, "M5", "layout", lambda: layout_engine.run(
        os.path.join(work, "narrative_graph.json"), os.path.join(work, "compression.json"), work,
        cvs), STAGE_BUDGET["M5"], deadline)
    if not lay.get("ok"):
        return _close("failed_at_layout")

    svg_path = os.path.join(out, "graphical_abstract.svg")
    sv = _stage(log, "M7", "svg", lambda: render_svg.run(os.path.join(work, "scene.json"), svg_path),
                STAGE_BUDGET["M7"], deadline)
    if sv.get("ok"):
        artifacts["svg"] = svg_path

    png_path = os.path.join(out, "graphical_abstract.png")
    pdf_path = os.path.join(out, "graphical_abstract.pdf")
    if not skip_export:
        exr = _stage(log, "M8", "export", lambda: export_artifacts.run(svg_path, out, scale=scale,
                                                                      canvas=cvs), STAGE_BUDGET["M7"], deadline)
        if exr.get("ok"):
            artifacts["png"] = exr["png"]["path"]
            artifacts["pdf"] = exr["pdf"]["path"]
            core.save_json(os.path.join(work, "export_report.json"), exr)
        else:
            core.save_json(os.path.join(work, "export_report.json"), exr)

    _stage(log, "M8b", "validate", lambda: validate_artifacts.run(
        os.path.join(work, "scene.json"), os.path.join(work, "narrative_graph.json"),
        os.path.join(work, "compression.json"), svg_path, artifacts.get("png"), artifacts.get("pdf"),
        work, cvs, scale=scale), STAGE_BUDGET["M8b"], deadline)

    fin = _stage(log, "M9", "finalize", lambda: finalize_result.run(work, out, artifacts), STAGE_BUDGET["M9"], deadline)
    log["status"] = (fin or {}).get("status", "unknown") if isinstance(fin, dict) else "unknown"
    if isinstance(fin, dict) and fin.get("evidence_map"):
        ev = _stage(log, "M9b", "evidence_map", lambda: validate_evidence.check(
            os.path.join(out, "evidence_map.json"), os.path.join(work, "scene.json"), svg_path),
                deadline)
        if isinstance(ev, dict):
            core.save_json(os.path.join(work, "evidence_check.json"), ev)
        # the evidence check is part of the result, not a side note: a failed check
        # downgrades the status in result.json (top level and every status field)
        ev_ok = isinstance(ev, dict) and bool(ev.get("ok"))
        ev_bad = [] if ev_ok else ((ev or {}).get("issues") or [{"type": (ev or {}).get("error", "evidence_check_failed")}])
        if not ev_ok:
            upd = finalize_result.apply_update(
                out, status="partial",
                add_uncertainty=[{"item": "evidence_check_failed", "state": "partial",
                                  "issues": ev_bad[:12], "issue_count": len(ev_bad)}],
                validation_patch={"evidence_ok": False, "evidence_issues": len(ev_bad)})
            log["status"] = (upd or {}).get("status", "partial")
        else:
            upd = finalize_result.apply_update(out, validation_patch={"evidence_ok": True,
                                                                      "evidence_issues": 0})
            log["status"] = (upd or {}).get("status", log.get("status"))
        log["evidence_check"] = {"ok": ev_ok, "issues": len(ev_bad)}

    # a re-read keeps the log consistent with whatever result.json now says
    res_now = core.load_json(os.path.join(out, "result.json")) or {}
    if isinstance(res_now, dict) and res_now.get("status"):
        log["status"] = res_now["status"]
    if log.get("budget_exhausted"):
        # a stage was skipped for lack of time: the result says so and cannot stay "completed"
        upd = finalize_result.apply_update(
            out, status="partial",
            add_uncertainty=[{"item": "budget_exhausted",
                              "detail": "a pipeline stage was skipped because the %ss wall-clock "
                                        "budget ran out; the figure or its checks are incomplete"
                                        % int(total_budget)}])
        if isinstance(upd, dict):
            log["status"] = upd.get("status", "partial")
    log["budget"] = {"total_seconds": total_budget,
                     "wall_seconds": round(time.time() - t_start, 2),
                     "exhausted": bool(log.get("budget_exhausted"))}
    log["total_seconds"] = round(time.time() - t_start, 2)
    log["artifacts"] = artifacts
    core.save_json(os.path.join(work, "run_log.json"), log)
    return log


def main(argv=None):
    ap = argparse.ArgumentParser(description="run the whole graphical-abstract pipeline")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task-md", default="/input/task.md")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--spec", default="")
    ap.add_argument("--edit-spec", default="")
    ap.add_argument("--scale", type=float, default=2.0)
    ap.add_argument("--skip-export", action="store_true")
    ap.add_argument("--time-budget", type=float, default=None,
                    help="wall-clock budget in seconds for the whole pipeline (default 780 or SGAB_TIME_BUDGET)")
    a = ap.parse_args(argv)
    log = run(a.case, a.task_md, a.work, a.out, spec_path=a.spec or None,
              edit_spec=a.edit_spec or None, scale=a.scale, skip_export=a.skip_export,
              time_budget=a.time_budget)
    print(json.dumps({"status": log.get("status"), "total_seconds": log.get("total_seconds"),
                      "stages": [{"stage": s["stage"], "status": s["status"], "seconds": s.get("seconds")}
                                 for s in log.get("stages", [])]}, ensure_ascii=False, indent=2))
    return 0 if log.get("status") in ("completed", "partial", "edit_ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
