"""Case contract adapter.

The official output contract is only available at run time and its shape is not
published. This module therefore *discovers* the contract instead of assuming a
schema: it recognises several plausible contract encodings, normalises them into
field specifications, and reports anything it cannot resolve. Nothing here
invents an official field name.
"""
from __future__ import annotations

import copy
import json
import os
import re

FILE_SUFFIXES = (".pdf", ".pptx", ".ppt", ".docx", ".md", ".txt", ".csv", ".tsv", ".json", ".xlsx", ".png", ".jpg", ".jpeg", ".svg")

PATH_KEYS = {
    "paper": ("paper", "paper_path", "paper_paths", "pdf", "pdf_path", "pdfs", "source_pdf", "article",
              "manuscript", "input_pdf", "documents", "material", "materials", "material_path", "source_material"),
    "template": ("template", "template_path", "template_pptx", "master_template", "slide_template", "templates",
                 "target_template", "target_template_path", "template_deck"),
    "deck": ("deck", "deck_path", "initial_deck", "starting_deck", "pptx", "pptx_path", "presentation",
             "input_pptx", "decks", "starting_deck_path", "editing_deck", "source_deck", "adapt_deck", "input_deck"),
    "data": ("data", "data_path", "data_paths", "data_table", "data_tables", "table", "tables", "dataset",
             "datasets", "figure_data", "measurements", "chart_data"),
    "figure": ("figure", "figure_path", "figure_paths", "figures", "figure_files", "image", "image_path",
               "image_paths", "images", "figures_dir", "image_dir"),
    "outline": ("outline", "outline_path", "notes", "brief", "source_text", "outline_file"),
}

# Sidecar documents the official runtime may place next to case.json. They are read when present
# and only contribute material paths and requirements; nothing is required to exist.
SIDECAR_NAMES = ("material.json", "slide-workorder.json", "workorder.json")
SIDECAR_DIRS = ("", "artifacts", "artifacts/slide-workorder", "input")

REQ_KEYS = {
    "audience": ("audience", "target_audience", "for_audience"),
    "duration_min": ("duration_min", "duration_minutes", "talk_minutes", "time_minutes", "duration"),
    "slide_count": ("slide_count", "slides", "num_slides", "n_slides", "page_count"),
    "language": ("language", "lang", "output_language"),
    "topic": ("topic", "title", "subject"),
    "instruction": ("instruction", "request", "task", "prompt", "edit_request", "change_request"),
    "focus": ("focus", "emphasis", "key_message"),
}

ALIASES = {
    "case_id": ("case_id", "caseid", "id", "case"),
    "status": ("status", "run_status", "state", "outcome"),
    "summary": ("summary", "main_result", "result", "abstract", "overview"),
    "slides": ("slides", "slide_plan", "pages", "deck_plan", "slideplan"),
    "evidence": ("evidence", "evidence_map", "sources", "provenance", "citations", "evidence_ledger"),
    "changes": ("changes", "change_log", "modifications", "edits"),
    "uncertainty": ("uncertainty", "uncertainties", "limitations", "limits", "caveats"),
    "validation": ("validation", "validation_report", "checks", "qa"),
    "artifacts": ("artifacts", "outputs", "files", "deliverables", "products"),
    "version": ("version", "version_record", "versioning"),
    "metrics": ("metrics", "statistics", "stats", "measurements"),
    "mode": ("mode", "task_mode", "operation"),
    "renderer": ("renderer", "render", "render_info"),
    "notes": ("notes", "speaker_notes", "script"),
    "template": ("template", "template_info", "template_used"),
    # names used by the official public interface example (interface-example output_contract)
    "editable_source": ("editable_source", "editable_artifact", "editable_pptx", "source_artifact", "editable_file"),
    "export_artifact": ("export_artifact", "export", "exported_artifact", "render_artifact", "pdf_artifact", "export_file"),
    "content_map": ("content_map", "claim_map", "claim_source_map", "slide_claim_map", "content_mapping", "page_map"),
    "compliance_checks": ("compliance_checks", "compliance", "contract_checks", "checks_summary", "template_checks"),
    "exceptions": ("exceptions", "exception_list", "residual_issues", "unresolved_items", "open_issues"),
}

