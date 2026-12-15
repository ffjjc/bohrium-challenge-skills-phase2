"""Material reading and evidence-bound model construction.

Two entry points share this module:

* ``build_ir`` — deterministic fallback.  It reads the declared materials and
  parses text with :mod:`semantics`; useful for simple inputs, regression tests
  and for producing a draft that an agent then reviews.
* ``load_agent_model`` (in :mod:`agent_model`) — the primary path.  The runtime
  agent writes a structured model after reading the material, and this module's
  file layer is reused to verify its evidence quotes against the actual sources.

Nothing here invents mechanism steps: every entity and interaction is bound to a
locator in a real input file.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import shutil
from typing import Any, Dict, List, Optional, Tuple

import semantics
from bioir import (BioIR, Compartment, DataMapping, Entity, Evidence,
                   Interaction, UncertaintyRecord)

REL_CUES = semantics.REL_CUES
HEDGES = semantics.HEDGES
TYPE_CUES = semantics.TYPE_CUES
COMPARTMENT_CUES = semantics.COMPARTMENT_CUES
_detect_type = semantics.detect_type
_detect_compartment = semantics.detect_compartment
_membrane_asserted = semantics.membrane_asserted
split_sentences = semantics.split_sentences

DEFAULT_COMPARTMENTS = [
    {"id": "extracellular", "name": "Extracellular", "parent": ""},
    {"id": "plasma_membrane", "name": "Plasma membrane", "parent": "", "membrane": True},
    {"id": "cytoplasm", "name": "Cytoplasm", "parent": ""},
    {"id": "nucleus", "name": "Nucleus", "parent": ""},
]


# ---------------------------------------------------------------- file layer
def _read_text(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def read_pdf(path: str) -> Tuple[str, Dict[str, Any]]:
    """Return page-tagged text via poppler pdftotext when available."""
    exe = shutil.which("pdftotext")
    if not exe:
        return "", {"ok": False, "reason": "pdftotext not available"}
    try:
        proc = subprocess.run([exe, "-layout", "-enc", "UTF-8", path, "-"],
                              capture_output=True, timeout=60)
    except Exception as exc:  # pragma: no cover - environment dependent
        return "", {"ok": False, "reason": f"pdftotext failed: {exc}"}
    if proc.returncode != 0:
        return "", {"ok": False, "reason": f"pdftotext exit {proc.returncode}"}
    text = proc.stdout.decode("utf-8", errors="replace")
    pages = text.split("\f")
    pages = [p for p in pages if p.strip()]
    tagged = "\n".join(f"[p.{i+1}]\n{p}" for i, p in enumerate(pages))
    return tagged, {"ok": True, "pages": len(pages), "chars": len(text)}


def material_text(path: str) -> Tuple[str, Dict[str, Any]]:
    """Text of a material file plus how it was obtained (used for quote checks)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return read_pdf(path)
    try:
        return _read_text(path), {"ok": True}
    except Exception as exc:
        return "", {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------- extraction
def extract_from_text(ir: BioIR, text: str, source_file: str,
                      hints: Dict[str, Dict[str, Any]], page_tagged: bool = False) -> Dict[str, Any]:
    return semantics.parse_text(ir, text, source_file, hints, page_tagged=page_tagged)


def apply_structured_spec(ir: BioIR, spec: Dict[str, Any], source_file: str,
                          locator: str) -> None:
    for comp in spec.get("compartments", []) or []:
        cid = comp.get("id") or comp.get("name", "").lower().replace(" ", "_")
        if any(c.id == cid for c in ir.compartments):
            continue
        ir.compartments.append(Compartment(
            id=cid, name=comp.get("name", cid), parent=comp.get("parent", ""),
            membrane=bool(comp.get("membrane", False))))
    for item in spec.get("entities", []) or []:
        eid = item.get("id") or item.get("name")
        if ir.entity(eid):
            continue
        evid = ir.add_evidence(Evidence(
            id=f"EV-{ir.case_id}-{len(ir.evidence)+1:03d}", file=source_file,
            locator=locator, quote=json.dumps(
                {k: item.get(k) for k in ("name", "type", "state", "compartment")},
                ensure_ascii=False),
            confidence="asserted", supports=f"entity declared: {item.get('name', eid)}"))
        ir.entities.append(Entity(
            id=eid, name=item.get("name", eid), type=item.get("type", "unknown"),
            species=item.get("species", ""), aliases=list(item.get("aliases", [])),
            state=item.get("state", ""), compartment=item.get("compartment", ""),
            evidence=[evid], uncertain=bool(item.get("uncertain", False)),
            note=item.get("note", "")))
    for item in spec.get("interactions", []) or []:
        src = item.get("src") or item.get("source")
        tgt = item.get("tgt") or item.get("target")
        rel = item.get("type", "unknown")
        evid = ir.add_evidence(Evidence(
            id=f"EV-{ir.case_id}-{len(ir.evidence)+1:03d}", file=source_file,
            locator=item.get("locator", locator),
            quote=item.get("quote", f"{src} {rel} {tgt}"),
            confidence=("negated" if item.get("negated") else
                        "uncertain" if item.get("uncertain") else "asserted"),
            supports=item.get("supports", f"{src} {rel} {tgt}"),
            conditions=list(item.get("conditions", [])),
            reviewed=item.get("reviewed", "structure_only")))
        ir.interactions.append(Interaction(
            id=item.get("id") or f"R{len(ir.interactions)+1:02d}", src=src, tgt=tgt,
            type=rel, directed=bool(item.get("directed", rel not in ("binding", "association"))),
            effect=item.get("effect", {"activation": "positive", "inhibition": "negative"}.get(
                rel, "unknown") if not item.get("negated") else "negated"),
            evidence=[evid], conditions=list(item.get("conditions", [])),
            uncertain=bool(item.get("uncertain", False)),
            mediator=item.get("mediator", ""),
            negated=bool(item.get("negated", False)),
            modality=item.get("modality", "negated" if item.get("negated") else
                              "uncertain" if item.get("uncertain") else "asserted")))
        if item.get("uncertain") and not item.get("negated"):
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{ir.interactions[-1].id}",
                kind="low_confidence_relation", detail=item.get("note", "declared uncertain"),
                action="dotted_edge_with_question_mark", evidence=[evid]))
        if item.get("negated"):
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{ir.interactions[-1].id}",
                kind="negated_statement", detail=item.get("note", "declared negated"),
                action="dashed_edge_with_cross", evidence=[evid]))
    for item in spec.get("data", []) or []:
        ir.data_mappings.append(DataMapping(
            id=item.get("id") or f"D{len(ir.data_mappings)+1:02d}",
            entity=item.get("entity", ""), metric=item.get("metric", "value"),
            value=item.get("value"), unit=item.get("unit", ""), group=item.get("group", ""),
            timepoint=item.get("timepoint", ""), signif=item.get("signif", ""),
            source=item.get("source") or locator, transform=item.get("transform", "none"),
            channel=item.get("channel", "fill"), encoding_value=str(item.get("encoding", "")),
            missing=bool(item.get("missing", item.get("value") is None)),
            source_verified=True,
            source_note="value read from the declared structured material itself"))
    for note in spec.get("notes", []) or []:
        ir.extraction_notes.append(str(note))
    for req in spec.get("requirements", []) or []:
        ir.task_requirements.append(dict(req))


