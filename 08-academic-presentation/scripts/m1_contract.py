"""M1 - input contract discovery, contract probing, capability adaptation.

Reads whatever the runtime actually provides and reports precisely what it found,
where it found it, and what is still unknown. It never assumes a fixed case schema.

Output probe follows the three-level strategy fixed in the Stage-0 audit addendum (E5):
  1. explicit   - a field literally named output_contract (or a close variant) holding
                  a field specification;
  2. equivalent - a differently named but structurally equivalent specification;
  3. missing    - nothing found; downstream must emit a semantic-level result and
                  declare `output_contract_missing` instead of inventing keys.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

AUDIENCE_KEYS = ("audience", "audience_type", "audiences", "listeners", "target_audience", "audience_profile")
GOAL_KEYS = ("goal", "objective", "purpose", "brief", "presentation_goal", "aim")
DURATION_KEYS = ("duration", "time_limit", "minutes", "duration_min", "duration_minutes", "talk_length", "time_budget")
SLIDE_KEYS = ("slide_count", "slides", "num_slides", "max_slides", "page_count", "pages")
QA_KEYS = ("qa_minutes", "qa_time", "qa_min", "question_minutes", "q_and_a_minutes", "discussion_minutes")
LANG_KEYS = ("language", "lang", "locale")
TEMPLATE_KEYS = ("template", "template_path", "template_file", "master", "theme")
STARTDECK_KEYS = ("starting_deck", "start_deck", "base_deck", "initial_deck", "draft_deck")
MATERIAL_KEYS = ("materials", "paper", "papers", "source", "sources", "attachments", "files", "inputs")
CONTRACT_KEYS = ("output_contract", "outputContract", "output_requirements", "expected_outputs",
                 "deliverables", "result_contract", "contract")

CONTRACT_META_KEYS = {"required", "optional", "fields", "properties", "schema", "type", "description",
                      "enums", "enum", "format", "items", "version"}

CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def walk(obj: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str, Any]]:
    """Yield (path, key, value) for every key in a nested structure."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield path, k, v
            yield from walk(v, path + (str(k),))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, path + (f"[{i}]",))


def match_keys(case: dict, keys: tuple[str, ...]) -> list[dict]:
    hits = []
    lowered = {k.lower() for k in keys}
    for path, key, value in walk(case):
        if str(key).lower() in lowered:
            hits.append({
                "json_path": ".".join(list(path) + [str(key)]) or str(key),
                "key": key,
                "value": value,
                "type": type(value).__name__,
            })
    return hits


def first_scalar(hits: list[dict]) -> dict | None:
    for h in hits:
        if isinstance(h["value"], (str, int, float)) and not isinstance(h["value"], bool):
            return h
    return None


def first_list(hits: list[dict]) -> dict | None:
    for h in hits:
        if isinstance(h["value"], list):
            return h
    return None


def coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        m = re.search(r"\d+", value)
        if m:
            return int(m.group(0))
    return None


TYPE_SYNONYMS = {
    "str": "string", "text": "string", "int": "integer", "float": "number", "double": "number",
    "bool": "boolean", "list": "array", "dict": "object", "map": "object", "file": "string",
    "path": "string", "filename": "string",
}


def _norm_type(t: Any) -> str | None:
    if isinstance(t, list):
        vals = [x for x in t if isinstance(x, str) and x.lower() != "null"]
        t = vals[0] if vals else None
    if not isinstance(t, str) or not t.strip():
        return None
    low = t.strip().lower()
    return TYPE_SYNONYMS.get(low, low)


