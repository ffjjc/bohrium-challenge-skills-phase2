"""Adapting our result to a case-supplied output contract.

A case file may state what the run must return. That statement is a requirement,
not a suggestion: the result carries the declared fields, with the declared types,
enum members and nesting -- or the run reports that it could not, and says which
part failed.

Version 1.1.1 closes four defects that a reviewer reproduced directly:

* a contract written as a list of field names was not recognised at all;
* a contract written as ``{"count": "integer"}`` kept a string in ``count`` and
  still returned ``complete``;
* an array's ``items`` schema was never applied, so a wrong object sat inside a
  valid-looking array;
* a status enum that named our own status (``complete``) was not matched, because
  only aliases were consulted, and the field was dropped.

Validation is done with the standard library. JSON Schema keywords this module
does not implement (``$ref``, ``oneOf``, ``allOf``, ...) are reported as an
unsupported keyword and the audit stops claiming strict validation; they are never
silently ignored.
"""
from __future__ import annotations

import json
import os
import re

AUDIT_FILE = "contract_audit.json"

# semantic aliases: a contract field name we do not produce under the same name
ALIASES = {
    "case_id": ("case_id", "caseid", "id", "task_id", "name"),
    "status": ("status", "state", "outcome"),
    "deliverables": ("deliverables", "deliverable", "outputs", "output", "files",
                     "artifacts", "results"),
    "editable_source": ("editable_source", "editable_svg", "editable", "svg",
                        "source_svg", "vector_source", "editable_file"),
    "exports": ("exports", "export", "formats", "rendered"),
    "mapping": ("mapping", "element_mapping", "provenance"),
    "score": ("score", "points", "grade", "evaluation"),
    "notes": ("notes", "note", "comment", "comments", "explanation", "reasoning",
              "summary", "description"),
    "error": ("error", "message", "detail", "reason"),
    "validation": ("validation", "checks", "verification"),
    "sources": ("sources", "source", "inputs", "input", "provenance", "source_data"),
    "preview": ("preview", "previews", "thumbnail", "image"),
    "confidence": ("confidence", "certainty"),
}

MISSING = object()

TYPE_TOKENS = {"object", "array", "string", "number", "integer", "boolean", "null", "any"}
CONTRACT_KEY_HINT = ("contract", "schema", "output", "response", "expect", "required",
                     "deliverable", "result")
SKIP_KEYS = ("input", "inputs", "files", "attachments", "data", "materials", "sources_data")

# keywords this validator implements
SUPPORTED_KEYWORDS = {"type", "properties", "required", "items", "enum",
                      "additionalProperties", "description", "title", "default",
                      "examples", "name"}
UNSUPPORTED_KEYWORDS = {
    "$ref": "no reference resolution: a $ref subtree is not followed",
    "oneOf": "no union semantics: oneOf is not decided",
    "anyOf": "no union semantics: anyOf is not decided",
    "allOf": "no intersection semantics: allOf is not merged",
    "not": "negation is not evaluated",
    "patternProperties": "pattern-keyed properties are not supported",
    "dependencies": "cross-field dependencies are not evaluated",
    "dependentRequired": "cross-field dependencies are not evaluated",
    "if": "conditional schemas are not evaluated",
    "then": "conditional schemas are not evaluated",
    "else": "conditional schemas are not evaluated",
    "$defs": "definitions are not resolved",
    "definitions": "definitions are not resolved",
    "pattern": "string patterns are not evaluated",
    "format": "format assertions are not evaluated",
    "minimum": "numeric bounds are not evaluated",
    "maximum": "numeric bounds are not evaluated",
    "exclusiveMinimum": "numeric bounds are not evaluated",
    "exclusiveMaximum": "numeric bounds are not evaluated",
    "multipleOf": "numeric constraints are not evaluated",
    "minLength": "length constraints are not evaluated",
    "maxLength": "length constraints are not evaluated",
    "minItems": "length constraints are not evaluated",
    "maxItems": "length constraints are not evaluated",
    "uniqueItems": "uniqueness constraints are not evaluated",
}

_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,63}$")
_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_INT = re.compile(r"^[+-]?\d+$")