def load_case(case_path: str) -> Dict[str, Any]:
    if os.path.isdir(case_path):
        candidate = os.path.join(case_path, "case.json")
        if not os.path.exists(candidate):
            raise FileNotFoundError(f"case.json not found in {case_path}")
        case_path = candidate
    data = json.loads(_read_text(case_path))
    data["_case_file"] = os.path.abspath(case_path)
    data["_case_dir"] = os.path.dirname(os.path.abspath(case_path))
    return data


# ---------------------------------------------------------------- task.md
EDIT_PATTERNS = [
    re.compile(r"(?:把|将)\s*[`「\"']?([^`」\"'，,。\s]+)[`」\"']?\s*(?:改|替换)(?:为|成)\s*[`「\"']?"
               r"([^`」\"'，,。\s]+)"),
    re.compile(r"(?:change|rename|replace)\s+(?:the\s+)?(?:label|text|name|title)?\s*[`\"']?"
               r"([^`\"'，,.\s]+)[`\"']?\s+(?:to|into|with)\s+[`\"']?"
               r"([^`\"'，,.\s]+)", re.IGNORECASE),
]
LEGEND_RE = re.compile(r"(?:图例|legend)[^。.\n]*?(?:包含|包括|含|include[s]?)[：: ]*([^。.\n]+)",
                       re.IGNORECASE)


def _clean_items(blob: str) -> List[str]:
    items = [x.strip(" `、,，.;。()（）") for x in re.split(r"[、,，/]|和|and", blob)]
    return [x for x in items if x and x.lower() not in ("a", "an", "the")]


