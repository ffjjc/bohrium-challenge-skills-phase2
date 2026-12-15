#!/usr/bin/env python3
"""output_validator.py — build and check result.json against the real contract.

The contract decides the field set. This module maps known semantic roles onto
whatever the contract calls them, and reports every field it could not map. It
never copies the contract object into the result, and never marks a field filled
when there is no real artifact behind it.

V1.1 additions:
  * enum constraints declared by the contract are enforced (IA01);
  * required keys nested inside object/array schemas are checked (IA02);
  * the delivered status is kept inside the declared status vocabulary, and an
    invalid status can never yield a `complete` verdict (IA01/D10).
"""
from __future__ import annotations

import json
import os

STATUS_VALUES = ("success", "partial", "blocked", "timeout", "error")

ROLE_HINTS = {
    "case_id": ["case_id", "caseid", "case", "id", "task_id"],
    "status": ["status", "run_status", "runstatus", "state", "outcome"],
    "diagram_type": ["diagram_type", "type", "figure_type", "kind"],
    "summary": ["summary", "description", "conclusion", "abstract", "main_result", "result_summary"],
    "svg": ["svg", "editable_source", "source_svg", "vector_source", "editable", "source_file", "figure_svg"],
    "png": ["png", "preview", "raster", "preview_png", "image"],
    "pdf": ["pdf", "export_pdf", "print", "pdf_export"],
    "figure": ["figure", "figure_file", "artifact", "file", "output_file", "image_file"],
    "evidence": ["evidence", "sources", "source_index", "citations", "provenance", "evidence_map"],
    "uncertainty": ["uncertainty", "uncertainties", "limitations", "caveats", "unknowns"],
    "changes": ["changes", "change_log", "modifications", "edit_log"],
    "validation": ["validation", "checks", "qc", "quality_checks", "topology_validation"],
    "notes": ["notes", "comments", "remarks", "explanation"],
}


def role_of(name: str) -> str | None:
    key = name.lower().replace("-", "_").replace(" ", "_")
    for role, hints in ROLE_HINTS.items():
        if key in hints:
            return role
    # longest hint first, so "validation_report" maps to validation, not to "id"
    pairs = sorted(((h, role) for role, hints in ROLE_HINTS.items() for h in hints),
                   key=lambda x: len(x[0]), reverse=True)
    for hint, role in pairs:
        if hint and hint in key:
            return role
    return None


def _enum_of(field: dict):
    if isinstance(field.get("enum"), list):
        return field["enum"]
    schema = field.get("schema")
    if isinstance(schema, dict) and isinstance(schema.get("enum"), list):
        return schema["enum"]
    return None


def _schema_of(field: dict):
    schema = field.get("schema")
    return schema if isinstance(schema, dict) else None


def _coerce(value, ftype: str):
    if value is None:
        return None, "none"
    if ftype in ("any", None):
        return value, None
    if ftype == "string":
        return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)), None
    if ftype in ("number", "integer"):
        try:
            num = float(value)
            return (int(num) if ftype == "integer" else num), None
        except (TypeError, ValueError):
            return value, f"cannot coerce to {ftype}"
    if ftype == "boolean":
        if isinstance(value, bool):
            return value, None
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true", None
        return value, "cannot coerce to boolean"
    if ftype == "array":
        return (value if isinstance(value, list) else [value]), None
    if ftype == "object":
        if isinstance(value, dict):
            return value, None
        return value, "cannot coerce to object"
    return value, None


def _check_nested(schema: dict, value, prefix: str, missing: list, type_errors: list,
                  enum_errors: list) -> None:
    """Validate required keys / enums / types declared inside object and array schemas."""
    if not isinstance(schema, dict) or value is None:
        return
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        enum_errors.append({"field": prefix, "value": value, "allowed": schema["enum"]})
    stype = schema.get("type")
    is_object = stype == "object" or isinstance(schema.get("properties"), dict)
    is_array = stype == "array" or isinstance(schema.get("items"), dict)
    if is_object:
        if not isinstance(value, dict):
            type_errors.append({"field": prefix, "type": "object",
                                "reason": f"expected object, got {type(value).__name__}"})
            return
        props = schema.get("properties") or {}
        req_list = schema.get("required")
        if not isinstance(req_list, list):
            req_list = []
        for req in req_list:
            if not isinstance(req, str):
                continue
            if req not in value or value[req] in (None, "", [], {}):
                missing.append(f"{prefix}.{req}" if prefix else str(req))
        for key, sub in props.items():
            if key in value:
                _check_nested(sub, value[key], f"{prefix}.{key}" if prefix else str(key),
                              missing, type_errors, enum_errors)
        for key, val in value.items():
            if key not in props and isinstance(val, (dict, list)):
                # undeclared branches still contribute any nested enum they carry
                pass
    if is_array and isinstance(schema.get("items"), dict):
        if not isinstance(value, list):
            type_errors.append({"field": prefix, "type": "array",
                                "reason": f"expected array, got {type(value).__name__}"})
            return
        for i, item in enumerate(value):
            _check_nested(schema["items"], item, f"{prefix}[{i}]", missing, type_errors, enum_errors)


