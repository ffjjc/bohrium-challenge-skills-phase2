"""Agent-authored semantic model: loading, source verification, BioIR conversion.

The runtime agent reads the real case material and writes a structured model
(entities, relations, evidence with page/sentence locators and verbatim quotes).
This module never invents content: it checks the model against the actual files
and reports every claim whose quote cannot be found where it says it is.

Model shape (all keys except case_id/entities are optional)::

    {
      "case_id": "...",
      "title": "...",
      "semantic_review": {"by": "runtime agent", "status": "done",
                          "notes": "...", "unresolved": [...]},
      "entities": [{"id","name","type","compartment","species","state","aliases",
                    "evidence": [{"file","locator","quote","supports","conditions",
                                  "reviewed"}]}],
      "interactions": [{"id","src","tgt","type","effect","directed","negated",
                        "uncertain","conditions","mediator","evidence": [...]}],
      "data": [...], "notes": [...], "requirements": [...]
    }
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import extract
from bioir import (BioIR, Compartment, DataMapping, Entity, Evidence, Interaction,
                   UncertaintyRecord, ENTITY_TYPES, REL_TYPES)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _sentences_by_page(text: str) -> List[Tuple[str, int, str]]:
    """Split page-tagged or plain text into (page, index, sentence) triples."""
    out: List[Tuple[str, int, str]] = []
    page = "p.1"
    idx = 0
    for line in text.split("\n"):
        s = line.strip()
        if s.startswith("[p.") and s.endswith("]"):
            page = s.strip("[]")
            continue
        for sent in extract.split_sentences(line):
            idx += 1
            out.append((page, idx, sent))
    return out


def _parse_locator(locator: str) -> Tuple[Optional[str], Optional[int]]:
    page = None
    m = re.search(r"p\.(\d+)", locator or "")
    if m:
        page = f"p.{m.group(1)}"
    m2 = re.search(r"(?:sentence|句)\s*(\d+)", locator or "")
    return page, int(m2.group(1)) if m2 else None


def verify(model: Dict[str, Any], case: Dict[str, Any], base_dir: str) -> Dict[str, Any]:
    """Check model structure and evidence against the real material files."""
    issues: List[Dict[str, str]] = []
    stats = {"entities": 0, "interactions": 0, "evidence": 0, "quotes_found": 0,
             "quotes_missing": 0, "locators_checked": 0}

    def add(code: str, severity: str, message: str, ref: str = "") -> None:
        issues.append({"code": code, "severity": severity, "message": message, "ref": ref,
                       "gate": "science"})

    if not isinstance(model, dict):
        add("M001", "P0", "agent model is not a JSON object")
        return {"issues": issues, "stats": stats}

    declared = {m.get("path", "") for m in case.get("materials", []) or []}
    cache: Dict[str, str] = {}
    for rel in declared:
        p = os.path.join(base_dir, rel)
        if os.path.exists(p):
            text, _ = extract.material_text(p)
            cache[rel] = text

    def check_evidence(ev: Dict[str, Any], owner: str) -> Optional[str]:
        stats["evidence"] += 1
        f = ev.get("file", "")
        loc = ev.get("locator", "")
        quote = ev.get("quote", "")
        if not f or not loc or not quote:
            add("M002", "P0", f"{owner} evidence lacks file/locator/quote", owner)
            return None
        if f not in cache:
            add("M004", "P0", f"{owner} evidence points to a file that is not a declared material: {f}",
                owner)
            return None
        text = cache[f]
        hay = _norm(text)
        needle = _norm(quote)
        if needle and needle in hay:
            stats["quotes_found"] += 1
        else:
            stats["quotes_missing"] += 1
            add("M006", "P0", f"{owner} quote not found in {f}: {quote[:80]!r}", owner)
        page, sent_no = _parse_locator(loc)
        if sent_no is not None:
            stats["locators_checked"] += 1
            sents = _sentences_by_page(text)
            target = [s for s in sents if s[1] == sent_no and (page is None or s[0] == page)]
            if not target:
                add("M005", "P1", f"{owner} locator {loc} does not resolve in {f}", owner)
            elif _norm(quote) and _norm(quote) not in _norm(target[0][2]):
                add("M005", "P1",
                    f"{owner} quote is not part of the sentence named by locator {loc}", owner)
        return None

    ents = model.get("entities") or []
    if not isinstance(ents, list):
        add("M001", "P0", "entities must be a list")
        ents = []
    ids = set()
    for ent in ents:
        stats["entities"] += 1
        eid = ent.get("id") or ent.get("name")
        if not eid:
            add("M003", "P0", "entity without id/name")
            continue
        if eid in ids:
            add("M003", "P0", f"duplicate entity id {eid}", eid)
        ids.add(eid)
        if ent.get("type") and ent["type"] not in ENTITY_TYPES:
            add("M007", "P0", f"invalid entity type '{ent['type']}' for {eid}", eid)
        evs = ent.get("evidence") or []
        if not evs:
            add("M002", "P0", f"entity {eid} has no evidence", eid)
        for ev in evs:
            check_evidence(ev, f"entity {eid}")

    ints = model.get("interactions") or []
    if not isinstance(ints, list):
        add("M001", "P0", "interactions must be a list")
        ints = []
    for it in ints:
        stats["interactions"] += 1
        iid = it.get("id") or f"I{stats['interactions']}"
        if it.get("src") not in ids or it.get("tgt") not in ids:
            add("M003", "P0", f"interaction {iid} has an endpoint that is not a declared entity", iid)
        if it.get("type") not in REL_TYPES:
            add("M007", "P0", f"invalid relation type '{it.get('type')}' for {iid}", iid)
        if it.get("negated") and it.get("effect") in ("positive", "negative"):
            add("M008", "P0", f"negated relation {iid} carries polarity '{it['effect']}'", iid)
        evs = it.get("evidence") or []
        if not evs:
            add("M002", "P0", f"interaction {iid} has no evidence", iid)
        for ev in evs:
            check_evidence(ev, f"interaction {iid}")

    review = model.get("semantic_review") or {}
    if not review.get("status"):
        add("M010", "P1", "agent model does not state the semantic review status", "")
    return {"issues": issues, "stats": stats, "review": review}


def to_ir(model: Dict[str, Any], case: Dict[str, Any]) -> BioIR:
    """Convert a verified agent model into BioIR (evidence objects included)."""
    case_id = str(model.get("case_id") or case.get("case_id") or "case")
    ir = BioIR(case_id=case_id, mode=model.get("mode") or
               (case.get("task") or {}).get("mode", "generate"),
               title=model.get("title") or case.get("title", ""))
    review = model.get("semantic_review") or {}
    ir.semantic_review = {
        "mode": "agent_model",
        "by": review.get("by", "runtime agent"),
        "status": review.get("status", ""),
        "notes": review.get("notes", ""),
        "unresolved": len(model.get("unresolved", []) or review.get("unresolved", []) or []),
    }
    raw_unresolved = model.get("unresolved", []) or review.get("unresolved", []) or []
    for item in raw_unresolved:
        if isinstance(item, dict):
            ir.unresolved.append(item)
        else:
            ir.unresolved.append({"kind": "agent_noted", "reason": str(item),
                                  "locator": "", "clause": ""})
    ir.extraction_notes.extend(model.get("notes", []) or [])
    ir.task_requirements.extend(model.get("requirements", []) or [])
    for comp in model.get("compartments", []) or extract.DEFAULT_COMPARTMENTS:
        ir.compartments.append(Compartment(
            id=comp.get("id") or comp.get("name"), name=comp.get("name", comp.get("id")),
            parent=comp.get("parent", ""), membrane=bool(comp.get("membrane", False))))

    counter = {"n": 0}

    def evidence_objects(rows: List[Dict[str, Any]], supports: str) -> List[str]:
        out = []
        for ev in rows or []:
            counter["n"] += 1
            eid = ev.get("id") or f"EV-{case_id}-{counter['n']:03d}"
            obj = Evidence(
                id=eid, file=ev.get("file", ""), locator=ev.get("locator", ""),
                quote=ev.get("quote", ""), confidence=ev.get("confidence", "asserted"),
                supports=ev.get("supports", supports),
                conditions=list(ev.get("conditions", []) or []),
                reviewed=ev.get("reviewed", "agent_reviewed"),
                review_note=ev.get("review_note", ""))
            out.append(ir.add_evidence(obj))
        return out

    for ent in model.get("entities", []) or []:
        evs = evidence_objects(ent.get("evidence", []), f"entity: {ent.get('name')}")
        ir.entities.append(Entity(
            id=ent.get("id") or ent.get("name"), name=ent.get("name", ent.get("id")),
            type=ent.get("type", "unknown"), species=ent.get("species", ""),
            aliases=list(ent.get("aliases", []) or []), state=ent.get("state", ""),
            compartment=ent.get("compartment", ""), evidence=evs,
            uncertain=bool(ent.get("uncertain", False)), note=ent.get("note", "")))
    for it in model.get("interactions", []) or []:
        evs = evidence_objects(it.get("evidence", []),
                               f"{it.get('src')} {it.get('type')} {it.get('tgt')}")
        inter = Interaction(
            id=it.get("id") or f"R{len(ir.interactions)+1:02d}",
            src=it.get("src", ""), tgt=it.get("tgt", ""), type=it.get("type", "unknown"),
            directed=bool(it.get("directed", it.get("type") not in ("binding", "association"))),
            effect=it.get("effect", "negated" if it.get("negated") else
                          {"activation": "positive", "inhibition": "negative"}.get(
                              it.get("type"), "unknown")),
            evidence=evs, conditions=list(it.get("conditions", []) or []),
            uncertain=bool(it.get("uncertain", False)), mediator=it.get("mediator", ""),
            negated=bool(it.get("negated", False)),
            modality=it.get("modality", "negated" if it.get("negated") else
                            "conditional" if it.get("conditions") else
                            "hedged" if it.get("uncertain") else "asserted"))
        ir.interactions.append(inter)
        if inter.uncertain and not inter.negated:
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                kind="low_confidence_relation", detail=it.get("note", "hedged in source"),
                action="dotted_edge_with_question_mark", evidence=evs))
        if inter.negated:
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                kind="negated_statement", detail=it.get("note", "negated in source"),
                action="dashed_edge_with_cross", evidence=evs))
    for d in model.get("data", []) or []:
        ir.data_mappings.append(DataMapping(
            id=d.get("id") or f"D{len(ir.data_mappings)+1:02d}", entity=d.get("entity", ""),
            metric=d.get("metric", "value"), value=d.get("value"), unit=d.get("unit", ""),
            group=d.get("group", ""), timepoint=d.get("timepoint", ""),
            signif=d.get("signif", ""), source=d.get("source", ""),
            transform=d.get("transform", "none"), channel=d.get("channel", "fill"),
            encoding_value=str(d.get("encoding", "")), missing=bool(d.get("missing", False))))
    if not ir.compartments:
        for comp in extract.DEFAULT_COMPARTMENTS:
            ir.compartments.append(Compartment(id=comp["id"], name=comp["name"],
                                               membrane=bool(comp.get("membrane", False))))
    return ir


def scaffold(case: Dict[str, Any], base_dir: str) -> Dict[str, Any]:
    """Skeleton for the runtime agent: material inventory + declared hints, no answers."""
    materials = []
    for mat in case.get("materials", []) or []:
        rel = mat.get("path", "")
        p = os.path.join(base_dir, rel)
        entry = {"file": rel, "exists": os.path.exists(p), "type": mat.get("type", "")}
        if os.path.exists(p) and os.path.splitext(p)[1].lower() != ".svg":
            text, info = extract.material_text(p)
            entry["chars"] = len(text)
            entry["preview"] = text[:800]
            entry["info"] = info
        materials.append(entry)
    task = extract.find_task_file(case, base_dir)
    return {
        "instructions": [
            "Read the material files listed below and the task statement if present.",
            "Write entities and interactions with verbatim quotes and a locator "
            "(p.N sentence M for PDF, sentence M for text).",
            "Mark negation, conditions, hedging, conflicting claims and unresolved items "
            "explicitly instead of guessing.",
            "Do not add mechanism steps that the material does not state.",
            "Set semantic_review.status to 'done' only after re-reading the sources.",
        ],
        "case_id": case.get("case_id", ""),
        "materials": materials,
        "task_file": os.path.relpath(task, base_dir).replace("\\", "/") if task else None,
        "entity_hints": case.get("entity_hints", []) or [],
        "template": {"case_id": case.get("case_id", ""), "title": case.get("title", ""),
                     "semantic_review": {"by": "runtime agent", "status": "", "notes": "",
                                         "unresolved": []},
                     "entities": [], "interactions": [], "data": [], "notes": [],
                     "unresolved": []},
    }