def parse_task_md(text: str) -> Dict[str, Any]:
    """Extract only requirements the task statement states explicitly."""
    reqs: List[Dict[str, Any]] = []
    ops: List[Dict[str, Any]] = []
    low = text.lower()
    formats = [f for f in ("svg", "png", "pdf") if f in low]
    if formats:
        reqs.append({"id": "T-OUT", "kind": "output_formats", "value": formats,
                     "text": "task names output formats", "required": True})
    for m in LEGEND_RE.finditer(text):
        items = _clean_items(m.group(1))
        if items:
            reqs.append({"id": "T-LEG", "kind": "legend_items", "value": items,
                         "text": m.group(0).strip(), "required": True})
    for i, pat in enumerate(EDIT_PATTERNS):
        for m in pat.finditer(text):
            ops.append({"op": "set_text", "target_text": m.group(1), "value": m.group(2),
                        "from_task": True})
            reqs.append({"id": f"T-EDIT-{i+1}", "kind": "edit", "value": m.group(0),
                         "text": m.group(0), "required": True})
    must = re.search(r"(?:必须包含|must include)[：: ]*([^。.\n]+)", text, re.IGNORECASE)
    if must:
        prefix = text[max(0, must.start() - 60):must.start()].lower()
        names = [] if ("legend" in prefix or "图例" in prefix) else _clean_items(must.group(1))
        if names:
            reqs.append({"id": "T-ENT", "kind": "entities", "value": names,
                         "text": must.group(0).strip(), "required": True})
    return {"requirements": reqs, "edit_operations": ops, "chars": len(text)}


def find_task_file(case: Dict[str, Any], base_dir: str) -> Optional[str]:
    explicit = case.get("task_file")
    if explicit:
        p = explicit if os.path.isabs(explicit) else os.path.join(base_dir, explicit)
        if os.path.exists(p):
            return p
    for cand in (os.path.join(base_dir, "task.md"), os.path.join(base_dir, "TASK.md"),
                 "/input/task.md"):
        if os.path.exists(cand):
            return cand
    return None


WORKORDER_NAMES = ("artifacts/figure-workorder.json", "artifacts/workorder.json",
                   "figure-workorder.json")


def find_workorder(case: Dict[str, Any], base_dir: str) -> Tuple[Optional[str], Dict[str, Any]]:
    """Locate the concrete drawing workorder the runtime may provide.

    The public runtime note says the input is 'actual source plus
    artifacts/figure-workorder.json and data when relevant'.  Its schema is not
    published, so the file is recorded verbatim and only fields that map onto
    existing case keys are merged; nothing is invented when it is absent.
    """
    candidates: List[str] = []
    explicit = case.get("workorder") or case.get("figure_workorder")
    if isinstance(explicit, str):
        candidates.append(explicit if os.path.isabs(explicit) else os.path.join(base_dir, explicit))
    elif isinstance(explicit, dict):
        return None, explicit
    for name in WORKORDER_NAMES:
        candidates.extend([
            os.path.join(base_dir, name),
            os.path.join(os.path.dirname(base_dir), name),
            os.path.join(os.path.dirname(base_dir), "work", name),
            os.path.join("/input", name),
            os.path.join("/app/work", name),
            os.path.join(os.getcwd(), name),
        ])
    for cand in candidates:
        if cand and os.path.exists(cand):
            try:
                data = json.loads(_read_text(cand))
            except Exception:
                continue
            if isinstance(data, dict):
                return cand, data
    return None, {}


def merge_workorder(case: Dict[str, Any], base_dir: str) -> Dict[str, Any]:
    """Merge workorder fields that the case itself does not define; return a report."""
    path, data = find_workorder(case, base_dir)
    report: Dict[str, Any] = {"found": bool(path), "path": None, "keys": [], "merged": []}
    if path:
        report["path"] = path
        report["keys"] = sorted(data.keys())
        for key in ("output_contract", "requirements", "edit_operations", "entity_hints",
                    "data", "title", "task"):
            if key in data and key not in case:
                case[key] = data[key]
                report["merged"].append(key)
        report["workorder"] = data
    elif data:
        report["embedded"] = True
        report["keys"] = sorted(data.keys())
        for key in ("output_contract", "requirements", "edit_operations", "entity_hints",
                    "data", "title"):
            if key in data and key not in case:
                case[key] = data[key]
                report["merged"].append(key)
        report["workorder"] = data
    return report


