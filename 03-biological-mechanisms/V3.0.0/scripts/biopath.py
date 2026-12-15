"""BioPath-Skill command line entry.

Usage
  python biopath.py scaffold --case case.json --out draft-model.json
  python biopath.py run --case case.json --out out [--bioir model.json]
  python biopath.py model-check --case case.json --bioir model.json [--out report.json]
  python biopath.py editcase --case edit_case.json --out out
  python biopath.py edit --input fig.svg --out out --op set_relation --target rel:X --value inhibition
  python biopath.py inspect --svg fig.svg
  python biopath.py selfcheck --out out --case case.json

Exit codes: 0 ok, 2 degraded/partial, 3 failed, 4 usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_model
import contract_adapter
import edit as edit_mod
import extract
import layout as layout_mod
import render as render_mod
import selfcheck as selfcheck_mod
import validate as validate_mod
from bioir import BioIR

ARTIFACTS = ("figure.svg", "figure.png", "figure.pdf")


def _write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)


def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _summary(ir: BioIR) -> str:
    return (f"{len(ir.entities)} entities, {len(ir.interactions)} relations, "
            f"{len(ir.data_mappings)} data mappings, {len(ir.uncertainties)} uncertainties")


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _final_contract(out_dir: str, result: Dict[str, Any], contract: Optional[Dict[str, Any]],
                    case_id: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Write result.json, read it back and validate the file that is actually on disk."""
    path = os.path.join(out_dir, "result.json")
    _write_json(path, result)
    disk = _read_json(path)
    ext = contract_adapter.validate_result_ext(disk, contract or {}, out_dir, case_id)
    unsupported = (meta or {}).get("unsupported_keywords") or ext.get("unsupported") or []
    if contract is None:
        status = "contract_absent"
    elif ext["violations"]:
        status = "contract_incompatible"
    elif unsupported:
        status = "contract_partial"          # cannot claim a full check with unsupported keywords
    else:
        status = "contract_valid"
    return {"path": path, "disk": disk, "violations": ext["violations"],
            "unsupported": unsupported, "checked": ext.get("checked", {}), "status": status}