def _contract_status_enum(contract: dict):
    for f in contract.get("fields", []) or []:
        if role_of(f.get("name", "")) == "status":
            enum = _enum_of(f)
            if enum:
                return list(enum)
    return None


def _allowed_status(contract: dict) -> list:
    """The contract's own status enum wins over the skill's internal vocabulary."""
    return _contract_status_enum(contract) or list(STATUS_VALUES)


def _fallback_status(allowed: list, run_status) -> str:
    for cand in ("partial", "error", "blocked", "timeout", "failed", "ok"):
        if cand in allowed and cand != run_status:
            return cand
    for cand in allowed:
        if cand != run_status:
            return cand
    return allowed[0] if allowed else "partial"


def build_result(contract: dict, run: dict) -> tuple[dict, dict]:
    """run carries: case_id, status, artifacts{svg,png,pdf}, model_summary,
    evidence_path, validation_path, changes_path, uncertainties, notes."""
    result, report = {}, {"schema": "sciworkflow/output-validation/v1", "fields": [], "unmapped": [],
                          "missing_required": [], "nested_missing": [], "type_errors": [],
                          "enum_errors": [], "dangling_references": [],
                          "notes": []}
    role_values = {
        "case_id": run.get("case_id"),
        "status": run.get("status"),
        "diagram_type": run.get("diagram_type"),
        "summary": run.get("summary"),
        "svg": run.get("artifacts", {}).get("svg"),
        "png": run.get("artifacts", {}).get("png"),
        "pdf": run.get("artifacts", {}).get("pdf"),
        "evidence": run.get("evidence_path"),
        "uncertainty": run.get("uncertainties"),
        "changes": run.get("changes_path"),
        "validation": run.get("validation_path"),
        "notes": run.get("notes"),
    }
    fig_roles = {"svg", "png", "pdf"}
    for f in contract.get("fields", []):
        name, ftype = f["name"], f.get("type", "any")
        role = role_of(name)
        entry = {"name": name, "type": ftype, "required": bool(f.get("required")), "role": role,
                 "filled": False}
        enum = _enum_of(f)
        if enum:
            entry["enum"] = enum
        if role == "figure":
            files = {k: role_values[k] for k in fig_roles if role_values.get(k)}
            value = files or None
        elif role:
            value = role_values.get(role)
        else:
            entry["reason"] = "no semantic mapping for this field name"
            report["unmapped"].append(name)
            if f.get("required"):
                report["missing_required"].append(name)
            report["fields"].append(entry)
            continue
        if value is None or value == [] or value == "":
            entry["reason"] = "no real artifact or value available"
            if f.get("required"):
                report["missing_required"].append(name)
            report["fields"].append(entry)
            continue
        coerced, err = _coerce(value, ftype)
        if err:
            entry["reason"] = err
            report["type_errors"].append({"field": name, "type": ftype, "reason": err})
        if enum is not None and coerced not in enum:
            entry["reason"] = f"value {coerced!r} is not one of the allowed values {enum}"
            report["enum_errors"].append({"field": name, "value": coerced,
                                          "allowed": enum, "where": "top_level"})
            report["fields"].append(entry)
            continue
        result[name] = coerced
        entry["filled"] = True
        entry["value_preview"] = str(coerced)[:120]
        entry["schema_present"] = bool(_schema_of(f))
        report["fields"].append(entry)

    # nested required keys / nested enums declared by object or array contracts
    for f in contract.get("fields", []):
        schema = _schema_of(f)
        if not schema:
            continue
        if f["name"] in result:
            _check_nested(schema, result[f["name"]], f["name"],
                          report["nested_missing"], report["type_errors"], report["enum_errors"])

    total = len(contract.get("fields", [])) or 0
    filled = sum(1 for f in report["fields"] if f["filled"])
    report["coverage"] = {"contract_fields": total, "filled": filled,
                          "ratio": round(filled / total, 4) if total else 0.0}
    # a result must always identify its case and its status, even with no contract
    if run.get("case_id"):
        result.setdefault("case_id", run["case_id"])
    allowed_status = _allowed_status(contract)
    if result.get("status") in (None, ""):
        run_status = run.get("status")
        result["status"] = run_status if run_status in allowed_status else _fallback_status(allowed_status, run_status)
    if result.get("status") not in allowed_status:
        report["notes"].append(f"status {result.get('status')!r} is not allowed by {allowed_status}; replaced")
        report["type_errors"].append({"field": "status", "type": "string",
                                      "reason": f"status {result.get('status')!r} is not one of {allowed_status}"})
        result["status"] = _fallback_status(allowed_status, result.get("status"))
    report["result_keys"] = sorted(result)
    return result, report


