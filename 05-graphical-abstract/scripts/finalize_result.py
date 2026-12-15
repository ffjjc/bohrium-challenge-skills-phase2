#!/usr/bin/env python3
"""M9 - output contract adaptation and structured delivery.

Writes ``result.json`` plus ``scientific_narrative.json`` and
``evidence_map.json``.

The official ``output_contract`` shape was not available when this Skill was
written, so the adapter does not hard-code field names. It reads the contract
from the case at run time and resolves each field against what was actually
produced, recording every mapping decision. A contract entry that is a
*definition* (for example a type hint or a required filename) is never copied
into the result as if it were a value: the produced value is used instead, and
the substitution is logged.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

ROLE_HINTS = {
    "change_records": ["change_records", "changelog", "change_log", "edits", "modifications", "change"],
    "evidence_map": ["evidence_map", "provenance", "element_map"],
    "uncertainty": ["uncertainty", "uncertainties", "limitations", "caveats", "open_questions"],
    "sources": ["sources", "source", "evidence", "citations", "references"],
    "case_id": ["case_id", "caseid", "identifier"],
    "status": ["status", "state", "outcome"],
    "summary": ["summary", "takeaway", "caption", "abstract"],
    "narrative": ["narrative", "story"],
    "title": ["title", "headline"],
    "results": ["results", "result", "findings", "key_results", "keyresults"],
    "methods": ["methods", "method"],
    "svg": ["figure_svg", "svg", "vector", "source_file", "editable"],
    "png": ["figure_png", "png", "raster", "preview"],
    "pdf": ["print_pdf", "pdf", "print", "export"],
}


def _role_of(name: str, definition=None):
    low = (name or "").lower()
    if isinstance(definition, str):
        ext = os.path.splitext(definition.strip())[1].lower()
        if ext == ".svg":
            return "svg"
        if ext == ".png":
            return "png"
        if ext == ".pdf":
            return "pdf"
    for role, hints in ROLE_HINTS.items():  # insertion order is priority order
        for h in hints:
            if h == low or h in low:
                return role
    return None


def build_evidence_map(scene, graph):
    """One provenance row per drawn scientific element, bound to what it shows.

    A data bar is bound to its measurement and that measurement's own source
    locator, a relation arrow to the relation and its cited evidence, a claim
    text to the claim. An entity glyph carries its entity id; it is not given a
    claim's source as if the glyph were a quantitative statement.
    """
    claims = {c["id"]: c for c in graph.get("claims", [])}
    sources = {s["id"]: s for s in graph.get("sources", [])}
    meas = {m["id"]: m for m in graph.get("measurements", [])}
    rels = {r["id"]: r for r in graph.get("relations", [])}
    entities = {e["id"]: e for e in graph.get("entities", [])}

    def claim_mentioning(entity_id):
        name = ((entities.get(entity_id) or {}).get("name") or "").strip().lower()
        if len(name) < 3:
            return None
        for c in graph.get("claims", []):
            if c.get("verification_status") == "supported" and name in (c.get("text") or "").lower():
                return c["id"]
        return None

    def fill_from_source(row, src_ids):
        first = sources.get(src_ids[0]) if src_ids else None
        row["source_id"] = src_ids[0] if src_ids else None
        row["source_file"] = (first or {}).get("file")
        row["source_locator"] = (first or {}).get("locator")
        row["source_excerpt"] = (first or {}).get("excerpt")
        row["verification_status"] = ((first or {}).get("verification_status")
                                      if first else ("no_source" if not src_ids else "unknown"))

    rows = []
    for e in scene.get("elements", []):
        sem = e.get("sem") or {}
        if not sem or sem.get("kind") != "scientific":
            continue
        cid = sem.get("claim_id")
        mid = sem.get("measurement_id")
        rid = sem.get("relation_id")
        eid = sem.get("entity_id")
        row = {"element_id": e["id"], "element_kind": e["kind"]}
        if mid and mid in meas:
            m = meas[mid]
            row.update({"binding": "measurement", "measurement_id": mid,
                        "measurement_label": m.get("label"), "value": m.get("value"),
                        "unit": m.get("unit"), "condition": m.get("condition"),
                        "source_file": m.get("source_file"),
                        "source_locator": m.get("source_locator"),
                        "verification_status": m.get("verification_status"),
                        "claim_id": cid})
        elif rid and rid in rels:
            r = rels[rid]
            row.update({"binding": "relation", "relation_id": rid,
                        "relation_type": r.get("type"),
                        "relation_status": r.get("status"),
                        "claim_id": r.get("claim_id")})
            src_ids = r.get("source_ids", [])
            fill_from_source(row, src_ids)
            if r.get("status") == "supported" and src_ids:
                row["verification_status"] = "supported"
            row["source_count"] = len(src_ids)
        elif cid and cid in claims:
            c = claims[cid]
            row.update({"binding": "claim", "claim_id": cid, "unit": None,
                        "condition": None})
            src_ids = [b["source"] for b in c.get("bound_sources", [])]
            fill_from_source(row, src_ids)
            row["uncertainty"] = c.get("uncertainty")
            row["source_count"] = len(src_ids)
        elif eid:
            row.update({"binding": "entity", "entity_id": eid,
                        "entity_name": (entities.get(eid) or {}).get("name"),
                        "verification_status": "entity_glyph"})
            mcid = claim_mentioning(eid)
            if mcid:
                row["mentioning_claim_id"] = mcid
        else:
            row.update({"binding": "none", "verification_status": "no_source"})
            src_ids = []
        rows.append({k: v for k, v in row.items() if v not in (None, "")})
    return {
        "schema": "scigraph.evidence_map/1",
        "note": "internal provenance map; field names are this Skill's own, not an official schema",
        "count": len(rows),
        "binding_counts": {b: sum(1 for r in rows if r.get("binding") == b)
                           for b in sorted({r.get("binding", "none") for r in rows})},
        "elements": rows,
        "claims_index": {c["id"]: {"text": c["text"], "status": c["verification_status"],
                                   "sources": [b["source"] for b in c.get("bound_sources", [])]}
                         for c in graph.get("claims", [])},
    }


def _artifact_for(role, produced, case_dir):
    return produced.get(role)


def _contract_relpath(definition):
    """Relative filename a contract field asks for, if it names one."""
    if not isinstance(definition, str):
        return None
    d = definition.strip()
    toks = re.findall(r"[A-Za-z0-9_\-./\\]+", d)
    cands = [t for t in toks if os.path.splitext(t)[1].lower() in
             (".svg", ".png", ".pdf", ".json", ".md", ".csv", ".txt")]
    if not cands:
        return None
    return cands[-1].replace("\\", "/")


def _safe_subpath(rel, out_dir):
    """A contract may ask for a filename in a subdirectory; keep it inside out_dir."""
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or rel.startswith("~"):
        return False, None, None, "absolute_path_refused"
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return False, None, None, "parent_segment_refused"
    root = os.path.realpath(out_dir)
    target = os.path.realpath(os.path.join(root, *parts))
    if os.path.commonpath([target, root]) != root:
        return False, None, None, "subpath_escapes_output_dir"
    return True, target, "/".join(parts), ""


def _expected_kind(definition):
    d = str(definition or "").lower()
    if any(w in d for w in ("true/false", "boolean", "bool ")):
        return "bool"
    if "integer" in d or re.search(r"\bint\b", d):
        return "integer"
    if any(w in d for w in ("number", "numeric", "float", "decimal")):
        return "number"
    if any(w in d for w in ("list of", "array of", "list[", "array[", "enumerat", "multiple")):
        return "array"
    if "object" in d or "mapping" in d or "dict" in d:
        return "object"
    return ""


def _coerce(value, kind):
    """Coerce to the type the contract describes; report when it cannot."""
    if value is None or not kind:
        return value, None
    try:
        if kind == "integer":
            if isinstance(value, bool):
                return value, "type_mismatch"
            if isinstance(value, (int, float)):
                return int(value), ("coerced" if not isinstance(value, int) else None)
            s = str(value).strip()
            return (int(float(s)), "coerced") if re.match(r"^-?\d+(\.\d+)?$", s) else (value, "type_mismatch")
        if kind == "number":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value), None
            s = str(value).strip()
            return (float(s), "coerced") if re.match(r"^-?\d+(\.\d+)?$", s) else (value, "type_mismatch")
        if kind == "bool":
            if isinstance(value, bool):
                return value, None
            s = str(value).strip().lower()
            if s in ("true", "yes", "1"):
                return True, "coerced"
            if s in ("false", "no", "0"):
                return False, "coerced"
            return value, "type_mismatch"
        if kind == "array":
            return (value, None) if isinstance(value, list) else ([value], "coerced_to_list")
        if kind == "object":
            return (value, None) if isinstance(value, dict) else (value, "type_mismatch")
    except Exception:
        return value, "type_mismatch"
    return value, None


def materialize_contract(contract_raw, values):
    """Rebuild the contract's nested shape with the produced values at its leaves.

    A flat ``field.path -> value`` table is not a result that follows a
    contract: nested objects stay nested objects, lists stay lists, and leaf
    values are coerced to the type the contract describes. Returns
    ``(outputs, notes)``.
    """
    notes = []

    def leaf(path, definition, value):
        kind = _expected_kind(definition)
        coerced, note = _coerce(value, kind)
        if note:
            notes.append({"field": path, "expected": kind, "note": note, "value": value})
        return coerced

    def walk(node, path=""):
        if isinstance(node, dict):
            return {k: walk(v, "%s.%s" % (path, k) if path else k) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, "%s[%d]" % (path, i)) for i, v in enumerate(node)]
        return leaf(path, node, values.get(path))

    if contract_raw is None:
        return {}, notes
    return walk(contract_raw), notes


# Pipeline metadata that has its own meaning in result.json. A contract field of
# the same name is recorded in `outputs` but never allowed to overwrite it.
RESERVED_PIPELINE_FIELDS = ("artifacts", "validation", "compression", "evidence_map",
                            "contract_values", "outputs", "contract_type_notes",
                            "contract_mapping", "contract_unresolved", "limits",
                            "key_results", "task_type", "edit", "contract_conflicts")
# Fields the pipeline writes at the root itself. They are never replaced by the
# contract copy: the root value is the one the run actually computed.
SAME_NAME_PIPELINE_FIELDS = ("case_id", "status", "summary", "sources", "uncertainty",
                             "change_records", "title")


def hoist_contract(result, contract_raw, outputs):
    """Put contract fields at the paths the contract names, root included.

    A contract written as flat top-level keys (``figure_svg``: "figure.svg") asks
    for root fields; a nested contract asks for its nested objects. ``outputs``
    keeps the full materialised tree as a supplemental record, but it does not
    replace the path the contract actually names. Pipeline metadata whose meaning
    differs from a same-named contract field is never overwritten; the clash is
    reported in ``contract_conflicts`` and the contract value stays in ``outputs``.
    """
    conflicts = []
    if not isinstance(contract_raw, dict) or not isinstance(outputs, dict):
        return conflicts
    for key in contract_raw:
        if key not in outputs:
            continue
        if key in RESERVED_PIPELINE_FIELDS:
            conflicts.append({"field": key, "reason": "reserved_pipeline_field",
                              "kept": "pipeline value", "contract_value_in": "outputs"})
            continue
        if key in SAME_NAME_PIPELINE_FIELDS and key in result:
            # the result already carries this field at the root with the same or a
            # richer value (e.g. sources rows, uncertainty items with detail)
            continue
        result[key] = copy.deepcopy(outputs[key])
    return conflicts


# Status keys that describe sub-object facts, not the overall task status.
_NON_TASK_STATUS_CONTAINERS = {
    "sources", "artifacts", "validation", "compression", "evidence_map", "key_results",
    "uncertainty", "limits", "contract_mapping", "contract_conflicts", "edit", "items",
    "checks", "claims", "relations", "measurements", "entities", "records", "rows",
    "elements", "excerpts", "texts", "objects", "file_checks",
}


def _walk_set_status(node, status, path=()):
    """Set overall-status fields only; per-object facts keep their own state."""
    if isinstance(node, dict):
        for k, v in node.items():
            kl = str(k).lower()
            if isinstance(v, (dict, list)):
                if kl in _NON_TASK_STATUS_CONTAINERS:
                    continue
                _walk_set_status(v, status, path + (kl,))
            elif kl in ("status", "result_status") and isinstance(v, str):
                if any(seg in _NON_TASK_STATUS_CONTAINERS for seg in path):
                    continue
                node[k] = status
    elif isinstance(node, list):
        for v in node:
            _walk_set_status(v, status, path)


def sync_status_fields(result, status):
    """Keep the overall task status equal everywhere it is reported.

    Only fields that mean "status of this submission" are rewritten (the root
    ``status``, a nested report/submission status, contract status leaves).
    Source verification, artifact validity, item checks and tool states are
    facts about their own object and are left untouched.
    """
    result["status"] = status
    _walk_set_status(result, status)
    cv = result.get("contract_values")
    if isinstance(cv, dict):
        for k in list(cv.keys()):
            parts = str(k).split(".")
            if parts[-1].lower() in ("status", "result_status") and not any(
                    seg.lower() in _NON_TASK_STATUS_CONTAINERS for seg in parts[:-1]):
                cv[k] = status
    return result


def apply_update(out_dir, status=None, add_uncertainty=None, validation_patch=None,
                 extra_fields=None):
    """Reload result.json, fold in a late finding and rewrite it consistently.

    Used after M9 (evidence check, wall-clock budget) so the final status is one
    value everywhere in the file, not just at the top level.
    """
    path = os.path.join(out_dir, "result.json")
    res = core.load_json(path)
    if not isinstance(res, dict):
        return None
    if add_uncertainty:
        unc = res.setdefault("uncertainty", [])
        if isinstance(unc, list):
            unc.extend(add_uncertainty)
    if validation_patch and isinstance(res.get("validation"), dict):
        res["validation"].update(validation_patch)
    for k, v in (extra_fields or {}).items():
        res[k] = v
    final = status or res.get("status") or "partial"
    sync_status_fields(res, final)
    core.save_json(path, res)
    return res


def adapt_contract(contract_raw, produced, out_dir, ctx=None):
    """Map contract fields to produced files/values; copy files when the contract
    names a different filename for an artifact we already produced.

    ``ctx`` carries the values the pipeline can prove it produced (status,
    summary, sources...). A contract leaf that merely *describes* a field (for
    example "one of: completed, partial, failed") is never copied through.
    """
    ctx = ctx or {}
    decisions, unresolved = [], []
    values = {}
    if contract_raw is None:
        return values, decisions, unresolved

    def walk(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, "%s.%s" % (path, k) if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, "%s[%d]" % (path, i))
        else:
            name = path.split(".")[-1]
            role = _role_of(name, node) or _role_of(path, node)
            if role in ("svg", "png", "pdf"):
                src = produced.get(role)
                rel = _contract_relpath(node)
                if rel:
                    okp, target_abs, relposix, why = _safe_subpath(rel, out_dir)
                    if not okp:
                        values[path] = None
                        decisions.append({"field": path, "role": role, "definition": node,
                                          "action": "refused subpath: %s" % why})
                        unresolved.append({"field": path, "reason": why, "definition": node})
                        return
                    if not (src and os.path.exists(src)):
                        # a file already sitting in the output directory is not this
                        # run's artifact: only what this run produced may be referenced
                        values[path] = None
                        decisions.append({"field": path, "role": role, "definition": node,
                                          "value": None, "action": "artifact not produced by this run"})
                        unresolved.append({"field": path, "reason": "artifact not produced"})
                        return
                    if os.path.abspath(src) != os.path.abspath(target_abs):
                        os.makedirs(os.path.dirname(target_abs), exist_ok=True)
                        shutil.copyfile(src, target_abs)   # always overwrite: no stale copy survives
                    values[path] = relposix
                    decisions.append({"field": path, "role": role, "definition": node,
                                      "value": relposix,
                                      "action": "copied artifact to the contract subpath"})
                else:
                    ok_src = bool(src) and os.path.exists(src)
                    values[path] = os.path.basename(src) if ok_src else None
                    decisions.append({"field": path, "role": role, "definition": node,
                                      "value": values[path],
                                      "action": "mapped to produced artifact" if ok_src
                                      else "artifact not produced by this run"})
                    if not ok_src:
                        unresolved.append({"field": path, "reason": "artifact not produced"})
            elif role and role in ctx:
                val = ctx[role]
                rel = _contract_relpath(node)
                src_name = val if isinstance(val, str) else None
                if rel and src_name and os.path.exists(os.path.join(out_dir, src_name)) \
                        and os.path.abspath(os.path.join(out_dir, src_name)) != \
                        os.path.abspath(os.path.join(out_dir, rel)):
                    # a non-artifact field (evidence map, narrative...) whose contract
                    # entry names a different filename: copy the produced file there
                    okp, target_abs, relposix, why = _safe_subpath(rel, out_dir)
                    if not okp:
                        values[path] = None
                        decisions.append({"field": path, "role": role, "definition": node,
                                          "action": "refused subpath: %s" % why})
                        unresolved.append({"field": path, "reason": why, "definition": node})
                        return
                    os.makedirs(os.path.dirname(target_abs), exist_ok=True)
                    shutil.copyfile(os.path.join(out_dir, src_name), target_abs)
                    values[path] = relposix
                    decisions.append({"field": path, "role": role, "definition": node,
                                      "value": relposix,
                                      "action": "copied produced file to the contract filename"})
                else:
                    values[path] = val
                    decisions.append({"field": path, "role": role, "definition": node,
                                      "value": val if not isinstance(val, list) else "<list>",
                                      "action": "filled from the produced result"})
            else:
                values[path] = None
                decisions.append({"field": path, "role": role or "unknown", "definition": node,
                                  "action": "left for the Agent to fill from the narrative"})
                unresolved.append({"field": path,
                                   "reason": "contract field is not mechanically derivable"})
    walk(contract_raw)
    return values, decisions, unresolved


def apply_contract_filenames(contract_raw, produced, out_dir):
    """Copy produced artifacts onto the filenames the case contract asks for.

    Used by the edit path, where there is no narrative graph to build a full
    ``result.json`` from. Only filename-shaped contract entries are acted on.
    """
    values, decisions, unresolved = adapt_contract(contract_raw, produced, out_dir, ctx={})
    return decisions, unresolved


def build_edit_result(run_inputs, artifacts, out_dir, change_records):
    """result.json for the edit path: no narrative graph exists, only a change log."""
    case_id = (run_inputs.get("case_id") or {}).get("value")
    contract_raw = (run_inputs.get("output_contract") or {}).get("raw")
    produced = {k: artifacts.get(k) for k in ("svg", "png", "pdf")}
    has_all = all(v and os.path.exists(v) for v in produced.values())
    applied = (change_records or {}).get("applied") or 0
    requested = (change_records or {}).get("requested_edits") or 0
    ok = bool((change_records or {}).get("ok")) and has_all
    status = "completed" if ok else "partial"
    chg_name = "change_records.json" if os.path.exists(os.path.join(out_dir, "change_records.json")) else None
    ctx = {"case_id": case_id, "status": status,
           "summary": "edited the supplied figure in place; %d of %d requested edits applied"
                      % (applied, requested),
           "change_records": chg_name, "title": "",
           "uncertainty": [], "sources": [], "results": [],
           "evidence_map": None, "narrative": ""}
    def _resolve():
        vals, decs, unres = adapt_contract(contract_raw, produced, out_dir, ctx)
        for path, val in list(vals.items()):
            if val is None and path.split(".")[-1] in ("case_id", "caseId", "id"):
                vals[path] = case_id
        return vals, decs, unres

    values, decisions, unresolved = _resolve()
    if unresolved and status == "completed":
        # a contract field this run could not produce keeps the result honest
        status = "partial"
        ctx["status"] = status
        values, decisions, unresolved = _resolve()
    outputs, type_notes = materialize_contract(contract_raw, values)
    uncertainty = []
    if not has_all:
        uncertainty.append({"item": "missing_artifacts", "state": "partial",
                            "detail": [k for k, v in produced.items() if not v or not os.path.exists(v)]})
    if applied != requested:
        uncertainty.append({"item": "partial_edit", "state": "partial",
                            "detail": {"applied": applied, "requested": requested,
                                       "records": (change_records or {}).get("records")}})
    if unresolved:
        uncertainty.append({"item": "contract_fields_unresolved", "state": "partial",
                            "fields": [u["field"] for u in unresolved]})
    files = []
    for role, path in produced.items():
        if path and os.path.exists(path):
            files.append({"role": role, "name": os.path.basename(path),
                          "bytes": os.path.getsize(path), "sha256": core.sha256_file(path)})
    result = {
        "case_id": case_id, "status": status, "task_type": "edit",
        "summary": ctx["summary"],
        "change_records": chg_name,
        "artifacts": files,
        "uncertainty": uncertainty,
        "edit": {"applied": applied, "requested": requested,
                 "modified_object_ids": (change_records or {}).get("modified_object_ids"),
                 "outside_bbox_pixel_ratio": ((change_records or {}).get("render_diff") or {}).get("outside_ratio"),
                 "non_target_objects_preserved": (change_records or {}).get("non_target_objects_preserved")},
        "contract_values": values,
        "outputs": outputs,
        "contract_type_notes": type_notes,
        "contract_mapping": decisions,
        "contract_unresolved": unresolved,
        "validation": {"note": "the edit path verifies through change_records, geometry sync and "
                               "pixel comparison; it does not run the V01-V18 generation check "
                               "suite, and reports only the checks it actually ran"},
    }
    result["contract_conflicts"] = hoist_contract(result, contract_raw, outputs)
    sync_status_fields(result, status)
    core.save_json(os.path.join(out_dir, "result.json"), result)
    result["skill"] = {"name": "sci-graph-abstract", "version": core.VERSION}

    return result


def build_result(run_inputs, graph, ecc, validation, artifacts, change_records_path,
                 out_dir, produced, evidence_map):
    case_id = (run_inputs.get("case_id") or {}).get("value")
    contract_raw = (run_inputs.get("output_contract") or {}).get("raw")

    vsum = validation.get("summary", {})
    failed = [c for c in validation.get("checks", []) if c["status"] == "fail"]
    missing_art = [k for k, v in produced.items() if not v or not os.path.exists(v)]
    has_svg = bool(produced.get("svg") and os.path.exists(produced["svg"]))

    if not has_svg:
        status = "failed"
    elif failed or missing_art or not validation.get("checks"):
        status = "partial"
    else:
        status = "completed"

    unsupported = [c["id"] for c in graph.get("claims", [])
                   if c.get("verification_status") not in (None, "supported")]
    if unsupported and status == "completed":
        status = "partial"   # a requested statement could not be supported and is not on the canvas

    uncertainty = []
    for u in (run_inputs.get("uncertainties") or []):
        uncertainty.append(u)
    for c in graph.get("claims", []):
        if c.get("uncertainty"):
            uncertainty.append({"item": "claim_uncertainty", "claim_id": c["id"],
                                "detail": c["uncertainty"]})
    for w in (graph.get("checks", {}).get("warnings") or [])[:12]:
        uncertainty.append({"source": "neg", "item": w.get("type"), "detail": w})
    if missing_art:
        uncertainty.append({"item": "missing_artifacts", "state": "partial", "artifacts": missing_art})
    if not validation.get("checks"):
        uncertainty.append({"item": "validation_not_run", "state": "partial",
                            "detail": "validate_artifacts produced no report for this run"})
    if unsupported:
        uncertainty.append({"item": "claim_not_drawn", "state": "partial", "claims": unsupported,
                            "detail": "statement has no verified source and is therefore not printed"})

    files = []
    for role, path in produced.items():
        if path and os.path.exists(path):
            files.append({"role": role, "name": os.path.basename(path),
                          "bytes": os.path.getsize(path),
                          "sha256": core.sha256_file(path)})

    summary_text = graph.get("takeaway") or ""
    key_results = [{"claim_id": c["id"], "text": c["text"],
                    "evidence": [b["source"] for b in c.get("bound_sources", [])],
                    "status": c["verification_status"]}
                   for c in graph.get("claims", []) if c.get("role") in ("result", "conclusion")]
    src_list = [{"id": s["id"], "file": s["file"], "locator": s["locator"],
                 "verification_status": s["verification_status"]}
                for s in graph.get("sources", [])]
    chg = os.path.basename(change_records_path) if change_records_path and os.path.exists(
        change_records_path) else None

    ctx = {
        "case_id": case_id,
        "status": status,
        "summary": summary_text,
        "title": graph.get("title", ""),
        "sources": ["%s:%s" % (s.get("file"), s.get("locator")) for s in graph.get("sources", [])],
        "uncertainty": uncertainty,
        "results": key_results,
        "change_records": chg,
        "evidence_map": "evidence_map.json",
        "narrative": summary_text,
        "methods": next((c["text"] for c in graph.get("claims", []) if c.get("role") == "method"), ""),
    }
    def _resolve():
        vals, decs, unres = adapt_contract(contract_raw, produced, out_dir, ctx)
        for path, val in list(vals.items()):
            if val is None and path.split(".")[-1] in ("case_id", "caseId", "id"):
                vals[path] = case_id
        return vals, decs, unres

    values, decisions, unresolved = _resolve()
    if unresolved and status == "completed":
        status = "partial"
        ctx["status"] = status
        values, decisions, unresolved = _resolve()
    outputs, type_notes = materialize_contract(contract_raw, values)
    if unresolved:
        uncertainty.append({"item": "contract_fields_unresolved", "state": "partial",
                            "fields": [u["field"] for u in unresolved]})

    result = {
        "case_id": case_id,
        "status": status,
        "task_type": (run_inputs.get("task_type") or {}).get("value"),
        "title": graph.get("title", ""),
        "summary": summary_text,
        "key_results": key_results,
        "sources": src_list,
        "uncertainty": uncertainty,
        "change_records": os.path.basename(change_records_path) if change_records_path
        and os.path.exists(change_records_path) else None,
        "artifacts": files,
        "compression": {"kept": len(ecc.get("keep_claims", [])),
                        "captioned": len(ecc.get("caption_claims", [])),
                        "dropped": len(ecc.get("drop_claims", [])),
                        "over_capacity_panels": len(ecc.get("over_capacity", []))},
        "validation": {"passed": vsum.get("passed"), "failed": vsum.get("failed"),
                       "p0_failed": vsum.get("p0_failed"),
                       "failed_checks": [c["id"] for c in failed]},
        "contract_values": values,
        "outputs": outputs,
        "contract_type_notes": type_notes,
        "contract_mapping": decisions,
        "contract_unresolved": unresolved,
        "evidence_map": {"file": "evidence_map.json", "elements": evidence_map.get("count")},
        "limits": {
            "interface_example_available": False,
            "note": "official case/result schema was not published to participants; "
                    "this result follows the case contract as found at run time",
        },
    }
    # contract fields land at the paths the contract names (root or nested);
    # outputs/contract_values remain as supplemental records
    result["contract_conflicts"] = hoist_contract(result, contract_raw, outputs)
    sync_status_fields(result, status)
    result["skill"] = {"name": "sci-graph-abstract", "version": core.VERSION}

    return result


def run(work_dir, out_dir, artifacts_info=None):
    run_inputs = core.load_json(os.path.join(work_dir, "run_inputs.json")) or {}
    graph = core.load_json(os.path.join(work_dir, "narrative_graph.json")) or {}
    ecc = core.load_json(os.path.join(work_dir, "compression.json")) or {}
    validation = core.load_json(os.path.join(work_dir, "validation_report.json")) or {}
    scene = core.load_json(os.path.join(work_dir, "scene.json")) or {}
    change_records_path = os.path.join(out_dir, "change_records.json")
    produced = {
        "svg": os.path.join(out_dir, "graphical_abstract.svg"),
        "png": os.path.join(out_dir, "graphical_abstract.png"),
        "pdf": os.path.join(out_dir, "graphical_abstract.pdf"),
    }
    if artifacts_info:
        for k in ("svg", "png", "pdf"):
            if artifacts_info.get(k):
                produced[k] = artifacts_info[k]

    emap = build_evidence_map(scene, graph)
    core.save_json(os.path.join(out_dir, "evidence_map.json"), emap)
    narr = {
        "schema": "scigraph.narrative/1",
        "title": graph.get("title", ""),
        "takeaway": graph.get("takeaway", ""),
        "question": next((c["text"] for c in graph.get("claims", []) if c.get("role") == "question"), ""),
        "method": next((c["text"] for c in graph.get("claims", []) if c.get("role") == "method"), ""),
        "results": [c["text"] for c in graph.get("claims", []) if c.get("role") == "result"],
        "conclusion": next((c["text"] for c in graph.get("claims", []) if c.get("role") == "conclusion"), ""),
        "conditions": [c["text"] for c in graph.get("claims", []) if c.get("role") == "constraint"],
        "panels": graph.get("panels", []),
        "entities": [{"id": e["id"], "name": e["name"], "category": e["category"]}
                     for e in graph.get("entities", [])],
        "relations": [{"id": r["id"], "from": r["from"], "to": r["to"], "type": r["type"],
                       "label": r.get("label", "")} for r in graph.get("relations", [])],
        "compression": ecc.get("decisions", []),
    }
    core.save_json(os.path.join(out_dir, "scientific_narrative.json"), narr)

    result = build_result(run_inputs, graph, ecc, validation, artifacts_info, change_records_path,
                          out_dir, produced, emap)
    core.save_json(os.path.join(out_dir, "result.json"), result)
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="M9 finalize result.json")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--artifacts", default="")
    a = ap.parse_args(argv)
    info = core.load_json(a.artifacts) if a.artifacts else None
    res = run(a.work, a.out, info)
    print(json.dumps({"case_id": res["case_id"], "status": res["status"],
                      "artifacts": [f["name"] for f in res["artifacts"]],
                      "unresolved_contract_fields": [u["field"] for u in res["contract_unresolved"]],
                      "validation": res["validation"]}, ensure_ascii=False, indent=2))
    return 0 if res["status"] in ("completed", "partial") else 2


if __name__ == "__main__":
    raise SystemExit(main())