def run_case(case_path: str, out_dir: str, ablate: Optional[List[str]] = None,
             title: Optional[str] = None, time_budget: float = 900.0,
             bioir_path: Optional[str] = None) -> Dict[str, Any]:
    ablate = ablate or []
    t_start = time.monotonic()
    timings: Dict[str, float] = {}
    os.makedirs(out_dir, exist_ok=True)
    limitations: List[str] = []
    pre_existing = {name: _mtime(os.path.join(out_dir, name)) for name in ARTIFACTS}

    def left() -> float:
        return max(0.0, time_budget - (time.monotonic() - t_start))

    # ---- 1. materials and semantic model
    t = time.monotonic()
    case = extract.load_case(case_path)
    base_dir = case["_case_dir"]
    wo = extract.merge_workorder(case, base_dir)
    workorder_info = {k: v for k, v in wo.items() if k != "workorder"}
    if wo.get("workorder"):
        workorder_info["workorder"] = wo["workorder"]
    model_issues: List[Dict[str, str]] = []
    model_stats: Dict[str, Any] = {}
    if bioir_path:
        model = _read_json(bioir_path)
        check = agent_model.verify(model, case, base_dir)
        model_issues = check["issues"]
        model_stats = check["stats"]
        ir = agent_model.to_ir(model, case)
        material_report = {"materials": [], "source": "agent_model", "model_file": bioir_path,
                           "verification": model_stats, "required_missing": [],
                           "optional_missing": [], "workorder": workorder_info}
        for mat in case.get("materials", []) or []:
            full = os.path.join(base_dir, mat.get("path", ""))
            material_report["materials"].append(
                {"path": mat.get("path", ""), "ok": os.path.exists(full),
                 "required": bool(mat.get("required", True))})
        material_report["required_missing"] = [m["path"] for m in material_report["materials"]
                                               if not m["ok"] and m["required"]]
        # structured requirements declared in the case still apply
        for req in case.get("requirements", []) or []:
            ir.task_requirements.append(dict(req))
        for op in case.get("edit_operations", []) or []:
            ir.edit_operations.append(op)
    else:
        ir, material_report = extract.build_ir(case, base_dir)
        model_stats = {"entities": len(ir.entities), "interactions": len(ir.interactions)}
    if title:
        ir.title = title
    if "compartment" in ablate:
        for ent in ir.entities:
            ent.compartment = ""
        ir.compartments = []
        limitations.append("ablation: compartment assignment disabled")
    timings["extract"] = round(time.monotonic() - t, 2)
    ir.write(os.path.join(out_dir, "bioir.json"))
    _write_json(os.path.join(out_dir, "material_report.json"), material_report)
    _write_json(os.path.join(out_dir, "workorder_report.json"), workorder_info)

    required_missing = material_report.get("required_missing") or []
    if required_missing:
        limitations.append(f"required material(s) unavailable: {required_missing}")

    # ---- 2. scientific checks (structural + model verification)
    t = time.monotonic()
    if "sci_checks" in ablate:
        sci_issues: List[Dict[str, str]] = []
        limitations.append("ablation: scientific gate disabled")
    else:
        sci_issues = validate_mod.science_checks(ir) + model_issues
    timings["science_checks"] = round(time.monotonic() - t, 2)
    _write_json(os.path.join(out_dir, "science_checks.json"), sci_issues)

    # ---- 3/4. layout + render, with bounded repair inside the real time budget
    render_info: Dict[str, Any] = {}
    scene: Dict[str, Any] = {}
    visual_issues: List[Dict[str, str]] = []
    attempts = 0
    timeout_stop = False
    task_allows_empty = any(r.get("kind") == "empty_allowed" for r in ir.task_requirements)
    fatal = ((required_missing and not ir.entities) or
             (not ir.entities and not ir.interactions and not task_allows_empty))
    if not fatal and left() < 5:
        fatal = True
        timeout_stop = True
        limitations.append("time budget exhausted before drawing; model and reports were saved "
                           "but no figure was produced")
    if fatal:
        # no content to draw: do not emit a figure that could pass for a result
        removed = []
        for name in ARTIFACTS:
            p = os.path.join(out_dir, name)
            if os.path.exists(p):
                os.remove(p)
                removed.append(name)
        limitations.append("no figure produced: the material does not yield a mechanism graph"
                           + (f"; removed artifacts from an earlier run: {removed}" if removed else ""))
        if required_missing:
            limitations.append(f"required material could not be read: {required_missing}")
        render_info = {}
    while not fatal and attempts < 2:
        attempts += 1
        if attempts > 1 and left() < 20:
            limitations.append("layout repair skipped: time budget nearly exhausted")
            break
        t = time.monotonic()
        scene = layout_mod.compute_layout(ir, {
            "simple_grid": "simple_layout" in ablate,
            "max_label_chars": 26,
        })
        timings[f"layout_{attempts}"] = round(time.monotonic() - t, 2)
        t = time.monotonic()
        try:
            render_info = render_mod.render_figure(ir, scene, out_dir,
                                                   {"png_dpi": 200,
                                                    "title_ascii": f"{ir.case_id} pathway "
                                                                   "(font fallback: labels from identifiers)",
                                                    "no_legend": "legend" in ablate})
        except Exception as exc:
            limitations.append(f"render failed on attempt {attempts}: {type(exc).__name__}: {exc}")
            render_info = {}
            timings[f"render_{attempts}"] = round(time.monotonic() - t, 2)
            break
        timings[f"render_{attempts}"] = round(time.monotonic() - t, 2)
        layout_issues = layout_mod.find_collisions(scene)
        visual_issues = validate_mod.visual_checks(scene, render_info, layout_issues)
        hard = [i for i in visual_issues if i["code"] in ("G101", "G102", "G104", "G105")]
        if not hard or attempts >= 2:
            break
        layout_mod.COL_GAP += 0.55
        limitations.append("layout repaired once after collision/text-overflow findings")

    non_ascii = [e.name for e in ir.entities if any(ord(ch) > 0x2E80 for ch in e.name)]
    substitutes = render_info.get("label_substitutions") or []
    if non_ascii and render_info.get("font") != "cjk":
        visual_issues.append(validate_mod._issue(
            "G110", "P1",
            "no CJK-capable font available; "
            f"{len(substitutes)} labels/titles rendered from a recorded ASCII mapping "
            f"({len(non_ascii)} non-ASCII names in the model)", "", "visual"))
        limitations.append("CJK font unavailable: labels rendered from a recorded mapping; "
                           "original strings remain in bioir.json / result.json")

    # real artifacts of this run, not leftovers from a previous one
    produced = {}
    stale = []
    for name in ARTIFACTS:
        p = os.path.join(out_dir, name)
        if not os.path.exists(p):
            continue
        if _mtime(p) <= pre_existing[name]:
            stale.append(name)
        produced[name] = {"path": p, "bytes": os.path.getsize(p)}
    if stale:
        limitations.append(f"stale artifacts not regenerated in this run: {stale}")
    if not render_info.get("artifacts"):
        limitations.append("no vector artifacts were produced")

    # ---- 5. task requirements
    requirement_report = validate_mod.check_requirements(
        ir, out_dir, render_info.get("artifacts", {}) or {}, render_info.get("metrics") or {})
    _write_json(os.path.join(out_dir, "requirement_report.json"), requirement_report)

    # ---- 6. status from gates, then contract on the file that is written
    output_issues: List[Dict[str, str]] = []
    contract, contract_meta = contract_adapter.discover(case, base_dir)
    zero_graph = (not ir.entities and not ir.interactions)
    task_allows_empty = any(r.get("kind") == "empty_allowed" for r in ir.task_requirements)
    if zero_graph and not task_allows_empty and not required_missing:
        limitations.append("no entities or relations were recovered from the material")

    artifacts_ok = all(os.path.exists(os.path.join(out_dir, a)) for a in ARTIFACTS) and not stale
    p0 = sum(1 for i in sci_issues + visual_issues if i["severity"] == "P0")
    req_fail = [r for r in requirement_report["requirements"] if not r["satisfied"]]

    if timeout_stop:
        final = "partial"           # partial results saved on purpose, not a silent success
    elif (not artifacts_ok) or (zero_graph and not task_allows_empty) or \
            (required_missing and not ir.entities):
        final = "failed"
    elif p0 or required_missing or req_fail or contract is None:
        final = "partial"
    else:
        final = "success"

    adapted = contract_adapter.adapt(
        ir.to_dict(), contract,
        {"case_id": ir.case_id, "status": final, "summary": _summary(ir),
         "title": ir.title, "limitations": limitations,
         "contract_status": "", "legend": [r for r in requirement_report["legend"]],
         "science_summary": validate_mod.summarise(sci_issues),
         "visual_summary": validate_mod.summarise(visual_issues),
         "requirement_report": requirement_report,
         "issues": sci_issues + visual_issues,
         "task_file": (material_report or {}).get("task_file"),
         "workorder": ({"path": workorder_info.get("path"), "keys": workorder_info.get("keys")}
                       if workorder_info.get("found") else None)},
        render_info.get("artifacts", {}), out_dir)
    result = adapted["result"]
    result["status"] = final
    if isinstance(result.get("limitations"), list):
        for item in limitations:
            if item not in result["limitations"]:
                result["limitations"].append(item)

    # The status written to disk is the status the gates produced; the contract is
    # reported separately and never rewritten to make the contract pass.
    real_status = final
    final_check = _final_contract(out_dir, result, contract, ir.case_id, contract_meta)
    contract_status = final_check["status"]
    if contract is not None and isinstance(result.get("compliance_checks"), dict):
        result["compliance_checks"]["contract"] = {
            "status": contract_status,
            "violations": len(final_check["violations"]),
            "unsupported_keywords": final_check.get("unsupported", []),
            "checked_fields": (final_check.get("checked") or {}).get("fields", 0),
        }
        final_check = _final_contract(out_dir, result, contract, ir.case_id, contract_meta)
        contract_status = final_check["status"]
    if "contract_status" in final_check["disk"] and \
            final_check["disk"]["contract_status"] != contract_status:
        result["contract_status"] = contract_status
        final_check = _final_contract(out_dir, result, contract, ir.case_id, contract_meta)
        contract_status = final_check["status"]

    if contract is None:
        overall = "partial" if real_status == "success" else real_status
        limitations.append("no output contract declared; run status capped at partial")
    elif contract_status != "contract_valid":
        overall = "failed" if real_status == "failed" else "partial"
        limitations.append(f"contract {contract_status}: the deliverable does not satisfy "
                           "the declared output contract")
        if real_status == "success":
            limitations.append("actual run status is success but the contract cannot express it; "
                               "recorded as a contract incompatibility instead of changing status")
    else:
        overall = real_status
    if overall != real_status:
        final_check = _final_contract(out_dir, result, contract, ir.case_id, contract_meta)
        contract_status = final_check["status"]

    output_issues = validate_mod.output_checks(
        out_dir, final_check["path"], contract_status, final_check["violations"])
    all_issues = sci_issues + visual_issues + output_issues
    summary = validate_mod.summarise(all_issues)

    gates = validate_mod.gate_report(
        ir, sci_issues, visual_issues, model_stats if bioir_path else None,
        agent_review_required=summary.get("agent_review_required", []),
        unresolved=ir.unresolved)
    _write_json(os.path.join(out_dir, "contract_report.json"),
                {"meta": contract_meta, "adapter": adapted["report"],
                 "violations": final_check["violations"], "status": contract_status,
                 "disk_status": final_check["disk"].get("status"),
                 "actual_run_status": real_status,
                 "unsupported_keywords": final_check.get("unsupported", []),
                 "checked": final_check.get("checked", {}),
                 "recheck": {"violations": final_check["violations"],
                             "sha256_of_result": _sha256(final_check["path"])}})

    run_status = {
        "case_id": ir.case_id,
        "status": overall,
        "actual_run_status": real_status,
        "result_status_on_disk": final_check["disk"].get("status"),
        "figure_status": "complete" if artifacts_ok and summary["p0"] == 0 else "degraded",
        "semantic_mode": ir.semantic_review.get("mode", "deterministic_fallback"),
        "semantic_review": ir.semantic_review,
        "ablation": ablate,
        "attempts": attempts,
        "timings_s": timings,
        "elapsed_s": round(time.monotonic() - t_start, 2),
        "time_budget_s": time_budget,
        "artifacts": render_info.get("artifacts", {}) or {},
        "stale_artifacts": stale,
        "issues": all_issues,
        "summary": summary,
        "gates": gates,
        "requirements": requirement_report,
        "contract": {"status": contract_status, "meta": contract_meta,
                     "unfilled": adapted["report"].get("fields_unfilled", []),
                     "violations": final_check["violations"],
                     "unsupported_keywords": final_check.get("unsupported", []),
                     "disk_status": final_check["disk"].get("status")},
        "limitations": limitations,
        "font_mode": render_info.get("font", "unknown"),
        "materials": material_report,
        "counts": {"entities": len(ir.entities), "interactions": len(ir.interactions),
                   "data_mappings": len(ir.data_mappings),
                   "uncertainties": len(ir.uncertainties),
                   "negated": sum(1 for i in ir.interactions if i.negated),
                   "unresolved": len(ir.unresolved)},
        "topology": {"cycles": len(scene.get("topology", {}).get("cycles", [])),
                     "feedback_edges": scene.get("topology", {}).get("feedback_edges", []),
                     "columns": scene.get("topology", {}).get("columns", 0),
                     "bands": [b["id"] for b in scene.get("bands", [])]},
        "provenance": ir.provenance_coverage(),
    }
    _write_json(os.path.join(out_dir, "run_status.json"), run_status)
    # V2.0.0: independent re-read of the delivered files from disk.
    try:
        sc = selfcheck_mod.verify(out_dir, case_path, write=True)
        run_status["delivery_selfcheck"] = {"passed": sc["passed"], "summary": sc["summary"]}
        _write_json(os.path.join(out_dir, "run_status.json"), run_status)
    except Exception as exc:  # never hide a delivery check failure
        run_status["delivery_selfcheck"] = {"passed": False,
                                            "error": f"{type(exc).__name__}: {exc}"}
        _write_json(os.path.join(out_dir, "run_status.json"), run_status)
    return run_status