# ------------------------------------------------------------------ discovery

def _is_field_map(node):
    """{'summary': 'object', 'status': 'string'} is a contract, not data."""
    return bool(node) and all(
        isinstance(k, str) and isinstance(v, str) and v.strip().lower() in TYPE_TOKENS
        for k, v in node.items())


def _is_schema(node):
    if not isinstance(node, dict):
        return False
    if isinstance(node.get("properties"), dict):
        return True
    if _is_field_map(node):
        return True
    return "type" in node and any(k in node for k in ("required", "items", "enum"))


def _is_field_list(node):
    """['case_id', 'status', 'svg'] -- a list of names, not a list of records."""
    if not isinstance(node, list) or not node or len(node) > 60:
        return False
    return all(isinstance(x, str) and _FIELD_NAME.match(x) for x in node)


def _looks_like_field_schema(node):
    """{'case_id': 'string', 'sources': {'type': 'array', ...}} is one object schema.

    Mixed values (a type token here, a nested schema there) are common in real case
    files; without this shape the nested schema would be mistaken for the contract
    itself.
    """
    if not isinstance(node, dict) or not node:
        return False
    nested = 0
    for k, v in node.items():
        if not (isinstance(k, str) and _FIELD_NAME.match(k)):
            return False
        if isinstance(v, str):
            if v.strip().lower() not in TYPE_TOKENS:
                return False
        elif isinstance(v, dict):
            if not ({"type", "properties", "items", "enum", "required"} & set(v)):
                return False
            nested += 1
        else:
            return False
    return True


def find_contract(case):
    """Locate the output contract inside a case file, at any depth."""
    if not isinstance(case, dict):
        return None, {"found": False, "reason": "case is not an object"}

    def hinted(path):
        if not path:
            return False
        tail = [p.lower() for p in path[-2:]]
        return any(any(h in t for h in CONTRACT_KEY_HINT) for t in tail)

    def search(node, path, depth=0):
        if depth > 8:
            return None
        if isinstance(node, dict):
            if hinted(path):
                # one wrapper key holding a real schema ("result": {"properties": ...})
                # describes the same object; descend rather than treat it as a field
                if len(node) == 1:
                    only = next(iter(node.values()))
                    if isinstance(only, dict) and isinstance(only.get("properties"), dict):
                        got = search(only, path + [next(iter(node))], depth + 1)
                        if got:
                            return got
                if _is_schema(node) or _is_field_map(node) or _looks_like_field_schema(node):
                    return node, path, "object"
            for key in sorted(node):
                if key.lower() in SKIP_KEYS:
                    continue
                got = search(node[key], path + [key], depth + 1)
                if got:
                    return got
        elif isinstance(node, list):
            if hinted(path) and _is_field_list(node):
                return node, path, "field_list"
            for i, v in enumerate(node):
                got = search(v, path + ["[%d]" % i], depth + 1)
                if got:
                    return got
        return None

    got = search(case, [])
    if not got:
        return None, {"found": False, "reason": "no contract-like node under a contract-named key"}
    contract, path, kind = got
    loc = ".".join(path)
    if kind == "field_list":
        return contract, {"found": True, "locator": loc, "kind": "field_list",
                          "fields": list(contract)}
    return contract, {"found": True, "locator": loc, "kind": "object", "keys": sorted(contract)}


def normalize(contract):
    """Turn any accepted contract shape into one object schema."""
    if isinstance(contract, list):
        return {"type": "object", "properties": {k: {} for k in contract},
                "required": [k for k in contract if isinstance(k, str)],
                "_kind": "field_list"}
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            schema = dict(contract)
            schema.setdefault("type", "object")
            schema["_kind"] = "json_schema"
            return schema
        if _is_field_map(contract):
            return {"type": "object",
                    "properties": {k: {"type": v.strip().lower()} for k, v in contract.items()},
                    "required": sorted(contract), "_kind": "field_map"}
        if _looks_like_field_schema(contract):
            props = {}
            for k, v in contract.items():
                props[k] = ({"type": v.strip().lower()} if isinstance(v, str) else dict(v))
            return {"type": "object", "properties": props,
                    "required": sorted(contract), "_kind": "field_schema"}
        if "type" in contract and any(k in contract for k in ("required", "items", "enum")):
            schema = dict(contract)
            schema["_kind"] = "schema_root"
            return schema
    return None