def describe_contract(block: Any) -> dict:
    """Turn a contract block into a nested schema without assuming its exact shape.

    Nested objects keep their structure (children) instead of being flattened into
    dotted names: a field declared as an object must be serialised as an object.
    """
    fields: list[dict] = []
    required: list[str] = []
    enums: dict[str, list] = {}

    def parse_spec(name: str, spec: Any, top: bool = True) -> dict:
        entry: dict[str, Any] = {"name": name, "type": None, "required": None,
                                 "description": None, "enum": None, "children": [],
                                 "items": None, "example": None}
        if isinstance(spec, str):
            entry["type"] = _norm_type(spec)
        elif isinstance(spec, dict):
            entry["type"] = _norm_type(spec.get("type"))
            if isinstance(spec.get("description"), str):
                entry["description"] = spec["description"]
            if isinstance(spec.get("enum"), list):
                entry["enum"] = spec["enum"]
                enums[name] = spec["enum"]
            if isinstance(spec.get("required"), bool):
                entry["required"] = spec["required"]
            if "example" in spec:
                entry["example"] = spec["example"]
            if isinstance(spec.get("items"), (dict, str)):
                entry["items"] = parse_spec(name + "[]", spec["items"])
                entry["type"] = entry["type"] or "array"
            for sub in ("fields", "properties"):
                if isinstance(spec.get(sub), dict):
                    entry["type"] = entry["type"] or "object"
                    for k, v in spec[sub].items():
                        # children stay inside their parent; a dotted child name is an
                        # internal path, never a root field of the result document
                        entry["children"].append(parse_spec(f"{name}.{k}", v, top=False))
        if top:
            fields.append(entry)
        return entry

    additional_props: bool | None = None
    if isinstance(block, dict):
        if isinstance(block.get("required"), list):
            required = [str(x) for x in block["required"]]
        if isinstance(block.get("additionalProperties"), bool):
            additional_props = block["additionalProperties"]
        container = None
        for k in ("fields", "properties", "schema", "outputs"):
            if isinstance(block.get(k), dict):
                container = block[k]
                break
        if container is None:
            # treat every non-meta key as a field
            container = {k: v for k, v in block.items() if k not in CONTRACT_META_KEYS}
        for k, v in container.items():
            parse_spec(str(k), v)
    elif isinstance(block, list):
        for item in block:
            if isinstance(item, str):
                parse_spec(item, None)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("id") or item.get("field")
                if name:
                    parse_spec(str(name), item)
    for f in fields:
        if f["required"] is None:
            f["required"] = True if f["name"] in required or f["name"].split(".")[0] in required else (
                False if required else None)
    return {"fields": fields, "required": required, "enums": enums,
            "additionalProperties": additional_props}