def validate_references(result, base_dir: str) -> list[dict]:
    """Every string that looks like a file reference must exist."""
    problems = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str):
            looks_like_file = os.path.splitext(node)[1].lower() in (".svg", ".png", ".pdf", ".json", ".md", ".csv")
            if looks_like_file:
                p = node if os.path.isabs(node) else os.path.join(base_dir, node)
                if not os.path.isfile(p):
                    problems.append({"at": path, "value": node, "reason": "referenced file does not exist"})

    walk(result, "")
    return problems


def _status_enum_conflict(contract: dict, result: dict) -> list[dict]:
    out = []
    for f in contract.get("fields", []):
        if role_of(f["name"]) == "status":
            enum = _enum_of(f)
            if enum and result.get("status") not in enum:
                out.append({"field": f["name"], "value": result.get("status"), "allowed": enum})
    return out


def finalize(contract: dict, run: dict, out_dir: str, write: bool = True) -> tuple[dict, dict]:
    contract = contract or {}
    result, report = build_result(contract, run)
    report["dangling_references"] = validate_references(result, out_dir)
    status_conflict = _status_enum_conflict(contract, result)
    if status_conflict:
        report["enum_errors"].extend({**c, "where": "status"} for c in status_conflict)
    missing = report["missing_required"]
    nested_missing = report["nested_missing"]
    reference_ok = not report["dangling_references"]
    enum_ok = not report["enum_errors"]
    type_ok = not report["type_errors"]
    complete = not missing and not nested_missing and type_ok and enum_ok and reference_ok
    allowed_status = _allowed_status(contract)
    if report["coverage"]["contract_fields"] == 0:
        complete = False
        report["notes"].append("no output contract was available; completion cannot be claimed")
        if result.get("status") in (None, "", "success"):
            result["status"] = _fallback_status(allowed_status, result.get("status"))
    if not complete and result.get("status") in (None, "", "success"):
        result["status"] = _fallback_status(allowed_status, result.get("status"))
        report["notes"].append("status downgraded because the contract is not fully satisfied")
    if contract.get("form") in ("natural_language", "unknown") and not contract.get("fields"):
        report["notes"].append("contract not machine-readable and no structured mapping was supplied; "
                               "result carries only the fields that could be justified")
        if result.get("status") == "success":
            result["status"] = _fallback_status(allowed_status, result.get("status"))
    if result.get("status") not in allowed_status:
        result["status"] = _fallback_status(allowed_status, result.get("status"))
        report["type_errors"].append({"field": "status", "type": "string",
                                      "reason": "status outside the allowed values"})
    report["verdict"] = "complete" if complete else "partial"
    report["status"] = result.get("status")
    report["run_notes"] = list(run.get("notes") or [])
    report["case_id_present"] = bool(result.get("case_id"))
    if write:
        with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    return result, report


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Validate a result against an adapted contract.")
    ap.add_argument("--contract", required=True, help="JSON file holding the adapted contract model")
    ap.add_argument("--run", required=True, help="JSON file holding the run facts")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--report")
    args = ap.parse_args(argv)
    with open(args.contract, "r", encoding="utf-8") as fh:
        contract = json.load(fh)
    with open(args.run, "r", encoding="utf-8") as fh:
        run = json.load(fh)
    _, report = finalize(contract, run, args.out_dir)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if report["verdict"] == "complete" else 6


if __name__ == "__main__":
    raise SystemExit(main())