TYPE_WORDS = {
    "string": "string", "str": "string", "text": "string",
    "number": "number", "float": "number", "double": "number",
    "integer": "integer", "int": "integer",
    "boolean": "boolean", "bool": "boolean",
    "array": "array", "list": "array", "sequence": "array",
    "object": "object", "dict": "object", "map": "object",
    "null": "null", "any": "any",
}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


class FieldSpec:
    __slots__ = ("name", "path", "type", "required", "description", "enum", "items_type", "source_index",
                 "sub_required")

    def __init__(self, name, path=None, type="any", required=False, description=None, enum=None, items_type=None, source_index=None,
                 sub_required=None):
        self.name = name
        self.path = path or name
        self.type = TYPE_WORDS.get(str(type).lower(), type if type in TYPE_WORDS.values() else "any")
        self.required = bool(required)
        self.description = description
        self.enum = enum
        self.items_type = items_type
        self.source_index = source_index
        self.sub_required = list(sub_required or [])

    def as_dict(self):
        return {"name": self.name, "path": self.path, "type": self.type, "required": self.required,
                "description": self.description, "enum": self.enum, "items_type": self.items_type,
                "sub_required": self.sub_required}


def _sub_required(spec):
    """Required keys declared inside a nested object or inside an array's item object."""
    out = []
    if not isinstance(spec, dict):
        return out
    for node in (spec, spec.get("items") if isinstance(spec.get("items"), dict) else None):
        if not isinstance(node, dict):
            continue
        props = node.get("properties") or node.get("fields")
        if isinstance(props, dict) and props:
            req = node.get("required")
            if isinstance(req, list):
                out.extend([r for r in req if isinstance(r, str)])
            elif isinstance(node.get("required_fields"), list):
                out.extend([r for r in node["required_fields"] if isinstance(r, str)])
    return sorted(set(out))


def _mk(name, spec, required_default=False, idx=None):
    if isinstance(spec, str):
        return FieldSpec(name, type=spec, required=required_default, source_index=idx)
    if isinstance(spec, dict):
        t = spec.get("type") or spec.get("datatype") or "any"
        items = spec.get("items")
        items_type = items.get("type") if isinstance(items, dict) else (items if isinstance(items, str) else None)
        return FieldSpec(
            name,
            path=spec.get("path") or spec.get("key") or name,
            type=t,
            required=bool(spec.get("required", required_default)),
            description=spec.get("description") or spec.get("desc") or spec.get("doc"),
            enum=spec.get("enum") or spec.get("allowed"),
            items_type=TYPE_WORDS.get(str(items_type).lower(), items_type) if items_type else None,
            source_index=idx,
            sub_required=_sub_required(spec),
        )
    return FieldSpec(name, required=required_default, source_index=idx)


