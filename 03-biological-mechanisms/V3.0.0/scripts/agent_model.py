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
                   UncertaintyRecord, ENTITY_TYPES, REL_TYPES, MODALITIES,
                   MEMBRANE_ASSOCIATIONS)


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


# Active-voice direction cues by relation type. Passive forms are handled separately
# ("B is activated by A") so a reversed active statement can be detected.
_DIRECTION_CUES = {
    "activation": r"\b(?:activates?|induces?|promotes?|stimulates?|upregulates?|drives?|increases?|诱导|激活|促进)\b",
    "inhibition": r"\b(?:inhibits?|represses?|suppresses?|blocks?|reduces?|抑制|阻遏)\b",
    "expression_regulation": r"\b(?:activates?|induces?|represses?|upregulates?|downregulates?|调控|激活|抑制)\b",
    "phosphorylation": r"\bphosphorylates?\b|磷酸化",
    "dephosphorylation": r"\bdephosphorylates?\b|去磷酸化",
    "ubiquitination": r"\bubiquitinates?\b|泛素化",
    "recruitment": r"\brecruits?|招募\b",
    "transport": r"\b(?:translocates?|transports?|moves?|enters?|exports?|imports?|shuttles?|易位|转运)\b",
    "stabilization": r"\b(?:stabilizes?|stabilises?)\b|稳定",
    "requirement": r"\b(?:is\s+required\s+for|are\s+required\s+for|is\s+not\s+required\s+for|not\s+required\s+for|requires?|需要)\b",
    "binding": r"\bbinds?|结合\b",
    "association": r"\b(?:associates?|correlates?|co-?localizes?)\b",
}
_PASSIVE_CUE = re.compile(
    r"\b(?:activated|induced|inhibited|repressed|phosphorylated|dephosphorylated|"
    r"recruited|transported|stabilized|stabilised|regulated|ubiquitinated)\s+by\b", re.I)


def _entity_name(ent: Dict[str, Any]) -> str:
    return (ent.get("name") or ent.get("id") or "").strip().lower()


def _name_position(text: str, ent: Dict[str, Any]) -> int:
    """Earliest position of an entity name or alias in text, -1 if absent."""
    names = [ent.get("name"), ent.get("id")] + list(ent.get("aliases", []) or [])
    positions = []
    for name in names:
        n = (name or "").strip().lower()
        if not n:
            continue
        pos = text.find(n)
        if pos >= 0:
            positions.append(pos)
    return min(positions) if positions else -1


