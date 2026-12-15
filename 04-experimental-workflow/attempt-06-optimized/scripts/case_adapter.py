#!/usr/bin/env python3
"""case_adapter.py — read whatever the real case input is and adapt to it.

The adapter never assumes a field name. It searches the parsed case for the
concepts it needs (case id, materials, output contract, edit plan) across the
common spellings, records where each value was found, and reports what it could
not resolve. The output contract is interpreted into a field model; if the
contract is not machine-readable the raw text is preserved and the run is
reported as partial instead of inventing fields.
"""
from __future__ import annotations

import json
import os
import re

ID_KEYS = ["case_id", "caseId", "case-id", "id", "task_id", "taskId", "uid"]
MATERIAL_KEYS = ["materials", "material", "files", "inputs", "input_files", "attachments",
                 "assets", "resources", "documents", "artifacts"]
CONTRACT_KEYS = ["output_contract", "outputContract", "output-contract", "contract", "outputs",
                 "expected_output", "result_contract"]
TASK_KEYS = ["task", "instruction", "instructions", "prompt", "description", "question", "brief"]
EDIT_KEYS = ["edit", "edits", "operations", "edit_plan", "modifications", "changes_requested"]
MATERIAL_EXT = (".pdf", ".svg", ".png", ".jpg", ".jpeg", ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl")


def _walk(node, path=""):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")


def find_first(case: dict, keys: list[str]) -> tuple:
    lowered = {k.lower(): k for k in case} if isinstance(case, dict) else {}
    for key in keys:
        if key.lower() in lowered:
            actual = lowered[key.lower()]
            return case[actual], actual
    for path, node in _walk(case):
        leaf = re.split(r"[.\[]", path)[-1].rstrip("]").lower() if path else ""
        if leaf in {k.lower() for k in keys}:
            return node, path
    return None, None


def collect_materials(case: dict) -> tuple[list[str], str | None]:
    """Every string that looks like a material path, with where it was found."""
    found, where = [], None
    for key in MATERIAL_KEYS:
        node, path = find_first(case, [key])
        if node is None:
            continue
        candidates = []

        def harvest(val):
            if isinstance(val, str):
                candidates.append(val)
            elif isinstance(val, dict):
                for k in ("path", "file", "name", "src", "uri"):
                    if isinstance(val.get(k), str):
                        candidates.append(val[k])
            elif isinstance(val, list):
                for v in val:
                    harvest(v)

        harvest(node)
        materials = [c for c in candidates if c.lower().endswith(MATERIAL_EXT)]
        if materials:
            found.extend(materials)
            where = where or path
    # fall back to any extension-bearing string anywhere in the case
    if not found:
        for path, node in _walk(case):
            if isinstance(node, str) and node.lower().endswith(MATERIAL_EXT):
                found.append(node)
                where = where or path
    seen, ordered = set(), []
    for m in found:
        if m not in seen:
            seen.add(m)
            ordered.append(m)
    return ordered, where


def _norm_type(t):
    """JSON Schema allows a list of types; keep the first non-null type."""
    if isinstance(t, list):
        for item in t:
            if isinstance(item, str) and item != "null":
                return item
        return "any"
    return t if isinstance(t, str) else "any"


def interpret_contract(contract) -> dict:
    """Turn an unknown contract object into a field model, or say why not.

    V1.1: the full schematic (enum, nested required keys, item schemas) is kept on
    each field's `schema` so the validator can enforce nested constraints (IA01/IA02).
    """
    model = {"form": "unknown", "fields": [], "required": [], "raw": contract,
             "notes": [], "machine_readable": False}
    if contract is None:
        model["notes"].append("no output_contract found in the case input")
        return model
    if isinstance(contract, str):
        names = re.findall(r"[A-Za-z_][A-Za-z0-9_]{1,40}", contract)
        model.update(form="natural_language", notes=["contract is free text; fields cannot be derived reliably"],
                     candidate_tokens=names[:40])
        return model
    if isinstance(contract, list) and all(isinstance(x, str) for x in contract):
        model.update(form="field_name_list", fields=[{"name": n, "type": "any", "required": True} for n in contract],
                     required=list(contract), machine_readable=True)
        return model
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            req = [r for r in contract.get("required", []) if isinstance(r, str)]
            fields = []
            for name, spec in contract["properties"].items():
                spec = spec if isinstance(spec, dict) else {}
                fld = {"name": name, "type": _norm_type(spec.get("type", "any")),
                       "required": name in req, "schema": spec,
                       "enum": spec.get("enum") if isinstance(spec.get("enum"), list) else None}
                if "const" in spec:
                    fld["const"] = spec["const"]
                fields.append(fld)
            model.update(form="json_schema", fields=fields, required=req, machine_readable=True,
                         schema=contract)
            return model
        for key in ("fields", "required_fields", "output_fields", "columns"):
            node = contract.get(key)
            if isinstance(node, list) and node:
                fields, req = [], []
                for item in node:
                    if isinstance(item, str):
                        fields.append({"name": item, "type": "any", "required": True})
                        req.append(item)
                    elif isinstance(item, dict):
                        name = item.get("name") or item.get("key") or item.get("field")
                        if not name:
                            continue
                        nested = item.get("schema") if isinstance(item.get("schema"), dict) else None
                        if nested is None and (isinstance(item.get("properties"), dict) or isinstance(item.get("items"), dict) or isinstance(item.get("additionalProperties"), (dict, bool))):
                            nested = {k: v for k, v in item.items() if k in (
                                "type", "properties", "required", "items", "enum", "const", "additionalProperties",
                                "minItems", "maxItems", "minProperties", "maxProperties", "minLength", "maxLength",
                                "pattern", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf")}
                        fld = {"name": name, "type": _norm_type(item.get("type", "any")),
                               "required": bool(item.get("required", True)),
                               "schema": nested,
                               "enum": item.get("enum") if isinstance(item.get("enum"), list) else None}
                        if "const" in item:
                            fld["const"] = item["const"]
                        for ck in ("minItems", "maxItems", "minProperties", "maxProperties", "minLength",
                                   "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
                                   "exclusiveMaximum", "multipleOf", "uniqueItems", "additionalProperties"):
                            if ck in item:
                                fld[ck] = item[ck]
                        fields.append(fld)
                        if item.get("required", True):
                            req.append(name)
                if fields:
                    model.update(form=f"field_list:{key}", fields=fields, required=req, machine_readable=True)
                    if isinstance(contract.get("schema"), dict):
                        model["schema"] = contract["schema"]
                    return model
        if all(isinstance(v, (dict, str)) for v in contract.values()) and contract:
            fields = []
            for k, v in contract.items():
                fld = {"name": k, "type": _type_from_spec_value(v),
                       "required": True, "schema": v if isinstance(v, dict) else None,
                       "enum": v.get("enum") if isinstance(v, dict) and isinstance(v.get("enum"), list) else None}
                if isinstance(v, str) and v.strip().lower().endswith("[]"):
                    fld["schema"] = {"type": "array", "items": {"type": _type_from_spec_value(v.strip()[:-2])}}
                if isinstance(v, dict) and "const" in v:
                    fld["const"] = v["const"]
                fields.append(fld)
            model.update(form="property_map", fields=fields, required=[f["name"] for f in fields],
                         machine_readable=True)
            return model
    model["notes"].append("unrecognised contract shape; preserved raw and treated as partial")
    return model


def _type_from_spec_value(v):
    """Property-map values may be a type name ("string", "array", "string[]") or a schema object."""
    if isinstance(v, dict):
        return _norm_type(v.get("type", "any"))
    s = str(v).strip().lower()
    if s.endswith("[]"):
        return "array"
    if s in ("string", "str", "text"):
        return "string"
    if s in ("array", "list", "[]"):
        return "array"
    if s in ("object", "dict", "map"):
        return "object"
    if s in ("integer", "int"):
        return "integer"
    if s in ("number", "float", "double"):
        return "number"
    if s in ("boolean", "bool"):
        return "boolean"
    if s in ("null", "none"):
        return "null"
    if s in ("any", ""):
        return "any"
    return "string"


def safe_join(base: str, rel: str) -> tuple[str | None, str | None]:
    base_abs = os.path.abspath(base)
    target = os.path.abspath(rel if os.path.isabs(rel) else os.path.join(base_abs, rel))
    if os.path.commonpath([base_abs, target]) != base_abs:
        return None, "path escapes the case directory"
    return target, None


def adapt(case_dir: str) -> dict:
    out = {"schema": "sciworkflow/case-adapter/v1", "case_dir": os.path.abspath(case_dir),
           "case_json": None, "task_md": None, "warnings": [], "errors": []}
    case_path = None
    for cand in ("case.json", "input/case.json", "inputs/case.json"):
        p = os.path.join(case_dir, cand)
        if os.path.isfile(p):
            case_path = p
            break
    case = {}
    if case_path:
        try:
            with open(case_path, "r", encoding="utf-8") as fh:
                case = json.load(fh)
            out["case_json"] = {"path": case_path, "keys": sorted(case) if isinstance(case, dict) else "not-an-object"}
        except Exception as exc:
            out["errors"].append({"stage": "case.json", "error": f"{type(exc).__name__}: {exc}"})
    else:
        out["warnings"].append("no case.json found; falling back to task.md and directory scan")

    task_md = None
    for cand in ("task.md", "instruction.md", "README.md"):
        p = os.path.join(case_dir, cand)
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8", errors="replace") as fh:
                task_md = {"path": p, "text": fh.read()}
            break
    out["task_md"] = task_md

    cid, cid_path = find_first(case, ID_KEYS)
    if not isinstance(cid, (str, int)):
        cid, cid_path = None, None
    out["case_id"] = {"value": str(cid) if cid is not None else None, "found_at": cid_path}

    materials, mpath = collect_materials(case)
    task_text = (task_md or {}).get("text", "")
    out["materials"] = {"declared": materials, "found_at": mpath,
                        "task_text_chars": len(task_text)}

    contract, cpath = find_first(case, CONTRACT_KEYS)
    if contract is None and task_text:
        m = re.search(r"output_contract\s*[:：]\s*(\{.*\}|\[.*\])", task_text, re.S)
        if m:
            try:
                contract = json.loads(m.group(1))
                cpath = "task.md:output_contract"
            except json.JSONDecodeError:
                contract = m.group(1)
                cpath = "task.md:output_contract(unparsed)"
    out["output_contract"] = interpret_contract(contract)
    out["output_contract"]["found_at"] = cpath

    edits, epath = find_first(case, EDIT_KEYS)
    if isinstance(edits, dict) and isinstance(edits.get("operations"), list):
        edits = edits["operations"]
    out["edit_plan"] = {"value": edits if isinstance(edits, list) else None, "found_at": epath}

    resolved, missing = [], []
    unresolved_paths = []
    for rel in materials:
        p, err = safe_join(case_dir, rel)
        if err:
            unresolved_paths.append({"declared": rel, "error": err})
        elif p and os.path.isfile(p):
            resolved.append({"declared": rel, "path": p, "bytes": os.path.getsize(p)})
        else:
            missing.append(rel)
    out["materials"]["resolved"] = resolved
    out["materials"]["missing"] = missing
    out["materials"]["rejected"] = unresolved_paths
    if missing:
        out["warnings"].append(f"{len(missing)} declared material(s) not found")
    if not out["output_contract"]["machine_readable"]:
        out["warnings"].append("output_contract is not machine-readable; result will be partial by design")
    out["status"] = "ok" if resolved and out["output_contract"]["machine_readable"] else "partial"
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Adapt to a real case directory.")
    ap.add_argument("--case-dir", required=True)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    rep = adapt(args.case_dir)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