def normalize_output_contract(contract):
    """Return (fields, mode, raw_shape_note). mode in {declared, absent, opaque}."""
    if contract is None:
        return [], "absent", "case.json carries no output_contract"
    if isinstance(contract, list):
        fields = []
        for i, item in enumerate(contract):
            if isinstance(item, str):
                fields.append(FieldSpec(item, required=True, source_index=i))
            elif isinstance(item, dict):
                nm = item.get("name") or item.get("field") or item.get("id")
                if not nm:
                    return [], "opaque", "list entry without a field name at index %d" % i
                fields.append(_mk(nm, item, required_default=bool(item.get("required")), idx=i))
        return fields, "declared", "list-of-fields encoding"

    if not isinstance(contract, dict):
        return [], "opaque", "output_contract is %s, not an object or list" % type(contract).__name__

    required = contract.get("required") or contract.get("required_fields") or []
    required = [r for r in required if isinstance(r, str)]

    for key in ("properties", "fields", "schema", "contract", "items"):
        sub = contract.get(key)
        if isinstance(sub, dict) and sub:
            fields = []
            for i, (nm, spec) in enumerate(sub.items()):
                fields.append(_mk(nm, spec, required_default=nm in required, idx=i))
            return fields, "declared", "mapping under '%s'" % key

    # {"field": "string", ...} directly, or {"field": {...}}
    scalars = {k: v for k, v in contract.items() if k not in ("required", "optional", "additionalProperties", "description", "title", "type")}
    typed = {k: v for k, v in scalars.items() if isinstance(v, (str, dict)) and (isinstance(v, dict) or TYPE_WORDS.get(v.lower()))}
    if typed:
        fields = [ _mk(nm, spec, required_default=nm in required, idx=i) for i, (nm, spec) in enumerate(typed.items()) ]
        return fields, "declared", "mapping of field -> type"

    if required:
        return [FieldSpec(nm, required=True, source_index=i) for i, nm in enumerate(required)], "declared", "required-name list only; types unknown"
    return [], "opaque", "object with no recognisable field declarations"


def _walk(node, path, out):
    if isinstance(node, dict):
        for k, v in node.items():
            _walk(v, path + [str(k)], out)
    elif isinstance(node, list):
        for i, v in enumerate(node[:20]):
            _walk(v, path + [str(i)], out)
    elif isinstance(node, (str, int, float, bool)):
        out.append((path, node))


def _leaf(path):
    """Key name for a material path, skipping list indices such as figure_paths[0]."""
    for seg in reversed(path or []):
        if not str(seg).isdigit():
            return _norm(seg)
    return ""


def _pick_path_str(value, base_dirs):
    if not isinstance(value, str) or len(value) > 512:
        return None
    if not value.lower().endswith(FILE_SUFFIXES):
        return None
    for base in base_dirs:
        cand = value if os.path.isabs(value) else os.path.join(base, value)
        if os.path.exists(cand):
            return os.path.abspath(cand)
    return None


