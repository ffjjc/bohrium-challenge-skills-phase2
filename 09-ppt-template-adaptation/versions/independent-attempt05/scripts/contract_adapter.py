"""Contract adapter: map real outputs onto whatever output_contract the case declares.

Three contract shapes are supported and tested:
  json_schema       - {"type": "object", "properties": {...}, "required": [...]}
  instance_template - a sample object whose leaf values are placeholders
  field_list        - [{"name": ..., "type": ..., "required": ...}, ...]

The adapter maps by *meaning* of the leaf name, never by copying the schema back.
If the contract cannot be read, the result says so and stays partial; it never
invents field names and calls them official.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from typing import Dict, List, Optional, Tuple

SEMANTIC = [
    ("case_id", re.compile(r"^(case|task|sample)[_-]?id$")),
    ("deck", re.compile(r"^(deck|pptx|slides?|presentation|main|deliverable)([_-]?(file|path))?$")),
    ("pdf", re.compile(r"^(pdf|render|rendered)([_-]?(file|path))?$")),
    ("previews", re.compile(r"^(previews?|pngs?|images?|page_images?)$")),
    ("evidence", re.compile(r"^(evidence|sources?|mapping|page_evidence|evidence_map|provenance)$")),
    ("page_count", re.compile(r"^(page_?count|pages|slide_?count|n_?slides|num_?pages|total_?pages)$")),
    ("status", re.compile(r"^(status|state|outcome|result_status)$")),
    ("uncertainty", re.compile(r"^(uncertainty|uncertainties|limitations?|open_questions?|risks?)$")),
    ("changes", re.compile(r"^(change_log|changes|modifications|revisions?|version_log|edit_log)$")),
    ("summary", re.compile(r"^(summary|notes?|description|conclusion)$")),
    ("metrics", re.compile(r"^(metrics|statistics|stats|quality)$")),
]


def find_contract(case: object) -> Tuple[Optional[object], Optional[str]]:
    """Depth-first search for an output contract and return (object, dotted path)."""
    if isinstance(case, dict):
        for key, value in case.items():
            if re.sub(r"[_-]", "", key.lower()) in ("outputcontract", "outputscontract"):
                return value, key
        for key, value in case.items():
            found, path = find_contract(value)
            if found is not None:
                return found, "%s.%s" % (key, path)
    elif isinstance(case, list):
        for index, value in enumerate(case):
            found, path = find_contract(value)
            if found is not None:
                return found, "[%d].%s" % (index, path)
    return None, None


def classify(contract: object) -> str:
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            return "json_schema"
        if contract.get("type") == "object" and "properties" not in contract:
            return "json_schema"
        return "instance_template"
    if isinstance(contract, list):
        if contract and all(isinstance(x, dict) and ("name" in x or "field" in x or "key" in x)
                            for x in contract):
            return "field_list"
        return "unknown"
    return "unknown"


def _leaf_type(spec: object) -> str:
    if isinstance(spec, dict):
        t = spec.get("type")
        if isinstance(t, list):
            t = next((x for x in t if x != "null"), None)
        if t in ("string", "number", "integer", "boolean", "array", "object"):
            return t
        return "object" if "properties" in spec else "string"
    return "string"


def _match_semantic(name: str) -> Optional[str]:
    key = name.lower().strip()
    for semantic, pattern in SEMANTIC:
        if pattern.match(key):
            return semantic
    return None


def _value_for(semantic: str, outputs: Dict[str, object], declared: str) -> object:
    raw = outputs.get(semantic)
    if semantic == "case_id":
        return outputs.get("case_id")
    if semantic == "status":
        return outputs.get("status")
    if semantic == "page_count":
        return outputs.get("page_count")
    if semantic in ("deck", "pdf"):
        if declared == "object":
            return {"path": raw} if raw else None
        if declared == "array":
            return [raw] if raw else []
        return raw
    if semantic in ("previews", "evidence", "uncertainty", "changes"):
        if declared == "string":
            return json.dumps(raw, ensure_ascii=False) if raw is not None else None
        return raw if raw is not None else []
    if semantic == "metrics":
        return raw if raw is not None else {}
    if semantic == "summary":
        return raw
    return raw


def _build_schema(contract: dict, outputs: Dict[str, object], base: str,
                  missing: List[str], unmapped: List[str], prefix: str = "") -> Dict[str, object]:
    props = contract.get("properties") or {}
    required = set(contract.get("required") or [])
    result: Dict[str, object] = {}
    for name, spec in props.items():
        declared = _leaf_type(spec)
        if declared == "object" and isinstance(spec.get("properties"), dict):
            nested = _build_schema(spec, outputs, base, missing, unmapped, prefix + name + ".")
            if nested or name in required:
                result[name] = nested
            continue
        semantic = _match_semantic(name)
        if semantic is None:
            if name in required:
                missing.append(prefix + name)
            unmapped.append(prefix + name)
            continue
        value = _value_for(semantic, outputs, declared)
        if value is None or value == [] or value == {}:
            if name in required:
                missing.append(prefix + name)
            continue
        if declared == "string" and semantic in ("deck", "pdf") and isinstance(value, str):
            value = _relative(value, base)
        if declared == "array" and semantic in ("previews", "evidence"):
            value = [_relativize_item(v, base) for v in value]
        result[name] = value
    return result


MISSING = object()


def _build_instance(name: str, spec: object, outputs: Dict[str, object], base: str,
                    missing: List[str], unmapped: List[str]) -> object:
    """Fill a sample object by leaf meaning; unmatched leaves are dropped, not faked."""
    semantic = _match_semantic(name) if name else None
    if semantic is not None:
        declared = "array" if isinstance(spec, list) else ("object" if isinstance(spec, dict) else "string")
        value = _value_for(semantic, outputs, declared)
        if value in (None, [], {}):
            missing.append(name or "<root>")
            return MISSING
        return value
    if isinstance(spec, dict):
        out = {}
        for key, value in spec.items():
            built = _build_instance(key, value, outputs, base, missing, unmapped)
            if built is not MISSING:
                out[key] = built
        return out if out else MISSING
    if isinstance(spec, list):
        items = []
        for item in spec:
            built = _build_instance(name, item, outputs, base, missing, unmapped)
            if built is not MISSING:
                items.append(built)
        return items if items else MISSING
    unmapped.append(name or "<scalar>")
    return MISSING


def _build_field_list(contract: List[dict], outputs: Dict[str, object], base: str,
                      missing: List[str], unmapped: List[str]) -> Dict[str, object]:
    result = {}
    for entry in contract:
        name = entry.get("name") or entry.get("field") or entry.get("key")
        required = bool(entry.get("required"))
        declared = entry.get("type") or "string"
        semantic = _match_semantic(name)
        if semantic is None:
            if required:
                missing.append(name)
            unmapped.append(name)
            continue
        value = _value_for(semantic, outputs, declared)
        if value in (None, [], {}):
            if required:
                missing.append(name)
            continue
        if declared == "string" and isinstance(value, str) and semantic in ("deck", "pdf"):
            value = _relative(value, base)
        result[name] = value
    return result


def _relative(path: str, base: str) -> str:
    try:
        rel = os.path.relpath(path, base)
        return rel.replace("\\", "/")
    except ValueError:
        return path


def _relativize_item(item: object, base: str) -> object:
    if isinstance(item, str):
        return _relative(item, base)
    if isinstance(item, dict):
        return {k: (_relative(v, base) if isinstance(v, str) and os.path.isabs(v) else v)
                for k, v in item.items()}
    return item


TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _type_ok(value: object, declared: object) -> bool:
    if isinstance(declared, list):
        return any(_type_ok(value, item) for item in declared)
    check = TYPE_CHECKS.get(str(declared))
    return check(value) if check else True


def _json_type(value: object) -> str:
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
    return "object"


def validate_schema(payload: object, schema: dict, prefix: str = "") -> List[Dict[str, object]]:
    """Validate a payload against the subset of JSON Schema this adapter emits for.

    Supported: type (including type lists), enum, const, required, nested properties
    and array items. Unknown keywords are ignored rather than guessed at.
    """
    out: List[Dict[str, object]] = []
    if not isinstance(schema, dict):
        return out
    where = prefix.rstrip(".") or "<root>"
    declared = schema.get("type")
    if declared is not None and not _type_ok(payload, declared):
        out.append({"path": where, "code": "type_mismatch",
                    "expected": declared, "actual": _json_type(payload)})
        return out
    if "enum" in schema and payload not in (schema.get("enum") or []):
        out.append({"path": where, "code": "not_in_enum",
                    "expected": schema.get("enum"), "actual": payload})
    if "const" in schema and payload != schema["const"]:
        out.append({"path": where, "code": "const_mismatch",
                    "expected": schema["const"], "actual": payload})
    if isinstance(payload, dict):
        props = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in payload:
                out.append({"path": (prefix + name).rstrip("."), "code": "required_missing"})
        if schema.get("additionalProperties") is False:
            for name in payload:
                if name not in props:
                    out.append({"path": (prefix + name).rstrip("."),
                                "code": "additional_property"})
        for name, sub in props.items():
            if name in payload:
                out.extend(validate_schema(payload[name], sub, prefix + name + "."))
    if isinstance(payload, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(payload):
            out.extend(validate_schema(item, schema["items"], "%s%d." % (prefix, index)))
    return out


def validate_field_list(payload: dict, contract: List[dict]) -> List[Dict[str, object]]:
    out: List[Dict[str, object]] = []
    declared_names = set()
    for entry in contract:
        name = entry.get("name") or entry.get("field") or entry.get("key")
        if not name:
            continue
        declared_names.add(name)
        declared = entry.get("type") or "string"
        if bool(entry.get("required")) and name not in payload:
            out.append({"path": name, "code": "required_missing"})
            continue
        if name not in payload:
            continue
        value = payload[name]
        if not _type_ok(value, declared):
            out.append({"path": name, "code": "type_mismatch", "expected": declared,
                        "actual": _json_type(value)})
        allowed = entry.get("enum") or entry.get("values") or entry.get("choices")
        if isinstance(allowed, list) and value not in allowed:
            out.append({"path": name, "code": "not_in_enum", "expected": allowed,
                        "actual": value})
    return out


def validate_instance(payload: object, template: object, prefix: str = "") -> List[Dict[str, object]]:
    """Check the mapped payload against the declared instance template's value types."""
    out: List[Dict[str, object]] = []
    where = prefix.rstrip(".") or "<root>"
    if isinstance(template, dict):
        if not isinstance(payload, dict):
            out.append({"path": where, "code": "type_mismatch",
                        "expected": "object", "actual": _json_type(payload)})
            return out
        for key, sample in template.items():
            if key in payload:
                out.extend(validate_instance(payload[key], sample, prefix + key + "."))
        return out
    if isinstance(template, list):
        if not isinstance(payload, list):
            out.append({"path": where, "code": "type_mismatch",
                        "expected": "array", "actual": _json_type(payload)})
            return out
        if template:
            for index, item in enumerate(payload):
                out.extend(validate_instance(item, template[0], "%s%d." % (prefix, index)))
        return out
    expected = _json_type(template)
    actual = _json_type(payload)
    if expected in ("integer", "number") and actual in ("integer", "number"):
        return out
    if expected != actual:
        out.append({"path": where, "code": "type_mismatch",
                    "expected": expected, "actual": actual})
    return out