def _interaction_support(ent_src: Dict[str, Any], ent_tgt: Dict[str, Any],
                         it: Dict[str, Any], quote: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (code, message) if a quote does not support the stated relation direction.

    Deterministic checks only: both endpoints must be named in the quote; an active
    voice cue must not place the endpoints in the order opposite to the model.
    What this cannot decide is marked for native-agent review (M014)."""
    q = (quote or "").lower()
    if not q.strip():
        return "M014", "relation evidence quote is empty"
    ps, pt = _name_position(q, ent_src), _name_position(q, ent_tgt)
    if ps < 0 or pt < 0:
        missing = []
        if ps < 0:
            missing.append(ent_src.get("name") or ent_src.get("id"))
        if pt < 0:
            missing.append(ent_tgt.get("name") or ent_tgt.get("id"))
        return ("M014", "relation evidence quote does not mention endpoint(s) "
                        f"{missing}; quote may be unrelated to this relation, requires native "
                        "Agent semantic review")
    rtype = it.get("type", "")
    passive = _PASSIVE_CUE.search(q)
    if passive:
        # passive: target is the grammatical subject before the cue, source follows 'by'
        if ps < pt:
            return ("M013", "evidence is passive voice but places the source before the target "
                            f"({ent_src.get('name')} -> {ent_tgt.get('name')}); stated direction is reversed")
        return None, None
    cue = _DIRECTION_CUES.get(rtype)
    if cue:
        m = re.search(cue, q)
        if m and pt < m.start() < ps:
            return ("M013", "active-voice evidence places the target before the cue and the source "
                            f"after it; relation {ent_src.get('name')} -> {ent_tgt.get('name')} is "
                            f"reversed relative to the quoted sentence")
    return None, None


def _parse_data_source(source: str) -> Tuple[str, str]:
    s = (source or "").strip()
    if not s:
        return "", ""
    if "#" in s:
        f, loc = s.split("#", 1)
        return f.strip(), loc.strip()
    m = re.match(r"^(.+?\.(?:csv|tsv|txt|json|jsonl|xlsx|xls|md))(?::(.+))?$", s, re.I)
    if m:
        return m.group(1).strip(), (m.group(2) or "").strip()
    if ":" in s:
        f, loc = s.split(":", 1)
        return f.strip(), loc.strip()
    return s, ""


def _verify_data_source(source: str, value: Any, base_dir: str) -> Tuple[bool, str]:
    """Check a declared data mapping source against a real data file on disk."""
    f, loc = _parse_data_source(source)
    if not f:
        return False, "data mapping has no source file"
    cand = f if os.path.isabs(f) else os.path.join(base_dir, f)
    if not os.path.exists(cand) or not os.path.isfile(cand):
        return False, f"data source file not found: {f}"
    if os.path.getsize(cand) == 0:
        return False, f"data source file is empty: {f}"
    try:
        text = open(cand, "r", encoding="utf-8-sig", errors="replace").read()
    except Exception as exc:
        return False, f"data source file unreadable: {f}: {exc}"
    if loc:
        m = re.search(r"(?:row|line|r|l)?\s*(\d+)", loc, re.I)
        if m:
            lines = [ln for ln in text.splitlines() if ln.strip()]
            n = int(m.group(1))
            if n < 1 or n > len(lines):
                return False, f"data source locator {loc} is outside {f} ({len(lines)} lines)"
            if value is not None and not isinstance(value, bool):
                probe = str(value)
                if probe not in lines[n - 1] and probe.rstrip("0").rstrip(".") not in lines[n - 1]:
                    return False, f"value {value!r} not found at {loc} in {f}"
    elif value is not None and not isinstance(value, bool):
        probe = str(value)
        if probe not in text and probe.rstrip("0").rstrip(".") not in text:
            return False, f"value {value!r} not found in {f}"
    return True, "source verified"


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

    expected_case_id = str(case.get("case_id") or "")
    model_case_id = str(model.get("case_id") or "")
    if expected_case_id and model_case_id and model_case_id != expected_case_id:
        add("M015", "P0", f"model case_id {model_case_id!r} does not match the authoritative "
                           f"case.json case_id {expected_case_id!r}; the model cannot override it",
            "case_id")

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
    by_name = {}
    for ent in ents:
        stats["entities"] += 1
        eid = ent.get("id") or ent.get("name")
        if not eid:
            add("M003", "P0", "entity without id/name")
            continue
        if eid in ids:
            add("M003", "P0", f"duplicate entity id {eid}", eid)
        ids.add(eid)
        by_name[(ent.get("name") or eid).strip().lower()] = eid
        if ent.get("type") and ent["type"] not in ENTITY_TYPES:
            add("M007", "P0", f"invalid entity type '{ent['type']}' for {eid}", eid)
        if ent.get("membrane_association") and ent["membrane_association"] not in MEMBRANE_ASSOCIATIONS:
            add("M007", "P1", f"entity {eid} has unknown membrane_association "
                               f"'{ent['membrane_association']}'", eid)
        for member in ent.get("members", []) or []:
            if member not in ids and (member or "").strip().lower() not in by_name:
                add("M009", "P1", f"complex {eid} lists member '{member}' that is not a declared entity", eid)
        evs = ent.get("evidence") or []
        if not evs:
            add("M002", "P0", f"entity {eid} has no evidence", eid)
        for ev in evs:
            check_evidence(ev, f"entity {eid}")

    ints = model.get("interactions") or []
    if not isinstance(ints, list):
        add("M001", "P0", "interactions must be a list")
        ints = []
    ent_by_id = {e.get("id") or e.get("name"): e for e in ents if (e.get("id") or e.get("name"))}
    for it in ints:
        stats["interactions"] += 1
        iid = it.get("id") or f"I{stats['interactions']}"
        if it.get("src") not in ids or it.get("tgt") not in ids:
            add("M003", "P0", f"interaction {iid} has an endpoint that is not a declared entity", iid)
        if it.get("type") not in REL_TYPES:
            add("M007", "P0", f"invalid relation type '{it.get('type')}' for {iid}", iid)
        modality = it.get("modality")
        if modality and modality not in MODALITIES:
            add("M010", "P1", f"interaction {iid} has unknown modality '{modality}'", iid)
        if it.get("negated") and it.get("effect") in ("positive", "negative", "not_required"):
            add("M008", "P0", f"negated relation {iid} carries polarity '{it['effect']}'", iid)
        if it.get("negated") and modality == "not_required":
            add("M008", "P0", f"relation {iid} is both negated and not_required; these are different claims", iid)
        if (modality == "not_required" or it.get("effect") == "not_required") and \
                it.get("effect") in ("positive", "negative"):
            add("M008", "P0", f"not_required relation {iid} carries polarity '{it['effect']}'", iid)
        if modality == "unsupported":
            add("M011", "P1", f"relation {iid} is marked unsupported; it will be kept as an "
                               f"unresolved record and not drawn", iid)
        if it.get("type") == "transport" and it.get("src") in ent_by_id:
            src_ent = ent_by_id[it["src"]]
            tgt_ent = ent_by_id.get(it.get("tgt")) or {}
            if src_ent.get("compartment") and tgt_ent.get("type") == "compartment" and \
                    tgt_ent.get("compartment") == src_ent.get("compartment"):
                add("M012", "P1",
                    f"transport {iid}: {it['src']} is placed in '{src_ent.get('compartment')}' and "
                    f"also transported to the same compartment; if the starting compartment is not "
                    f"stated, leave compartment unset so the molecule sits in the unspecified band", iid)
        evs = it.get("evidence") or []
        if not evs:
            add("M002", "P0", f"interaction {iid} has no evidence", iid)
        support_code = None
        support_msg = ""
        for ev in evs:
            check_evidence(ev, f"interaction {iid}")
            if it.get("src") in ent_by_id and it.get("tgt") in ent_by_id and ev.get("quote"):
                code, msg = _interaction_support(ent_by_id[it["src"]], ent_by_id[it["tgt"]],
                                                  it, ev.get("quote", ""))
                if code == "M013":
                    support_code, support_msg = code, msg
                    break
                if code == "M014" and support_code is None:
                    support_code, support_msg = code, msg
        if support_code:
            add(support_code, "P0" if support_code == "M013" else "P1", support_msg, iid)
        # explicit conditions in the quoted sentence must be carried by the relation
        declared_conds = [str(c).lower() for c in (it.get("conditions") or [])]
        for ev in evs:
            quote = ev.get("quote", "") or ""
            for m in re.finditer(
                    r"\b(?:under|when|after|before|in the absence of|in this strain|"
                    r"in this background|during|in the nucleus|in the cytoplasm|in the cytosol)\s+"
                    r"[^,.;]+", quote, re.I):
                phrase = _norm(m.group(0))
                if not phrase:
                    continue
                if not any(phrase in c or c in phrase for c in declared_conds):
                    add("M020", "P1", f"interaction {iid}: quoted condition {m.group(0).strip()!r} "
                                      f"is not carried by relation conditions", iid)
                    break

    data_rows = model.get("data") or []
    if not isinstance(data_rows, list):
        add("M001", "P0", "data must be a list")
        data_rows = []
    for d in data_rows:
        if not isinstance(d, dict):
            continue
        did = d.get("id") or "data"
        src = d.get("source", "")
        if not src:
            add("M016", "P0", f"data mapping {did} has no data source", did)
            continue
        ok, note = _verify_data_source(src, d.get("value"), base_dir)
        if not ok:
            add("M016", "P0", f"data mapping {did}: {note} (source={src!r}); the value is not "
                              f"verified and must not be drawn as a confirmed numerical fact", did)
        if d.get("missing") and d.get("value") not in (None, ""):
            add("M018", "P1", f"data mapping {did} is marked missing but also carries a value; "
                              f"missing values must not be treated as numbers", did)

    review = model.get("semantic_review") or {}
    if not review.get("status"):
        add("M010", "P1", "agent model does not state the semantic review status", "")
    if ints and review.get("status") == "done" and not review.get("relation_reviews"):
        add("M019", "P2", "semantic_review.relation_reviews is absent: the native Agent's "
                          "per-relation support/direction review is not recorded in the model",
            "")
    return {"issues": issues, "stats": stats, "review": review}


def to_ir(model: Dict[str, Any], case: Dict[str, Any]) -> BioIR:
    """Convert a verified agent model into BioIR (evidence objects included)."""
    case_id = str(case.get("case_id") or model.get("case_id") or "case")
    if model.get("case_id") and case.get("case_id") and str(model.get("case_id")) != str(case.get("case_id")):
        # never let an agent model override the authoritative case.json identity
        case_id = str(case.get("case_id"))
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
        "relation_reviews": len(review.get("relation_reviews", []) or []),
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
            uncertain=bool(ent.get("uncertain", False)), note=ent.get("note", ""),
            members=list(ent.get("members", []) or []),
            membrane_association=ent.get("membrane_association", "")))
    id_by_name = {e.name.strip().lower(): e.id for e in ir.entities}
    for ent in ir.entities:
        ent.members = [m if any(x.id == m for x in ir.entities)
                       else id_by_name.get((m or "").strip().lower(), m)
                       for m in ent.members]
    for it in model.get("interactions", []) or []:
        modality_given = it.get("modality")
        if modality_given == "unsupported":
            # an explicitly unsupported claim is recorded, never drawn as a relation
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}",
                scope=f"interaction:{it.get('id') or it.get('src')}",
                kind="unsupported_claim",
                detail=it.get("note") or "claim marked unsupported in the agent model; not drawn",
                action="not_drawn", evidence=[]))
            ir.unresolved.append({
                "kind": "unsupported_claim",
                "reason": (f"{it.get('src')} {it.get('type')} {it.get('tgt')}: "
                           + (it.get("note") or "source does not support the claim")),
                "locator": "", "clause": ""})
            continue
        negated_flag = bool(it.get("negated", False))
        not_required = (modality_given == "not_required" or it.get("effect") == "not_required"
                        or it.get("semantic_class") == "not_required")
        unknown_flag = modality_given in ("unknown", "unresolved")
        evs = evidence_objects(it.get("evidence", []),
                               f"{it.get('src')} {it.get('type')} {it.get('tgt')}")
        effect = it.get("effect")
        if effect is None:
            effect = ("negated" if negated_flag else "not_required" if not_required else
                      {"activation": "positive", "inhibition": "negative"}.get(
                          it.get("type"), "unknown"))
        if negated_flag:
            effect = "negated"
        elif not_required:
            effect = "not_required"
        modality = (modality_given or ("negated" if negated_flag else
                                       "not_required" if not_required else
                                       "conditional" if it.get("conditions") else
                                       "hedged" if it.get("uncertain") else "asserted"))
        uncertain_flag = (bool(it.get("uncertain", False)) and not negated_flag
                          and not not_required) or unknown_flag
        inter = Interaction(
            id=it.get("id") or f"R{len(ir.interactions)+1:02d}",
            src=it.get("src", ""), tgt=it.get("tgt", ""), type=it.get("type", "unknown"),
            directed=bool(it.get("directed", it.get("type") not in ("binding", "association"))),
            effect=effect,
            evidence=evs, conditions=list(it.get("conditions", []) or []),
            uncertain=uncertain_flag, mediator=it.get("mediator", ""),
            negated=negated_flag, modality=modality, note=it.get("note", ""))
        ir.interactions.append(inter)
        if inter.uncertain and not inter.negated and inter.effect != "not_required":
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                kind=("unknown_claim" if unknown_flag else "low_confidence_relation"),
                detail=it.get("note", "hedged in source"),
                action="dotted_edge_with_question_mark", evidence=evs))
        if inter.effect == "not_required":
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                kind="not_required_statement",
                detail=it.get("note", "source states the factor is not required; "
                                      "no causal or inhibitory claim is drawn"),
                action="dotted_edge_with_open_circle", evidence=evs))
        if inter.negated:
            ir.uncertainties.append(UncertaintyRecord(
                id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                kind="negated_statement", detail=it.get("note", "negated in source"),
                action="dashed_edge_with_cross", evidence=evs))
    base_dir = case.get("_case_dir", "") or ""
    for d in model.get("data", []) or []:
        ok, note = _verify_data_source(d.get("source", ""), d.get("value"), base_dir)
        ir.data_mappings.append(DataMapping(
            id=d.get("id") or f"D{len(ir.data_mappings)+1:02d}", entity=d.get("entity", ""),
            metric=d.get("metric", "value"), value=d.get("value"), unit=d.get("unit", ""),
            group=d.get("group", ""), timepoint=d.get("timepoint", ""),
            signif=d.get("signif", ""), source=d.get("source", ""),
            transform=d.get("transform", "none"), channel=d.get("channel", "fill"),
            encoding_value=str(d.get("encoding", "")), missing=bool(d.get("missing", False)),
            source_verified=ok, source_note=note))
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
    wo_path, wo_data = extract.find_workorder(case, base_dir)
    workorder = None
    if wo_data:
        workorder = {"path": wo_path or "(embedded in case.json)",
                     "keys": sorted(wo_data.keys()),
                     "full_text": json.dumps(wo_data, ensure_ascii=False, indent=2)[:12000],
                     "note": "Read the full workorder text; the program only merges a few "
                             "known keys and this field is not a substitute for the file."}
    return {
        "instructions": [
            "Read the material files listed below, the task statement and the full text of "
            "artifacts/figure-workorder.json if present (not only fields the program recognised).",
            "Write entities and interactions with verbatim quotes and a locator "
            "(p.N sentence M for PDF, sentence M for text).",
            "Distinguish semantic classes explicitly: asserted, conditional, hedged (uncertain), "
            "negated (a stated event that does not occur), not_required (a factor dispensable for "
            "a process; use type 'requirement', effect/modality 'not_required'), unknown "
            "(not determined in the source) and unsupported (not backed by the source; will be "
            "kept as an unresolved record and not drawn).",
            "Model complexes as entities of type 'complex' with a members list; use type "
            "'recruitment' for recruitment and 'stabilization' for complex stabilization. Do not "
            "replace a complex-level statement by a direct relation between its members.",
            "For transport, point the relation at a compartment entity. 'compartment' on a "
            "molecule is where it is depicted; leave it unset when only the destination is stated.",
            "Mark membrane association explicitly (transmembrane / peripheral / associated / "
            "recruited) instead of treating every membrane-band molecule as transmembrane.",
            "Mark negation, conditions, hedging, conflicting claims and unresolved items "
            "explicitly instead of guessing.",
            "For every relation, re-read the quoted sentence and verify that it names both "
            "endpoints, states the same direction (active or passive voice), and carries every "
            "condition and qualifier; record this in semantic_review.relation_reviews with the "
            "supporting proposition, locator, direction, conditions, explicitness and result. "
            "A quote that merely exists in the file is not evidence that it supports the relation.",
            "Every data mapping must cite a real data file and locator that exist in the case "
            "materials (source e.g. 'data.csv:row3' or 'data.json#/data/0'); value, unit, group, "
            "timepoint and significance must come from that source. Never treat a missing value "
            "as zero; unverified values are not drawn as confirmed numbers.",
            "Set the model case_id to the exact case.json case_id; it cannot be overridden.",
            "Do not add mechanism steps that the material does not state.",
            "Set semantic_review.status to 'done' only after re-reading the sources.",
        ],
        "case_id": case.get("case_id", ""),
        "materials": materials,
        "task_file": os.path.relpath(task, base_dir).replace("\\", "/") if task else None,
        "workorder": workorder,
        "entity_hints": case.get("entity_hints", []) or [],
        "template": {"case_id": case.get("case_id", ""), "title": case.get("title", ""),
                     "semantic_review": {"by": "runtime agent", "status": "", "notes": "",
                                         "unresolved": []},
                     "entities": [], "interactions": [], "data": [], "notes": [],
                     "unresolved": []},
    }