class CaseSpec:
    def __init__(self, raw, case_path):
        self.raw = raw or {}
        self.case_path = os.path.abspath(case_path) if case_path else None
        self.base_dirs = [d for d in [os.path.dirname(self.case_path) if self.case_path else None, "/input", os.getcwd()] if d]
        self.sidecar_paths, self.sidecar_docs = self._find_sidecars()
        self.case_id = self._find_case_id()
        self.materials = self._find_materials()
        self.requirements = self._find_requirements()
        self.task = self._first_str("task", "assignment", "goal")
        self.instruction = self._first_str("instruction", "edit_instruction", "request", "change_request") \
            or (self.requirements.get("instruction") if isinstance(self.requirements.get("instruction"), str) else None)
        self.contract_fields, self.contract_mode, self.contract_note = normalize_output_contract(self._find_contract())
        self.declared_keys = sorted(self.raw.keys()) if isinstance(self.raw, dict) else []
        self.unknown_top_keys = self._unknown_keys()
        self.conflicts = []

    def _first_str(self, *keys):
        for k in keys:
            v = self.raw.get(k) if isinstance(self.raw, dict) else None
            if isinstance(v, str) and v.strip():
                return v.strip()
        return None

    def _find_sidecars(self):
        """material.json / slide-workorder.json next to case.json, when the runtime supplies them."""
        docs, paths, seen = [], [], set()
        for root in self.base_dirs:
            for sub in SIDECAR_DIRS:
                for name in SIDECAR_NAMES:
                    p = os.path.abspath(os.path.join(root, sub, name) if sub else os.path.join(root, name))
                    if p in seen or not os.path.isfile(p):
                        continue
                    seen.add(p)
                    try:
                        if os.path.getsize(p) > 4 * 1024 * 1024:
                            continue
                        with open(p, "r", encoding="utf-8-sig") as fh:
                            doc = json.load(fh)
                    except Exception:
                        continue
                    if isinstance(doc, (dict, list)):
                        paths.append(p)
                        docs.append(doc)
        return paths, docs

    def _pool(self):
        return [self.raw] + list(self.sidecar_docs)

    def _find_case_id(self):
        for k in ("case_id", "caseId", "id", "case"):
            if isinstance(self.raw, dict) and isinstance(self.raw.get(k), (str, int)):
                return str(self.raw[k])
        meta = self.raw.get("meta") if isinstance(self.raw, dict) else None
        if isinstance(meta, dict):
            for k in ("case_id", "caseId", "id"):
                if isinstance(meta.get(k), (str, int)):
                    return str(meta[k])
        return None

    def _find_materials(self):
        found = {}
        flat = []
        for node in self._pool():
            _walk(node, [], flat)
        # a referenced material/workorder json contributes its own paths, one extra level
        if self.sidecar_docs:
            pass
        for path, value in list(flat):
            if not isinstance(value, str):
                continue
            base = os.path.basename(value).lower()
            if base.endswith(".json") and any(tag in base for tag in ("material", "workorder", "work-order")):
                p = _pick_path_str(value, self.base_dirs)
                if p and os.path.getsize(p) < 4 * 1024 * 1024:
                    try:
                        with open(p, "r", encoding="utf-8-sig") as fh:
                            _walk(json.load(fh), [], flat)
                    except Exception:
                        pass
        for role, keys in PATH_KEYS.items():
            hits = []
            for path, value in flat:
                leaf = _leaf(path)
                if any(_norm(k) == leaf for k in keys):
                    p = _pick_path_str(value, self.base_dirs)
                    if p:
                        hits.append(p)
            found[role] = sorted(set(hits))
        # unkeyed file references still count as materials, never dropped silently
        other = []
        for path, value in flat:
            p = _pick_path_str(value, self.base_dirs)
            if p and not any(p in v for v in found.values()):
                other.append(p)
        found["other"] = sorted(set(other))
        return found

    def _find_requirements(self):
        req = {}
        flat = []
        for node in self._pool():
            _walk(node, [], flat)
        for name, keys in REQ_KEYS.items():
            for path, value in flat:
                leaf = _leaf(path)
                if any(_norm(k) == leaf for k in keys) and name not in req:
                    req[name] = value
        return req

    def _find_contract(self):
        if not isinstance(self.raw, dict):
            return None
        for k in ("output_contract", "outputContract", "output", "deliverables_contract"):
            if k in self.raw:
                return self.raw[k]
        nested = self.raw.get("contract")
        if isinstance(nested, dict):
            for k in ("output_contract", "outputs", "result"):
                if k in nested:
                    return nested[k]
        return None

    def _unknown_keys(self):
        known = set()
        for keys in PATH_KEYS.values():
            known.update(_norm(k) for k in keys)
        for keys in REQ_KEYS.values():
            known.update(_norm(k) for k in keys)
        known.update(_norm(k) for k in ("case_id", "caseId", "id", "case", "output_contract", "outputContract", "output", "deliverables_contract", "meta", "contract"))
        return [k for k in (self.raw.keys() if isinstance(self.raw, dict) else []) if _norm(k) not in known]

    def primary(self, role):
        hits = self.materials.get(role) or []
        return hits[0] if hits else None

    def mode(self):
        deck = bool(self.materials.get("deck"))
        instr = str(self.requirements.get("instruction") or "")
        edit_words = ("edit", "modify", "update", "change", "revise", "replace", "compress", "translate", "改写", "修改", "替换", "压缩", "换")
        wants_edit = any(w in instr.lower() for w in edit_words) or bool(self.raw.get("edit_request"))
        if deck and wants_edit:
            return "edit"
        if deck and self.materials.get("template"):
            return "mixed"
        if deck:
            return "adapt"
        return "create"

    def summary(self):
        return {
            "case_id": self.case_id,
            "case_path": self.case_path,
            "mode": self.mode(),
            "task": self.task,
            "instruction": self.instruction,
            "materials": self.materials,
            "requirements": self.requirements,
            "contract_mode": self.contract_mode,
            "contract_note": self.contract_note,
            "contract_fields": [f.as_dict() for f in self.contract_fields],
            "sidecars": [os.path.basename(p) for p in self.sidecar_paths],
            "declared_keys": self.declared_keys,
            "unknown_top_keys": self.unknown_top_keys,
            "conflicts": self.conflicts,
        }


