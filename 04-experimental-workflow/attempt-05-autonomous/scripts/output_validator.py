#!/usr/bin/env python3
"""output_validator.py — build and check result.json against the real contract.

The contract decides the field set and the delivered status vocabulary. The
validator keeps the raw contract untouched, maps semantic roles (or an explicit
agent-supplied field map) onto contract field names, and validates the produced
values with a recursive JSON-Schema subset implemented in the standard library.

V1.2 additions:
  * presence is distinguished from a legitimate empty value: [] / {} / null are
    checked against the real schema instead of being treated as missing (IA07);
  * recursive scalar / union type validation (string, integer, number, boolean,
    null, array, object) without coercing values into another type (IA08);
  * additionalProperties, required, items, enum, const, minItems/maxItems,
    minProperties/maxProperties, minLength/maxLength/pattern and numeric range
    constraints are enforced (IA09, IA11);
  * contract status aliases (e.g. run_status) are mapped onto the contract enum
    by semantic class; failure is never mapped to a success word, and an enum
    that cannot express the real state is reported as a status conflict (IA10);
  * file references are resolved inside the real output root only, rejecting
    absolute paths, parent traversal, symlinks, stale files and wrong formats,
    while plain description strings are not checked as files (IA12);
  * the optional jsonschema package is used when available, otherwise the
    validator declares its stdlib subset and reports unsupported keywords.
"""
from __future__ import annotations

import copy
import json
import os
import re

STATUS_VALUES = ("success", "partial", "blocked", "timeout", "error")
ABSENT = object()

ROLE_HINTS = {
    "case_id": ["case_id", "caseid", "case", "id", "task_id"],
    "status": ["status", "run_status", "runstatus", "state", "outcome", "result_status"],
    "diagram_type": ["diagram_type", "type", "figure_type", "kind"],
    "summary": ["summary", "description", "conclusion", "abstract", "main_result", "result_summary"],
    "svg": ["svg", "editable_source", "source_svg", "vector_source", "editable", "source_file", "figure_svg"],
    "png": ["png", "preview", "raster", "preview_png", "image"],
    "pdf": ["pdf", "export_pdf", "print", "pdf_export"],
    "figure": ["figure", "figure_file", "artifact", "file", "output_file", "image_file"],
    "evidence": ["evidence", "sources", "source_index", "citations", "provenance", "evidence_map"],
    "uncertainty": ["uncertainty", "uncertainties", "limitations", "caveats", "unknowns"],
    "changes": ["changes", "change_log", "modifications", "edit_log"],
    "validation": ["validation", "checks", "qc", "quality_checks", "topology_validation", "validation_report"],
    "notes": ["notes", "comments", "remarks", "explanation"],
}

SUPPORTED_KEYWORDS = {
    "type", "required", "enum", "const", "properties", "items", "additionalProperties",
    "minItems", "maxItems", "minProperties", "maxProperties", "minLength", "maxLength",
    "pattern", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "uniqueItems", "nullable", "title", "description", "default", "$schema", "$id", "$comment",
}
UNSUPPORTED_KEYWORDS = {"allOf", "anyOf", "oneOf", "not", "if", "then", "else", "dependencies",
                        "patternProperties", "dependentSchemas", "contains", "propertyNames",
                        "unevaluatedProperties", "unevaluatedItems", "$ref", "definitions", "$defs"}
SUCCESS_WORDS = ("success", "succeeded", "succeed", "complete", "completed", "done", "ok",
                 "passed", "pass", "finished", "valid", "accepted")
FAILURE_WORDS = ("partial", "incomplete", "error", "failed", "failure", "fail", "blocked",
                 "timeout", "timed_out", "invalid", "rejected", "stopped", "aborted")
FILE_EXT = (".svg", ".png", ".pdf", ".json", ".md", ".csv")
REF_RE = re.compile(r"^(?:[A-Za-z]:[\\/])?[A-Za-z0-9_.\-（）()\u4e00-\u9fff/\\ ]+\.(?:svg|png|pdf|json|md|csv)(?:[?#].*)?$", re.I)


