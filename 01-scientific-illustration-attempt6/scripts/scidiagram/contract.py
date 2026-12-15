"""Input case parsing and result.json assembly.

The official ``output_contract`` schema was not published with this challenge
(``contract_status: unknown``), so the Skill does two things at once:

1. If an output contract *is* present at run time (inside case.json, a sibling
   file, or a fenced JSON block in task.md), parse it, fill every field it
   defines, and verify the referenced paths exist.
2. Always emit the six semantic slots the statement requires - input id, main
   result, evidence/source locations, run status, uncertainty, change records -
   plus artifacts, validation and environment.

The fallback block is labelled ``schema_source: "fallback_semantic_v1"`` so it is
never mistaken for an official schema.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import util

STATUS = ("success", "partial", "insufficient_material", "failed")

_CONTRACT_KEYS = {"output_contract", "outputcontract", "output_schema", "outputs_schema",
                  "required_outputs", "result_contract", "result_schema"}
_ID_KEYS = ["case_id", "caseid", "case", "id", "uuid", "key", "task_id", "instance_id"]


def load_case(input_dir, log=None):
    input_dir = Path(input_dir)
    case = {}
    case_path = None
    for cand in (input_dir / "case.json", input_dir / "input" / "case.json"):
        if cand.exists():
            case_path = cand
            break
    if case_path:
        try:
            case = util.read_json(case_path)
            if not isinstance(case, dict):
                case = {"value": case}
        except Exception as exc:
            case = {"_parse_error": str(exc)}
    task_md = ""
    for cand in (input_dir / "task.md", input_dir / "input" / "task.md"):
        if cand.exists():
            task_md = cand.read_text(encoding="utf-8", errors="replace")
            break
    case_id = None
    for k in _ID_KEYS:
        for kk, vv in case.items():
            if kk.lower() == k and isinstance(vv, (str, int)):
                case_id = str(vv)
                break
        if case_id:
            break
    contract, contract_source = find_contract(case, task_md, input_dir)
    constraints = extract_constraints(case, task_md)
    if log:
        log.event("case", "case loaded", case_id=case_id, contract=bool(contract), materials=len(constraints.get("materials", [])))
    return {
        "case": case,
        "case_path": str(case_path) if case_path else None,
        "case_id": case_id,
        "task_md": task_md,
        "contract": contract,
        "contract_source": contract_source,
        "constraints": constraints,
    }


def find_contract(case, task_md, input_dir):
    # 1) sibling files
    for name in ("output_contract.json", "output-contract.json", "contract.json", "result_schema.json"):
        p = Path(input_dir) / name
        if p.exists():
            try:
                return normalize_contract(util.read_json(p)), str(p)
            except Exception:
                pass
    # 2) inside case.json
    found = _deep_find(case, _CONTRACT_KEYS)
    if found is not None:
        return normalize_contract(found), "case.json"
    # 3) fenced JSON in task.md that mentions output_contract
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", task_md or "", re.S):
        block = m.group(1)
        if "output_contract" in block.lower() or "case_id" in block.lower():
            try:
                return normalize_contract(json.loads(block)), "task.md fenced JSON"
            except Exception:
                continue
    return None, None


def _deep_find(obj, keys, depth=0):
    if depth > 6:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in keys:
                return v
        for v in obj.values():
            r = _deep_find(v, keys, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj[:20]:
            r = _deep_find(v, keys, depth + 1)
            if r is not None:
                return r
    return None


def normalize_contract(raw):
    """Accept JSON-Schema, a field dict, or a field-name list."""
    fields, required = [], []
    if isinstance(raw, dict):
        if isinstance(raw.get("properties"), dict):
            required = [str(x) for x in raw.get("required", [])]
            for name, spec in raw["properties"].items():
                spec = spec if isinstance(spec, dict) else {"type": str(spec)}
                fields.append({"name": str(name), "type": spec.get("type"),
                               "description": spec.get("description", ""),
                               "required": name in required})
        elif isinstance(raw.get("fields"), list):
            for item in raw["fields"]:
                if isinstance(item, str):
                    fields.append({"name": item, "type": None, "description": "", "required": True})
                elif isinstance(item, dict):
                    fields.append({"name": item.get("name"), "type": item.get("type"),
                                   "description": item.get("description", ""),
                                   "required": item.get("required", True)})
        else:
            for name, spec in raw.items():
                if name.startswith("$") or name in ("type", "description", "required", "title"):
                    continue
                if isinstance(spec, dict):
                    fields.append({"name": str(name), "type": spec.get("type"),
                                   "description": spec.get("description", ""),
                                   "required": spec.get("required", True)})
                elif isinstance(spec, str):
                    fields.append({"name": str(name), "type": spec if spec in (
                        "string", "number", "integer", "boolean", "object", "array") else None,
                        "description": "" if spec in ("string", "number", "integer", "boolean", "object", "array") else spec,
                        "required": True})
                else:
                    fields.append({"name": str(name), "type": None, "description": "", "required": True})
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields.append({"name": item, "type": None, "description": "", "required": True})
            elif isinstance(item, dict) and item.get("name"):
                fields.append({"name": item["name"], "type": item.get("type"),
                               "description": item.get("description", ""),
                               "required": item.get("required", True)})
    return {"fields": fields, "raw": raw}


def extract_constraints(case, task_md):
    """Best-effort read of canvas / format / material constraints."""
    c = {"formats": [], "width_mm": None, "height_mm": None, "dpi": None,
         "font": None, "materials": [], "language": None}
    text = json.dumps(case, ensure_ascii=False) + "\n" + (task_md or "")
    for fmt in ("svg", "png", "pdf", "eps", "tiff", "jpg"):
        if re.search(r"\b%s\b" % fmt, text, re.I):
            c["formats"].append(fmt)
    m = re.search(r"(\d{2,3})\s*mm", text)
    if m:
        c["width_mm"] = float(m.group(1))
    m = re.search(r"(\d{3,4})\s*dpi", text, re.I)
    if m:
        c["dpi"] = int(m.group(1))
    if re.search(r"[\u4e00-\u9fff]{4,}", task_md or ""):
        c["language"] = "zh"
    for k in ("materials", "files", "attachments", "sources"):
        v = _deep_find(case, {k})
        if isinstance(v, list):
            c["materials"] = [x for x in v if isinstance(x, str)]
    return c


# --------------------------------------------------------------------------- #
# Result assembly
# --------------------------------------------------------------------------- #

ALIASES = {
    "case_id": ["case_id", "caseid", "case", "id", "task_id", "instance_id"],
    "status": ["status", "run_status", "state", "execution_status"],
    "summary": ["summary", "message", "description", "abstract", "result_summary", "notes"],
    "artifacts": ["artifacts", "outputs", "files", "deliverables", "output_files", "products",
                  "exports", "exported_files", "previews"],
    "sources": ["sources", "evidence", "source_locations", "citations", "provenance", "references"],
    "uncertainty": ["uncertainty", "uncertainties", "caveats", "limitations", "unknowns"],
    "changes": ["changes", "change_log", "edits", "edit_log", "modifications", "diff"],
    "validation": ["validation", "checks", "verification", "qa", "quality"],
    "task_type": ["task_type", "type", "workorder", "task"],
}


def _match_field(name, key):
    n = str(name).lower().replace("-", "_").replace(" ", "_")
    for a in ALIASES.get(key, []):
        if n == a or n.endswith("_" + a) or n.startswith(a + "_"):
            return True
    return False


def _artifact_by_ext(artifacts, ext):
    for a in artifacts:
        if str(a.get("format", "")).lower() == ext or str(a.get("path", "")).lower().endswith("." + ext):
            return a
    return None


STATUS_SYNONYMS = {
    "success": ["success", "ok", "succeeded", "complete", "completed", "done", "pass", "passed"],
    "partial": ["partial", "incomplete", "degraded", "warning", "warnings", "partially_complete"],
    "failed": ["failed", "failure", "error", "errored", "fail"],
}


def _schema_spec(contract, name):
    """Return the raw JSON-Schema fragment for a declared field, if any."""
    raw = (contract or {}).get("raw")
    if isinstance(raw, dict) and isinstance(raw.get("properties"), dict):
        spec = raw["properties"].get(name)
        if isinstance(spec, dict):
            return spec
        if isinstance(spec, str):
            return {"type": spec}
    for f in (contract or {}).get("fields", []):
        if f["name"] == name:
            return {"type": f.get("type")} if f.get("type") else {}
    return {}


def _slot_value(name, base, artifacts):
    val = None
    low = str(name).lower()
    # counters such as n_entities, entity_count, num_relations
    counts = base.get("counts") or {}
    m = re.match(r"^(?:n|num|count|total)_?([a-z_]+)$", low) or re.match(r"^([a-z_]+?)_count$", low)
    if m:
        key = m.group(1).rstrip("s")
        for k, v in counts.items():
            if k.rstrip("s") == key:
                return v
    for key in ALIASES:
        if _match_field(name, key):
            val = base.get(key)
            break
    if val is None:
        low = name.lower()
        for ext in ("svg", "png", "pdf", "eps", "tiff"):
            if low == ext or low.endswith("_" + ext) or low.startswith(ext + "_") or ("." + ext) in low:
                a = _artifact_by_ext(artifacts, ext)
                val = a.get("path") if a else None
                break
    if val is None and name in base:
        val = base[name]
    return val


def _resolve_ref(spec, root):
    """Resolve a local JSON pointer ($ref '#/$defs/x' or '#/definitions/x'); other refs stay as-is."""
    if not isinstance(spec, dict):
        return spec
    ref = spec.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        node = root
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return spec
        if isinstance(node, dict):
            merged = dict(node)
            merged.update({k: v for k, v in spec.items() if k != "$ref"})
            return merged
    return spec


def _merge_allof(spec, root):
    """Merge simple allOf fragments (object properties / required / scalar keywords)."""
    if not isinstance(spec, dict) or not isinstance(spec.get("allOf"), list):
        return spec
    out = {k: v for k, v in spec.items() if k != "allOf"}
    props = dict(out.get("properties") or {})
    req = list(out.get("required") or [])
    for sub in spec["allOf"]:
        r = _resolve_ref(sub, root)
        if not isinstance(r, dict):
            continue
        props.update(r.get("properties") or {})
        for x in r.get("required") or []:
            if x not in req:
                req.append(x)
        for k in ("type", "additionalProperties", "items", "enum", "minimum", "maximum"):
            if k in r and k not in out:
                out[k] = r[k]
        if isinstance(out.get("items"), dict) and isinstance(r.get("items"), dict):
            out["items"] = _merge_allof({"allOf": [out["items"], r["items"]]}, root)
    if props:
        out["properties"] = props
    if req:
        out["required"] = req
    return out


def project_to_schema(value, spec, root=None, depth=0):
    """Project a value onto what the schema declares.

    Nested objects keep only declared properties when additionalProperties is false,
    object arrays are projected item by item, and undeclared keys are dropped instead
    of leaking into a strict contract.  Values are never invented: missing required
    data stays missing and is reported by validation.
    """
    if root is None:
        root = spec
    if depth > 8 or not isinstance(spec, dict):
        return value
    spec = _merge_allof(_resolve_ref(spec, root), root)
    if value is None or not isinstance(spec, dict):
        return value
    if isinstance(value, dict) and (spec.get("properties") is not None or spec.get("type") == "object"
                                    or "additionalProperties" in spec):
        props = spec.get("properties") or {}
        addl = spec.get("additionalProperties")
        out = {}
        for k, v in value.items():
            if k in props:
                out[k] = project_to_schema(v, props[k], root, depth + 1)
            elif addl is False:
                continue
            elif isinstance(addl, dict):
                out[k] = project_to_schema(v, addl, root, depth + 1)
            else:
                out[k] = v
        return out
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        return [project_to_schema(x, spec["items"], root, depth + 1) for x in value]
    return value


def _build_value(name, spec, base, artifacts, depth=0, root=None):
    """Build a value that fits the declared schema fragment."""
    if depth > 4:
        return None
    if root is None:
        root = spec
    spec = _merge_allof(_resolve_ref(spec, root), root)
    typ = spec.get("type")
    if typ == "object" or isinstance(spec.get("properties"), dict):
        props = spec.get("properties") or {}
        out = {}
        for pname, pspec in props.items():
            pspec = pspec if isinstance(pspec, dict) else {"type": str(pspec)}
            v = _build_value(pname, pspec, base, artifacts, depth + 1, root)
            if v is not None:
                out[pname] = v
            elif pname in (spec.get("required") or []):
                return None
        if out:
            return project_to_schema(out, spec, root)
        # nothing could be derived: fall back to a same-named structured value
        existing = _slot_value(name, base, artifacts)
        return project_to_schema(existing, spec, root) if isinstance(existing, dict) else None
    if typ == "array":
        items = spec.get("items") or {}
        items_r = _merge_allof(_resolve_ref(items, root), root) if isinstance(items, dict) else {}
        if _match_field(name, "artifacts"):
            if isinstance(items_r, dict) and (items_r.get("type") == "object" or "properties" in items_r):
                return project_to_schema([dict(a) for a in artifacts], spec, root) or None
            return [a.get("path") for a in artifacts] or None
        v = _slot_value(name, base, artifacts)
        return project_to_schema(v, spec, root) if isinstance(v, list) and v else None
    v = _slot_value(name, base, artifacts)
    return _coerce(v, spec, name)


def _coerce(val, spec, name=""):
    if val is None:
        return None
    typ = spec.get("type")
    enum = spec.get("enum")
    if enum:
        candidates = [str(e).lower() for e in enum]
        for e in enum:
            if str(val).lower() == str(e).lower():
                return e
        if name.lower().endswith("status"):
            for word in STATUS_SYNONYMS.get(str(val).lower(), []):
                if word in candidates:
                    return enum[candidates.index(word)]
        return val
    if typ == "string":
        if isinstance(val, (dict, list)):
            # a schema that asks for a string is not satisfied by dumping a
            # structure into JSON: report the field as unfilled instead
            return None
        return val if isinstance(val, str) else str(val)
    if typ == "integer":
        try:
            return int(val)
        except (TypeError, ValueError):
            return val
    if typ == "number":
        try:
            return float(val)
        except (TypeError, ValueError):
            return val
    if typ == "boolean":
        return bool(val)
    return val


def _type_ok(value, typ):
    if typ is None:
        return True
    if typ == "object":
        return isinstance(value, dict)
    if typ == "array":
        return isinstance(value, list)
    if typ == "string":
        return isinstance(value, str)
    if typ == "boolean":
        return isinstance(value, bool)
    if typ == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if typ == "null":
        return value is None
    return True


def validate_contract(result, contract):
    """Validate the assembled result against the declared schema.

    Uses ``jsonschema`` when importable; otherwise a builtin checker covering
    required / type / enum / items / nested properties / additionalProperties.
    """
    errors, warnings = [], []
    raw = (contract or {}).get("raw")
    if not isinstance(raw, dict) or not raw:
        return {"ok": True, "validator": "none", "errors": [], "warnings": [],
                "note": "no schema-like contract to validate against"}

    try:
        import jsonschema  # type: ignore

        validator = jsonschema.Draft202012Validator(raw)
        for err in sorted(validator.iter_errors(result), key=lambda e: list(e.path)):
            errors.append({"path": "/".join(str(p) for p in err.path) or "(root)", "message": err.message})
        name = "jsonschema"
    except Exception:
        name = "builtin"

        def walk(value, schema, path):
            if not isinstance(schema, dict):
                return
            typ = schema.get("type")
            if typ and not _type_ok(value, typ):
                errors.append({"path": path or "(root)",
                               "message": "expected %s, found %s" % (typ, type(value).__name__)})
                return
            enum = schema.get("enum")
            if enum and value not in enum:
                errors.append({"path": path or "(root)", "message": "value %r not in enum %r" % (value, enum)})
            if isinstance(value, dict):
                props = schema.get("properties") or {}
                for req in schema.get("required") or []:
                    if req not in value:
                        errors.append({"path": (path + "/" + req).strip("/"), "message": "required field missing"})
                if schema.get("additionalProperties") is False:
                    extra = [k for k in value if k not in props]
                    if extra:
                        errors.append({"path": path or "(root)",
                                       "message": "additional properties not allowed: %s" % ", ".join(sorted(extra))})
                for k, v in value.items():
                    if k in props:
                        walk(v, props[k], (path + "/" + k).strip("/"))
                    elif isinstance(schema.get("additionalProperties"), dict):
                        walk(v, schema["additionalProperties"], (path + "/" + k).strip("/"))
            if isinstance(value, list) and isinstance(schema.get("items"), dict):
                for i, item in enumerate(value):
                    walk(item, schema["items"], "%s/%d" % (path, i))
            if isinstance(value, list):
                lo, hi = schema.get("minItems"), schema.get("maxItems")
                if isinstance(lo, int) and len(value) < lo:
                    errors.append({"path": path or "(root)",
                                   "message": "expected at least %d item(s), found %d" % (lo, len(value))})
                if isinstance(hi, int) and len(value) > hi:
                    errors.append({"path": path or "(root)",
                                   "message": "expected at most %d item(s), found %d" % (hi, len(value))})
            if isinstance(value, str):
                lo, hi = schema.get("minLength"), schema.get("maxLength")
                if isinstance(lo, int) and len(value) < lo:
                    errors.append({"path": path or "(root)",
                                   "message": "expected at least %d character(s)" % lo})
                if isinstance(hi, int) and len(value) > hi:
                    errors.append({"path": path or "(root)",
                                   "message": "expected at most %d character(s)" % hi})
            known = {"type", "enum", "properties", "required", "additionalProperties", "items",
                     "minItems", "maxItems", "minLength", "maxLength", "const", "pattern",
                     "minimum", "maximum", "oneOf", "anyOf", "allOf", "$ref", "description",
                     "title", "default", "examples", "$schema", "format"}
            for kw in schema:
                if kw not in known:
                    unverified.append("%s%s" % (path or "(root)", "/" + kw if path else kw))

        unverified = []
        walk(result, raw, "")

    out = {"ok": not errors, "validator": name, "errors": errors[:20], "warnings": warnings,
           "error_count": len(errors)}
    if name == "builtin":
        out["unverified_keywords"] = sorted(set(unverified))
        out["coverage"] = ("builtin checker covers type, required, enum, items, minItems/maxItems, "
                           "minLength/maxLength and additionalProperties; keywords listed in "
                           "unverified_keywords were not evaluated")
    return out


def fill_contract(contract, base, artifacts=None):
    """Fill declared contract fields from the semantic base result."""
    if not contract:
        return {}, []
    artifacts = artifacts if artifacts is not None else base.get("artifacts", [])
    root = (contract or {}).get("raw") if isinstance((contract or {}).get("raw"), dict) else None
    filled, missing = {}, []
    for f in contract["fields"]:
        name = f["name"]
        spec = _schema_spec(contract, name) or {}
        val = _build_value(name, spec, base, artifacts, root=root or spec)
        if val is None and spec.get("type") not in ("object", "array"):
            raw = _slot_value(name, base, artifacts)
            val = _coerce(raw, spec, name) if raw is not None else None
        filled[name] = val
        if val in (None, "", [], {}):
            missing.append({"field": name, "required": bool(f.get("required", True))})
    return filled, missing


ARTIFACT_REF_RE = re.compile(r"[^\s\"']+\.(?:svg|png|pdf|eps|tiff?)\b", re.I)


def collect_artifact_refs(obj, acc=None, depth=0):
    """Recursively collect file references from artifacts / nested contract values."""
    if acc is None:
        acc = []
    if depth > 8 or obj is None:
        return acc
    if isinstance(obj, dict):
        p = obj.get("path")
        if isinstance(p, str) and ARTIFACT_REF_RE.fullmatch(p.strip()):
            acc.append(p.strip())
        for k, v in obj.items():
            if k != "path":
                collect_artifact_refs(v, acc, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            collect_artifact_refs(v, acc, depth + 1)
    elif isinstance(obj, str):
        m = ARTIFACT_REF_RE.fullmatch(obj.strip())
        if m:
            acc.append(obj.strip())
    return acc


def _is_within(path, out_dir):
    """True when path resolves inside out_dir (blocks traversal and absolute escapes)."""
    try:
        p = Path(path)
        if p.is_absolute():
            target = p.resolve()
        else:
            target = (Path(out_dir) / p).resolve()
        base = Path(out_dir).resolve()
        target.relative_to(base)
        return True, target
    except Exception:
        return False, None


def _check_paths(result, out_dir):
    """Every artifact path referenced by the result must exist inside the output dir."""
    if not out_dir:
        return []
    refs = []
    for a in result.get("artifacts", []) or []:
        if isinstance(a, dict) and a.get("path"):
            refs.append(str(a["path"]))
    for f in (result.get("output_contract", {}) or {}).get("fields_filled", {}).values():
        collect_artifact_refs(f, refs)
    # nested contract values projected to the root
    for k, v in result.items():
        if k in ("artifacts", "artifacts_detail", "output_contract"):
            continue
        collect_artifact_refs(v, refs)
    missing = []
    for ref in sorted(set(refs)):
        inside, _ = _is_within(ref, out_dir)
        if not inside:
            missing.append(ref + " (outside output directory)")
            continue
        if not (Path(out_dir) / ref).exists():
            missing.append(ref)
    return missing


def build_result(case_ctx, *, status, status_reason, artifacts, ir=None, validation=None,
                 digest=None, cited_evidence=None, changes=None, uncertainties=None,
                 environment=None, task_type="generate", summary="", extra=None,
                 contract_override=None, out_dir=None):
    contract = contract_override if contract_override is not None else case_ctx.get("contract")
    change_value = changes or []
    if contract:
        change_spec = _schema_spec(contract, "changes") or {}
        if change_spec.get("type") == "array" and isinstance(change_value, dict):
            change_value = [change_value]
        elif change_spec.get("type") == "object" and isinstance(change_value, list):
            change_value = {"operations": change_value}
    base = {
        "case_id": case_ctx.get("case_id"),
        "counts": {
            "entities": len((ir or {}).get("entities") or []),
            "relations": len((ir or {}).get("relations") or []),
            "groups": len((ir or {}).get("groups") or []),
            "datasets": len((ir or {}).get("datasets") or []),
            "evidence": len(cited_evidence or []),
            "findings": len(((validation or {}).get("findings")) or []),
        },
        "status": status,
        "status_reason": status_reason,
        "task_type": task_type,
        "summary": summary,
        "artifacts": artifacts,
        "sources": sources_block(digest, cited_evidence),
        "uncertainty": uncertainties or [],
        "changes": change_value,
        "validation": validation or {},
    }
    filled, missing = fill_contract(contract, base, artifacts=artifacts)
    required_missing = [m for m in missing if m["required"]]

    result = {
        "case_id": case_ctx.get("case_id"),
        "status": status,
        "status_reason": status_reason,
        "task_type": task_type,
        "generated_at": util.now_iso(),
        "summary": summary,
        "artifacts": artifacts,
        "sources": base["sources"],
        "uncertainties": base["uncertainty"],
        "changes": base["changes"],
        "validation": validation or {},
        "environment": environment or {},
        "diagram": {
            "title": (ir or {}).get("title"),
            "entities": len((ir or {}).get("entities", [])),
            "relations": len((ir or {}).get("relations", [])),
            "groups": len((ir or {}).get("groups", [])),
            "datasets": len((ir or {}).get("datasets", [])),
            "export_profile": (ir or {}).get("export_profile", {}),
            "ir_version": (ir or {}).get("ir_version"),
        },
    }

    # contract fields are written where the contract asks for them: at the root
    status_before = result["status"]
    projected = []
    result["artifacts_detail"] = artifacts
    if contract:
        for name, val in filled.items():
            if val is None:
                continue
            spec = _schema_spec(contract, name) or {}
            # keep a richer existing value when it already satisfies the schema
            if name in result and _type_ok(result[name], spec.get("type")) and not spec.get("enum") \
                    and not (spec.get("type") == "array" and isinstance(spec.get("items"), dict)):
                continue
            if name in result and result[name] != val:
                projected.append(name)
            result[name] = val
        if result.get("status") != status_before:
            result["status_semantic"] = status_before

    contract_check = validate_contract(result, contract) if contract else {
        "ok": True, "validator": "none", "errors": [],
        "note": "no output_contract was provided; the fallback semantic block is informational only"}

    # A contract with additionalProperties:false describes the *whole* document.
    # In that case result.json may contain only the declared fields, and the full
    # run report goes to run_report.json next to it.
    raw_schema = (contract or {}).get("raw") or {}
    strict = bool(contract) and raw_schema.get("additionalProperties") is False
    if strict:
        allowed = list((raw_schema.get("properties") or {}).keys())

        def public_view():
            return {k: result[k] for k in allowed if k in result and result[k] is not None}

        public = public_view()
        strict_missing = [{"field": k, "required": True}
                          for k in (raw_schema.get("required") or []) if k not in public]
        contract_check = validate_contract(public, contract)
        required_missing = strict_missing
    path_missing = _check_paths(result, out_dir)
    if path_missing:
        contract_check["errors"].append(
            {"path": "artifacts", "message": "referenced path(s) not found: %s" % ", ".join(path_missing)})
        contract_check["ok"] = False
        contract_check["error_count"] = len(contract_check["errors"])

    if (required_missing or not contract_check["ok"]) and result["status"] == "success":
        result["status"] = "partial"
        reasons = []
        if required_missing:
            reasons.append("output_contract fields left unfilled: " + ", ".join(m["field"] for m in required_missing))
        if not contract_check["ok"]:
            reasons.append("output_contract validation failed: %s"
                           % (contract_check["errors"][0]["message"] if contract_check["errors"] else "unknown"))
        result["status_reason"] = (result["status_reason"] + " | " if result["status_reason"] else "") + "; ".join(reasons)

    if strict:
        # the file is written after the status may have changed, so re-check
        # exactly what will be written, not what was checked before
        final_public = public_view()
        result["__contract_public__"] = final_public
        result["__contract_schema__"] = raw_schema
        result["contract_public_check"] = validate_contract(final_public, contract)

    result["output_contract"] = {
        "schema_source": "case_output_contract" if contract else "fallback_semantic_v1",
        "source": case_ctx.get("contract_source"),
        "fields_filled": filled,
        "unfilled": missing,
        "required_unfilled": required_missing,
        "projected_to_root": sorted(set(filled) - {"status"} | set(projected)) if contract else [],
        "validation": contract_check,
        "paths_checked": len([a for a in artifacts if a.get("path")]),
        "paths_missing": path_missing,
        "note": (None if contract else
                 "No output_contract was present at run time. This block implements the semantic slots the "
                 "statement requires and is not an official schema."),
    }
    if extra:
        for k, v in extra.items():
            result.setdefault(k, v)
    return result


def sources_block(digest, cited=None):
    out = {"materials": [], "evidence": [], "coverage": {}}
    if not digest:
        return out
    for m in digest.get("materials", []):
        out["materials"].append({
            "id": m["id"], "name": m.get("name"), "kind": m.get("kind"),
            "sha256": m.get("sha256"), "bytes": m.get("bytes"),
            "pages": m.get("pages"), "read_ok": m.get("read_ok"),
        })
    cited = set(cited or [])
    by_id = {e["id"]: e for e in digest.get("evidence", [])}
    for evid in sorted(cited):
        e = by_id.get(evid)
        if not e:
            out["evidence"].append({"id": evid, "status": "missing"})
            continue
        out["evidence"].append({
            "id": evid, "material_id": e.get("material_id"), "kind": e.get("kind"),
            "locator": e.get("locator"), "quote": e.get("quote"),
        })
    out["coverage"] = {
        "materials": len(digest.get("materials", [])),
        "evidence_in_digest": digest.get("evidence_count", 0),
        "evidence_cited": len(cited),
        "resolved": sum(1 for x in out["evidence"] if x.get("quote")),
    }
    return out


def verify_written(out_dir, contract=None, semantic_status=None):
    """Re-read result.json from disk and check it as a consumer would."""
    out_dir = Path(out_dir)
    path = out_dir / "result.json"
    report = {"file": str(path.name), "exists": path.exists(), "ok": False, "errors": [],
              "fields": [], "status": None, "semantic_status": semantic_status,
              "checked_at": util.now_iso()}
    if not path.exists():
        report["errors"].append({"path": "", "message": "result.json is missing"})
        return report
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        report["errors"].append({"path": "", "message": "result.json is not valid JSON: %s" % exc})
        return report
    if not isinstance(data, dict):
        report["errors"].append({"path": "", "message": "result.json is not a JSON object"})
        return report
    report["fields"] = sorted(data)
    report["status"] = data.get("status")
    if contract:
        check = validate_contract(data, contract)
        report["ok"] = bool(check.get("ok"))
        report["errors"] = check.get("errors", [])
        report["validator"] = check.get("validator")
        report["unverified"] = check.get("unverified", [])
    else:
        report["ok"] = True
        report["validator"] = "none"
    refs = []
    for key in ("artifacts", "exports", "figure"):
        collect_artifact_refs(data.get(key), refs)
    collect_artifact_refs((data.get("output_contract") or {}).get("fields_filled"), refs)
    missing = []
    for r in sorted(set(refs)):
        inside, _ = _is_within(r, out_dir)
        if not inside:
            missing.append(r + " (outside output directory)")
            continue
        if not (out_dir / r).exists():
            missing.append(r)
    if missing:
        report["ok"] = False
        report["errors"].append({"path": "paths",
                                 "message": "referenced file(s) missing: %s" % ", ".join(missing[:5])})
    if semantic_status and report["status"] and report["status"] != semantic_status:
        report["status_remapped"] = {"written": report["status"], "semantic": semantic_status}
    return report


def finalize(out_dir, contract=None, semantic_status=None):
    """Verify the written result.json and store the check next to it."""
    out_dir = Path(out_dir)
    check = verify_written(out_dir, contract, semantic_status)
    target = out_dir / "run_report.json"
    if not target.exists():
        target = out_dir / "result.json"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return check
    data["result_file_check"] = check
    util.write_json(target, data)
    return check


def write_result(result, out_dir):
    """Write the external result.json and, when the contract is strict, the full report.

    A strict contract (additionalProperties:false) governs what result.json may
    contain; everything else the run knows stays available in run_report.json.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    public = result.get("__contract_public__")
    schema = result.get("__contract_schema__")
    if public is not None:
        public = dict(public)
        # keep the public view in step with the final (possibly downgraded) status
        if "status" in public or "status" in schema.get("properties", {}):
            public["status"] = result.get("status")
        if "status_reason" in schema.get("properties", {}) and result.get("status_reason"):
            public["status_reason"] = result.get("status_reason")
        result["__contract_public__"] = public
        util.write_json(out_dir / "result.json", public)
        report_view = {k: v for k, v in result.items()
                       if k not in ("__contract_public__", "__contract_schema__", "__public__")}
        util.write_json(out_dir / "run_report.json", report_view)
        result["__written__"] = {"file": "result.json", "strict": True,
                                 "fields": sorted(public), "schema": schema}
        result["__public__"] = public
    else:
        util.write_json(out_dir / "result.json", result)
    md = ["# Result: %s" % (result.get("case_id") or "(no case id)"), "",
          "- status: **%s**" % result.get("status"),
          "- reason: %s" % (result.get("status_reason") or "-"),
          "- task: %s" % result.get("task_type"),
          "", "## Artifacts", ""]
    for a in result.get("artifacts_detail") or result.get("artifacts", []):
        if not isinstance(a, dict):
            md.append("- `%s`" % a)
            continue
        md.append("- `%s` - %s%s" % (a.get("path"), a.get("role", ""),
                                     " (%sx%s)" % (a.get("width"), a.get("height")) if a.get("width") else ""))
    md += ["", "## Sources", ""]
    for m in result.get("sources", {}).get("materials", []):
        md.append("- %s `%s` sha256=%s" % (m.get("name"), m.get("kind"), (m.get("sha256") or "")[:16]))
    if result.get("uncertainties"):
        md += ["", "## Uncertainties", ""]
        for u in result["uncertainties"]:
            md.append("- (%s) %s" % (u.get("kind"), u.get("statement")))
    v = result.get("validation") or {}
    if v:
        md += ["", "## Validation", "",
               "- P0/P1/P2: %s/%s/%s" % (v.get("counts", {}).get("P0", "-"),
                                         v.get("counts", {}).get("P1", "-"),
                                         v.get("counts", {}).get("P2", "-"))]
    (out_dir / "result.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return out_dir / "result.json"