def load_case(case_path):
    with open(case_path, "r", encoding="utf-8-sig") as fh:
        raw = json.load(fh)
    return CaseSpec(raw, case_path)


def detect_task_conflict(case, task_md_text):
    """Record observable conflicts between task.md and case.json; never resolve silently."""
    conflicts = []
    if not task_md_text:
        conflicts.append({"kind": "task_md_absent", "detail": "no task.md text was available at run time"})
        return conflicts
    if case.case_id and str(case.case_id) not in task_md_text:
        conflicts.append({
            "kind": "case_id_not_in_task_md",
            "detail": "case_id %r does not appear verbatim in task.md" % case.case_id,
            "resolution": "case.json is treated as the run-time authority for case_id; task.md governs the task rules",
        })
    m = re.search(r"(?i)(?:slide[_ ]?count|页数|slides?)[^\n\d]{0,20}(\d{1,2})", task_md_text)
    if m:
        declared = int(m.group(1))
        req = case.requirements.get("slide_count")
        try:
            if req is not None and int(req) != declared:
                conflicts.append({"kind": "slide_count_mismatch", "task_md": declared, "case_json": int(req),
                                  "resolution": "task.md constraint preferred; recorded for audit"})
        except (TypeError, ValueError):
            pass
    return conflicts


def _coerce(value, spec, notes):
    if value is None:
        return None
    t = spec.type
    if t == "string":
        if isinstance(value, (dict, list)):
            notes.append({"field": spec.name, "issue": "type_mismatch", "expected": "string", "actual": type(value).__name__,
                          "action": "serialised to compact JSON string"})
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    if t in ("number", "integer"):
        try:
            num = float(value)
            return int(num) if t == "integer" else num
        except (TypeError, ValueError):
            notes.append({"field": spec.name, "issue": "type_mismatch", "expected": t, "actual": type(value).__name__,
                          "action": "left unchanged"})
            return value
    if t == "boolean":
        if isinstance(value, bool):
            return value
        notes.append({"field": spec.name, "issue": "type_mismatch", "expected": "boolean", "action": "left unchanged"})
        return value
    if t == "array":
        if isinstance(value, list):
            return value
        notes.append({"field": spec.name, "issue": "type_mismatch", "expected": "array", "actual": type(value).__name__,
                      "action": "wrapped single value in a one-element list"})
        return [value]
    if t == "object":
        if isinstance(value, dict):
            return value
        notes.append({"field": spec.name, "issue": "type_mismatch", "expected": "object", "actual": type(value).__name__,
                      "action": "wrapped under key 'value'"})
        return {"value": value}
    return value


