#!/usr/bin/env python3
"""run_workflow.py — one entry point for the whole SciWorkflow run.

Stage order is fixed and every stage writes its product before the next starts,
so an interrupted run still leaves usable artefacts behind.

V1.1 additions:
  * blocked/timeout leave a real partial result.json with whatever artefacts were
    produced so far instead of only a runtime log (D09);
  * after the overall status is decided the output contract is validated again
    against the final status (D10);
  * export calls receive the remaining run deadline, so a hung renderer cannot
    exceed the budget (D12);
  * a colour/style edit is checked against the real before/after render (D08).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import case_adapter  # noqa: E402
import environment_probe  # noqa: E402
import export_manager  # noqa: E402
import layout_engine  # noqa: E402
import output_validator  # noqa: E402
import semantic_model as sm  # noqa: E402
import source_editor  # noqa: E402
import source_reader  # noqa: E402
import svg_renderer  # noqa: E402
import topology_validator  # noqa: E402

STATUS_CODE = {"success": 0, "partial": 6, "blocked": 7, "timeout": 7, "error": 8}


def _dump(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def _read_json(path: str):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


class Clock:
    def __init__(self, budget: float):
        self.start = time.time()
        self.budget = budget
        self.stages = []

    def left(self) -> float:
        return self.budget - (time.time() - self.start)

    def deadline(self, reserve: float = 2.0) -> float:
        """Absolute wall-clock deadline for a bounded operation."""
        return self.start + max(0.0, self.budget - reserve)

    def stage(self, name: str, t0: float, extra: dict | None = None) -> dict:
        rec = {"stage": name, "seconds": round(time.time() - t0, 3), **(extra or {})}
        self.stages.append(rec)
        return rec


def _file_sig(root: str) -> dict:
    out = {}
    import hashlib
    for dp, _d, fns in os.walk(root):
        for fn in fns:
            fp = os.path.join(dp, fn)
            rel = os.path.relpath(fp, root).replace(os.sep, "/")
            try:
                st = os.stat(fp)
                h = hashlib.sha256(open(fp, "rb").read()).hexdigest()
                out[rel] = (st.st_size, st.st_mtime_ns, h)
            except OSError:
                continue
    return out


def _clean_previous_outputs(out_dir: str) -> list[str]:
    """Remove files listed by a previous SciWorkflow run manifest in this directory.

    Only files recorded in that manifest and located inside out_dir are removed, so a
    reused output directory cannot pass old figures off as current run artifacts.
    """
    removed = []
    man_path = os.path.join(out_dir, "run_manifest.json")
    if not os.path.isfile(man_path):
        return removed
    try:
        with open(man_path, "r", encoding="utf-8") as fh:
            prev = json.load(fh)
        files = prev.get("files") if isinstance(prev, dict) else None
        if not isinstance(files, dict):
            return removed
        base = os.path.realpath(os.path.abspath(out_dir))
        for rel in files:
            rel_norm = str(rel).replace("\\", "/")
            if rel_norm.startswith("/") or ".." in rel_norm.split("/") or ":" in rel_norm:
                continue
            fp = os.path.join(out_dir, rel_norm)
            real = os.path.realpath(fp)
            if os.path.commonpath([base, real]) != base:
                continue
            if os.path.isfile(fp) and not os.path.islink(fp):
                os.remove(fp)
                removed.append(rel_norm)
        os.remove(man_path)
    except Exception:
        pass
    return removed


def run(case_dir: str, out_dir: str, spec_path: str | None, decl_path: str | None,
        budget: float, edit_ops: str | None = None, expect_labels: bool = True,
        env_report_path: str | None = None, contract_fields: str | None = None,
        agent_elapsed: float = 0.0, field_map_path: str | None = None) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    cleaned_previous = _clean_previous_outputs(out_dir)
    before_sig = _file_sig(out_dir)
    budget_original = float(budget)
    effective_budget = max(1.0, budget_original - max(0.0, float(agent_elapsed or 0.0)))
    clock = Clock(effective_budget)
    runtime = {"schema": "sciworkflow/runtime-log/v1", "case_dir": os.path.abspath(case_dir),
               "out_dir": os.path.abspath(out_dir), "budget_seconds": effective_budget,
               "budget_seconds_original": budget_original,
               "agent_elapsed_seconds": max(0.0, float(agent_elapsed or 0.0)),
               "budget_rule": "script time budget = task budget minus time already spent by the agent",
               "model_requests_by_scripts": 0, "status": "running", "events": [],
               "cleaned_previous_outputs": cleaned_previous,
               "preexisting_files": sorted(before_sig.keys())}

    runtime["run_id"] = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}"
    state = {"adapt": None, "spec": None, "artifacts": {}, "evidence_path": None,
             "validation_path": None, "changes_path": None, "uncertainties": [],
             "notes": [], "validation": None, "render": None, "layout": None,
             "change_log": None, "field_map": None}

    def _produced_now() -> set:
        cur = _file_sig(out_dir)
        out = set()
        for rel, sig in cur.items():
            if rel in ("run_manifest.json",):
                continue
            old_sig = before_sig.get(rel)
            if old_sig is None or old_sig != sig:
                out.add(rel)
        return out

    def _contract_status_value(result, validation):
        if result.get("status") is not None:
            return result.get("status")
        for f in validation.get("fields", []):
            if f.get("role") in ("status", "result_status") and f.get("filled"):
                return result.get(f.get("name"))
        return None

    def _finish(contract, facts, write=True):
        return output_validator.finalize(contract, facts, out_dir, write=write,
                                         produced=_produced_now(),
                                         field_map=state.get("field_map"))

    def _write_run_manifest(status: str):
        cur = _file_sig(out_dir)
        produced = _produced_now()
        files = {rel: {"bytes": sig[0], "sha256": sig[2]}
                 for rel, sig in sorted(cur.items())
                 if rel in produced and rel not in ("run_manifest.json",)}
        man = {"schema": "sciworkflow/run-manifest/v1", "run_id": runtime.get("run_id"),
               "status": status, "files": files,
               "preexisting": sorted(before_sig.keys()),
               "cleaned_previous_outputs": cleaned_previous}
        _dump(os.path.join(out_dir, "run_manifest.json"), man)

    def _facts(status: str) -> dict:
        spec = state["spec"] or {}
        lay = state["layout"] or {"diagram_type": spec.get("diagram_type"), "issue_counts": {}}
        val = state["validation"] or {"summary": {"verdict": "not_run"}}
        notes = list(state["notes"])
        summary = (f"{lay.get('diagram_type')} figure with {len(spec.get('entities', []))} entities, "
                   f"{len(spec.get('relations', []))} relations, {len(spec.get('steps', []))} steps; "
                   f"topology verdict {val.get('summary', {}).get('verdict')}")
        return {
            "case_id": spec.get("case_id") or ((state["adapt"] or {}).get("case_id") or {}).get("value"),
            "status": status,
            "diagram_type": spec.get("diagram_type"),
            "summary": summary,
            "artifacts": {k: v for k, v in state["artifacts"].items() if v},
            "evidence_path": state["evidence_path"],
            "validation_path": state["validation_path"],
            "changes_path": state["changes_path"] if (state["change_log"] or {}).get("edits") else None,
            "uncertainties": state["uncertainties"] or ["no uncertainty was recorded by the semantic model"],
            "notes": notes,
        }

    def _contract():
        return ((state["adapt"] or {}).get("output_contract")
                or {"fields": [], "form": "unknown"})

    def bail(status: str, reason: str):
        """Leave a real partial result.json plus the runtime log (D09)."""
        state["notes"].append(f"run stopped as {status}: {reason}")
        facts = _facts(status)
        result, out_validation = _finish(_contract(), facts, write=True)
        _dump(os.path.join(out_dir, "output_validation.json"), out_validation)
        runtime.update({"status": status, "reason": reason,
                        "seconds_total": round(time.time() - clock.start, 3), "stages": clock.stages,
                        "budget_left_seconds": round(clock.left(), 3),
                        "result_verdict": out_validation.get("verdict"),
                        "final_status": _contract_status_value(result, out_validation),
                        "partial_artifacts": sorted(state["artifacts"].keys())})
        _dump(os.path.join(out_dir, "runtime_log.json"), runtime)
        _write_run_manifest(status)
        return runtime

    # 1 environment
    t = time.time()
    if env_report_path and os.path.isfile(env_report_path):
        env = _read_json(env_report_path)
    else:
        env = environment_probe.probe(out_dir)
        _dump(os.path.join(out_dir, "environment_report.json"), env)
    clock.stage("environment", t, {"backends": env.get("summary", {}).get("svg_to_png_backends", [])})
    if clock.left() <= 0:
        return bail("timeout", "budget exhausted after environment probe")

    # 2 adapt the real case
    t = time.time()
    adapt = case_adapter.adapt(case_dir)
    state["adapt"] = adapt
    if contract_fields and os.path.isfile(contract_fields):
        try:
            with open(contract_fields, "r", encoding="utf-8") as fh:
                mapping = json.load(fh)
            fields = mapping.get("fields") if isinstance(mapping, dict) else mapping
            if isinstance(fields, list) and fields:
                raw_contract = adapt.get("output_contract", {})
                adapt["output_contract_raw"] = {k: raw_contract.get(k) for k in ("form", "raw", "candidate_tokens")}
                adapt["output_contract"] = {"form": "agent_mapping", "fields": fields,
                                            "required": [f["name"] for f in fields if f.get("required", True)],
                                            "machine_readable": True,
                                            "source": "agent-authored structured mapping of the natural-language contract",
                                            "mapping_note": mapping.get("note") if isinstance(mapping, dict) else None}
                adapt.setdefault("warnings", []).append("output contract mapped by the agent from free text")
        except Exception as exc:
            adapt.setdefault("warnings", []).append(f"contract mapping could not be loaded: {type(exc).__name__}: {exc}")
    if field_map_path and os.path.isfile(field_map_path):
        try:
            with open(field_map_path, "r", encoding="utf-8") as fh:
                fm = json.load(fh)
            mapping = fm.get("mapping") if isinstance(fm, dict) and isinstance(fm.get("mapping"), dict) else fm
            if isinstance(mapping, dict) and mapping:
                state["field_map"] = mapping
                adapt["field_map"] = {"source": "agent-supplied semantic field map", "mapping": mapping,
                                      "note": fm.get("note") if isinstance(fm, dict) else None}
                _dump(os.path.join(out_dir, "field_map.json"),
                      {"mapping": mapping, "note": adapt["field_map"]["note"]})
            else:
                adapt.setdefault("warnings", []).append("field map file did not contain a mapping object")
        except Exception as exc:
            adapt.setdefault("warnings", []).append(f"field map could not be loaded: {type(exc).__name__}: {exc}")
    _dump(os.path.join(out_dir, "case_adapter.json"), adapt)
    clock.stage("case_adapter", t, {"status": adapt.get("status"),
                                    "materials": len(adapt["materials"]["resolved"])})

    # 3 read materials
    t = time.time()
    paths = [m["path"] for m in adapt["materials"]["resolved"]]
    src_index = source_reader.read_materials(case_dir, paths)
    state["evidence_path"] = "evidence_map.json"
    _dump(os.path.join(out_dir, "evidence_map.json"), src_index)
    clock.stage("source_reader", t, {"evidence": len(src_index["evidence"]),
                                     "missing": src_index["missing"]})
    if clock.left() <= 0:
        return bail("timeout", "budget exhausted after reading materials")

    # 4 semantic model
    t = time.time()
    spec = None
    model_source = None
    if spec_path and os.path.isfile(spec_path):
        spec = sm.normalize(_read_json(spec_path))
        model_source = "agent_spec:" + os.path.basename(spec_path)
    elif decl_path and os.path.isfile(decl_path):
        with open(decl_path, "r", encoding="utf-8") as fh:
            spec = sm.from_declaration(fh.read(), case_id=(adapt.get("case_id") or {}).get("value"))
        model_source = "declaration:" + os.path.basename(decl_path)
    else:
        picked, texts = [], []
        for s in adapt["materials"]["resolved"]:
            if s["declared"].lower().endswith((".md", ".txt")):
                with open(s["path"], "r", encoding="utf-8", errors="replace") as fh:
                    texts.append(fh.read())
                picked.append(s["declared"])
        if texts:
            spec = sm.from_declaration("\n".join(texts), case_id=(adapt.get("case_id") or {}).get("value"))
            model_source = "auto_extract:" + ",".join(picked)
    if spec is None:
        return bail("blocked", "no semantic model available: no spec, no declaration and no text material")
    if not spec.get("case_id"):
        spec["case_id"] = (adapt.get("case_id") or {}).get("value")
    if not spec.get("title"):
        spec["title"] = (spec.get("title") or (adapt.get("case_id") or {}).get("value") or "figure")
    source_reader.normalize_refs(spec, src_index)
    structural = sm.structural_errors(spec)
    state["spec"] = spec
    state["uncertainties"] = [u.get("note") for u in spec.get("uncertainties", [])]
    _dump(os.path.join(out_dir, "semantic_model.json"),
          {"model": spec, "summary": sm.summarize(spec), "structural_errors": structural,
           "model_source": model_source})
    clock.stage("semantic_model", t, {"source": model_source, "entities": len(spec["entities"]),
                                      "relations": len(spec["relations"])})
    empty_model = not spec["entities"] and not spec["steps"]
    if empty_model:
        return bail("blocked",
                    "no diagram structure could be established from the material "
                    f"({len(structural)} structural error(s)); refusing to draw an empty figure")
    if clock.left() <= 0:
        return bail("timeout", "budget exhausted after semantic model")

    # 5 validate
    t = time.time()
    validation = topology_validator.run_checks(spec, src_index, spec.get("constraints") or {})
    state["validation"] = validation
    state["validation_path"] = "topology_validation.json"
    _dump(os.path.join(out_dir, "topology_validation.json"), validation)
    _dump(os.path.join(out_dir, "relation_review.json"),
          {"schema": "sciworkflow/relation-review/v1",
           "policy": validation.get("review_policy"),
           "reviews": validation.get("relation_reviews", [])})
    clock.stage("topology_validation", t, validation["summary"])

    # 6 layout + svg
    t = time.time()
    lay = layout_engine.layout(spec)
    state["layout"] = lay
    _dump(os.path.join(out_dir, "layout.json"), lay)
    svg = svg_renderer.render(lay)
    svg_path = os.path.join(out_dir, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as fh:
        fh.write(svg)
    state["artifacts"]["svg"] = "figure.svg"
    clock.stage("layout_and_svg", t, {"bytes": len(svg.encode("utf-8")), "issues": len(lay["issues"])})

    # 7 export (bounded by the remaining run budget)
    t = time.time()
    labels = [e.get("name") for e in spec["entities"]][:4] if expect_labels else []
    render = export_manager.export_bundle(svg_path, out_dir, "figure", expect_labels=labels,
                                          deadline=clock.deadline(reserve=3.0))
    state["render"] = render
    state["artifacts"]["png"] = "figure.png" if render.get("png") else None
    state["artifacts"]["pdf"] = "figure.pdf" if render.get("pdf") else None
    _dump(os.path.join(out_dir, "render_report.json"), render)
    clock.stage("export", t, {"status": render.get("status"),
                              "png_backend": (render.get("png") or {}).get("backend"),
                              "pdf_backend": (render.get("pdf") or {}).get("backend"),
                              "verified": (render.get("verification") or {}).get("verified")})

    # 8 optional source-preserving edit
    change_log = {"schema": "sciworkflow/change-log/v1", "edits": [], "status": "not_requested"}
    edit_report = None
    style_change_expected = False
    style_change_confirmed = None
    ops = None
    if edit_ops and os.path.isfile(edit_ops):
        ops = _read_json(edit_ops)
    elif isinstance(adapt.get("edit_plan", {}).get("value"), list):
        ops = adapt["edit_plan"]["value"]
    if ops:
        t = time.time()
        target_svg = None
        for s in adapt["materials"]["resolved"]:
            if s["declared"].lower().endswith(".svg"):
                target_svg = s["path"]
                break
        if target_svg:
            backend = (render.get("png") or {}).get("backend", "cairosvg")
            before_png = os.path.join(out_dir, "figure_before.png")
            try:
                export_manager.render_png(target_svg, before_png, backend, 2.0,
                                          deadline=clock.deadline(reserve=2.0))
            except Exception:
                pass
            edited = os.path.join(out_dir, "figure_edited.svg")
            edit_report = source_editor.edit_svg(
                target_svg, edited, ops,
                original_copy=os.path.join(out_dir, "source_original.svg"))
            style_change_expected = any(o.get("op") in ("set_fill",) or
                                        (o.get("op") == "set_attr" and str(o.get("name", "")).lower() in ("fill", "style"))
                                        for o in ops)
            _dump(os.path.join(out_dir, "edit_report.json"), edit_report)
            after_png = os.path.join(out_dir, "figure_edited.png")
            try:
                export_manager.render_png(edited, after_png, backend, 2.0,
                                          deadline=clock.deadline(reserve=2.0))
            except Exception as exc:
                edit_report.setdefault("warnings", []).append(f"render after edit failed: {exc}")
            if os.path.isfile(before_png) and os.path.isfile(after_png):
                region = None
                if style_change_expected:
                    try:
                        import xml.etree.ElementTree as _ET
                        _root = _ET.parse(edited).getroot()
                        _w = float(str(_root.get("width", "")).replace("px", "") or 0)
                        _h = float(str(_root.get("height", "")).replace("px", "") or 0)
                        _bb = None
                        for _o in edit_report.get("operations", []):
                            if _o.get("bbox"):
                                _bb = _o["bbox"]
                                break
                        if _w > 0 and _h > 0 and _bb and len(_bb) == 4:
                            region = [max(0.0, _bb[0] / _w), max(0.0, _bb[1] / _h),
                                      min(1.0, _bb[2] / _w), min(1.0, _bb[3] / _h)]
                    except Exception:
                        region = None
                edit_report["render_diff"] = source_editor.compare_renders(before_png, after_png, region=region)
                if style_change_expected:
                    changed = (edit_report["render_diff"] or {}).get("changed_pixels") or 0
                    reg = (edit_report["render_diff"] or {}).get("region")
                    if reg is not None:
                        style_change_confirmed = bool(reg.get("inside_changed", 0) > 0 and
                                                      reg.get("outside_changed_ratio", 0) <= 0.05)
                        edit_report["render_effect"] = {
                            "expected_change": True, "changed_pixels": changed,
                            "inside_changed": reg.get("inside_changed"),
                            "inside_changed_ratio": reg.get("inside_changed_ratio"),
                            "outside_changed_ratio": reg.get("outside_changed_ratio"),
                            "target_region": reg.get("pixel_box"),
                            "confirmed": style_change_confirmed}
                    else:
                        style_change_confirmed = bool(changed > 0)
                        edit_report["render_effect"] = {"expected_change": True,
                                                        "changed_pixels": changed,
                                                        "target_region": None,
                                                        "confirmed": style_change_confirmed}
                    if not style_change_confirmed:
                        edit_report.setdefault("warnings", []).append(
                            "a colour/style change was requested but the target region did not change as expected")
                _dump(os.path.join(out_dir, "edit_report.json"), edit_report)
            # the edited figure becomes the primary deliverable for an edit case
            if edit_report.get("status") in ("ok", "partial"):
                if render.get("png"):
                    os.replace(os.path.join(out_dir, "figure.png"), os.path.join(out_dir, "figure_generated.png"))
                if render.get("pdf"):
                    os.replace(os.path.join(out_dir, "figure.pdf"), os.path.join(out_dir, "figure_generated.pdf"))
                _dump(os.path.join(out_dir, "render_report_generated.json"), render)
                edited_render = export_manager.export_bundle(
                    edited, out_dir, "figure",
                    expect_labels=[o.get("text", "") for o in ops if o.get("op") == "set_text"][:3],
                    deadline=clock.deadline(reserve=2.0))
                _dump(os.path.join(out_dir, "render_report.json"), edited_render)
                render = edited_render
                state["render"] = render
                state["artifacts"]["svg"] = "figure_edited.svg"
                state["artifacts"]["png"] = "figure.png" if edited_render.get("png") else None
                state["artifacts"]["pdf"] = "figure.pdf" if edited_render.get("pdf") else None
            if os.path.isfile(after_png):
                state["artifacts"]["edited_png"] = "figure_edited.png"
            change_log = {"schema": "sciworkflow/change-log/v1", "status": edit_report.get("status"),
                          "edits": edit_report.get("operations", []),
                          "objects": edit_report.get("objects"),
                          "connectors": edit_report.get("connectors"),
                          "render_diff": edit_report.get("render_diff"),
                          "render_effect": edit_report.get("render_effect")}
            clock.stage("source_edit", t, {"status": edit_report.get("status"),
                                           "connectors_updated": (edit_report.get("connectors") or {}).get("updated") and
                                           len(edit_report["connectors"]["updated"])})
        else:
            change_log = {"schema": "sciworkflow/change-log/v1", "status": "no_editable_svg_found",
                          "edits": []}
    state["change_log"] = change_log
    state["changes_path"] = "change_log.json"
    _dump(os.path.join(out_dir, "change_log.json"), change_log)

    # 9 provisional result contract check
    t = time.time()
    validation = state["validation"]
    lay = state["layout"]
    states = validation["summary"]["support_states"]
    review_pending = states.get("ambiguous", 0) + states.get("unsupported", 0) + states.get("conflict", 0)
    notes = [f"layout issues: {lay['issue_counts']}"] if lay["issues"] else []
    if not notes:
        notes.append(f"no layout defect detected; {len(validation['checks'])} topology checks run, "
                     f"verdict {validation['summary']['verdict']}")
    if review_pending:
        notes.append(f"{review_pending} relation(s) need semantic review (ambiguous/unsupported/conflict)")
    state["notes"] = notes
    provisional_result, provisional_val = _finish(_contract(), _facts("success"), write=False)

    # overall status decision
    if validation["summary"]["verdict"] == "fail":
        overall = "partial"
    elif provisional_val["verdict"] != "complete":
        overall = "partial"
    elif render.get("status") != "ok":
        overall = "partial"
    elif review_pending:
        overall = "partial"
    elif any(lay["issue_counts"].get(code) for code in
             ("text_truncated", "canvas_overflow", "node_overlap", "edge_through_node",
              "param_truncated", "label_duplicate", "symbol_unknown", "legend_missing",
              "edge_through_label", "edge_label_conflict")):
        overall = "partial"
        notes.append("structural layout defects are present: "
                     + ", ".join(f"{k}={v}" for k, v in lay["issue_counts"].items()))
    elif change_log.get("status") in ("refused", "no_editable_svg_found", "failed", "partial"):
        overall = "partial"
        notes.append(f"edit request was not fully applied: {change_log.get('status')}")
    elif style_change_expected and style_change_confirmed is False:
        overall = "partial"
        notes.append("a requested colour/style change did not change the real render")
    elif clock.left() <= 0:
        overall = "partial"
        notes.append("run budget was exhausted before finalisation")
    else:
        overall = "success"

    # D10: validate the final status against the real contract again
    result, out_validation = _finish(_contract(), _facts(overall), write=True)
    if overall == "success" and out_validation["verdict"] != "complete":
        overall = "partial"
        notes.append("final contract re-validation downgraded the status to partial")
        result, out_validation = _finish(_contract(), _facts(overall), write=True)
    # the contract may map the internal state onto its own vocabulary (e.g. run_status=complete);
    # the internal runtime status stays the authoritative execution state
    _dump(os.path.join(out_dir, "output_validation.json"), out_validation)
    clock.stage("output_validation", t, {"verdict": out_validation["verdict"],
                                         "coverage": out_validation["coverage"],
                                         "status": overall})

    runtime.update({"status": overall, "seconds_total": round(time.time() - clock.start, 3),
                    "stages": clock.stages,
                    "budget_left_seconds": round(clock.left(), 3),
                    "topology_verdict": validation["summary"]["verdict"],
                    "render_status": render.get("status"),
                    "result_verdict": out_validation["verdict"],
                    "final_status": _contract_status_value(result, out_validation),
                    "internal_status": overall})
    _dump(os.path.join(out_dir, "runtime_log.json"), runtime)
    _write_run_manifest(overall)
    return runtime


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the SciWorkflow pipeline on one case.")
    ap.add_argument("--case-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--spec", help="agent-authored semantic spec JSON")
    ap.add_argument("--declaration", help="SWD declaration text file")
    ap.add_argument("--edit-ops", help="JSON list of object-level SVG edit operations")
    ap.add_argument("--env-report", help="reuse an existing environment_report.json")
    ap.add_argument("--budget", type=float, default=280.0,
                    help="script time budget in seconds for this run")
    ap.add_argument("--agent-elapsed-seconds", type=float, default=0.0,
                    help="time already spent by the agent on this task; subtracted from --budget")
    ap.add_argument("--contract-fields", help="agent-authored JSON mapping of a natural-language output contract")
    ap.add_argument("--field-map", help="JSON mapping contract field names/paths to semantic roles or run.fact paths")
    ap.add_argument("--no-expect-labels", action="store_true")
    args = ap.parse_args(argv)
    try:
        rt = run(args.case_dir, args.out, args.spec, args.declaration, args.budget,
                 args.edit_ops, not args.no_expect_labels, args.env_report,
                 contract_fields=args.contract_fields, agent_elapsed=args.agent_elapsed_seconds,
                 field_map_path=args.field_map)
    except Exception:
        err = traceback.format_exc()
        with open(os.path.join(args.out, "runtime_log.json"), "w", encoding="utf-8") as fh:
            json.dump({"status": "error", "traceback": err}, fh, ensure_ascii=False, indent=2)
        sys.stderr.write(err)
        return 8
    print(json.dumps({k: v for k, v in rt.items() if k != "stages"}, ensure_ascii=False, indent=2))
    return STATUS_CODE.get(rt["status"], 8)


if __name__ == "__main__":
    raise SystemExit(main())