def unsupported_keywords(schema, path="", out=None):
    out = out if out is not None else []
    if isinstance(schema, dict):
        for k, v in schema.items():
            if k in UNSUPPORTED_KEYWORDS:
                out.append({"path": path or "<root>", "keyword": k,
                            "consequence": UNSUPPORTED_KEYWORDS[k]})
            if k == "properties" and isinstance(v, dict):
                for name, sub in v.items():
                    unsupported_keywords(sub, "%s.%s" % (path, name) if path else name, out)
            elif k == "items":
                unsupported_keywords(v, path + "[]", out)
    return out


# -------------------------------------------------------------------- lookup

def _lookup(payload, name, depth=3):
    """Find a value for a contract field: exact name, alias, then nested search."""
    if not isinstance(payload, dict):
        return MISSING
    low = name.lower()
    if name in payload:
        return payload[name]
    for k, v in payload.items():
        if k.lower() == low:
            return v
    for alias in ALIASES.get(low, ()):
        for k, v in payload.items():
            if k.lower() == alias:
                return v
    if depth > 0:
        cands = [alias for alias in (low,) + ALIASES.get(low, ())]
        for v in payload.values():
            if isinstance(v, dict):
                got = _lookup(v, name, depth - 1)
                if got is not MISSING:
                    return got
                for alias in cands:
                    for k, vv in v.items():
                        if k.lower() == alias:
                            return vv
    return MISSING


# --------------------------------------------------------------- type checks

def _type_of(value):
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
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _issue(issues, path, kind, expected=None, actual=None, detail=None):
    issues.append({"path": path, "kind": kind, "expected": expected, "actual": actual,
                   "detail": detail})


def convert(value, schema, path, issues, notes=None):
    """Return (ok, value). A wrong type is an issue, never a silent pass-through."""
    notes = notes if notes is not None else []
    typ = schema.get("type")
    if isinstance(typ, list):
        typ = next((t for t in typ if t != "null"), None)
    if typ is None:
        typ = "object" if isinstance(schema.get("properties"), dict) else "any"
    actual = _type_of(value)
    if typ in ("any", None):
        return True, value
    if typ == "null":
        return (True, None) if value is None else (_issue(issues, path, "type", "null", actual),
                                                   None)
    if typ == "string":
        if actual == "string":
            return True, value
        if actual in ("integer", "number"):
            notes.append({"path": path, "coerced": "%s->string" % actual})
            return True, ("%s" % value)
        if actual == "boolean":
            return True, ("true" if value else "false")
        _issue(issues, path, "type", "string", actual, "a container is not a string")
        return False, None
    if typ in ("number", "integer"):
        if actual == "boolean":
            _issue(issues, path, "type", typ, "boolean", "a boolean is not a number")
            return False, None
        if actual in ("integer", "number"):
            if typ == "integer":
                if isinstance(value, float) and not float(value).is_integer():
                    _issue(issues, path, "type", "integer", "non-integral number",
                           "an integer field cannot carry a fraction")
                    return False, None
                return True, int(value)
            return True, float(value)
        if actual == "string" and (_INT.match(value.strip()) if typ == "integer"
                                   else _NUM.match(value.strip())):
            notes.append({"path": path, "coerced": "string->%s" % typ})
            return True, (int(value.strip()) if typ == "integer" else float(value.strip()))
        _issue(issues, path, "type", typ, actual,
               "the value cannot be read as a number" if actual == "string"
               else "a container is not a number")
        return False, None
    if typ == "boolean":
        if actual == "boolean":
            return True, value
        if actual == "string" and value.strip().lower() in ("true", "false"):
            notes.append({"path": path, "coerced": "string->boolean"})
            return True, value.strip().lower() == "true"
        _issue(issues, path, "type", "boolean", actual)
        return False, None
    if typ == "array":
        if actual != "array":
            _issue(issues, path, "type", "array", actual,
                   "a single value is not wrapped into a list")
            return False, None
        item_schema = schema.get("items") or {}
        out, kept, dropped = [], 0, []
        for i, item in enumerate(value):
            if not isinstance(item_schema, dict) or not item_schema:
                out.append(item)
                kept += 1
                continue
            before = len(issues)
            ok, conv = convert(item, item_schema, "%s[%d]" % (path, i), issues, notes)
            if ok and len(issues) == before:
                out.append(conv)
                kept += 1
            else:
                # an element that violates its schema is not written back: keeping it
                # would make the array look complete while one record is wrong
                dropped.append({"index": i, "value_kind": _type_of(item),
                                "issues": [x["path"] for x in issues[before:]][:4]})
        if dropped:
            notes.append({"path": path, "dropped_items": dropped,
                          "why": "an array element that violates the items schema is not written "
                                 "back as if it satisfied it"})
        return (kept > 0 or not value), out
    if typ == "object":
        if actual != "object":
            _issue(issues, path, "type", "object", actual)
            return False, None
        if not isinstance(schema.get("properties"), dict) or not schema.get("properties"):
            # {"type": "object"} with no properties constrains nothing; passing the
            # value through is what the schema says, emptying it would be data loss
            notes.append({"path": path,
                          "passed_through": "object without declared properties",
                          "why": "no property is declared, so nothing can be dropped or "
                                 "type-checked inside this object"})
            return True, value
        ok, built = build_object(value, schema, path, issues, notes)
        return ok, built
    return True, value


