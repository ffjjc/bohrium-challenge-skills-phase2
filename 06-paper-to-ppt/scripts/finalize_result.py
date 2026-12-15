"""Assemble result.json from the real contract and the produced artifacts.

The contract is data: field names, nesting, declared types, array item types
and file references are read from case_contract.json. No schema of its own is
imposed. Without a contract the run is written as an explicitly labelled local
partial result and the process exits non-zero: a missing contract is never
reported as success.
"""

import argparse
import hashlib
import json
import os
import re
import sys

ALIASES = {
    "state": "status",
    "open_issues": "uncertainty",
    "slide_index": "slides",
    "index": "slides",
    "presentation": "deck.pptx",
    "rendered_pdf": "deck.pdf",
    "slide_evidence_map": "evidence_map.json",
    "provenance": "provenance",
}
ITEM_ALIASES = {
    "no": "slide_no", "slide": "slide_no", "number": "slide_no",
    "claim": "claim", "evidence": "evidence_ids", "evidences": "evidence_ids",
    "locator": "source_locator", "source": "source_locator",
    "title": "title",
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def data_get(key, data):
    if key in data:
        return data[key]
    alt = ALIASES.get(key, key)
    if alt in data:
        return data[alt]
    return None


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


UNSUPPORTED_KEYS = {"$ref", "oneOf", "anyOf", "allOf", "not", "patternProperties",
                    "dependentSchemas", "if", "then", "else", "prefixItems", "contains",
                    "propertyNames", "unevaluatedProperties", "dependencies"}
KNOWN_TYPES = {"string", "str", "integer", "number", "boolean", "array", "object", "dict", "file", "null"}


def type_ok(v, typ):
    if typ in ("string", "str"):
        return isinstance(v, str)
    if typ == "integer":
        return is_int(v)
    if typ == "number":
        return (isinstance(v, (int, float)) and not isinstance(v, bool))
    if typ == "boolean":
        return isinstance(v, bool)
    if typ == "null":
        return v is None
    if typ == "array":
        return isinstance(v, list)
    if typ in ("object", "dict"):
        return isinstance(v, dict)
    if typ.startswith("array<") and typ.endswith(">"):
        inner = typ[6:-1]
        return isinstance(v, list) and all(type_ok(x, inner) for x in v)
    return None


def spec_type(spec):
    if isinstance(spec, str):
        return spec if spec in KNOWN_TYPES or spec.startswith("array<") else "literal"
    if isinstance(spec, dict):
        return spec.get("type", "file" if "file" in spec else ("object" if spec else "literal"))
    return "literal"


def scan_spec(spec, path, issues):
    """Flag JSON Schema constructs this finalizer cannot verify honestly."""
    if isinstance(spec, list):
        for i, x in enumerate(spec):
            scan_spec(x, "%s[%d]" % (path, i), issues)
        return
    if not isinstance(spec, dict):
        return
    for k, v in spec.items():
        p = "%s.%s" % (path, k) if path else k
        if k in UNSUPPORTED_KEYS:
            issues.append({"level": "P0", "code": "unsupported_contract_structure",
                           "detail": "%s uses %s" % (p, k)})
        if k == "additionalProperties" and not isinstance(v, bool):
            issues.append({"level": "P0", "code": "unsupported_contract_structure",
                           "detail": "%s uses a schema-valued additionalProperties" % p})
        if k == "required" and isinstance(v, list):
            issues.append({"level": "P0", "code": "unsupported_contract_structure",
                           "detail": "%s uses JSON-Schema required arrays" % p})
        if k == "items" and isinstance(v, list):
            issues.append({"level": "P0", "code": "unsupported_contract_structure",
                           "detail": "%s uses tuple items" % p})
        if k not in ("enum", "required") and isinstance(v, (dict, list)):
            scan_spec(v, p, issues)
        typ = v if isinstance(v, str) else None
        if k in ("type",) and isinstance(v, str) and v not in KNOWN_TYPES and not v.startswith("array<"):
            issues.append({"level": "P0", "code": "unknown_declared_type",
                           "detail": "%s: %s" % (p, v)})


def check_enums(spec, value, path, issues):
    if isinstance(spec, str):
        if spec in KNOWN_TYPES or spec.startswith("array<"):
            return
        if value != spec and value is not None:
            issues.append({"level": "P0", "code": "literal_mismatch",
                           "detail": "%s expected literal %r got %r" % (path, spec, value)})
        return
    if not isinstance(spec, dict):
        return
    if "enum" in spec and isinstance(spec["enum"], list) and value is not None:
        if value not in spec["enum"]:
            issues.append({"level": "P0", "code": "enum_violation",
                           "detail": "%s=%r not in %s" % (path, value, spec["enum"])})
    typ = spec.get("type", "object" if spec else None)
    if typ == "array" and isinstance(value, list):
        item_spec = spec.get("item", spec.get("items"))
        if isinstance(item_spec, (dict, str)):
            for i, row in enumerate(value):
                check_enums(item_spec, row, "%s[%d]" % (path, i), issues)
        elif isinstance(item_spec, list) and item_spec:
            # list-style item specs only name fields; no per-field schema to walk
            pass
        return
    if typ == "file":
        return
    if isinstance(value, dict):
        if isinstance(spec.get("item"), dict):
            return
        for k, vspec in spec.items():
            if k in ("raw_keys", "required", "additionalProperties", "type", "enum"):
                continue
            if isinstance(vspec, (dict, str, list)) and k in value:
                check_enums(vspec, value.get(k), "%s.%s" % (path, k) if path else k, issues)


def fspec_of(item_spec, field, row):
    """Spec for a field of a list-style item spec is just its declared type name."""
    return field and (item_spec_field_type(field, item_spec, row))


def item_spec_field_type(field, item_spec, row):
    # list-style item specs only name fields; the value's own type is checked
    # when it is scalar/array, and nested enum validation is not declared there.
    return "string" if isinstance(row.get(field), str) else ("array" if isinstance(row.get(field), list) else "string")


def find_artifact(artifacts, name, ext=None):
    if name and (os.path.isabs(name) or ".." in name.replace("\\", "/").split("/")):
        return None
    base = os.path.realpath(artifacts)
    candidates = []
    for cand in (name, os.path.basename(name)):
        candidates.append(os.path.normpath(os.path.join(artifacts, cand)))
    for root, dirs, files in os.walk(artifacts):
        # never follow a symlink/junction out of the artifact directory
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for f in files:
            if name and f == os.path.basename(name):
                candidates.append(os.path.join(root, f))
    for p in candidates:
        if not p:
            continue
        real = os.path.realpath(p)
        try:
            inside = os.path.commonpath([real, base]) == base
        except ValueError:
            inside = False
        if not inside or real == base:
            return None
        if os.path.islink(p) or os.path.islink(os.path.dirname(p)):
            return None
        if os.path.isfile(real):
            return real
    if ext:
        for f in os.listdir(artifacts):
            p = os.path.join(artifacts, f)
            if os.path.islink(p):
                continue
            if f.lower().endswith(ext) and os.path.isfile(p):
                real = os.path.realpath(p)
                if os.path.commonpath([real, base]) == base:
                    return real
    return None


def validate_item(row, spec, key, issues, prefix):
    """Validate every element of an array against the declared item type."""
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        return
    typ = spec.get("type", "object")
    if typ == "object" or (typ is None and spec):
        for field, fspec in spec.items():
            if field in ("raw_keys",):
                continue
            if isinstance(fspec, dict):
                ftyp = fspec.get("type")
            else:
                ftyp = fspec
            if fspec in ("array",) or (isinstance(fspec, dict) and fspec.get("type") == "array" and "item" in fspec):
                pass
            if field not in row:
                issues.append({"level": "P0", "code": "array_item_field_missing",
                               "detail": "%s[%s].%s" % (prefix, key, field)})
                continue
            v = row[field]
            if fspec == "array" or (isinstance(fspec, dict) and fspec.get("type") == "array" and "item" not in fspec):
                if not isinstance(v, list):
                    issues.append({"level": "P0", "code": "array_item_type_mismatch",
                                   "detail": "%s.%s expected array got %s" % (prefix, field, type(v).__name__)})
            elif isinstance(ftyp, str) and not type_ok(v, ftyp):
                issues.append({"level": "P0", "code": "array_item_type_mismatch",
                               "detail": "%s.%s expected %s got %r" % (prefix, field, ftyp, v)})
        return
    if isinstance(typ, str) and not type_ok(row, typ):
        issues.append({"level": "P0", "code": "array_item_type_mismatch",
                       "detail": "%s expected %s got %s" % (prefix, typ, type(row).__name__)})


def build_value(spec, key, artifacts, data, issues, parent=None):
    """Return a value for one contract field."""
    src = parent if isinstance(parent, dict) else data
    if isinstance(spec, str):
        if spec in KNOWN_TYPES or spec.startswith("array<"):
            spec = {"type": spec}
        elif re.match(r"^[A-Za-z_]+$", spec):
            issues.append({"level": "P0", "code": "unknown_declared_type",
                           "detail": "%s:%s" % (key, spec)})
            return None
        else:
            return spec  # literal constant such as a schema id
    if not isinstance(spec, dict):
        issues.append({"level": "P2", "code": "contract_field_unreadable", "detail": key})
        return None
    typ = spec.get("type")
    if typ == "file" or (typ is None and "file" in spec):
        name = spec.get("path") or spec.get("file") or key
        path = find_artifact(artifacts, name)
        if not path:
            issues.append({"level": "P0", "code": "missing_artifact", "detail": "%s -> %s" % (key, name)})
            return None
        rel = os.path.relpath(path, artifacts).replace("\\", "/")
        if rel.startswith("..") or os.path.isabs(rel):
            issues.append({"level": "P0", "code": "artifact_path_escape", "detail": "%s -> %s" % (key, rel)})
            return None
        return {"path": rel, "exists": True,
                "size_bytes": os.path.getsize(path), "sha256": sha256(path)}
    if typ == "array":
        val = data_get(key, src)
        if val is None:
            for alt in ("slides", "slide_index", "provenance", "open_issues", "uncertainty"):
                if key in alt or alt in key:
                    val = src.get(alt)
                    break
        if val is None:
            issues.append({"level": "P1", "code": "array_value_missing", "detail": key})
            return []
        if not isinstance(val, list):
            issues.append({"level": "P0", "code": "type_mismatch",
                           "detail": "%s expected array got %s" % (key, type(val).__name__)})
            return []
        item_spec = spec.get("item", spec.get("items"))
        if isinstance(item_spec, str):
            if item_spec not in KNOWN_TYPES and not item_spec.startswith("array<"):
                issues.append({"level": "P0", "code": "unknown_declared_type",
                               "detail": "%s.item:%s" % (key, item_spec)})
            else:
                for i, x in enumerate(val):
                    if not type_ok(x, item_spec):
                        issues.append({"level": "P0", "code": "array_item_type_mismatch",
                                       "detail": "%s[%d] expected %s got %s" % (key, i, item_spec, type(x).__name__)})
        elif isinstance(item_spec, dict):
            mapped_rows = []
            for i, row in enumerate(val):
                if not isinstance(row, dict):
                    issues.append({"level": "P0", "code": "array_item_type_mismatch",
                                   "detail": "%s[%d] expected object got %s" % (key, i, type(row).__name__)})
                    continue
                mapped = {}
                for field in item_spec:
                    src = ITEM_ALIASES.get(field, field)
                    if src not in row or row.get(src) is None:
                        issues.append({"level": "P0", "code": "array_item_field_missing",
                                       "detail": "%s[%d].%s" % (key, i, field)})
                    mapped[field] = row.get(src)
                validate_item(mapped, item_spec, key, issues, "%s[%d]" % (key, i))
                mapped_rows.append(mapped)
            val = mapped_rows if mapped_rows else val
        elif isinstance(item_spec, list) and val:
            converted = []
            for i, row in enumerate(val):
                if not isinstance(row, dict):
                    issues.append({"level": "P0", "code": "array_item_type_mismatch",
                                   "detail": "%s[%d] expected object got %s" % (key, i, type(row).__name__)})
                    converted.append(row)
                    continue
                out = {}
                for field in item_spec:
                    src = ITEM_ALIASES.get(field, field)
                    out[field] = row.get(src)
                    if out[field] is None:
                        issues.append({"level": "P0", "code": "array_item_field_missing",
                                       "detail": "%s[%d].%s" % (key, i, field)})
                converted.append(out)
            val = converted
        elif isinstance(item_spec, list) and not val:
            issues.append({"level": "P1", "code": "required_field_empty", "detail": key})
        return val
    if typ in ("string", "number", "integer", "boolean"):
        v = data_get(key, src)
        if v is None:
            issues.append({"level": "P1", "code": "scalar_value_missing", "detail": key})
            return None
        if not type_ok(v, typ):
            issues.append({"level": "P0", "code": "type_mismatch",
                           "detail": "%s expected %s got %s (%r)" % (key, typ, type(v).__name__, v)})
            return None
        return v
    if typ in (None, "object", "dict"):
        out = {}
        sub = src.get(key) if isinstance(src, dict) else None
        sub = sub if isinstance(sub, dict) else {}
        for k, v in spec.items():
            if k in ("raw_keys", "required", "additionalProperties", "type"):
                continue
            out[k] = build_value(v, k, artifacts, data, issues, parent=sub)
        return out
    issues.append({"level": "P0", "code": "unknown_declared_type", "detail": "%s:%s" % (key, typ)})
    return None


def write_audit(out, audit):
    base = os.path.splitext(out)[0]
    with open(base + ".audit.json", "w", encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False, indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case-contract", required=True)
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--data", required=True, help="json with slides/uncertainty/changes/status")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    cc = json.load(open(args.case_contract, encoding="utf-8"))
    data = json.load(open(args.data, encoding="utf-8"))
    contract = cc.get("contract_raw")
    issues = []

    if not contract:
        issues.append({"level": "P0", "code": "contract_missing",
                       "detail": "case.json has no output_contract; no official shape can be verified"})
        status = data.get("status", "partial")
        if status == "success":
            status = "partial"
        result = {
            "case_id": data.get("case_id"),
            "status": status,
            "note": "No output_contract was found in case.json. This is a local partial result, "
                    "not a validated official contract response.",
            "artifacts": {k: v for k, v in data.get("artifacts", {}).items()},
            "slides": data.get("slides", []),
            "uncertainty": data.get("uncertainty", []),
            "changes": data.get("changes", []),
        }
    else:
        scan_spec(contract, "", issues)
        result = {}
        META = {"additionalProperties", "required", "$schema", "$id", "$defs", "definitions",
                "title", "description", "type"}
        for key, spec in contract.items():
            if key in META:
                continue
            result[key] = build_value(spec, key, args.artifacts, data, issues)
        check_enums({k: v for k, v in contract.items() if k not in META}, result, "", issues)
        strict = contract.get("additionalProperties") is False
        if "case_id" not in result and not strict:
            result["case_id"] = data.get("case_id") or cc.get("concepts", {}).get("case_id", [{}])[0].get("preview")
        elif isinstance(result.get("case_id"), str) and data.get("case_id") and result["case_id"] != data["case_id"]:
            issues.append({"level": "P0", "code": "case_id_mismatch",
                           "detail": "%r != %r" % (result["case_id"], data["case_id"])})
        for key, spec in contract.items():
            if key in META:
                continue
            if isinstance(spec, dict) and spec.get("required"):
                if result.get(key) is None:
                    issues.append({"level": "P0", "code": "required_field_missing", "detail": key})
                elif result.get(key) in ([], {}):
                    issues.append({"level": "P1", "code": "required_field_empty", "detail": key})
        keys = set(contract)
        if not strict:
            if "status" not in keys and "state" not in keys:
                result["status"] = data.get("status", "partial")
            if "uncertainty" not in keys and "open_issues" not in keys:
                result["uncertainty"] = data.get("uncertainty", [])
            if "changes" not in keys:
                result["changes"] = data.get("changes", [])

    p0 = [i for i in issues if i["level"] == "P0"]
    status_key = "status" if "status" in result else ("state" if "state" in result else None)
    if p0 and status_key:
        spec = contract.get(status_key) if isinstance(contract, dict) else None
        enum = spec.get("enum") if isinstance(spec, dict) and isinstance(spec.get("enum"), list) else None
        cur = result.get(status_key)
        if enum:
            if cur not in enum or cur in ("success", "pass"):
                target = None
                for cand in ("partial", "failed", "fail", "unverified", "error"):
                    if cand in enum:
                        target = cand
                        break
                if target is not None:
                    result[status_key] = target
                else:
                    issues.append({"level": "P0", "code": "status_enum_cannot_express_failure",
                                   "detail": "enum=%s current=%r" % (enum, cur)})
        elif cur == "success":
            result[status_key] = "partial"
    audit = {"issues": issues, "p0": len(p0), "p1": len([i for i in issues if i["level"] == "P1"]),
             "contract_path": cc.get("contract_path"),
             "contract_status": "resolved" if contract else "missing",
             "artifact_hashes": {k: v.get("sha256") for k, v in
                                 (result.get("artifacts") or {}).items() if isinstance(v, dict)}}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    write_audit(args.out, audit)
    print(json.dumps({"status": result.get("status"), "contract_status": audit["contract_status"],
                      "p0": len(p0), "p1": audit["p1"], "fields": len([k for k in result if not k.startswith("_")])},
                     ensure_ascii=False))
    sys.exit(0 if not p0 else 1)


if __name__ == "__main__":
    main()
