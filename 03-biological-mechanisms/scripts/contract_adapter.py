"""Runtime output_contract adaption.

The contract is whatever the actual case material declares.  This module never
invents field names: it reads the declared fields, maps only values it can
substantiate, and reports the fields it could not fill instead of padding them
with empty strings, zeros or placeholders.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

CONTRACT_KEYS = ("output_contract", "output_contract_ref", "result_contract",
                 "contract", "outputs_contract")


def _normalise(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _field_name_contract(names: List[Any]) -> Dict[str, Any]:
    """A contract given as a bare list of field names (official example-input style).

    Only the names are declared; the types are not constrained, so each field is
    validated for presence and for the case_id consistency rule.
    """
    fields: Dict[str, Any] = {}
    for item in names:
        if isinstance(item, str) and item.strip():
            fields[item.strip()] = {"type": "any"}
        elif isinstance(item, dict) and item.get("name"):
            fields[item["name"]] = {k: v for k, v in item.items() if k != "name"}
    return {"fields": fields, "__declared_as__": "field_names"}


def discover(case: Dict[str, Any], base_dir: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Find the contract declared by the case, inline or by reference.

    Accepts three shapes: a list of field names (the public interface-example),
    a mapping with ``fields``, or a JSON-Schema-lite mapping with ``properties``.
    """
    meta: Dict[str, Any] = {"found": False, "source": None, "style": None, "notes": []}
    for key in CONTRACT_KEYS:
        if key not in case:
            continue
        raw = case[key]
        if isinstance(raw, str):
            path = raw if os.path.isabs(raw) else os.path.join(base_dir, raw)
            if not os.path.exists(path):
                meta["notes"].append(f"{key} references missing file {raw}")
                continue
            raw = json.loads(open(path, "r", encoding="utf-8").read())
            meta["source"] = raw
            meta["source_ref"] = path
        elif isinstance(raw, (dict, list)):
            meta["source"] = raw
        if isinstance(raw, dict):
            meta["found"] = True
            meta["source"] = meta.get("source", raw)
            break
        if isinstance(raw, list):
            meta["found"] = True
            meta["source"] = _field_name_contract(raw)
            break
    contract = meta.get("source")
    if not contract:
        meta["notes"].append("no output_contract declared in case.json")
        return None, meta
    if contract.get("__declared_as__") == "field_names":
        meta["style"] = "field-names"
    elif "fields" in contract:
        meta["style"] = "fields"
    elif "properties" in contract:
        meta["style"] = "jsonschema-lite"
        widened = dict(contract)
        widened["fields"] = contract.get("properties", {})
        contract = widened
    else:
        meta["style"] = "unknown"
    meta["unsupported_keywords"] = schema_unsupported(contract)
    meta["schema_keys"] = sorted(contract.keys()) if isinstance(contract, dict) else []
    return contract, meta


# ---------------------------------------------------------------- validation
TYPE_CHECKS = {
    "any": lambda v: True,
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "path": lambda v: isinstance(v, str),
    "file": lambda v: isinstance(v, str),
    "filepath": lambda v: isinstance(v, str),
}


def field_map(spec_fields: Any) -> Dict[str, Any]:
    """Normalise a field declaration to {name: spec}; accepts maps and lists."""
    if isinstance(spec_fields, list):
        out: Dict[str, Any] = {}
        for item in spec_fields:
            if isinstance(item, str) and item.strip():
                out[item.strip()] = {"type": "any"}
            elif isinstance(item, dict) and item.get("name"):
                out[item["name"]] = {k: v for k, v in item.items() if k != "name"}
        return out
    return spec_fields or {}


def validate_result(result: Any, contract: Dict[str, Any],
                    output_dir: str = "", case_id: str = "") -> List[Dict[str, str]]:
    return validate_result_ext(result, contract, output_dir, case_id)["violations"]


UNSUPPORTED_KEYWORDS = ("oneOf", "anyOf", "allOf", "$ref", "not", "if", "then",
                        "else", "patternProperties", "dependencies", "contains",
                        "propertyNames", "unevaluatedProperties")


def schema_unsupported(spec: Any, found: Optional[set] = None) -> List[str]:
    """Keywords this lightweight validator cannot enforce, collected recursively."""
    found = found if found is not None else set()
    if isinstance(spec, dict):
        for key, value in spec.items():
            if key in UNSUPPORTED_KEYWORDS:
                found.add(key)
            schema_unsupported(value, found)
    elif isinstance(spec, list):
        for item in spec:
            schema_unsupported(item, found)
    return sorted(found)