def parse_task_md(text: str) -> dict:
    """Pull the constraints a task statement states in prose.

    The task text is a first-class input: audience, goal, time, slide count, language
    and slide rules often appear only there. Values found here are recorded with
    `source: task_md` so the JSON value always wins when both exist.
    """
    out: dict[str, Any] = {}
    if not text:
        return out
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    flat = " ".join(lines)

    m = re.search(r"(?:Audience|Listener[s]?|听众|受众)\s*[:：]\s*(.+?)(?:\n|$|(?<=\.)\s)",
                  text, re.I)
    if m:
        out["audience"] = {"value": m.group(1).strip(" .;"), "source": "task_md"}
    m = re.search(r"(?:Goal|Objective|Purpose|目标)\s*[:：]\s*(.+?)(?:\n|$)", text, re.I)
    if m:
        out["goal"] = {"value": m.group(1).strip(" .;"), "source": "task_md"}

    # duration: "8-minute", "12 minutes total", "8 分钟", "40 min"
    candidates = []
    for rx in (r"(\d+(?:\.\d+)?)\s*[- ]?\s*(?:minute|min)\b[-\s]?(?:talk|update|presentation|seminar|segment|total)?",
               r"(\d+(?:\.\d+)?)\s*分钟", r"(\d+(?:\.\d+)?)\s*分(?!钟)"):
        for mm in re.finditer(rx, flat, re.I):
            candidates.append(float(mm.group(1)))
    if candidates:
        # prefer the explicit duration attached to a word like 'total' or '-' hyphen
        explicit = re.search(r"(\d+(?:\.\d+)?)\s*(?:[- ]?(?:minute|min)\b|分钟|分)", flat, re.I)
        val = float(explicit.group(1)) if explicit else max(candidates)
        out["duration_min"] = {"value": val, "source": "task_md"}

    m = re.search(r"(?:including|含|包括)\s*(\d+(?:\.\d+)?)\s*(?:minutes?\s*of\s*)?(?:question|Q\s*&\s*A|问答|提问)", flat, re.I)
    if not m:
        m = re.search(r"(?:leaving|with|plus|and|reserving|so)\s*(\d+(?:\.\d+)?)\s*(?:minutes?|min)\s*(?:of\s*)?"
                      r"(?:for\s*)?(?:questions?|Q\s*&\s*A|discussion)", flat, re.I)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:minutes?|min)\s*(?:of\s*)?(?:questions?|Q\s*&\s*A)", flat, re.I)
    if not m:
        m = re.search(r"Q\s*&\s*A\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(?:minutes?|min|分钟)", flat, re.I)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:分钟|min|minutes?)?\s*(?:用于|用来|作为|for|of)?\s*(?:问答|提问)", flat, re.I)
    if m:
        out["qa_minutes"] = {"value": float(m.group(1)), "source": "task_md"}

    m = re.search(r"(\d+)\s*[- ]?\s*(?:slide|slides|pages?)\b", flat, re.I) or re.search(r"(\d+)\s*页", flat)
    if m:
        out["slide_count"] = {"value": int(m.group(1)), "source": "task_md"}

    if re.search(r"\b(?:in|use|using|written in|spoken in)\s+Chinese\b|中文|汉语", flat, re.I) or (
            CJK_RE.search(flat) and len(CJK_RE.findall(text)) > 12):
        out["language"] = {"value": "zh", "source": "task_md"}
    elif re.search(r"\b(in English|use English|English)\b", flat, re.I):
        out["language"] = {"value": "en", "source": "task_md"}

    if "audience" not in out:
        for pattern, label in [
            (r"thesis\s+defen[cs]e|defen[cs]e\s+of\s+(?:the\s+)?thesis|答辩", "thesis defence"),
            (r"group\s+meeting|lab\s+meeting|组会", "group meeting"),
            (r"grant\s+review|review\s+panel|评审", "grant review panel"),
            (r"seminar|colloquium|讲座", "interdisciplinary seminar"),
            (r"journal\s+club|文献", "journal club"),
        ]:
            if re.search(pattern, flat, re.I):
                out["audience"] = {"value": label, "source": "task_md"}
                break

    if re.search(r"no\s+(?:extra\s+)?(?:backup|appendix|reserve)\s*slides?|不允许.{0,4}备用|不得.{0,4}备用|"
                 r"不需要.{0,4}备用", flat, re.I):
        out["allow_backup"] = {"value": False, "source": "task_md"}
    elif re.search(r"backup\s+slides?|备用页|附录页|appendix", flat, re.I):
        out["allow_backup"] = {"value": True, "source": "task_md"}

    if re.search(r"\bhid(?:e|den)\b.{0,20}(?:backup|appendix)|隐藏.{0,4}备用", flat, re.I):
        out["backup_hidden"] = {"value": True, "source": "task_md"}
    if re.search(r"unchanged|do not (?:edit|modify) (?:the )?template|keep the template", flat, re.I):
        out["template_edit"] = {"value": "restricted", "source": "task_md"}
    return out


def locate_contract(case: dict) -> dict:
    lowered = {k.lower() for k in CONTRACT_KEYS}
    for path, key, value in walk(case):
        if str(key).lower() not in lowered:
            continue
        json_path = ".".join(list(path) + [str(key)])
        if isinstance(value, (dict, list)) and value:
            level = "explicit" if str(key).lower() in ("output_contract", "outputcontract", "result_contract") else "equivalent"
            return {"status": level, "json_path": json_path, "key": key, "raw": value,
                    "described": describe_contract(value)}
    # bare list of strings directly under "output"/"expected"
    for path, key, value in walk(case):
        if str(key).lower() in ("output", "outputs") and isinstance(value, (dict, list)) and value:
            json_path = ".".join(list(path) + [str(key)])
            return {"status": "equivalent", "json_path": json_path, "key": key, "raw": value,
                    "described": describe_contract(value)}
    return {"status": "missing", "json_path": None, "key": None, "raw": None,
            "described": {"fields": [], "required": [], "enums": {}}}