def build_object(payload, schema, path, issues, notes, base_status=None):
    """Build one object from a schema. Never invents a value it does not have."""
    props = schema.get("properties") or {}
    required = [r for r in (schema.get("required") or []) if isinstance(r, str)]
    extra_ok = schema.get("additionalProperties", True) is not False
    out = {}
    for name, sub in props.items():
        sub = sub if isinstance(sub, dict) else {}
        full = ("%s.%s" % (path, name)) if path else name
        if name.lower() == "status" and "enum" in sub:
            value = _lookup(payload, name)
            chosen = _status_value(base_status or (value if isinstance(value, str) else "complete"),
                                   sub["enum"], full, issues)
            if chosen is MISSING:
                continue
            out[name] = chosen
            continue
        value = _lookup(payload, name)
        if value is MISSING:
            value = _default(name, sub, payload, base_status, issues, notes)
        if isinstance(value, str) and not value.strip() and name in required:
            _issue(issues, full, "required", sub.get("type", "any"), "empty string",
                   "a required field may not be satisfied by an empty string")
            continue
        if value is MISSING or value is None:
            if name in required:
                _issue(issues, full, "required", sub.get("type", "any"), "absent",
                       "the contract requires this field")
            continue
        ok, conv = convert(value, sub, full, issues, notes)
        if not ok:
            if name in required and not any(i["path"] == full and i["kind"] == "required"
                                            for i in issues):
                _issue(issues, full, "required", sub.get("type", "any"), "rejected",
                       "the value did not satisfy the declared type")
            continue
        enum = sub.get("enum")
        if enum and conv not in enum:
            _issue(issues, full, "enum", list(enum), conv)
            continue
        out[name] = conv
    if not extra_ok:
        for d in sorted(set(out) - set(props)):
            out.pop(d, None)
            notes.append({"path": ("%s.%s" % (path, d)).lstrip("."), "stripped": True,
                          "why": "additionalProperties is false"})
    for r in required:
        if r not in out and not any(i["path"] == (("%s.%s" % (path, r)).lstrip("."))
                                    for i in issues):
            _issue(issues, ("%s.%s" % (path, r)).lstrip("."), "required",
                   (props.get(r) or {}).get("type", "any"), "absent",
                   "the contract requires this field")
    return True, out


def _default(name, sub, payload, base_status, issues, notes):
    """The only values this skill may supply for a field the payload does not name.

    An empty object or list is not supplied: that would look like a satisfied
    structure while saying nothing, so a missing container stays missing.
    """
    low = name.lower()
    if low == "case_id":
        return _lookup(payload, "case_id")
    return MISSING


# ------------------------------------------------------------------- statuses