def role_of(name: str) -> str | None:
    key = str(name or "").lower().replace("-", "_").replace(" ", "_").replace(".", "_")
    leaf = key.split("_")[-1]
    for role, hints in ROLE_HINTS.items():
        if key in hints or leaf in hints:
            return role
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


def _schema_of(field: dict) -> dict | None:
    schema = field.get("schema")
    field_type = field.get("type", "any")
    out = copy.deepcopy(schema) if isinstance(schema, dict) else {}
    if field_type not in ("any", None) and "type" not in out:
        out["type"] = field_type
    if isinstance(field.get("enum"), list) and "enum" not in out:
        out["enum"] = field["enum"]
    for key in ("const", "minItems", "maxItems", "minProperties", "maxProperties", "minLength",
                "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
                "exclusiveMaximum", "multipleOf", "uniqueItems", "items", "properties",
                "additionalProperties"):
        if key in field and key not in out:
            out[key] = field[key]
    return out or None


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _json_eq(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_num(a) and _is_num(b):
        return float(a) == float(b)
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_json_eq(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_eq(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def _type_ok(value, t) -> bool:
    if isinstance(t, list):
        return any(_type_ok(value, x) for x in t)
    if t in ("any", None):
        return True
    if t == "null":
        return value is None
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return (isinstance(value, int) and not isinstance(value, bool)) or \
               (isinstance(value, float) and value.is_integer())
    if t == "number":
        return _is_num(value)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    return True


def _type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _join(prefix: str, key: str) -> str:
    return f"{prefix}.{key}" if prefix else str(key)


def _validate(value, schema, path: str, report: dict) -> None:
    """Recursively validate value against the supported JSON-Schema subset."""
    if not isinstance(schema, dict) or not schema:
        return
    for kw in sorted(k for k in schema if k in UNSUPPORTED_KEYWORDS):
        rec = {"field": path, "keyword": kw}
        if rec not in report["unsupported_constraints"]:
            report["unsupported_constraints"].append(rec)
    stype = schema.get("type")
    nullable = schema.get("nullable") is True
    if stype is not None:
        if value is None and nullable:
            pass
        elif not _type_ok(value, stype):
            report["type_errors"].append({"field": path, "expected": stype,
                                          "got": _type_name(value),
                                          "reason": f"expected {stype}, got {_type_name(value)}"})
            return
    elif schema.get("properties") or schema.get("required"):
        if not isinstance(value, dict):
            report["type_errors"].append({"field": path, "expected": "object",
                                          "got": _type_name(value),
                                          "reason": f"expected object, got {_type_name(value)}"})
            return
    elif schema.get("items"):
        if not isinstance(value, list):
            report["type_errors"].append({"field": path, "expected": "array",
                                          "got": _type_name(value),
                                          "reason": f"expected array, got {_type_name(value)}"})
            return
    if "enum" in schema and isinstance(schema["enum"], list):
        if not any(_json_eq(value, allowed) for allowed in schema["enum"]):
            report["enum_errors"].append({"field": path, "value": value, "allowed": schema["enum"]})
    if "const" in schema and not _json_eq(value, schema["const"]):
        report["const_errors"].append({"field": path, "value": value, "expected": schema["const"]})
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            report["schema_errors"].append({"field": path, "keyword": "minLength",
                                            "reason": f"length {len(value)} < {schema['minLength']}"})
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            report["schema_errors"].append({"field": path, "keyword": "maxLength",
                                            "reason": f"length {len(value)} > {schema['maxLength']}"})
        if "pattern" in schema:
            try:
                if re.search(schema["pattern"], value) is None:
                    report["schema_errors"].append({"field": path, "keyword": "pattern",
                                                    "reason": f"does not match {schema['pattern']}"})
            except re.error as exc:
                report["unsupported_constraints"].append({"field": path, "keyword": "pattern",
                                                          "reason": f"invalid regex: {exc}"})
    if _is_num(value):
        def _num_keyword(kw, check):
            if kw in schema and schema[kw] is not None:
                try:
                    if not check(float(value), float(schema[kw])):
                        report["schema_errors"].append({"field": path, "keyword": kw,
                                                        "reason": f"{value} violates {kw}={schema[kw]}"})
                except (TypeError, ValueError):
                    report["unsupported_constraints"].append({"field": path, "keyword": kw,
                                                              "reason": "non-numeric bound"})
        _num_keyword("minimum", lambda a, b: a >= b)
        _num_keyword("maximum", lambda a, b: a <= b)
        _num_keyword("exclusiveMinimum", lambda a, b: a > b)
        _num_keyword("exclusiveMaximum", lambda a, b: a < b)
        if "multipleOf" in schema and schema["multipleOf"]:
            mo = float(schema["multipleOf"])
            if mo and abs((float(value) / mo) - round(float(value) / mo)) > 1e-9:
                report["schema_errors"].append({"field": path, "keyword": "multipleOf",
                                                "reason": f"{value} is not a multiple of {mo}"})
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        req = schema.get("required") if isinstance(schema.get("required"), list) else []
        for key in req:
            if isinstance(key, str) and key not in value:
                report["nested_missing"].append(_join(path, key))
        for key, sub in props.items():
            if key in value:
                _validate(value[key], sub if isinstance(sub, dict) else {}, _join(path, key), report)
        addl = schema.get("additionalProperties", True)
        extra_keys = [k for k in value if k not in props]
        if addl is False:
            for k in extra_keys:
                report["additional_properties"].append({"field": _join(path, k), "key": k,
                                                        "reason": "additionalProperties is false"})
        elif isinstance(addl, dict):
            for k in extra_keys:
                _validate(value[k], addl, _join(path, k), report)
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            report["schema_errors"].append({"field": path, "keyword": "minProperties",
                                            "reason": f"{len(value)} properties < {schema['minProperties']}"})
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            report["schema_errors"].append({"field": path, "keyword": "maxProperties",
                                            "reason": f"{len(value)} properties > {schema['maxProperties']}"})
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            report["schema_errors"].append({"field": path, "keyword": "minItems",
                                            "reason": f"{len(value)} items < {schema['minItems']}"})
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            report["schema_errors"].append({"field": path, "keyword": "maxItems",
                                            "reason": f"{len(value)} items > {schema['maxItems']}"})
        if schema.get("uniqueItems") is True:
            seen = []
            for item in value:
                if any(_json_eq(item, s) for s in seen):
                    report["schema_errors"].append({"field": path, "keyword": "uniqueItems",
                                                    "reason": "duplicate item"})
                    break
                seen.append(item)
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(value):
                _validate(item, items, f"{path}[{i}]", report)
        elif isinstance(items, list):
            for i, sub in enumerate(items):
                if i < len(value):
                    _validate(value[i], sub if isinstance(sub, dict) else {}, f"{path}[{i}]", report)


def _contract_status_fields(contract: dict, field_map: dict | None = None) -> list[str]:
    names = []
    for f in contract.get("fields", []) or []:
        name = f.get("name", "")
        src = (field_map or {}).get(name)
        if role_of(name) == "status" or src == "status" or (isinstance(src, str) and src.endswith(".status")):
            names.append(name)
    return names


def _map_status(internal: str, enum: list | None) -> tuple[str | None, bool]:
    """Map the internal run status onto the contract status vocabulary.

    A real failure (error/blocked/timeout) is only expressed by a genuine failure
    word: "partial" in a contract vocabulary does not represent an execution
    failure, so those cases report a conflict instead of downgrading silently.
    """
    internal = internal if internal in STATUS_VALUES else "partial"
    if not enum:
        return internal, False
    if internal in enum:
        return internal, False
    words = [w for w in enum if isinstance(w, str)]
    if internal == "success":
        for cand in words:
            if cand.strip().lower() in SUCCESS_WORDS:
                return cand, False
        return None, True
    if internal == "partial":
        for cand in words:
            low = cand.strip().lower()
            if low in FAILURE_WORDS and low not in SUCCESS_WORDS:
                return cand, False
        return None, True
    for cand in words:
        low = cand.strip().lower()
        if low in FAILURE_WORDS and low not in ("partial", "incomplete"):
            return cand, False
    return None, True


def _field_value_for_object(field: dict, run: dict, role_values: dict, field_map: dict):
    """Build an object value from nested properties that map onto real roles."""
    schema = _schema_of(field) or {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if not props:
        return ABSENT
    obj = {}
    for pname, pspec in props.items():
        mapping = (field_map or {}).get(f"{field['name']}.{pname}") or (field_map or {}).get(pname)
        role = mapping if isinstance(mapping, str) and mapping in role_values else role_of(pname)
        if role and role_values.get(role) not in (None, ""):
            obj[pname] = role_values[role]
    return obj if obj else ABSENT


def _prune_extra(value, schema):
    """Drop keys rejected by additionalProperties=false so the delivered JSON is valid."""
    if not isinstance(schema, dict):
        return
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        if schema.get("additionalProperties") is False:
            for key in list(value):
                if key not in props:
                    value.pop(key, None)
        for key, val in list(value.items()):
            if key in props:
                _prune_extra(val, props[key])
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for item in value:
            _prune_extra(item, schema["items"])


def build_result(contract: dict, run: dict, field_map: dict | None = None) -> tuple[dict, dict]:
    result, report = {}, {
        "schema": "sciworkflow/output-validation/v2", "fields": [], "unmapped": [],
        "missing_required": [], "nested_missing": [], "type_errors": [], "enum_errors": [],
        "const_errors": [], "schema_errors": [], "additional_properties": [],
        "dangling_references": [], "status_conflicts": [], "unsupported_constraints": [],
        "notes": [],
    }
    if isinstance(field_map, dict) and isinstance(field_map.get("mapping"), dict):
        field_map = field_map["mapping"]
    field_map = field_map if isinstance(field_map, dict) else {}
    role_values = {
        "case_id": run.get("case_id"),
        "status": run.get("status"),
        "diagram_type": run.get("diagram_type"),
        "summary": run.get("summary"),
        "svg": run.get("artifacts", {}).get("svg"),
        "png": run.get("artifacts", {}).get("png"),
        "pdf": run.get("artifacts", {}).get("pdf"),
        "figure": run.get("artifacts"),
        "evidence": run.get("evidence_path"),
        "uncertainty": run.get("uncertainties"),
        "changes": run.get("changes_path"),
        "validation": run.get("validation_path"),
        "notes": run.get("notes"),
    }
    internal_status = run.get("status") if run.get("status") in STATUS_VALUES else "partial"
    mapped_status_cache = {}
    for name in _contract_status_fields(contract, field_map):
        enum = None
        for f in contract.get("fields", []) or []:
            if f.get("name") == name:
                enum = _enum_of(f)
        mapped_status_cache[name] = _map_status(internal_status, enum)

    for f in contract.get("fields", []) or []:
        name, ftype = f["name"], f.get("type", "any")
        mapping = field_map.get(name)
        role = mapping if isinstance(mapping, str) and mapping in role_values else role_of(name)
        if isinstance(mapping, str) and mapping.startswith("run."):
            mapping = mapping[4:]
        if isinstance(mapping, str) and "." in mapping and mapping not in role_values:
            cur = run
            ok = True
            for part in mapping.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    ok = False
                    break
            value = cur if ok else None
            role = "explicit_path"
        elif role == "figure":
            value = role_values.get("figure")
        elif role:
            value = role_values.get(role)
        else:
            entry = {"name": name, "type": ftype, "required": bool(f.get("required")),
                     "role": role, "filled": False, "reason": "no semantic mapping for this field name"}
            report["unmapped"].append(name)
            if f.get("required"):
                report["missing_required"].append(name)
            report["fields"].append(entry)
            continue
        if value is None and role != "status" and role != "explicit_path":
            # a single-file contract field may still be filled from role_values["figure"]
            if role in ("svg", "png", "pdf"):
                value = role_values.get("figure", {}).get(role) if isinstance(role_values.get("figure"), dict) else None
        entry = {"name": name, "type": ftype, "required": bool(f.get("required")), "role": role,
                 "filled": False}
        enum = _enum_of(f)
        if enum:
            entry["enum"] = enum
        schema = _schema_of(f)
        # status aliases: deliver the contract-mapped status value
        if name in mapped_status_cache:
            mapped, conflict = mapped_status_cache[name]
            if conflict:
                report["status_conflicts"].append({
                    "field": name, "internal_status": internal_status,
                    "allowed": enum or list(STATUS_VALUES),
                    "reason": "the contract vocabulary cannot express the real run state"})
                entry["reason"] = "status vocabulary cannot express the real run state"
                report["fields"].append(entry)
                if f.get("required"):
                    report["missing_required"].append(name)
                continue
            value = mapped
        if value is ABSENT:
            entry["reason"] = "no real artifact or value available"
            report["fields"].append(entry)
            if f.get("required"):
                report["missing_required"].append(name)
            continue
        if value is None:
            allows_null = False
            if schema:
                st = schema.get("type")
                allows_null = (schema.get("nullable") is True) or st == "null" or \
                              (isinstance(st, list) and "null" in st) or (st is None and not schema.get("properties"))
            if allows_null or (schema is None and ftype in ("any", None)):
                result[name] = None
                entry["filled"] = True
                entry["value_preview"] = "null"
                report["fields"].append(entry)
                continue
            entry["reason"] = "real value is null and the contract does not allow null"
            if f.get("required"):
                report["missing_required"].append(name)
            else:
                report["notes"].append(f"optional field {name} is null and was omitted")
            report["fields"].append(entry)
            continue
        if isinstance(value, dict) and role == "figure":
            # a contract object field called "figure" may expect the real artifact map
            value = dict(value)
        elif ftype == "object" and schema and isinstance(schema.get("properties"), dict) and not isinstance(value, dict):
            built = _field_value_for_object(f, run, role_values, field_map)
            if built is not ABSENT:
                value = built
        if enum is not None and not any(_json_eq(value, allowed) for allowed in enum):
            rec = {"field": name, "value": value, "allowed": enum, "where": "top_level"}
            if rec not in report["enum_errors"]:
                report["enum_errors"].append(rec)
            entry["reason"] = f"value is not one of the allowed values {enum}"
            report["fields"].append(entry)
            continue
        result[name] = value
        entry["filled"] = True
        entry["value_preview"] = str(value)[:120]
        entry["schema_present"] = bool(schema)
        report["fields"].append(entry)

    # nested / recursive validation of everything that made it into the result
    for f in contract.get("fields", []) or []:
        schema = _schema_of(f)
        if schema and f["name"] in result:
            _validate(result[f["name"]], schema, f["name"], report)
            if report["additional_properties"]:
                _prune_extra(result[f["name"]], schema)

    fields = contract.get("fields", []) or []
    total = len(fields)
    filled = sum(1 for f in report["fields"] if f["filled"])
    report["coverage"] = {"contract_fields": total, "filled": filled,
                          "ratio": round(filled / total, 4) if total else 0.0}
    # a result must always identify its case and its status, even with no contract
    if run.get("case_id") and "case_id" not in result and not any(role_of(f["name"]) == "case_id" for f in fields):
        result["case_id"] = run["case_id"]
    if not _contract_status_fields(contract, field_map):
        result["status"] = internal_status
    report["result_keys"] = sorted(result)
    return result, report


def _looks_like_reference(text: str) -> bool:
    s = text.strip()
    if not s or len(s) > 260:
        return False
    if s.lower().startswith(("http://", "https://", "data:", "#", "file://")):
        return False
    if "\n" in s or "\r" in s:
        return False
    if s.lower().endswith(FILE_EXT):
        if "。" in s or "；" in s or "; " in s or "，" in s:
            return False
        return bool(REF_RE.match(s))
    return False


def _check_format(path: str, ext: str) -> dict | None:
    try:
        size = os.path.getsize(path)
        if size == 0:
            return {"reason": "file is empty"}
        with open(path, "rb") as fh:
            head = fh.read(2048)
    except OSError as exc:
        return {"reason": f"cannot read file: {type(exc).__name__}"}
    if ext == ".png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            return {"reason": "not a real PNG file (bad signature)"}
    elif ext == ".pdf":
        if not head.startswith(b"%PDF-"):
            return {"reason": "not a real PDF file (missing %PDF- header)"}
    elif ext == ".svg":
        low = head.lower()
        if b"<svg" not in low or not (low.startswith(b"<?xml") or low.startswith(b"<svg") or b"<svg" in low):
            return {"reason": "not a real SVG file (no <svg root found)"}
        import xml.etree.ElementTree as ET
        try:
            ET.parse(path)
        except Exception as exc:
            return {"reason": f"SVG is not well-formed XML: {type(exc).__name__}"}
    elif ext == ".json":
        try:
            with open(path, "r", encoding="utf-8") as fh:
                json.load(fh)
        except Exception as exc:
            return {"reason": f"not valid JSON: {type(exc).__name__}"}
    return None


def validate_references(result, base_dir: str, produced: set | None = None) -> list[dict]:
    """Check file references inside the real output root only (IA12)."""
    problems = []
    base_real = os.path.realpath(os.path.abspath(base_dir))
    produced_norm = set()
    if produced:
        produced_norm = {p.replace("\\", "/").lstrip("./") for p in produced}

    def check_ref(node: str, path: str):
        if not _looks_like_reference(node):
            return
        raw = node.strip().split("?", 1)[0].split("#", 1)[0]
        is_abs = os.path.isabs(raw) or bool(re.match(r"^[A-Za-z]:[\\/]", raw)) or raw.startswith("\\\\")
        if is_abs:
            problems.append({"at": path, "value": node, "reason": "absolute path is not allowed in an output reference"})
            return
        rel = raw.replace("\\", "/")
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            problems.append({"at": path, "value": node, "reason": "parent-directory traversal is not allowed"})
            return
        target = os.path.realpath(os.path.join(base_real, rel))
        try:
            if os.path.commonpath([base_real, target]) != base_real:
                problems.append({"at": path, "value": node, "reason": "path escapes the output root"})
                return
        except ValueError:
            problems.append({"at": path, "value": node, "reason": "path on a different drive"})
            return
        if os.path.islink(os.path.join(base_real, rel)):
            problems.append({"at": path, "value": node, "reason": "symlink reference is not allowed"})
            return
        if not os.path.isfile(target):
            problems.append({"at": path, "value": node, "reason": "referenced file does not exist in the output root"})
            return
        if produced_norm and rel not in produced_norm:
            problems.append({"at": path, "value": node, "reason": "referenced file was not produced by this run (stale file)"})
            return
        ext = os.path.splitext(target)[1].lower()
        fmt = _check_format(target, ext)
        if fmt:
            problems.append({"at": path, "value": node, "reason": fmt["reason"]})

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str):
            check_ref(node, path)

    walk(result, "")
    return problems


def _verdict_complete(report: dict) -> bool:
    return not (report["missing_required"] or report["nested_missing"] or report["type_errors"] or
                report["enum_errors"] or report["const_errors"] or report["schema_errors"] or
                report["additional_properties"] or report["dangling_references"] or
                report["status_conflicts"])


def finalize(contract: dict, run: dict, out_dir: str, write: bool = True,
             produced: set | None = None, field_map: dict | None = None) -> tuple[dict, dict]:
    contract = contract or {}
    result, report = build_result(contract, run, field_map)
    raw_internal = run.get("status")
    if raw_internal is not None and raw_internal not in STATUS_VALUES:
        report["status_conflicts"].append({
            "field": "status", "internal_status": raw_internal,
            "reason": "internal run status is outside the supported internal vocabulary (success/partial/blocked/timeout/error)"})
        report["notes"].append("an unknown internal status was not accepted as a completed run")
    # optional external validator when the package is genuinely installed
    report["validator_engine"] = "stdlib-subset"
    try:
        import jsonschema  # type: ignore
        raw = contract.get("raw")
        if isinstance(raw, dict) and isinstance(raw.get("properties"), dict):
            try:
                jsonschema.validate(instance=result, schema=raw)
                report["validator_engine"] = "jsonschema+stdlib-subset"
                report["jsonschema_ok"] = True
            except Exception as exc:
                report["validator_engine"] = "jsonschema+stdlib-subset"
                report["jsonschema_ok"] = False
                report["jsonschema_error"] = str(exc)[:300]
        else:
            report["validator_engine"] = "jsonschema-available-not-applicable"
    except Exception:
        report["full_schema_validated"] = False
    report["dangling_references"] = validate_references(result, out_dir, produced)
    if report.get("jsonschema_ok") is False:
        report["schema_errors"].append({"field": "(root)", "keyword": "jsonschema",
                                        "reason": report.get("jsonschema_error", "jsonschema validation failed")})
    if report["unsupported_constraints"]:
        report["notes"].append("some contract keywords are outside the supported schema subset and were reported, "
                               "not silently treated as validated")
    complete = _verdict_complete(report)
    if report["coverage"]["contract_fields"] == 0:
        complete = False
        report["notes"].append("no output contract was available; completion cannot be claimed")
    if not complete and result.get("status") in (None, "", "success"):
        # never claim success: prefer the contract's failure word when one exists
        status_fields = _contract_status_fields(contract, field_map)
        if status_fields:
            enum = None
            for f in contract.get("fields", []) or []:
                if f.get("name") == status_fields[0]:
                    enum = _enum_of(f)
            mapped, conflict = _map_status("partial", enum)
            if mapped and not conflict:
                result[status_fields[0]] = mapped
            elif "status" in result:
                result["status"] = "partial"
        else:
            result["status"] = "partial"
        report["notes"].append("result state downgraded because the contract is not fully satisfied")
    if contract.get("form") in ("natural_language", "unknown") and not contract.get("fields"):
        report["notes"].append("contract not machine-readable and no structured mapping was supplied; "
                               "result carries only the fields that could be justified")
        if result.get("status") == "success":
            result["status"] = "partial"
    report["verdict"] = "complete" if complete else "partial"
    report["status"] = result.get("status", "partial")
    report["run_notes"] = list(run.get("notes") or [])
    report["case_id_present"] = bool(result.get("case_id")) or any(
        role_of(f.get("name", "")) == "case_id" and result.get(f["name"]) for f in contract.get("fields", []) or [])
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
    ap.add_argument("--field-map", help="JSON file mapping contract field names to semantic roles")
    ap.add_argument("--report")
    args = ap.parse_args(argv)
    with open(args.contract, "r", encoding="utf-8") as fh:
        contract = json.load(fh)
    with open(args.run, "r", encoding="utf-8") as fh:
        run = json.load(fh)
    fmap = None
    if args.field_map:
        with open(args.field_map, "r", encoding="utf-8") as fh:
            fmap = json.load(fh)
    _, report = finalize(contract, run, args.out_dir, field_map=fmap)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if report["verdict"] == "complete" else 6


if __name__ == "__main__":
    raise SystemExit(main())