def validate_result_ext(result: Any, contract: Dict[str, Any],
                        output_dir: str = "", case_id: str = "") -> Dict[str, Any]:
    issues: List[Dict[str, str]] = []
    checked = {"fields": 0, "paths": 0}

    def err(path: str, code: str, msg: str) -> None:
        for item in issues:
            if item["path"] == path and item["code"] == code:
                return
        issues.append({"path": path, "code": code, "message": msg})

    def check_path_value(value: str, spec: Dict[str, Any], path: str,
                         field_type: str) -> None:
        """Unified containment + existence + type check for path/file references."""
        checked["paths"] += 1
        if not output_dir:
            return
        root = os.path.realpath(output_dir)
        candidate = value if os.path.isabs(value) else os.path.join(output_dir, value)
        real = os.path.realpath(candidate)
        try:
            inside = os.path.commonpath([os.path.abspath(real), os.path.abspath(root)]) == os.path.abspath(root)
        except ValueError:
            inside = False
        if not inside:
            err(path, "C007", f"declared path escapes the output directory: {value}")
            return
        if os.path.islink(candidate) or not os.path.exists(candidate):
            err(path, "C003", f"declared path does not exist: {value}")
            return
        if os.path.isdir(candidate):
            if spec.get("format") in ("file", "filepath") or field_type == "file":
                err(path, "C008", f"declared file reference is a directory: {value}")
            return
        if not os.path.isfile(candidate):
            err(path, "C008", f"declared path is not a regular file: {value}")
            return
        if os.path.getsize(candidate) == 0:
            err(path, "C009", f"declared output file is empty: {value}")

    def walk(value: Any, spec: Dict[str, Any], path: str) -> None:
        checked["fields"] += 1
        ftype = spec.get("type", "object")
        nullable = False
        if isinstance(ftype, list):
            nullable = "null" in ftype
            primary = [t for t in ftype if t != "null"]
            ftype = primary[0] if primary else "string"
        checker = TYPE_CHECKS.get(ftype)
        if value is None:
            if nullable:
                return
            if spec.get("required", True) is True or isinstance(spec.get("required"), list):
                err(path, "C001", f"required field missing ({ftype})")
            return
        if checker and not checker(value):
            err(path, "C002", f"type mismatch: expected {ftype}, got {type(value).__name__}")
            return
        if ftype == "object":
            fields = field_map(spec.get("fields") or spec.get("properties"))
            for name, sub in fields.items():
                walk(value.get(name), sub, f"{path}.{name}" if path else name)
            required_names = spec.get("required")
            if isinstance(required_names, list):
                for name in required_names:
                    if name not in value:
                        err(f"{path}.{name}" if path else name, "C001",
                            "required field missing")
            if spec.get("additionalProperties") is False:
                known = set(fields) | set(required_names or [])
                for name in value:
                    if name not in known:
                        err(f"{path}.{name}" if path else name, "C004",
                            "field not allowed by additionalProperties:false")
        if ftype == "array" and isinstance(value, list) and spec.get("items"):
            for i, item in enumerate(value):
                walk(item, spec["items"], f"{path}[{i}]")
        if ftype in ("path", "file", "filepath") and isinstance(value, str):
            check_path_value(value, spec, path, ftype)
        elif spec.get("format") in ("path", "file", "filepath") and isinstance(value, str):
            check_path_value(value, spec, path, spec.get("format"))
        if spec.get("enum") and value not in spec["enum"]:
            err(path, "C004", f"value {value!r} not in enum {spec['enum']}")
        if spec.get("pattern") and isinstance(value, str):
            if not re.match(spec["pattern"], value):
                err(path, "C005", f"value {value!r} does not match pattern {spec['pattern']}")

    fields = field_map(contract.get("fields"))
    if not isinstance(result, dict):
        err("$", "C000", "result is not an object")
        return {"violations": issues, "unsupported": schema_unsupported(contract),
                "checked": checked}
    for name, spec in fields.items():
        walk(result.get(name), spec, name)
    required_top = contract.get("required", []) if isinstance(contract, dict) else []
    if isinstance(required_top, list):
        for name in required_top:
            if name not in result:
                err(name, "C001", "required top-level field missing")
    if isinstance(contract, dict) and contract.get("additionalProperties") is False:
        known = set(fields) | set(required_top or [])
        for name in result:
            if name not in known:
                err(name, "C004", "field not allowed by additionalProperties:false")
    # Official seven-field result may declare artifacts as loose objects/strings; always
    # verify the actual referenced SVG/PNG/PDF files on disk.
    def _artifact_paths(value: Any, path: str) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        if isinstance(value, str):
            out.append((path, value))
        elif isinstance(value, dict):
            for k, v in value.items():
                if isinstance(v, str) and k in ("path", "file", "svg", "png", "pdf"):
                    out.append((f"{path}.{k}" if path else k, v))
                elif isinstance(v, dict):
                    out.extend(_artifact_paths(v, f"{path}.{k}" if path else k))
        return out

    for field in ("editable_source", "export_artifact"):
        if field in result and result.get(field) is not None:
            for pth, val in _artifact_paths(result.get(field), field):
                if not val or val in ("None", "null"):
                    continue
                check_path_value(val, {"format": "file"}, pth, "file")
    if case_id:
        got = result.get("case_id")
        if got is not None and got != case_id:
            err("case_id", "C006", f"case_id mismatch: {got!r} != {case_id!r}")
    return {"violations": issues, "unsupported": schema_unsupported(contract),
            "checked": checked}