# only members that mean the same outcome -- a generic 'failed' is allowed only
# for a status that is itself a failure, and the substitution is recorded
STATUS_ALIASES = {
    "complete": ("ok", "success", "succeeded", "passed", "done", "completed", "finished"),
    "partial": ("incomplete", "partly_complete", "partially_complete"),
    "material_missing": ("missing_material", "input_missing", "failed", "error"),
    "invalid_input": ("bad_input", "invalid", "failed", "error"),
    "cannot_judge": ("undetermined", "unknown", "failed"),
    "validation_failed": ("check_failed", "failed", "error"),
    "runtime_failure": ("failed", "error", "crash", "aborted"),
}


def _status_value(base_status, enum, path, issues):
    """The enum member that is true of this run, never a flattering one."""
    members = [v for v in enum if isinstance(v, str)]
    if base_status in members:
        return base_status
    low = {v.lower(): v for v in members}
    if base_status.lower() in low:
        return low[base_status.lower()]
    for alias in STATUS_ALIASES.get(base_status, ()):
        for v in members:
            if v.lower() == alias:
                issues.append({"path": path, "kind": "status_alias", "expected": base_status,
                               "actual": v,
                               "detail": "the enum has no member with this name; %r means the "
                                         "same outcome" % v})
                return v
    issues.append({"path": path, "kind": "enum", "expected": list(enum), "actual": base_status,
                   "detail": "no member of the enum describes this outcome; the field is omitted "
                             "rather than filled with a flattering value"})
    return MISSING


def effective_status(base_status, issues):
    """A run with an unmet requirement is not complete, whatever the payload says."""
    if base_status != "complete":
        return base_status
    kinds = {i["kind"] for i in issues}
    if "required" in kinds:
        return "material_missing"
    if kinds & {"type", "enum", "unsupported"}:
        return "partial"
    return base_status


# -------------------------------------------------------------------- build

def build_result(case_id, contract, payload, locator=None):
    """Return (result, audit). The audit never enters the result object."""
    payload = dict(payload or {})
    if case_id:
        payload["case_id"] = case_id
    base_status = payload.get("status") or "complete"

    audit = {
        "mode": "fallback_minimal",
        "schema_kind": None,
        "validator": "stdlib",
        "jsonschema_available": _jsonschema_available(),
        "strict": False,
        "official_schema_validation": False,
        "official_validation_note": "the contract was interpreted by this skill; the platform "
                                    "published no official validator for it",
        "case_id": case_id,
        "locator": locator,
        "required_missing": [],
        "enum_violations": [],
        "type_issues": [],
        "unsupported_keywords": [],
        "coercions": [],
        "notes": [],
        "status_written": None,
        "base_status": base_status,
        "effective_status": base_status,
        "status_downgraded": False,
        "supported_keywords": sorted(SUPPORTED_KEYWORDS),
        "field_count": 0,
    }

    schema = normalize(contract) if contract else None
    if not schema:
        result = {"status": base_status}
        result.update({k: v for k, v in payload.items() if k != "status"})
        result["case_id"] = case_id or result.get("case_id")
        if contract:
            audit["schema_kind"] = "unrecognised"
            audit["notes"].append({"unrecognised_contract": type(contract).__name__,
                                   "why": "the node is neither an object schema, a field map nor a "
                                          "field list; the payload is returned unchanged and this "
                                          "audit says so"})
        audit["status_written"] = result.get("status")
        return result, audit

    audit["mode"] = schema.get("_kind") or "json_schema"
    audit["schema_kind"] = "object"
    audit["unsupported_keywords"] = unsupported_keywords(schema)
    audit["strict"] = not audit["unsupported_keywords"]
    if audit["unsupported_keywords"]:
        audit["notes"].append({
            "support_boundary": "the following keywords are not implemented; the result is "
                                "checked on the rest of the schema and this audit does not claim "
                                "strict validation",
            "keywords": sorted({u["keyword"] for u in audit["unsupported_keywords"]}),
        })

    issues, notes = [], []
    built = build_object(payload, schema, "", issues, notes, base_status)
    _, result = built
    audit["field_count"] = len(result)

    effective = effective_status(base_status, issues)
    audit["effective_status"] = effective
    audit["status_downgraded"] = effective != base_status
    if effective != base_status and isinstance(schema.get("properties"), dict) \
            and "status" in schema["properties"]:
        # rebuild so the written status is the downgraded one, mapped into the enum
        issues2, notes2 = [], []
        _, result = build_object(dict(payload, status=effective), schema, "", issues2, notes2,
                                 effective)
        issues = issues2 + [i for i in issues if i["kind"] == "required"]
        notes = notes2 + notes
        audit["notes"].append({"status_downgraded_because": sorted({i["kind"] for i in issues2})})

    audit["required_missing"] = list(dict.fromkeys(i["path"] for i in issues
                                                   if i["kind"] == "required"))
    audit["required_details"] = [{"path": i["path"], "expected": i.get("expected"),
                                  "actual": i.get("actual"), "detail": i.get("detail")}
                                 for i in issues if i["kind"] == "required"]
    audit["type_issues"] = [i for i in issues if i["kind"] == "type"]
    audit["enum_violations"] = [i for i in issues if i["kind"] == "enum"]
    audit["status_aliases"] = [i for i in issues if i["kind"] == "status_alias"]
    audit["coercions"] = [n for n in notes if "coerced" in n]
    audit["dropped_items"] = [n for n in notes if "dropped_items" in n]
    audit["stripped"] = [n for n in notes if n.get("stripped")]
    audit["status_written"] = result.get("status")
    audit["final_check"] = validate_against(result, contract)
    if not audit["final_check"]["ok"]:
        audit["notes"].append({"final_check": "the produced result does not satisfy the contract",
                               "issues": audit["final_check"]["issues"][:8]})
    return result, audit