FILE_EXTENSIONS = (".pptx", ".pdf", ".png", ".xlsx")


ARTIFACT_KEYS = ("deck", "pdf", "previews", "preview", "render", "rendered", "artifact",
                 "artifacts", "file", "files", "path", "paths", "output", "outputs")


def validate_files(payload: object, base: str) -> Dict[str, object]:
    """Every artifact path the contract carries must exist next to the result.

    Only artifact references are checked: values under artifact-like keys, absolute paths
    and paths with a directory separator. Bare names used as provenance labels (for
    example the input figure a page cites) are not outputs and are not resolved here.
    """
    checked = 0
    missing: List[str] = []
    violations: List[Dict[str, object]] = []

    def walk(value: object, path: str, key: str) -> None:
        nonlocal checked
        if isinstance(value, dict):
            for sub_key, item in value.items():
                walk(item, path + str(sub_key) + ".", str(sub_key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, "%s%d." % (path, index), key)
        elif isinstance(value, str) and value.lower().endswith(FILE_EXTENSIONS):
            looks_like_path = (key.lower() in ARTIFACT_KEYS or os.path.isabs(value)
                              or "/" in value or "\\" in value)
            if not looks_like_path:
                return
            checked += 1
            candidate = value if os.path.isabs(value) else os.path.join(base, value)
            if not os.path.exists(candidate):
                missing.append(value)
                violations.append({"path": path.rstrip("."), "code": "file_missing",
                                   "value": value})

    walk(payload, "", "")
    return {"checked": checked, "missing": missing, "violations": violations}


def adapt(case_path: str, outputs: Dict[str, object], out_dir: str) -> Dict[str, object]:
    case = {}
    if case_path and os.path.exists(case_path):
        with open(case_path, "r", encoding="utf-8") as handle:
            case = json.load(handle)
    contract, path = find_contract(case)
    base = os.path.abspath(out_dir)
    missing: List[str] = []
    unmapped: List[str] = []
    if contract is None:
        result = {
            "case_id": outputs.get("case_id"),
            "status": outputs.get("status") or "partial",
            "artifacts": {k: _relativize_item(v, base) for k, v in outputs.items()
                          if k in ("deck", "pdf", "previews")},
            "evidence": outputs.get("evidence") or [],
            "uncertainty": outputs.get("uncertainty") or [],
            "change_log": outputs.get("changes") or [],
            "_contract": {"source": "absent",
                          "note": "case.json carried no output_contract; this file is an "
                                  "internal diagnostic shape, not an official schema"},
        }
        return {"result": result, "kind": "absent", "missing": [], "unmapped": [],
                "contract_path": None, "violations": [], "valid": False,
                "injected": [], "conflicts": [],
                "validation": {"checked": False, "valid": False,
                               "reason": "no output_contract declared"}}
    kind = classify(contract)
    if kind == "json_schema":
        payload = _build_schema(contract, outputs, base, missing, unmapped)
    elif kind == "field_list":
        payload = _build_field_list(contract, outputs, base, missing, unmapped)
    elif kind == "instance_template":
        built = _build_instance("", contract, outputs, base, missing, unmapped)
        payload = {} if built is MISSING else built
    else:
        payload = {"_contract": {"source": "unreadable", "path": path}}
        missing.append("<contract>")
    # case_id is required by the challenge itself; keep it even when the contract omits it
    injected: List[str] = []
    conflicts: List[Dict[str, object]] = []
    case_id_names = [name for name in payload if _match_semantic(str(name)) == "case_id"]
    if case_id_names:
        for name in case_id_names:
            payload[name] = outputs.get("case_id")
    elif outputs.get("case_id") is not None:
        payload = {"case_id": outputs.get("case_id"), **payload}
        injected.append("case_id")
        if kind == "json_schema":
            props = contract.get("properties") or {}
            if contract.get("additionalProperties") is False and "case_id" not in props:
                conflicts.append({"code": "case_id_not_in_strict_schema",
                                  "detail": "case_id is required by the challenge while the "
                                            "schema forbids additional properties"})
        elif kind == "field_list":
            names = [e.get("name") for e in contract if isinstance(e, dict)]
            if "case_id" not in names:
                conflicts.append({"code": "case_id_added_by_challenge_rule",
                                  "detail": "field list declares no case_id field"})
    violations: List[Dict[str, object]] = []
    checked = False
    if kind == "json_schema":
        violations = validate_schema(payload, contract)
        checked = True
    elif kind == "field_list":
        violations = validate_field_list(payload, contract)
        checked = True
    elif kind == "instance_template":
        violations = validate_instance(payload, contract)
        checked = True
    file_report = validate_files(payload, base)
    violations = list(violations) + list(file_report["violations"])
    valid = bool(kind != "unknown" and checked and not missing and not unmapped
                 and not violations)
    validation = {"checked": checked, "violations": len(violations), "kind": kind,
                  "valid": valid, "injected": injected, "conflicts": conflicts,
                  "files_checked": file_report["checked"],
                  "files_missing": file_report["missing"],
                  "scope": "types, enums, required, nested properties, array items, "
                           "additionalProperties=false, instance template value types, "
                           "actual file references"}
    if not checked:
        validation["reason"] = "contract shape has no machine-checkable schema"
    return {"result": payload, "kind": kind, "missing": missing, "unmapped": unmapped,
            "contract_path": path, "violations": violations, "validation": validation,
            "valid": valid, "injected": injected, "conflicts": conflicts}


def write_result(payload: Dict[str, object], out_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(out_path)), suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, out_path)


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Adapt outputs to the declared contract")
    parser.add_argument("--case", required=True)
    parser.add_argument("--outputs", required=True, help="json file with internal outputs")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    outputs = json.load(open(args.outputs, encoding="utf-8"))
    adapted = adapt(args.case, outputs, args.out_dir)
    write_result(adapted["result"], args.out)
    print(json.dumps({"kind": adapted["kind"], "missing": adapted["missing"],
                      "unmapped": adapted["unmapped"], "valid": adapted.get("valid"),
                      "violations": adapted.get("violations")}, ensure_ascii=False))
    return 0