# ---------------------------------------------------------------- adaption
def _artifact_map(artifacts: Dict[str, Any]) -> Dict[str, str]:
    out = {}
    for fmt, info in (artifacts or {}).items():
        if isinstance(info, dict) and info.get("path"):
            out[fmt] = os.path.basename(info["path"])
    return out


def _evidence_list(ir_dict: Dict[str, Any]) -> List[Dict[str, str]]:
    ev = {e["id"]: e for e in ir_dict.get("evidence", [])}
    rows = []
    for e in ir_dict.get("evidence", []):
        rows.append({"id": e["id"], "file": e.get("file", ""),
                     "locator": e.get("locator", ""), "quote": e.get("quote", "")[:200],
                     "confidence": e.get("confidence", "")})
    return rows


def _resolve(name: str, spec: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[Any, str]:
    """Return (value, provenance) for a declared field, or (None, reason)."""
    key = _normalise(name)
    ftype = spec.get("type", "string")
    artifacts = ctx.get("artifacts", {})
    formats = _artifact_map(artifacts)

    if key in ("caseid", "case"):
        return ctx.get("case_id"), "case.json:case_id"
    if key in ("status", "runstatus", "resultstatus"):
        return ctx.get("status"), "run status"
    if key in ("summary", "title", "description", "name"):
        if key == "name" and ftype == "string" and ctx.get("title"):
            return ctx["title"], "task title"
        return ctx.get("summary"), "generated summary"
    if key in ("sources", "evidence", "provenance", "evidences"):
        items = (spec.get("items") or {})
        if items.get("type") == "string":
            return ([f"{e.get('file','')}#{e.get('locator','')}"
                     for e in ctx["ir"].get("evidence", [])], "BioIR evidence (file#locator)")
        return _evidence_list(ctx["ir"]), "BioIR evidence"
    if key in ("uncertainties", "uncertainty", "unknowns"):
        return ctx["ir"].get("uncertainties", []), "BioIR uncertainty"
    if key in ("limitations", "notes", "warnings", "issues"):
        return ctx.get("limitations", []), "validation findings"
    if key in ("contractstatus", "contract"):
        return ctx.get("contract_status"), "contract adapter"
    if key in ("editoperations", "edits"):
        return ctx["ir"].get("edit_operations", []), "BioIR edit operations"
    if key in ("datamappings", "data", "encodings"):
        return ctx["ir"].get("data_mappings", []), "BioIR data mappings"
    if key in ("entities", "entity", "nodes", "node"):
        return ctx["ir"].get("entities", []), "BioIR entities"
    if key in ("relations", "relation", "interactions", "interaction", "edges", "links"):
        return ctx["ir"].get("interactions", []), "BioIR interactions"
    if key in ("compartments", "bands"):
        return ctx["ir"].get("compartments", []), "BioIR compartments"
    if key in ("legend", "legenditems", "encodinglegend"):
        return ctx.get("legend", []), "generated legend"

    # ---- fields declared by the public interface-example (official Q03 contract)
    if key in ("editablesource", "editablesourcefile", "sourceeditable"):
        formats = _artifact_map(artifacts)
        svg = formats.get("svg")
        if not svg:
            return None, "no editable SVG artifact produced"
        info = artifacts.get("svg", {})
        return ({"path": svg, "format": "svg", "editable_text": True,
                 "bytes": info.get("bytes"),
                 "layers": ["title", "band", "entity", "relation", "label", "legend"]},
                "editable SVG source")
    if key in ("exportartifact", "exportartifacts", "exports", "exportedartifacts"):
        formats = _artifact_map(artifacts)
        exports = {}
        for fmt in ("png", "pdf"):
            if fmt in formats:
                info = artifacts.get(fmt, {})
                row = {"path": formats[fmt], "bytes": info.get("bytes")}
                if info.get("dpi"):
                    row["dpi"] = info["dpi"]
                exports[fmt] = row
        if not exports:
            return None, "no rendered PNG/PDF export artifact produced"
        return exports, "rendered exports"
    if key in ("contentmap", "contentmapping", "entityrelationmap", "diagrammap"):
        def _ev_ids(items: Any) -> List[Any]:
            out: List[Any] = []
            for ev in items or []:
                out.append(ev.get("id") if isinstance(ev, dict) else ev)
            return out

        cmap: Dict[str, Any] = {
            "entities": [{"id": e.get("id"), "name": e.get("name"), "type": e.get("type"),
                          "compartment": e.get("compartment", ""),
                          "state": e.get("state", ""),
                          "members": e.get("members", []),
                          "membrane_association": e.get("membrane_association", ""),
                          "evidence": _ev_ids(e.get("evidence"))}
                         for e in ctx["ir"].get("entities", [])],
            "relations": [{"id": r.get("id"),
                           "source": r.get("src") or r.get("source"),
                           "target": r.get("tgt") or r.get("target"),
                           "type": r.get("type"),
                           "directed": r.get("directed", True),
                           "effect": r.get("effect", ""), "negated": bool(r.get("negated")),
                           "modality": r.get("modality", ""),
                           "note": r.get("note", ""),
                           "conditions": r.get("conditions", []),
                           "evidence": _ev_ids(r.get("evidence"))}
                          for r in ctx["ir"].get("interactions", [])],
            "legend": ctx.get("legend", []),
            "data_mappings": ctx["ir"].get("data_mappings", []),
            "sources": [{"id": e.get("id"), "file": e.get("file", ""),
                         "locator": e.get("locator", ""), "quote": e.get("quote", "")[:300],
                         "reviewed": e.get("reviewed", "")}
                        for e in ctx["ir"].get("evidence", [])],
        }
        if ctx["ir"].get("edit_operations"):
            cmap["edit_operations"] = ctx["ir"].get("edit_operations", [])
        if ctx.get("workorder"):
            cmap["workorder"] = ctx["workorder"]
        return cmap, "BioIR content map with evidence and legend"
    if key in ("compliancechecks", "compliance", "checks", "qualitychecks"):
        sci = ctx.get("science_summary") or {}
        vis = ctx.get("visual_summary") or {}
        req = ctx.get("requirement_report") or {}
        failed = [r.get("text", r.get("id", "")) for r in req.get("unsatisfied", [])]
        checks = {
            "artifacts": {fmt: bool((artifacts or {}).get(fmt))
                          for fmt in ("svg", "png", "pdf")},
            "science": {"p0": sci.get("p0"), "p1": sci.get("p1"), "p2": sci.get("p2"),
                        "issues": sci.get("total")},
            "visual": {"p0": vis.get("p0"), "p1": vis.get("p1"), "p2": vis.get("p2"),
                       "issues": vis.get("total")},
            "requirements": {"declared": len(req.get("requirements", [])),
                             "unsatisfied": failed},
            "task_file": ctx.get("task_file"),
            "contract": ctx.get("contract_status") or "",
        }
        return checks, "recorded gate results"
    if key in ("exceptions", "exception", "deviations", "exceptionslist"):
        rows: List[Dict[str, Any]] = []
        for item in ctx["ir"].get("unresolved", []) or []:
            if isinstance(item, dict):
                rows.append({"kind": "unresolved", "detail": item.get("reason", str(item)),
                             "ref": item.get("kind", "")})
            else:
                rows.append({"kind": "unresolved", "detail": str(item), "ref": ""})
        for item in ctx["ir"].get("uncertainties", []) or []:
            if isinstance(item, dict):
                rows.append({"kind": item.get("kind") or "uncertainty",
                             "detail": item.get("detail") or item.get("note") or str(item),
                             "ref": item.get("scope", item.get("target", ""))})
        for item in ctx.get("limitations", []) or []:
            rows.append({"kind": "limitation", "detail": str(item), "ref": ""})
        for issue in (ctx.get("issues") or []):
            if issue.get("severity") in ("P0", "P1"):
                rows.append({"kind": "check", "detail": f"{issue.get('code')}: "
                             f"{issue.get('message')}", "ref": issue.get("ref", "")})
        return rows, "unresolved items, uncertainties, limitations and P0/P1 findings"

    # format-specific artefact fields: figure_svg / svg / png_path ...
    for fmt in ("svg", "png", "pdf"):
        if fmt in key and key not in ("sources",):
            if fmt in formats:
                return formats[fmt], f"rendered {fmt}"
            return None, f"no {fmt} artifact produced"
    if key in ("artifacts", "outputs", "files", "results", "figures", "figure"):
        if ftype == "array":
            return ctx.get("artifact_list", []), "rendered artifacts"
        return formats, "rendered artifacts"
    return None, "no substantiated value for this field"


def adapt(ir_dict: Dict[str, Any], contract: Optional[Dict[str, Any]], ctx: Dict[str, Any],
          artifacts: Dict[str, Any], output_dir: str) -> Dict[str, Any]:
    """Build a result object that matches the declared contract as far as the
    actual artefacts allow; unfillable fields are reported, never padded."""
    ctx = dict(ctx)
    ctx["ir"] = ir_dict
    ctx["artifacts"] = artifacts
    ctx["artifact_list"] = [
        {"name": f"figure.{fmt}", "format": fmt, "path": os.path.basename(info["path"])}
        for fmt, info in (artifacts or {}).items() if isinstance(info, dict) and info.get("path")
    ]
    result: Dict[str, Any] = {}
    report: Dict[str, Any] = {"contract_present": contract is not None,
                              "fields_declared": 0, "fields_filled": 0,
                              "fields_unfilled": [], "notes": []}
    if contract is None:
        result = {
            "case_id": ctx.get("case_id"),
            "status": ctx.get("status"),
            "summary": ctx.get("summary"),
            "artifacts": ctx.get("artifact_list", []),
            "evidence": _evidence_list(ir_dict),
            "uncertainties": ir_dict.get("uncertainties", []),
            "limitations": ctx.get("limitations", []),
            "contract_status": "absent",
            "_note": ("No machine-readable output_contract was present in the case material; "
                      "this object is BioPath-Skill's internal result, not an official contract."),
        }
        report["notes"].append("contract absent - internal result emitted, not claimed as official")
        return {"result": result, "report": report, "violations": [], "status": "contract_absent"}

    fields = contract.get("fields", {})

    def fill(spec_fields: Any, target: Dict[str, Any], prefix: str) -> None:
        for name, spec in field_map(spec_fields).items():
            ftype = spec.get("type", "string")
            if ftype == "object":
                sub = {}
                target[name] = sub
                fill(spec.get("fields") or spec.get("properties") or {}, sub, prefix + name + ".")
                if not sub and not spec.get("required", True):
                    del target[name]
                continue
            if ftype == "array" and (spec.get("items") or {}).get("type") == "object":
                items_spec = (spec.get("items") or {}).get("fields", {})
                rows = _resolve(name, spec, ctx)[0]
                if isinstance(rows, list) and rows:
                    mapped = []
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        obj = {}
                        for sub_name in items_spec:
                            val = None
                            for k, v in row.items():
                                if _normalise(k) == _normalise(sub_name):
                                    val = v
                                    break
                            if val is None:
                                val = _resolve(sub_name, items_spec[sub_name], ctx)[0]
                            if val is not None:
                                obj[sub_name] = val
                        if obj:
                            mapped.append(obj)
                    if mapped:
                        target[name] = mapped
                        report["fields_filled"] += 1
                    else:
                        report["fields_unfilled"].append(prefix + name)
                else:
                    report["fields_unfilled"].append(prefix + name)
                continue
            value, why = _resolve(name, spec, ctx)
            if value is not None:
                target[name] = value
                report["fields_filled"] += 1
            else:
                report["fields_unfilled"].append(f"{prefix}{name} ({why})")

    report["fields_declared"] = sum(1 for _ in fields)
    fill(fields, result, "")
    # case_id is required by the challenge statement even when the contract omits it
    if "case_id" not in result and ctx.get("case_id"):
        result["case_id"] = ctx["case_id"]
        report["notes"].append("case_id injected per challenge runtime contract (absent from contract)")
    violations = validate_result(result, contract, output_dir, ctx.get("case_id", ""))
    status = "contract_valid" if not violations and not report["fields_unfilled"] else "contract_partial"
    if violations:
        report["notes"].append(f"{len(violations)} contract violations remain")
    return {"result": result, "report": report, "violations": violations, "status": status}
