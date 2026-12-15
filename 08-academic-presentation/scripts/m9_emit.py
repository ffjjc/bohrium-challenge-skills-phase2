"""M9 - dynamic output contract serialisation.

Builds result.json from the contract that actually exists at runtime.

  explicit / equivalent : serialise each declared field *as its schema says* - nested
                          objects stay nested, arrays stay arrays, enum members are
                          respected, and a file reference must point at an artifact that
                          exists and is structurally valid (a zero-byte or corrupt file is
                          not an artifact). Anything that cannot be produced truthfully is
                          reported as a gap, never padded.
  missing               : emit the semantic-level result required by the task statement
                          (input id, main result, evidence locators, run status,
                          uncertainty) and declare output_contract_missing.

Placeholder padding is forbidden by design: an unmapped required field is a truthful
failure signal, not something to paper over.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

# ---- name -> artifact / scalar resolution -------------------------------------------
# Aliases are exact after normalisation. A file alias resolves only if the artifact exists
# and passes validate_artifact(); otherwise the field is a gap.
FILE_ALIASES: dict[str, str] = {}
for _alias, _artifact in [
    (("presentation", "slides", "slide_deck", "deck", "pptx", "presentation_pptx", "slides_pptx",
      "slidesfile", "deck_file", "演示文稿", "幻灯片"), "presentation.pptx"),
    (("rendered_preview", "preview", "rendered", "pdf", "rendered_pdf", "preview_pdf",
      "导出", "预览"), "presentation.pdf"),
    (("speaker_notes", "notes", "speaker_script", "script", "讲稿", "备注"), "speaker-notes.json"),
    (("qa_preparation", "qa", "q_and_a", "questions", "问答"), "qa-preparation.json"),
    (("slide_plan", "plan", "page_plan", "页级规划"), "slide-plan.json"),
    (("evidence_ledger", "ledger", "evidence", "证据账本"), "evidence-ledger.json"),
    (("evidence_map", "claim_evidence_map", "claim_evidence", "evidence_mapping", "映射"), "claim-evidence-map.json"),
    (("content_selection", "selection", "selection_log", "取舍"), "content-selection-log.json"),
    (("template_usage", "template", "模板"), "template-usage.json"),
    (("render_report", "render_report_json", "render_log", "rendering_report", "渲染报告"), "render-report.json"),
    (("quality_report", "quality", "verification", "quality_check", "质量"), "quality-report.json"),
    (("change_log", "changes", "history", "修改记录"), "change-log.json"),
    (("backup_material", "backup", "appendix", "备用材料"), "backup-material.md"),
]:
    for _a in _alias:
        FILE_ALIASES[_a] = _artifact

SCALAR_ALIASES = {
    "case_id": "case_id", "caseid": "case_id", "input_id": "case_id",
    "status": "status", "run_status": "status", "result_status": "status",
    "slide_count": "planned_slide_count", "planned_slide_count": "planned_slide_count",
    "physical_slide_count": "physical_slide_count", "total_slide_count": "physical_slide_count",
    "backup_slide_count": "backup_slide_count",
    "duration_min": "duration_min", "duration": "duration_min", "minutes": "duration_min",
    "language": "language", "lang": "language", "audience": "audience",
    "uncertainty": "uncertainty", "uncertainties": "uncertainty", "uncertainty_notes": "uncertainty",
    "gaps": "gaps", "limitations": "gaps", "limits": "gaps",
    "summary": "summary", "main_result": "summary", "result_summary": "summary",
    "notes_summary": "summary", "timing": "timing", "time_plan": "timing",
    "speaking_time": "timing", "speaking_seconds": "timing", "planned_seconds": "timing",
    "contract_status": "contract_status", "output_contract_status": "contract_status",
    "evidence": "evidence_file", "render_report_file": "render_report_file",
}
# Artifact fields whose own artifact already exists are handled by FILE_ALIASES first.

STATUS_ENUMS = {
    # internal status -> acceptable members of a declared enum, most specific first
    "success": ["success", "succeeded", "completed", "complete", "ok", "done", "pass", "passed"],
    "partial": ["partial", "partial_success", "incomplete", "partially_completed", "degraded", "warning"],
    "material_missing": ["material_missing", "missing_material", "no_material", "partial", "incomplete", "failed"],
    "insufficient_evidence": ["insufficient_evidence", "insufficient", "unverified", "partial", "incomplete"],
    "failed": ["failed", "failure", "error", "fail", "failed_error"],
}


def norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(name).lower()).strip("_")


def resolve_file(field_name: str, out: Path) -> tuple[str | None, str]:
    n = norm_name(field_name)
    art = FILE_ALIASES.get(n)
    if not art:
        # token fallback: unique alias whose tokens all appear in the field name
        cands = []
        for alias, a in FILE_ALIASES.items():
            if "_" not in alias and len(alias) < 6:
                continue
            if alias in n or n in alias:
                cands.append((alias, a))
        if len(cands) == 1:
            art = cands[0][1]
    if not art:
        return None, "no artifact alias matches this field name"
    ok, why = C.validate_artifact(out / art)
    if not ok:
        return None, f"artifact {art} exists={((out / art).is_file())} valid={ok} ({why})"
    return art, "ok"


def resolve_scalar(field_name: str, ctx: dict) -> tuple[Any, str]:
    key = SCALAR_ALIASES.get(norm_name(field_name))
    if key is None:
        return None, "no semantic value for this field"
    val = ctx.get(key)
    if val is None:
        return None, f"value {key} unavailable"
    return val, "ok"


def check_type(value: Any, spec_type: str | None) -> tuple[bool, str]:
    if spec_type is None:
        return True, "untyped"
    t = spec_type.lower()
    if t == "string":
        return isinstance(value, str), f"expected string, got {type(value).__name__}"
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool), f"expected integer, got {type(value).__name__}"
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool), f"expected number, got {type(value).__name__}"
    if t == "boolean":
        return isinstance(value, bool), f"expected boolean, got {type(value).__name__}"
    if t == "array":
        return isinstance(value, list), f"expected array, got {type(value).__name__}"
    if t == "object":
        return isinstance(value, dict), f"expected object, got {type(value).__name__}"
    return True, f"unchecked type {t}"


def adapt_enum(field: str, value: Any, enum: list, status: str) -> tuple[Any, str]:
    if not enum or value in enum:
        return value, "ok"
    if field in ("status", "run_status", "result_status") and isinstance(value, str):
        for cand in STATUS_ENUMS.get(status, []) + STATUS_ENUMS.get(value, []):
            if cand in enum:
                return cand, f"status '{value}' expressed as enum member '{cand}'"
    return None, f"value {value!r} is not one of the declared enum members {enum}"


def serialise_object(children: list[dict], ctx: dict, out: Path, path: str, gaps: list[dict],
                     status: str) -> dict:
    obj: dict = {}
    for child in children:
        leaf = child["name"].split(".")[-1]
        val, gap = serialise_field(child, ctx, out, f"{path}.{leaf}" if path else leaf, gaps, status)
        if val is not None:
            obj[leaf] = val
    return obj


def serialise_field(spec: dict, ctx: dict, out: Path, path: str, gaps: list[dict],
                    status: str) -> tuple[Any, str | None]:
    """Return (value, gap_reason). value None means the field was not produced."""
    name = spec.get("name", path.split(".")[-1])
    ftype = (spec.get("type") or "").lower() or None
    required = spec.get("required")
    leaf = name.split(".")[-1]

    if ftype == "object" or (spec.get("children") and not ftype):
        if spec.get("children"):
            val = serialise_object(spec["children"], ctx, out, path, gaps, status)
        else:
            raw, _ = resolve_scalar(leaf, ctx)
            val = raw if isinstance(raw, dict) else {}
        if not val:
            if required is not False:
                gaps.append({"field": path, "reason": "object field has no producible members"})
            return None, "empty_object"
        return val, None

    if ftype == "array":
        item_spec = spec.get("items") or {}
        it_t = (item_spec.get("type") or "").lower()
        if it_t == "object":
            # an array of objects is built from its item schema; a file path is never
            # substituted for an object member
            children = item_spec.get("children") or []
            if not children:
                gaps.append({"field": path,
                             "reason": "array of objects required but no item schema declared; "
                                       "refusing to emit file-name strings as objects"})
                return None, "object_array_without_schema"
            raw, _ = resolve_scalar(leaf, ctx)
            if isinstance(raw, list) and raw and all(isinstance(x, dict) for x in raw):
                return raw, None
            obj = serialise_object(children, ctx, out, path, gaps, status)
            if obj:
                return [obj], None
            gaps.append({"field": path, "reason": "array of objects has no producible member"})
            return None, "empty_object_array"
        leaf_norm = norm_name(leaf)
        # arrays of file references: a single artifact becomes a one-element array
        art, why = resolve_file(leaf, out)
        if art:
            return [art], None
        raw, rwhy = resolve_scalar(leaf, ctx)
        if isinstance(raw, list):
            if it_t == "string":
                raw = [x for x in raw if isinstance(x, str)]
            if item_spec.get("enum"):
                raw = [x for x in raw if x in item_spec["enum"]]
            if it_t and it_t != "string":
                ok, tmsg = check_type(raw, "array")
                if not ok:
                    gaps.append({"field": path, "reason": f"type mismatch: {tmsg}"})
                    return None, tmsg
            return raw, None
        if raw is not None:
            return [raw], None
        if required is not False:
            gaps.append({"field": path, "reason": why if art is None else rwhy})
        return None, "no_array_value"

    # scalar or untyped
    art, why = resolve_file(leaf, out)
    if art:
        value: Any = art
    else:
        value, why2 = resolve_scalar(leaf, ctx)
        if value is None:
            if required is not False:
                gaps.append({"field": path, "reason": why2})
            return None, why2
    if spec.get("enum"):
        value, why3 = adapt_enum(leaf, value, spec["enum"], status)
        if value is None:
            if required is not False:
                gaps.append({"field": path, "reason": why3})
            return None, why3
    ok, tmsg = check_type(value, ftype)
    if not ok:
        # never coerce an object to a string or the reverse: report the mismatch
        gaps.append({"field": path, "reason": f"type mismatch: {tmsg}"})
        return None, tmsg
    return value, None




def contract_json_schema(contract: dict) -> dict | None:
    """A JSON Schema for the declared top-level fields (used when jsonschema is present)."""
    def field_schema(spec: dict) -> dict:
        ftype = (spec.get("type") or "").lower()
        s: dict = {}
        if spec.get("children"):
            props = {c["name"].split(".")[-1]: field_schema(c) for c in spec["children"]}
            s["type"] = "object"
            s["properties"] = props
            req = [c["name"].split(".")[-1] for c in spec["children"] if c.get("required") is True]
            if req:
                s["required"] = req
            return s
        if ftype == "array":
            it = spec.get("items") or {}
            s["type"] = "array"
            s["items"] = field_schema(it) if it else {}
            return s
        if ftype in ("string", "number", "integer", "boolean", "object", "array"):
            s["type"] = ftype
        if spec.get("enum"):
            s["enum"] = spec["enum"]
        return s
    fields = contract.get("fields") or []
    if not fields:
        return None
    props = {f["name"]: field_schema(f) for f in fields}
    schema: dict = {"type": "object", "properties": props}
    req = [f["name"] for f in fields if f.get("required") is True]
    if req:
        schema["required"] = req
    if strict_contract(contract):
        schema["additionalProperties"] = False
    return schema


def strict_contract(contract: dict) -> bool:
    """additionalProperties may sit on the described contract or on its raw block."""
    v = contract.get("additionalProperties")
    if v is None and isinstance(contract.get("raw"), dict):
        v = contract["raw"].get("additionalProperties")
    return v is False


def status_spec_declared(contract: dict) -> bool:
    return any(f.get("name") == "status" for f in contract.get("fields", []))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--partial-reason", default=None)
    ap.add_argument("--run-status", default=None,
                    help="status reported by run_case: success|partial|material_missing|insufficient_evidence|failed")
    ap.add_argument("--failure-reason", default=None)
    args = ap.parse_args()

    work = Path(args.work).resolve()
    out = Path(args.out).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M9 result serialisation")

    norm = C.load_json(work / "input-normalized.json") or {}
    contract = norm.get("output_contract", {"status": "missing", "fields": []})
    plan = C.load_json(work / "slide-plan.json") or {}
    qrep = C.load_json(work / "quality-report.json") or {}
    rrep = C.load_json(work / "render-report.json") or {}
    cmap = C.load_json(work / "claim-evidence-map.json") or {}
    sel = C.load_json(work / "content-selection-log.json") or {}
    m2stat = C.load_json(work / "m2-status.json") or {}
    case_id = args.case_id or norm.get("case_id")
    deck_ok, deck_why = C.validate_artifact(out / "presentation.pptx")

    gaps: list[dict] = []
    status = args.run_status or "success"
    if args.partial_reason:
        status = "partial" if status == "success" else status
        gaps.append({"item": "run", "reason": args.partial_reason,
                     "note": "artifacts produced before the stop are kept; later stages did not run"})
    if args.failure_reason and status != "success":
        gaps.append({"item": "run", "reason": args.failure_reason})
    if not deck_ok:
        status = "failed" if status in ("success", "partial") else status
        gaps.append({"item": "presentation.pptx", "reason": f"deck not produced or invalid ({deck_why})"})
    elif qrep.get("verdict") != "pass":
        status = "partial" if status == "success" else status
        gaps.append({"item": "quality", "reason": "quality report verdict is not pass"})
    if rrep.get("status") != "rendered":
        status = "partial" if status == "success" else status
        gaps.append({"item": "rendered preview", "reason": rrep.get("reason", "no render backend")})
    if plan.get("conflicts"):
        status = "partial" if status == "success" else status
    if m2stat.get("status") == "degraded":
        status = "partial" if status == "success" else status
        gaps.append({"item": "material extraction", "reason": "; ".join(m2stat.get("degraded", []))})
    if sel.get("mandatory_dropped"):
        status = "insufficient_evidence" if status == "success" else status
        gaps.append({"item": "mandatory claims dropped",
                     "reason": f"{sel['mandatory_dropped']} failed the evidence screen and were not shown"})

    uncertainty = []
    for c in cmap.get("claims", []):
        if c["verdict"] in ("weak_support", "supported_with_caveat", "insufficient"):
            uncertainty.append({"claim_id": c["claim_id"], "verdict": c["verdict"],
                                "caveat": c.get("required_caveat")})
    if plan.get("conflicts"):
        uncertainty.append({"item": "planning_conflicts", "detail": plan["conflicts"]})

    def existing(name: str) -> str | None:
        ok, _ = C.validate_artifact(out / name)
        return name if ok else None

    budget = plan.get("budget", {})
    ctx: dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "planned_slide_count": plan.get("planned_slide_count"),
        "physical_slide_count": plan.get("physical_slide_count"),
        "backup_slide_count": plan.get("backup_slide_count"),
        "duration_min": budget.get("declared_duration_min"),
        "language": plan.get("language"),
        "audience": (C.load_json(work / "audience-model.json") or {}).get("profile_key"),
        "uncertainty": uncertainty,
        "gaps": gaps,
        "summary": (C.load_json(work / "speaker-notes.json") or {}).get("coverage"),
        "timing": {k: budget.get(k) for k in ("total_s", "qa_s", "speaking_s", "planned_s", "headroom_s")},
        "contract_status": contract.get("status"),
        "evidence_file": existing("evidence-ledger.json"),
        "render_report_file": existing("render-report.json"),
    }

    core = {
        "case_id": case_id,
        "status": status,
        "presentation": existing("presentation.pptx"),
        "rendered_preview": existing("presentation.pdf"),
        "slide_count": plan.get("planned_slide_count"),
        "physical_slide_count": plan.get("physical_slide_count"),
        "backup_slide_count": plan.get("backup_slide_count"),
        "duration_min": budget.get("declared_duration_min"),
        "timing": ctx["timing"],
        "evidence": existing("evidence-ledger.json"),
        "claim_evidence_map": existing("claim-evidence-map.json"),
        "speaker_notes": existing("speaker-notes.json"),
        "qa_preparation": existing("qa-preparation.json"),
        "slide_plan": existing("slide-plan.json"),
        "quality_report": existing("quality-report.json"),
        "render_report": existing("render-report.json"),
        "change_log": existing("change-log.json"),
        "template_usage": existing("template-usage.json"),
        "content_selection": existing("content-selection-log.json"),
        "uncertainty": uncertainty,
        "gaps": gaps,
    }

    mode = contract.get("status")
    if mode in ("explicit", "equivalent"):
        result: dict = {}
        mapped, unmapped = 0, []
        for spec in contract.get("fields", []):
            val, reason = serialise_field(spec, ctx, out, spec.get("name", ""), gaps, status)
            if val is not None:
                result[spec["name"]] = val
                mapped += 1
            elif spec.get("required") is not False:
                unmapped.append(spec.get("name"))
        # the input identity always travels with the result unless the contract forbids
        # extra members (additionalProperties: false)
        strict = strict_contract(contract)
        if not strict:
            result.setdefault("case_id", case_id)
            result["status"] = status
        elif "status" not in result and status_spec_declared(contract):
            result["status"] = status
        if unmapped and status == "success":
            status = "partial"
            if "status" in result:
                result["status"] = status
        log.kv("contract_mode", mode)
        log.kv("fields_mapped", mapped)
        log.kv("fields_unmapped", unmapped)
    else:
        result = dict(core)
        result["output_contract_missing"] = True
        result["_contract_note"] = (
            "The runtime input declared no output_contract. This result follows the "
            "semantic requirements of the task statement: input identity, main result, "
            "evidence/source locators, run status and uncertainty.")
        log.warn("output contract missing; emitting semantic-level result")

    # The status field is written once, in whatever vocabulary the contract declares:
    # an enum such as ["complete","partial","failed"] maps our internal vocabulary onto
    # its members instead of being overwritten by it.
    status_spec = None
    if mode in ("explicit", "equivalent"):
        status_spec = next((s for s in contract.get("fields", []) if s.get("name") == "status"), None)
    strict = strict_contract(contract)
    if status_spec and status_spec.get("enum"):
        mapped_status, _ = adapt_enum("status", status, status_spec["enum"], status)
        result["status"] = mapped_status or status
    elif not strict or "status" in result:
        result["status"] = status
    # final schema validation with a real validator when the environment provides one
    schema_report = {"validator": None, "ok": None, "errors": []}
    schema = contract_json_schema(contract) if mode in ("explicit", "equivalent") else None
    if schema is not None:
        try:
            import jsonschema  # optional; declared as a test-side dependency
            schema_report["validator"] = "jsonschema"
            errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(result), key=lambda e: e.path)
            schema_report["errors"] = [f"{'/'.join(map(str, e.path))}: {e.message}" for e in errs][:5]
            schema_report["ok"] = not errs
        except ImportError:
            schema_report["validator"] = "builtin"
            req = schema.get("required", [])
            extra_ok = True
            if schema.get("additionalProperties") is False:
                extra_ok = set(result) <= set(schema.get("properties", {}))
            schema_report["ok"] = all(k in result for k in req) and extra_ok
            schema_report["errors"] = ([] if all(k in result for k in req) else ["missing required"])
            schema_report["errors"] += ([] if extra_ok else ["additional properties present"])
    if schema_report["ok"] is False:
        gaps.append({"item": "contract_schema", "reason": "; ".join(schema_report["errors"])[:300]})
        if status == "success":
            status = "partial"
        if "status" in result:
            result["status"] = status
    if gaps and status == "success":
        status = "partial"
        if "status" in result:
            result["status"] = status
    if gaps and not strict_contract(contract):
        result.setdefault("gaps", gaps)
    C.save_json(out / "result.json", result)

    C.save_json(work / "m9-status.json", {
        "contract_mode": mode,
        "emitted_mode": "contract_mapped" if mode in ("explicit", "equivalent") else "semantic_fallback",
        "status": status,
        "gaps": gaps,
        "schema_validation": schema_report,
        "uncertainty_items": len(uncertainty),
    })
    log.kv("status", status)
    log.kv("gaps", len(gaps))
    log.kv("uncertainty_items", len(uncertainty))
    log.info(f"M9 done in {log.elapsed()}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