def validate_against(result, contract):
    """Independent re-check of a finished result against the same contract."""
    schema = normalize(contract) if contract else None
    if not schema:
        return {"ok": True, "checked": 0, "issues": [], "note": "no contract to check"}
    issues, notes = [], []
    if schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
        build_object(result, schema, "", issues, notes)
    else:
        convert(result, schema, "", issues, notes)
    return {"ok": not [i for i in issues if i["kind"] in ("type", "enum", "required")],
            "checked": len(schema.get("properties") or {}),
            "issues": issues, "unsupported": unsupported_keywords(schema)}


def reconcile_status(audit, base_status):
    """Kept for callers of the 1.1 API; the value now comes from the same rule."""
    return audit.get("effective_status") or effective_status(
        base_status, audit.get("type_issues", []) + audit.get("enum_violations", []))


def _jsonschema_available():
    try:
        import jsonschema  # noqa: F401
        return True
    except Exception:
        return False


def check_references(result, out_dir):
    """Paths the result claims as deliverables must exist and stay in the output tree."""
    checked, missing, outside, inputs = [], [], [], []

    def walk(node, chain):
        if isinstance(node, str):
            ext = os.path.splitext(node)[1].lower()
            if ext in (".svg", ".png", ".pdf", ".json", ".csv", ".txt", ".md"):
                if any(k in chain for k in ("sources", "source", "inputs", "input", "provenance",
                                            "source_data", "source_manifest")):
                    inputs.append(node)
                    return
                cand = os.path.normpath(node if os.path.isabs(node)
                                        else os.path.join(out_dir, node))
                checked.append(node)
                if not os.path.exists(cand):
                    missing.append(node)
                else:
                    try:
                        base = os.path.abspath(out_dir)
                        if os.path.commonpath([os.path.abspath(cand), base]) != base:
                            outside.append(node)
                    except ValueError:  # different drives on Windows
                        outside.append(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, chain + (k,))
        elif isinstance(node, list):
            for v in node:
                walk(v, chain)

    walk(result, ())
    return {"checked": len(checked), "missing": missing, "outside_output_dir": outside,
            "declared_inputs": inputs,
            "ok": not missing and not outside}


def write_atomic(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, default=str)
        fh.write("\n")
    os.replace(tmp, path)


def write_audit(out_dir, audit):
    write_atomic(os.path.join(out_dir, AUDIT_FILE), audit)
    return os.path.join(out_dir, AUDIT_FILE)