def _sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _apply_ops(input_svg: str, out_dir: str, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
    steps = []
    current = input_svg
    for idx, op in enumerate(ops):
        dst = os.path.join(out_dir, f"edited_{idx + 1}.svg")
        kind = op.get("op", "set_text")
        target = op.get("target")
        try:
            if not target and op.get("target_text"):
                target = edit_mod.find_id_by_text(current, op["target_text"])
                if not target:
                    return {"error": f"no unique object with text {op['target_text']!r} "
                                     f"(missing or ambiguous)",
                            "failed_op": idx, "operations": steps, "output": current,
                            "available": [o["id"] for o in edit_mod.list_objects(current)]}
            if not target:
                return {"error": "edit operation has no target id or target_text",
                        "failed_op": idx, "operations": steps, "output": current}
            if kind == "set_text":
                rec = edit_mod.set_text(current, dst, target, str(op.get("value", "")))
            elif kind == "set_relation":
                rec = edit_mod.set_relation(current, dst, target, str(op.get("value", "")))
            elif kind == "set_style":
                value = op.get("value", {})
                props = json.loads(value) if isinstance(value, str) else value
                if not isinstance(props, dict):
                    raise ValueError("set_style value must be a JSON object of attributes")
                rec = edit_mod.set_style(current, dst, target, props)
            else:
                return {"error": f"unsupported op {kind}", "failed_op": idx,
                        "operations": steps, "output": current}
        except Exception as exc:
            return {"error": f"operation {idx + 1} ({kind}) failed: {type(exc).__name__}: {exc}",
                    "failed_op": idx, "operations": steps, "output": current}
        if rec.get("degraded"):
            rec["degraded"] = True
        steps.append(rec)
        current = dst
    return {"output": current, "operations": steps}


def edit_case(case_path: str, out_dir: str) -> Dict[str, Any]:
    """Edit an existing SVG and emit the same kind of result.json as a generate run."""
    t_start = time.monotonic()
    os.makedirs(out_dir, exist_ok=True)
    case = extract.load_case(case_path)
    base_dir = case["_case_dir"]
    wo = extract.merge_workorder(case, base_dir)
    limitations: List[str] = []
    svg = None
    for mat in case.get("materials", []) or []:
        path = os.path.join(base_dir, mat.get("path", ""))
        if mat.get("type") == "svg" or path.lower().endswith(".svg"):
            svg = path
            break
    ops = list(case.get("edit_operations", []) or [])
    task_path = extract.find_task_file(case, base_dir)
    requirements: List[Dict[str, Any]] = []
    if task_path:
        parsed = extract.parse_task_md(extract._read_text(task_path))
        requirements = parsed["requirements"]
        for op in parsed["edit_operations"]:
            if op not in ops:
                ops.append(op)
    if not svg:
        limitations.append("case declares no editable SVG material")
    if not ops:
        limitations.append("no edit operation could be resolved")

    applied = _apply_ops(svg, out_dir, ops) if svg and ops else {"error": "nothing to edit",
                                                                 "operations": [], "output": svg}
    if applied.get("error"):
        limitations.append(applied["error"])
        steps = applied.get("operations", []) or []
        partial_edit = bool(steps)
        fail_status = "partial" if partial_edit else "failed"
        last_svg = applied.get("output") or svg
        editable = (os.path.basename(last_svg)
                    if partial_edit and last_svg and os.path.exists(last_svg) else None)
        result = {
            "case_id": case.get("case_id", ""),
            "status": fail_status,
            "editable_source": ({"path": editable, "format": "svg", "editable_text": True}
                                if editable else ""),
            "export_artifact": {},
            "content_map": {"entities": [], "relations": [],
                            "edit_operations": steps, "sources": []},
            "compliance_checks": {"edit_error": applied["error"],
                                  "completed_operations": len(steps)},
            "exceptions": [{"kind": "edit_error", "detail": applied["error"],
                            "ref": f"operation {applied.get('failed_op', 0) + 1}"}],
            "figure_svg": editable, "limitations": limitations,
            "edit": {"operations": steps, "error": applied["error"],
                     "failed_op": applied.get("failed_op"),
                     "rollback_or_partial_policy": ("earlier successful operations kept and "
                                                    "reported as partial" if partial_edit
                                                    else "no operation applied; no output written")},
        }
        contract, contract_meta = contract_adapter.discover(case, base_dir)
        check = _final_contract(out_dir, result, contract, case.get('case_id', ''), contract_meta)
        _write_json(os.path.join(out_dir, "contract_report.json"),
                    {"meta": contract_meta, "violations": check["violations"],
                     "status": check["status"], "disk_status": check["disk"].get("status")})
        _write_json(os.path.join(out_dir, "edit_report.json"),
                    {"input": svg, "output": applied.get("output"), "operations": steps,
                     "error": applied["error"], "failed_op": applied.get("failed_op"),
                     "status": fail_status})
        _write_json(os.path.join(out_dir, "run_status.json"), {
            "case_id": case.get("case_id", ""), "status": fail_status,
            "mode": "edit", "edit_error": applied["error"],
            "operations_completed": len(steps),
            "contract": {"status": check["status"],
                         "disk_status": check["disk"].get("status")},
            "issues": [], "limitations": limitations})
        return {"status": fail_status, "reason": applied["error"],
                "contract": check["status"], "result_exists": True,
                "completed_operations": len(steps)}

    current = applied["output"]
    diff = edit_mod.diff_svg(svg, current,
                             allowed_ids=[s["target"] for s in applied["operations"]])
    fidelity = edit_mod.fidelity_report(svg, current, diff)
    render_before = edit_mod.render_svg(svg, out_dir, stem="before")
    render_after = edit_mod.render_svg(current, out_dir, stem="after")
    pix = None
    if render_before.get("png") and render_after.get("png"):
        pix = edit_mod.pixel_diff(render_before["png"]["path"], render_after["png"]["path"])
        pix["boxes"] = edit_mod.changed_boxes(svg, current, [c["id"] for c in diff["changed"]],
                                              png_size=tuple(pix.get("size") or (0, 0)))
        pix["outside_changed_regions"] = edit_mod.pixel_diff_outside(
            render_before["png"]["path"], render_after["png"]["path"], pix)
        pix["fidelity"] = fidelity

    degraded = [s for s in applied["operations"] if s.get("degraded")]
    if degraded:
        limitations.append(f"{len(degraded)} edit(s) degraded: {[d['target'] for d in degraded]}")

    # task requirements that name legend items or output formats
    legend_check = []
    for req in requirements:
        if req["kind"] == "legend_items":
            present = edit_mod.legend_texts(current)
            missing = [i for i in req["value"] if i.lower() not in present.lower()]
            legend_check.append({"requirement": req["text"], "missing": missing,
                                 "satisfied": not missing})
    req_fail = [r for r in legend_check if not r["satisfied"]]

    artifacts = {"svg": {"path": current, "bytes": os.path.getsize(current)}}
    if render_after.get("pdf"):
        artifacts["pdf"] = render_after["pdf"]
    if render_after.get("png"):
        artifacts["png"] = render_after["png"]

    status = "success"
    if degraded or req_fail or not render_after.get("pdf") or not render_after.get("png"):
        status = "partial"
    if diff["non_target_changes"]:
        status = "partial"
        limitations.append("unauthorized non-target changes detected: "
                           f"{diff['non_target_changes'][:6]}")
    if pix and (pix.get("fidelity", {}).get("untouched_structure") is False):
        if status == "success":
            status = "partial"
        limitations.append("fidelity report shows structure changed beyond the edited objects")
    if not diff["changed"]:
        status = "failed"
        limitations.append("edit produced no change in the target object")

    result = {
        "case_id": case.get("case_id", ""),
        "status": status,
        "figure_svg": os.path.basename(current),
        "figure_png": os.path.basename((render_after.get("png") or {}).get("path", "")) or None,
        "figure_pdf": os.path.basename((render_after.get("pdf") or {}).get("path", "")) or None,
        "mode": "edit",
        "edit": {"operations": applied["operations"],
                 "changed": [c["id"] for c in diff["changed"]],
                 "non_target_changes": diff["non_target_changes"],
                 "fidelity": fidelity},
        "sources": [{"file": os.path.basename(svg), "locator": "input svg",
                     "quote": "source object retained"}],
        "limitations": limitations,
    }
    contract, contract_meta = contract_adapter.discover(case, base_dir)
    if contract is not None:
        edit_ir = {"entities": [], "interactions": [], "compartments": [],
                   "evidence": [{"id": "E-SRC", "file": os.path.basename(svg),
                                 "locator": "input svg", "quote": "source object retained",
                                 "reviewed": "structure_only"}],
                   "uncertainties": [], "unresolved": [], "data_mappings": [],
                   "edit_operations": applied["operations"]}
        edit_legend = [{"text": r.get("text", ""), "satisfied": r.get("satisfied")}
                       for r in legend_check]
        adapted = contract_adapter.adapt(
            edit_ir, contract,
            {"case_id": case.get("case_id", ""), "status": status, "summary": "",
             "title": case.get("title", ""), "limitations": limitations,
             "legend": edit_legend,
             "science_summary": {"p0": 0, "p1": 0, "p2": 0, "total": 0},
             "visual_summary": {"p0": 0, "p1": 0, "p2": 0, "total": 0},
             "requirement_report": {"requirements": legend_check, "unsatisfied": req_fail},
             "issues": [], "task_file": task_path,
             "workorder": ({"path": wo.get("path"), "keys": wo.get("keys")}
                           if wo.get("found") else None)},
            artifacts, out_dir)
        for key, value in adapted["result"].items():
            if key not in result:
                result[key] = value
    check = _final_contract(out_dir, result, contract, case.get('case_id', ''), contract_meta)
    contract_status = check["status"]
    if contract_status == "contract_incompatible" and status == "success":
        status = "partial"
        result["status"] = status
        check = _final_contract(out_dir, result, contract, case.get('case_id', ''), contract_meta)
        contract_status = check["status"]
    if contract is None and status == "success":
        status = "partial"
        result["status"] = status
        check = _final_contract(out_dir, result, contract, case.get('case_id', ''), contract_meta)

    report = {"input": svg, "output": current, "operations": applied["operations"], "diff": diff,
              "fidelity": fidelity, "render_before": render_before,
              "render_after": render_after, "pixel_diff": pix,
              "requirements": legend_check}
    _write_json(os.path.join(out_dir, "edit_report.json"), report)
    _write_json(os.path.join(out_dir, "contract_report.json"),
                {"meta": contract_meta, "violations": check["violations"],
                 "status": contract_status, "disk_status": check["disk"].get("status")})
    _write_json(os.path.join(out_dir, "run_status.json"), {
        "case_id": case.get("case_id", ""), "status": status, "mode": "edit",
        "changed": [c["id"] for c in diff["changed"]],
        "non_target_changes": diff["non_target_changes"],
        "degraded": [d["target"] for d in degraded],
        "artifacts": artifacts,
        "contract": {"status": contract_status, "violations": check["violations"],
                     "disk_status": check["disk"].get("status")},
        "requirements": legend_check, "limitations": limitations,
        "elapsed_s": round(time.monotonic() - t_start, 2),
    })
    # V3.0.0: audit the edited delivery from disk as well.
    try:
        sc = selfcheck_mod.verify(out_dir, case_path, write=True)
        rs_path = os.path.join(out_dir, "run_status.json")
        rs = _read_json(rs_path) if os.path.isfile(rs_path) else {}
        rs["delivery_selfcheck"] = {"passed": sc["passed"], "summary": sc["summary"]}
        _write_json(rs_path, rs)
    except Exception as exc:
        _write_json(os.path.join(out_dir, "run_status.json"), {
            "case_id": case.get("case_id", ""), "status": status, "mode": "edit",
            "delivery_selfcheck": {"passed": False, "error": f"{type(exc).__name__}: {exc}"}})
    return {"status": status, "changed": [c["id"] for c in diff["changed"]],
            "non_target_changes": diff["non_target_changes"], "pixel_diff": pix,
            "contract": contract_status}


def edit_figure(args: argparse.Namespace) -> Dict[str, Any]:
    os.makedirs(args.out, exist_ok=True)
    ops = [{"op": op, "target": target, "value": value}
           for op, target, value in (args.operations or [])]
    applied = _apply_ops(args.input, args.out, ops)
    if applied.get("error"):
        raise SystemExit(applied["error"])
    current = applied["output"]
    diff = edit_mod.diff_svg(args.input, current,
                             allowed_ids=[rec["target"] for rec in applied["operations"]])
    fidelity = edit_mod.fidelity_report(args.input, current, diff)
    render_before = edit_mod.render_svg(args.input, args.out, stem="before")
    render_after = edit_mod.render_svg(current, args.out, stem="after")
    pix = None
    if render_before.get("png") and render_after.get("png"):
        pix = edit_mod.pixel_diff(render_before["png"]["path"], render_after["png"]["path"])
        pix["boxes"] = edit_mod.changed_boxes(args.input, current,
                                              [c["id"] for c in diff["changed"]],
                                              png_size=tuple(pix.get("size") or (0, 0)))
        pix["outside_changed_regions"] = edit_mod.pixel_diff_outside(
            render_before["png"]["path"], render_after["png"]["path"], pix)
        pix["fidelity"] = fidelity
    report = {"input": args.input, "output": current, "operations": applied["operations"],
              "diff": diff, "fidelity": fidelity,
              "render_before": render_before, "render_after": render_after, "pixel_diff": pix}
    _write_json(os.path.join(args.out, "edit_report.json"), report)
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="biopath", description="BioPath-Skill")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="generate a figure from a case")
    p_run.add_argument("--case", default=None,
                       help="case file; defaults to /input/case.json, then ./case.json")
    p_run.add_argument("--out", default=None,
                       help="output directory; defaults to /app/output, then ./out")
    p_run.add_argument("--bioir", default=None,
                       help="agent-authored semantic model to render instead of the fallback parser")
    p_run.add_argument("--title", default=None)
    p_run.add_argument("--ablate", default="")
    p_run.add_argument("--time-budget", type=float, default=900.0)

    p_sc = sub.add_parser("scaffold", help="emit a material inventory for the runtime agent")
    p_sc.add_argument("--case", default=None)
    p_sc.add_argument("--out", default=None)

    p_mc = sub.add_parser("model-check", help="verify an agent model against the real material")
    p_mc.add_argument("--case", default=None)
    p_mc.add_argument("--bioir", required=True)
    p_mc.add_argument("--out", default=None)

    p_edit = sub.add_parser("edit", help="source-preserving edit of an existing SVG")
    p_edit.add_argument("--input", required=True)
    p_edit.add_argument("--out", required=True)
    p_edit.add_argument("--op", choices=["set_text", "set_relation", "set_style"], required=True)
    p_edit.add_argument("--target", required=True)
    p_edit.add_argument("--value", required=True)

    p_insp = sub.add_parser("inspect", help="list editable objects in an SVG")
    p_insp.add_argument("--svg", required=True)

    p_ec = sub.add_parser("editcase", help="apply the edit_operations declared in a case file")
    p_ec.add_argument("--case", required=True)
    p_ec.add_argument("--out", required=True)

    p_sc2 = sub.add_parser("selfcheck",
                           help="independently re-read delivered files and verify the result")
    p_sc2.add_argument("--out", required=True, help="delivered output directory")
    p_sc2.add_argument("--case", default=None, help="case.json for case_id binding")
    p_sc2.add_argument("--base-dir", default=None,
                       help="base directory for material source paths (default: case dir)")
    p_sc2.add_argument("--no-write", action="store_true")

    p_as = sub.add_parser("audit-skill",
                          help="audit a Skill package against official resource constraints")
    p_as.add_argument("--dir", default=None,
                      help="skill directory; defaults to the directory containing scripts/")
    p_as.add_argument("--write", action="store_true")

    args = parser.parse_args(argv)

    def default_case() -> str:
        for cand in ("/input/case.json", "case.json", "input/case.json"):
            if os.path.exists(cand):
                return cand
        raise SystemExit("no case file found; pass --case")

    def default_out(path: Optional[str], stem: str = "output") -> str:
        if path:
            return path
        for cand in ("/app/output", "out"):
            if os.path.isdir(cand) or cand == "out":
                return cand
        return stem

    if args.command == "run":
        ablate = [a for a in (args.ablate or "").split(",") if a]
        status = run_case(args.case or default_case(), default_out(args.out), ablate,
                          args.title, args.time_budget, args.bioir)
        print(json.dumps({"case_id": status["case_id"], "status": status["status"],
                          "p0": status["summary"]["p0"], "p1": status["summary"]["p1"],
                          "contract": status["contract"]["status"],
                          "semantic_mode": status["semantic_mode"],
                          "elapsed_s": status["elapsed_s"]}, ensure_ascii=False))
        return 0 if status["status"] == "success" else (2 if status["status"] == "partial" else 3)

    if args.command == "scaffold":
        case = extract.load_case(args.case or default_case())
        draft = agent_model.scaffold(case, case["_case_dir"])
        target = args.out
        if not target:
            target = ("/app/work/draft-model.json" if os.path.isdir("/app/work")
                      else "draft-model.json")
        _write_json(target, draft)
        print(json.dumps({"case_id": draft["case_id"], "materials": len(draft["materials"]),
                          "task_file": draft["task_file"], "out": target}, ensure_ascii=False))
        return 0

    if args.command == "model-check":
        case = extract.load_case(args.case or default_case())
        model = _read_json(args.bioir)
        check = agent_model.verify(model, case, case["_case_dir"])
        p0 = sum(1 for i in check["issues"] if i["severity"] == "P0")
        report = {"case_id": case.get("case_id", ""), "p0": p0,
                  "stats": check["stats"], "issues": check["issues"],
                  "review": check.get("review", {})}
        if args.out:
            _write_json(args.out, report)
        print(json.dumps({k: report[k] for k in ("case_id", "p0", "stats")}, ensure_ascii=False))
        return 0 if p0 == 0 else 2

    if args.command == "edit":
        report = edit_figure(argparse.Namespace(
            input=args.input, out=args.out,
            operations=[(args.op, args.target, args.value)]))
        print(json.dumps({"output": report["output"],
                          "non_target_changes": report["diff"]["non_target_changes"],
                          "pixel_diff": report["pixel_diff"]}, ensure_ascii=False))
        return 0

    if args.command == "inspect":
        print(json.dumps(edit_mod.list_objects(args.svg), indent=2, ensure_ascii=False))
        return 0

    if args.command == "selfcheck":
        rep = selfcheck_mod.verify(args.out, args.case, write=not args.no_write,
                                   base_dir=args.base_dir)
        print(json.dumps({"passed": rep["passed"], "summary": rep["summary"],
                          "issues": rep["issues"]}, ensure_ascii=False))
        return 0 if rep["passed"] else (2 if rep["summary"]["p0"] else 0)

    if args.command == "audit-skill":
        skill_dir = args.dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        rep = selfcheck_mod.audit_skill(skill_dir, write=args.write)
        print(json.dumps({"passed": rep["passed"], "summary": rep["summary"],
                          "issues": rep["issues"],
                          "file_count": rep["checks"].get("file_count"),
                          "total_bytes": rep["checks"].get("total_bytes")},
                         ensure_ascii=False))
        return 0 if rep["passed"] else 2

    if args.command == "editcase":
        out = edit_case(args.case, args.out)
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("status") == "success" else (2 if out.get("status") == "partial" else 3)

    return 4


if __name__ == "__main__":
    raise SystemExit(main())