# ---------------------------------------------------------------- build_ir
def build_ir(case: Dict[str, Any], base_dir: str,
             use_agent_model: bool = False) -> Tuple[BioIR, Dict[str, Any]]:
    case_id = str(case.get("case_id", "")) or "case"
    mode = (case.get("task") or {}).get("mode", case.get("mode", "generate"))
    ir = BioIR(case_id=case_id, mode=mode,
               title=(case.get("task") or {}).get("title", case.get("title", "")))
    ir.semantic_review = {"mode": "agent_model" if use_agent_model else "deterministic_fallback",
                          "semantic_review": "", "unresolved": 0}
    hints: Dict[str, Dict[str, Any]] = {}
    for h in case.get("entity_hints", []) or []:
        key = (h.get("name") or h.get("id", "")).lower()
        hints[key] = h
        for al in h.get("aliases", []) or []:
            hints[al.lower()] = h
    for comp in case.get("compartments", []) or DEFAULT_COMPARTMENTS:
        ir.compartments.append(Compartment(
            id=comp.get("id") or comp.get("name"), name=comp.get("name", comp.get("id")),
            parent=comp.get("parent", ""), membrane=bool(comp.get("membrane", False))))

    report: Dict[str, Any] = {"materials": [], "pdf": {}, "required_missing": [],
                              "optional_missing": [], "task_file": None, "task_requirements": []}
    for idx, mat in enumerate(case.get("materials", []) or []):
        rel_path = mat.get("path", "")
        suffix = os.path.splitext(rel_path)[1].lstrip(".").lower()
        mtype = (mat.get("type") or "").lower()
        if not mtype:
            mtype = {"md": "text", "markdown": "text", "txt": "text", "text": "text",
                     "json": "json", "pdf": "pdf", "svg": "svg"}.get(suffix, "")
        full = os.path.join(base_dir, rel_path) if rel_path else ""
        required = bool(mat.get("required", True))
        entry = {"index": idx, "type": mtype, "path": rel_path, "ok": False, "required": required}
        try:
            if mtype == "text":
                text = _read_text(full)
                stats = extract_from_text(ir, text, rel_path, hints)
                entry.update(ok=True, chars=len(text), parse=stats)
            elif mtype == "json":
                spec = json.loads(_read_text(full))
                apply_structured_spec(ir, spec, rel_path, f"{rel_path}#/")
                entry.update(ok=True, entities=len(spec.get("entities", []) or []))
            elif mtype == "pdf":
                text, info = read_pdf(full)
                report["pdf"] = info
                stats = {}
                if text:
                    stats = extract_from_text(ir, text, rel_path, hints, page_tagged=True)
                entry.update(ok=bool(text), info=info, parse=stats)
            elif mtype == "svg":
                entry.update(ok=os.path.exists(full), role=mat.get("role", "existing_figure"))
                ir.drawing_constraints.setdefault("input_artifacts", []).append(rel_path)
            else:
                entry.update(ok=False, reason=f"unsupported material type '{mtype}'")
        except Exception as exc:
            entry.update(ok=False, reason=f"{type(exc).__name__}: {exc}")
        if not entry["ok"]:
            (report["required_missing"] if required else report["optional_missing"]).append(rel_path)
        report["materials"].append(entry)

    task_path = find_task_file(case, base_dir)
    if task_path:
        task_text = _read_text(task_path)
        parsed = parse_task_md(task_text)
        report["task_file"] = os.path.relpath(task_path, base_dir).replace("\\", "/")
        report["task_requirements"] = parsed["requirements"]
        ir.task_requirements.extend(parsed["requirements"])
        for op in parsed["edit_operations"]:
            ir.edit_operations.append(op)
        ir.drawing_constraints.setdefault("task_text", task_text[:4000])

    for op in case.get("edit_operations", []) or []:
        if op not in ir.edit_operations:
            ir.edit_operations.append(op)
    wo = merge_workorder(case, base_dir)
    report["workorder"] = {k: v for k, v in wo.items() if k != "workorder"}
    if wo.get("workorder"):
        report["workorder"]["workorder"] = wo["workorder"]
    for req in case.get("requirements", []) or []:
        ir.task_requirements.append(dict(req))
    for key in ("layout", "style", "constraints"):
        if isinstance(case.get(key), dict):
            ir.drawing_constraints.setdefault(key, case[key])
    report["entities"] = len(ir.entities)
    report["relations"] = len(ir.interactions)
    report["negated"] = sum(1 for i in ir.interactions if i.negated)
    report["unresolved"] = len(ir.unresolved)
    return ir, report