def build_result(case, payload, extra_meta=None):
    """Assemble result.json against the discovered contract without inventing fields."""
    notes = []
    alias_index = {}
    for canon, names in ALIASES.items():
        for n in names:
            alias_index[_norm(n)] = canon

    def resolve(spec):
        for cand in (spec.name, spec.path):
            key = _norm(cand)
            if key in alias_index and alias_index[key] in payload:
                return payload[alias_index[key]], "alias:%s" % alias_index[key]
            if cand in payload:
                return payload[cand], "exact"
        return None, "unresolved"

    result = {}
    unresolved = []
    resolved = []
    for spec in case.contract_fields:
        value, how = resolve(spec)
        if how == "unresolved":
            if spec.required:
                unresolved.append(spec.name)
            result[spec.path] = None
            notes.append({"field": spec.name, "issue": "unresolved_required_field" if spec.required else "unresolved_optional_field",
                          "action": "set to null and reported; value not fabricated"})
            continue
        if spec.enum and value not in spec.enum:
            notes.append({"field": spec.name, "issue": "enum_violation", "allowed": spec.enum, "actual": value,
                          "action": "kept actual value; violation reported"})
        coerced = _coerce(value, spec, notes)
        if spec.sub_required:
            nodes = coerced if isinstance(coerced, list) else [coerced]
            missing = set()
            for nd in nodes:
                if isinstance(nd, dict):
                    missing.update(k for k in spec.sub_required if k not in nd)
                elif coerced is not None:
                    missing.update(spec.sub_required)
            if missing:
                notes.append({"field": spec.name, "issue": "nested_required_missing", "missing": sorted(missing),
                              "action": "declared nested keys absent from the produced value; reported, not fabricated"})
                unresolved.extend("%s.%s" % (spec.name, m) for m in sorted(missing))
        result[spec.path] = coerced
        resolved.append({"field": spec.name, "from": how})

    # case_id is mandatory even when the contract omits it
    if case.case_id is not None and not any(_norm(k) == "caseid" for k in result):
        result["case_id"] = case.case_id
        notes.append({"field": "case_id", "issue": "added_because_mandatory", "action": "case.json value retained verbatim"})

    if case.contract_mode == "absent":
        for k, v in payload.items():
            result.setdefault(k, v)
        notes.append({"field": "*", "issue": "no_output_contract", "action": "canonical payload emitted whole; this is not contract-validated"})

    allow_extra = True
    if isinstance(case.raw.get("output_contract"), dict):
        ap = case.raw["output_contract"].get("additionalProperties")
        if ap is False:
            allow_extra = False
    if allow_extra:
        result.setdefault("_meta", {})
        if isinstance(result["_meta"], dict):
            result["_meta"].update({
                "generator": "SciSlideGuard",
                "contract_mode": case.contract_mode,
                "contract_note": case.contract_note,
                "resolved_fields": len(resolved),
                "unresolved_required": unresolved,
                **(extra_meta or {}),
            })
    else:
        notes.append({"field": "*", "issue": "additionalProperties_false", "action": "_meta omitted"})
    return result, {"notes": notes, "unresolved_required": unresolved, "resolved": resolved,
                    "contract_mode": case.contract_mode, "allow_extra": allow_extra}


def _schema_problems(value, schema, path, problems, depth=0):
    """Recursive JSON-Schema check: type, required, enum, nullable, additionalProperties, items."""
    if depth > 16 or not isinstance(schema, dict):
        return
    t = schema.get("type")
    types = [t] if isinstance(t, str) else (list(t) if isinstance(t, list) else [])
    nullable = bool(schema.get("nullable")) or "null" in types
    if value is None:
        if types and "null" not in types and not nullable:
            problems.append({"path": path, "problem": "null_not_allowed",
                             "expected": types if len(types) > 1 else (types[0] if types else None)})
        return
    if types:
        ok = False
        for tt in types:
            if tt == "object" and isinstance(value, dict):
                ok = True
            elif tt == "array" and isinstance(value, list):
                ok = True
            elif tt == "string" and isinstance(value, str):
                ok = True
            elif tt == "boolean" and isinstance(value, bool):
                ok = True
            elif tt == "integer" and isinstance(value, int) and not isinstance(value, bool):
                ok = True
            elif tt == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
                ok = True
            elif tt == "null" and value is None:
                ok = True
        if not ok and "null" not in types:
            problems.append({"path": path, "problem": "type_mismatch", "expected": types,
                             "actual": type(value).__name__})
            return
    if schema.get("enum") and value not in schema["enum"]:
        problems.append({"path": path, "problem": "enum_violation", "allowed": schema["enum"]})
    if isinstance(value, dict):
        props = schema.get("properties") or schema.get("fields")
        props = props if isinstance(props, dict) else {}
        reqs = schema.get("required") if isinstance(schema.get("required"), list) else []
        reqs = reqs or (schema.get("required_fields") if isinstance(schema.get("required_fields"), list) else [])
        for req in reqs:
            if isinstance(req, str) and req not in value:
                problems.append({"path": path, "problem": "required_field_missing", "field": req})
        for k, v in value.items():
            if k in props:
                _schema_problems(v, props[k] if isinstance(props[k], dict) else {}, "%s.%s" % (path, k), problems, depth + 1)
            elif schema.get("additionalProperties") is False:
                problems.append({"path": "%s.%s" % (path, k), "problem": "additional_property_not_allowed"})
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value[:50]):
            _schema_problems(item, schema["items"], "%s[%d]" % (path, i), problems, depth + 1)