def find_case_json(case_dir: Path) -> tuple[Path | None, list[str]]:
    notes = []
    primary = case_dir / "case.json"
    if primary.is_file():
        return primary, notes
    notes.append("case.json not present at case root")
    cands = sorted(p for p in case_dir.rglob("*.json") if "case" in p.name.lower())
    if cands:
        notes.append(f"fallback to {cands[0].name}")
        return cands[0], notes
    any_json = sorted(case_dir.rglob("*.json"))
    if len(any_json) == 1:
        notes.append(f"single JSON in case dir used: {any_json[0].name}")
        return any_json[0], notes
    notes.append("no usable case JSON found")
    return None, notes


def discover_materials(case_dir: Path, case: dict) -> list[dict]:
    found: list[dict] = []
    seen: set[str] = set()

    for h in match_keys(case, MATERIAL_KEYS):
        val = h["value"]
        items = val if isinstance(val, list) else [val]
        for it in items:
            if isinstance(it, str):
                p = (case_dir / it).resolve()
                key = str(p)
                if key in seen:
                    continue
                seen.add(key)
                found.append({"declared": it, "resolved": str(p), "exists": p.is_file(),
                              "sha256": C.sha256_file(p) if p.is_file() else None,
                              "declared_at": h["json_path"]})
            elif isinstance(it, dict):
                for k in ("path", "file", "filename", "pdf"):
                    if isinstance(it.get(k), str):
                        p = (case_dir / it[k]).resolve()
                        key = str(p)
                        if key in seen:
                            continue
                        seen.add(key)
                        found.append({"declared": it[k], "resolved": str(p), "exists": p.is_file(),
                                      "sha256": C.sha256_file(p) if p.is_file() else None,
                                      "declared_at": h["json_path"]})
                        break

    for p in sorted(case_dir.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".pdf", ".md", ".txt") and p.name not in ("task.md",):
            key = str(p.resolve())
            if key in seen:
                continue
            seen.add(key)
            found.append({"declared": None, "resolved": str(p), "exists": True,
                          "sha256": C.sha256_file(p), "declared_at": "filesystem_scan"})
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case-dir", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    case_dir = Path(args.case_dir).resolve()
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    log = C.RunLog(work / "run.log", header="ScholarNarrative M1 input-contract probe\n" + "=" * 78)

    log.section("M1 input discovery")
    log.kv("case_dir", case_dir)
    if not case_dir.is_dir():
        log.error("case directory does not exist")
        C.save_json(work / "m1-status.json", {"status": "failed", "reason": "case_dir_missing"})
        return 2

    case_path, notes = find_case_json(case_dir)
    for n in notes:
        log.warn(n)
    case = C.load_json(case_path, default={}) if case_path else {}
    log.kv("case_json", case_path or "MISSING")
    log.kv("case_json_keys", len(case) if isinstance(case, dict) else 0)
    if not isinstance(case, dict):
        case = {}

    task_md = case_dir / "task.md"
    log.kv("task_md", task_md if task_md.is_file() else "MISSING")

    log.section("M1 capability probe")
    caps = C.probe_capabilities()
    for k, v in caps.to_dict().items():
        if k != "fonts":
            log.kv(k, v)
    log.kv("font_families_found", len(caps.fonts))

    log.section("M1 semantic field detection")
    task_md_text = task_md.read_text(encoding="utf-8", errors="replace") if task_md.is_file() else ""
    task_fields = parse_task_md(task_md_text)
    for k, v in task_fields.items():
        log.kv(f"task_md:{k}", v["value"])

    detected: dict[str, dict] = {}
    for label, keys, caster in (
        ("audience", AUDIENCE_KEYS, None),
        ("goal", GOAL_KEYS, None),
        ("duration_min", DURATION_KEYS, C.parse_minutes),
        ("slide_count", SLIDE_KEYS, coerce_int),
        ("qa_minutes", QA_KEYS, C.parse_minutes),
        ("language", LANG_KEYS, None),
        ("template", TEMPLATE_KEYS, None),
        ("starting_deck", STARTDECK_KEYS, None),
    ):
        hits = match_keys(case, keys)
        chosen = first_scalar(hits) or (first_list(hits) if label in ("audience",) else None)
        if chosen is None:
            fb = task_fields.get(label)
            if fb is not None:
                detected[label] = {"value": fb["value"], "raw_value": fb["value"], "json_path": None,
                                   "type": type(fb["value"]).__name__, "candidates": [],
                                   "status": "found", "source": "task_md"}
                log.kv(label, f"{fb['value']!r} @ task.md")
                continue
            detected[label] = {"value": None, "json_path": None, "type": None,
                               "candidates": [h["json_path"] for h in hits], "status": "absent"}
            log.kv(label, "ABSENT")
            continue
        val = chosen["value"]
        casted = caster(val) if caster else val
        detected[label] = {"value": casted, "raw_value": val, "json_path": chosen["json_path"],
                           "type": chosen["type"], "candidates": [h["json_path"] for h in hits],
                           "status": "found" if casted is not None else "uncastable",
                           "source": "case_json"}
        log.kv(label, f"{casted!r} @ {chosen['json_path']} ({chosen['type']})")

    # Non-semantic task flags that also steer planning / deck structure.
    task_flags = {k: v for k, v in task_fields.items()
                  if k in ("qa_minutes", "allow_backup", "backup_hidden", "template_edit")}

    log.section("M1 output contract probe")
    contract = locate_contract(case)
    log.kv("contract_status", contract["status"])
    log.kv("contract_path", contract["json_path"])
    log.kv("contract_field_count", len(contract["described"]["fields"]))
    if contract["status"] == "missing":
        log.warn("no output_contract found; downstream will emit semantic-level result and declare the gap")

    log.section("M1 material discovery")
    materials = discover_materials(case_dir, case)
    for m in materials:
        log.kv(Path(m["resolved"]).name, f"exists={m['exists']} sha256={(m['sha256'] or '')[:16]}")

    case_id = None
    for h in match_keys(case, ("case_id", "id", "caseId", "task_id")):
        if isinstance(h["value"], str):
            case_id = h["value"]
            break
    if case_id is None:
        case_id = case_dir.name
        log.warn(f"case_id absent in JSON; using directory name {case_id!r}")
    log.kv("case_id", case_id)

    normalized = {
        "_schema": "scholar-narrative/internal-input/v1",
        "_note": "Internal intermediate representation. NOT an official schema.",
        "case_id": case_id,
        "case_dir": str(case_dir),
        "sources": {
            "case_json": str(case_path) if case_path else None,
            "task_md": str(task_md) if task_md.is_file() else None,
            "case_json_notes": notes,
        },
        "fields": detected,
        "task_flags": task_flags,
        "materials": materials,
        "output_contract": {
            "status": contract["status"],
            "json_path": contract["json_path"],
            "fields": contract["described"]["fields"],
            "required": contract["described"]["required"],
            "enums": contract["described"]["enums"],
            "raw": contract["raw"],
        },
        "capabilities": caps.to_dict(),
        "probed_at": log.stamp(),
    }
    C.save_json(work / "input-normalized.json", normalized)
    C.save_json(work / "capabilities.json", caps.to_dict())
    C.save_json(work / "output-contract-schema.json", {
        "status": contract["status"],
        "json_path": contract["json_path"],
        "fields": contract["described"]["fields"],
        "required": contract["described"]["required"],
        "enums": contract["described"]["enums"],
    })

    missing = [k for k, v in detected.items() if v["status"] != "found"]
    C.save_json(work / "m1-status.json", {
        "status": "ok" if caps.can_build_deck() else "degraded",
        "case_id": case_id,
        "materials_found": sum(1 for m in materials if m["exists"]),
        "contract_status": contract["status"],
        "missing_semantic_fields": missing,
        "render_backend": caps.render_backend(),
        "can_build_deck": caps.can_build_deck(),
    })
    log.info(f"M1 done in {log.elapsed()}s; contract={contract['status']} materials={len(materials)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