def _contract_schema(case):
    """The declared contract as a JSON-Schema-like object, or None when it is not a schema."""
    raw = case.raw.get("output_contract") if isinstance(case.raw, dict) else None
    if isinstance(raw, dict):
        for key in ("properties", "fields", "schema", "contract", "items"):
            sub = raw.get(key)
            if isinstance(sub, dict) and sub and any(isinstance(v, dict) for v in sub.values()):
                return {"type": "object", "properties": sub,
                        "required": [r for r in (raw.get("required") or []) if isinstance(r, str)],
                        "additionalProperties": raw.get("additionalProperties")}
    return None


def validate_result(result, case):
    """Structural validation of result against the discovered contract, recursively."""
    problems = []
    schema = _contract_schema(case)
    if schema:
        _schema_problems(result, schema, "$", problems)
    for spec in case.contract_fields:
        present = spec.path in result
        value = result.get(spec.path)
        if spec.required and not present:
            if not any(p.get("problem") == "required_field_missing" and p.get("field") == spec.path for p in problems):
                problems.append({"field": spec.name, "problem": "required_field_missing"})
            continue
        if not present or value is None:
            continue
        t = spec.type
        ok = True
        if t == "string":
            ok = isinstance(value, str)
        elif t == "number":
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif t == "integer":
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif t == "boolean":
            ok = isinstance(value, bool)
        elif t == "array":
            ok = isinstance(value, list)
        elif t == "object":
            ok = isinstance(value, dict)
        if not ok:
            problems.append({"field": spec.name, "problem": "type_mismatch", "expected": t, "actual": type(value).__name__})
        if spec.enum and value not in spec.enum:
            if not any(p.get("problem") == "enum_violation" and p.get("path", "").endswith(spec.name) for p in problems):
                problems.append({"field": spec.name, "problem": "enum_violation", "allowed": spec.enum})
        if spec.sub_required:
            nodes = value if isinstance(value, list) else [value]
            for nd in nodes:
                if isinstance(nd, dict):
                    for k in spec.sub_required:
                        if k not in nd:
                            problems.append({"path": "$.%s.%s" % (spec.name, k), "problem": "required_field_missing", "field": k})
    if case.case_id is not None and result.get("case_id") not in (None, case.case_id):
        problems.append({"field": "case_id", "problem": "case_id_altered"})
    coverage = None
    if case.contract_fields:
        coverage = round(sum(1 for s in case.contract_fields if result.get(s.path) is not None) / len(case.contract_fields), 4)
    return {"ok": not problems, "problems": problems, "coverage": coverage,
            "declared_fields": len(case.contract_fields), "mode": case.contract_mode}


def artifact_links(output_dir):
    """Reference table for produced artifacts, relative to the output directory."""
    names = ["presentation.pptx", "presentation.pdf", "result.json", "evidence-map.json", "slide-plan.json",
             "change-log.json", "validation-report.json", "version-record.json"]
    links = {}
    for n in names:
        p = os.path.join(output_dir, n)
        if os.path.exists(p):
            links[n] = {"path": n, "bytes": os.path.getsize(p)}
    prev = os.path.join(output_dir, "previews")
    if os.path.isdir(prev):
        files = sorted(f for f in os.listdir(prev) if f.lower().endswith(".png"))
        links["previews"] = {"path": "previews", "count": len(files), "files": files}
    return links
