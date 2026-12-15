"""Sentence-level semantic parsing used by the deterministic fallback path.

This module is deliberately conservative.  It splits a sentence into clauses,
locates one relation cue per clause, resolves the two endpoints (including
passive voice), and records negation, conditions and hedging as separate
properties instead of folding them into polarity.

Nothing here invents knowledge: a relation is only emitted when both endpoints
and a cue are present in the same clause, and every emitted relation carries the
quoted clause as evidence.  Anything the parser cannot resolve is written to
``ir.unresolved`` for the agent or the user to settle.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from bioir import BioIR, Compartment, Entity, Evidence, Interaction, UncertaintyRecord

# ---------------------------------------------------------------- cue tables
# longest / most specific first: "inhibited by" must win over "inhibits"
REL_CUES: List[Tuple[str, str]] = [
    ("is not required for", "requirement"), ("are not required for", "requirement"),
    ("not required for", "requirement"), ("is dispensable for", "requirement"),
    ("is required for", "requirement"), ("are required for", "requirement"),
    ("required for", "requirement"),
    ("stabilizes", "stabilization"), ("stabilises", "stabilization"),
    ("stabilize", "stabilization"), ("stabilise", "stabilization"),
    ("stabilization of", "stabilization"), ("stabilisation of", "stabilization"),
    ("is inhibited by", "inhibition"), ("are inhibited by", "inhibition"),
    ("inhibited by", "inhibition"), ("is repressed by", "inhibition"),
    ("repressed by", "inhibition"), ("is activated by", "activation"),
    ("are activated by", "activation"), ("activated by", "activation"),
    ("induced by", "activation"), ("driven by", "activation"),
    ("does not activate", "activation"), ("do not activate", "activation"),
    ("does not inhibit", "inhibition"), ("do not inhibit", "inhibition"),
    ("cannot activate", "activation"), ("cannot inhibit", "inhibition"),
    ("去磷酸化", "dephosphorylation"), ("dephosphorylates", "dephosphorylation"),
    ("磷酸化", "phosphorylation"), ("phosphorylates", "phosphorylation"),
    ("泛素化", "ubiquitination"), ("ubiquitinates", "ubiquitination"),
    ("解离", "dissociation"), ("dissociates", "dissociation"),
    ("募集", "recruitment"), ("recruits", "recruitment"),
    ("转运", "transport"), ("易位", "transport"), ("translocates", "transport"),
    ("跨膜", "transport"),
    ("结合", "binding"), ("binds", "binding"),
    ("激活", "activation"), ("促进", "activation"), ("上调", "activation"),
    ("增强", "activation"), ("诱导", "activation"),
    ("activates", "activation"), ("activate", "activation"),
    ("promotes", "activation"), ("promote", "activation"), ("drives", "activation"),
    ("upregulates", "activation"), ("enhances", "activation"), ("induces", "activation"),
    ("抑制", "inhibition"), ("下调", "inhibition"), ("阻断", "inhibition"),
    ("减弱", "inhibition"), ("inhibits", "inhibition"), ("inhibit", "inhibition"),
    ("suppresses", "inhibition"), ("represses", "inhibition"), ("blocks", "inhibition"),
    ("相关", "association"), ("关联", "association"),
    ("correlates", "association"), ("associates", "association"),
]

NEGATION_CUES = (
    "does not", "do not", "did not", "is not", "are not", "was not", "were not",
    "cannot", "can not", "can't", "doesn't", "don't", "not ", "no longer",
    "fails to", "failed to", "不能", "不会", "不再", "并未", "没有", "并非", "无法", "不",
)

CONDITION_STARTS = (
    "under ", "in the presence of ", "in the absence of ", "when ", "if ",
    "after ", "following ", "in this strain", "in this background",
    "在", "当", "若", "如果", "条件下",
)

HEDGES = ("可能", "提示", "推测", "疑似", "尚未", "据报", "may", "might", "could",
          "suggest", "suggests", "putative", "possibly", "unclear", "appears to")

TYPE_CUES = [
    ("复合物", "complex"), ("complex", "complex"),
    ("家族", "family"), ("family", "family"),
    ("基因", "gene"), ("gene", "gene"),
    ("蛋白", "protein"), ("protein", "protein"),
    ("小分子", "small_molecule"), ("inhibitor", "small_molecule"),
    ("细胞", "cell_type"), ("cell line", "cell_type"),
    ("表型", "phenotype"), ("phenotype", "phenotype"),
]

COMPARTMENT_CUES = [
    ("细胞核", "nucleus"), ("核内", "nucleus"), ("nucleus", "nucleus"), ("nuclear", "nucleus"),
    ("细胞质", "cytoplasm"), ("胞质", "cytoplasm"), ("cytoplasm", "cytoplasm"),
    ("细胞膜", "plasma_membrane"), ("质膜", "plasma_membrane"),
    ("plasma membrane", "plasma_membrane"), ("membrane", "plasma_membrane"),
    ("线粒体", "mitochondrion"), ("mitochondri", "mitochondrion"),
    ("内质网", "er"), ("endoplasmic", "er"),
    ("高尔基", "golgi"), ("golgi", "golgi"),
    ("细胞外", "extracellular"), ("extracellular", "extracellular"),
    ("细胞核外", "cytoplasm"), ("溶酶体", "lysosome"), ("lysosom", "lysosome"),
]

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "also", "then", "that", "this", "these",
    "those", "it", "its", "in", "on", "at", "by", "to", "of", "with", "from", "as",
    "is", "are", "was", "were", "be", "been", "being", "has", "have", "had", "not",
    "no", "does", "do", "did", "can", "could", "may", "might", "will", "would",
    "which", "while", "when", "where", "after", "before", "during", "under",
    "both", "each", "all", "via", "per", "than", "into", "within", "without",
    "we", "our", "they", "their", "here", "there", "however", "moreover", "thus",
    "data", "results", "figure", "table", "study", "shown", "observed",
    "growth", "factor", "factors", "network", "dense", "export", "import",
    "repeatable", "repeat", "run", "task", "material", "materials", "source",
    "sources", "note", "notes", "summary", "overview", "panel", "scheme",
    "discussion", "introduction", "background", "abstract", "method", "methods",
    "modification", "phosphorylated", "binding", "correlation", "expression",
    "hedged", "uncertain", "negated", "activation", "inhibition", "transport",
    "cell", "cells", "cycle", "arrest", "damage", "pathway", "pathways",
    "signaling", "signalling", "protein", "proteins", "kinase", "kinases",
    "gene", "genes", "complex", "complexes", "level", "levels", "activity",
    "treatment", "response", "effect", "effects", "mouse", "mice", "human",
    "patients", "model", "models", "condition", "conditions", "dose", "time",
    "day", "days", "hour", "hours", "addition", "absence", "presence",
    "的", "和", "与", "及", "在", "中", "后", "前", "被", "这", "那", "其", "该",
}

PRONOUNS = {"it", "its", "they", "them", "this", "these", "该", "其", "它"}

CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
CJK_RUN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]{2,}")
LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*")
CLAUSE_SPLIT = re.compile(r"(?:;|；|,?\s+and\s+|,\s*and\s+|，?并且|，?同时|，?而)")
SENT_END = "。．.!?！？"


def detect_type(name: str, sentence: str, hints: Dict[str, Dict[str, Any]]) -> str:
    hint = hints.get(name.lower(), {})
    if hint.get("type"):
        return hint["type"]
    window = sentence.lower()
    for cue, etype in TYPE_CUES:
        if cue in window:
            return etype
    if name.isupper() and len(name) <= 8:
        return "gene"
    return "unknown"


def detect_compartment(sentence: str) -> str:
    low = sentence.lower()
    for cue, cid in COMPARTMENT_CUES:
        if cue and cue.lower() in low:
            return cid
    return ""


def membrane_asserted(sentence: str) -> bool:
    low = sentence.lower()
    return ("跨膜" in sentence) or ("transmembrane" in low) or ("膜蛋白" in sentence)


def split_sentences(line: str) -> List[str]:
    out, buf = [], ""
    for ch in line:
        buf += ch
        if ch in SENT_END:
            if buf.strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def split_clauses(sentence: str) -> List[str]:
    parts = [p.strip(" ，,") for p in CLAUSE_SPLIT.split(sentence) if p and p.strip(" ，,")]
    return parts or [sentence]


def find_cue(clause: str) -> Optional[Tuple[str, str, int]]:
    low = clause.lower()
    best: Optional[Tuple[str, str, int]] = None
    for cue, rel in REL_CUES:
        pos = low.find(cue.lower())
        if pos < 0:
            continue
        if best is None or len(cue) > len(best[0]):
            best = (cue, rel, pos)
    return best


_NEG_RE = None


def _negation_re() -> "re.Pattern[str]":
    global _NEG_RE
    if _NEG_RE is None:
        parts = []
        for cue in sorted(set(NEGATION_CUES), key=len, reverse=True):
            if cue == "不":
                parts.append(r"(?<![A-Za-z0-9_])不(?!同)")
            else:
                parts.append(re.escape(cue))
        _NEG_RE = re.compile("|".join(parts), re.IGNORECASE)
    return _NEG_RE


def negation_hits(clause: str) -> List[str]:
    """Non-overlapping negation markers (longest cue wins at each position)."""
    return [m.group(0) for m in _negation_re().finditer(clause or "")]


def negated(clause: str) -> Tuple[bool, bool]:
    """Return (negated, double_negation) for a clause."""
    hits = negation_hits(clause)
    if not hits:
        return False, False
    if len(hits) >= 2:
        return False, True
    return True, False


def conditions(clause: str) -> List[str]:
    low = clause.lower()
    out = []
    for marker in CONDITION_STARTS:
        pos = low.find(marker)
        if pos >= 0:
            tail = clause[pos:].strip(" .。;；,")
            if tail and tail not in out:
                out.append(tail)
            break
    return out


def _strip_edge(token: str) -> str:
    return token.strip(" \t\r\n.,;:。，；：、()（）[]【】\"'“”‘’")


def _span_ok(token: str, cue_words: set) -> bool:
    low = token.lower()
    if low in STOPWORDS or low in cue_words:
        return False
    if len(token) < 2:
        return False
    return True


def _latin_candidates(clause: str, cue: str) -> List[Tuple[int, int, str]]:
    cue_words = {c.lower() for c, _ in REL_CUES}
    out = []
    for m in LATIN_TOKEN.finditer(clause):
        token = _strip_edge(m.group(0))
        if not token or not _span_ok(token, cue_words):
            continue
        has_upper = any(ch.isupper() for ch in token)
        has_digit = any(ch.isdigit() for ch in token)
        if has_upper or has_digit:
            out.append((m.start(), m.start() + len(token), token))
    return out


def _cjk_candidates(clause: str, cue: str) -> List[Tuple[int, int, str]]:
    body = clause.replace(cue, " " if cue else " ")
    for neg in sorted(NEGATION_CUES, key=len, reverse=True):
        if CJK_RE.search(neg):
            body = body.replace(neg, " ")
    out = []
    for m in CJK_RUN.finditer(body):
        token = _strip_edge(m.group(0))
        if token and token not in STOPWORDS:
            # position in body is shifted by the cue removal; approximate from the original
            idx = clause.find(token)
            out.append((max(idx, 0), max(idx, 0) + len(token), token))
    return out


def _symbol_like(name: str) -> bool:
    """Gene/protein identifier shape: contains a digit or is a short all-caps token."""
    return bool(re.search(r"\d", name)) or (name.isupper() and len(name) >= 2)


def _keep_candidate(name: str, known: List[str], sent_first: str) -> bool:
    """Reject modifiers, sentence-initial words and cue vocabulary used as names."""
    low = name.lower()
    if low in {k.lower() for k in known}:
        return True
    if "-" in name or "_" in name:
        return False                      # hyphens usually mark compounds/adjectives
    if _symbol_like(name):
        return True
    if low in STOPWORDS:
        return False
    if sent_first and name.lower() == sent_first.lower():
        return False
    return True


def _known_spans(clause: str, known: List[str]) -> List[Tuple[int, int, str]]:
    spans = []
    for name in sorted(known, key=len, reverse=True):
        for m in re.finditer(re.escape(name), clause, flags=re.IGNORECASE):
            spans.append((m.start(), m.end(), name))
    return spans


def _resolve_overlaps(spans: List[Tuple[int, int, str]]) -> List[Tuple[int, int, str]]:
    chosen: List[Tuple[int, int, str]] = []
    for s in sorted(spans, key=lambda x: (x[0], -(x[1] - x[0]))):
        if any(not (s[1] <= a or s[0] >= b) for a, b, _ in chosen):
            continue
        chosen.append(s)
    return sorted(chosen)


def _match_existing(ir: BioIR, name: str) -> Optional[Entity]:
    hits = ir.by_name(name)
    if not hits:
        return None
    if len(hits) == 1:
        return hits[0]
    # several entities share the name: prefer the one whose species/state is named
    return hits[0]


def _register(ir: BioIR, name: str, sentence: str, hints: Dict[str, Dict[str, Any]],
              source_file: str, locator: str, single: bool, assigned: Dict[str, str]) -> Entity:
    hint = hints.get(name.lower(), {})
    canonical = hint.get("name") or name
    existing = _match_existing(ir, canonical) or _match_existing(ir, name)
    if existing:
        return existing
    etype = detect_type(name, sentence, hints)
    eid = hint.get("id") or re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]", "_", canonical)
    if ir.entity(eid):
        eid = f"{eid}_{len(ir.entities)}"
    comp = hint.get("compartment") or (detect_compartment(sentence) if single else "")
    ev = ir.add_evidence(Evidence(
        id=f"EV-{ir.case_id}-{len(ir.evidence)+1:03d}", file=source_file, locator=locator,
        quote=sentence[:220], confidence="asserted", supports=f"entity mention: {canonical}"))
    ent = Entity(id=eid, name=canonical, type=etype, species=hint.get("species", ""),
                 aliases=list(hint.get("aliases", [])), state=hint.get("state", ""),
                 compartment=comp, evidence=[ev], uncertain=False,
                 members=list(hint.get("members", []) or []),
                 membrane_association=hint.get("membrane_association", ""))
    ir.entities.append(ent)
    assigned[canonical.lower()] = ent.id
    return ent


def parse_text(ir: BioIR, text: str, source_file: str, hints: Dict[str, Dict[str, Any]],
               page_tagged: bool = False) -> Dict[str, Any]:
    """Parse material text into BioIR; returns parser statistics."""
    known = set()
    for hint in hints.values():
        if hint.get("name"):
            known.add(hint["name"])
        for alias in hint.get("aliases", []) or []:
            known.add(alias)
    for ent in ir.entities:
        known.add(ent.name)
        known.update(ent.aliases)

    stats = {"sentences": 0, "clauses": 0, "relations": 0, "negated": 0,
             "conditional": 0, "unresolved": 0}
    page = "p.1"
    seq = 0
    last_subject: Optional[str] = None

    for line in text.split("\n"):
        stripped = line.strip()
        if page_tagged and stripped.startswith("[p.") and stripped.endswith("]"):
            page = stripped.strip("[]")
            continue
        if stripped.startswith("#"):
            continue                      # headings name sections, not mechanism steps
        for sent in split_sentences(line):
            seq += 1
            stats["sentences"] += 1
            clean = sent.replace("[p.", "").strip()
            first = LATIN_TOKEN.search(clean)
            sent_first = _strip_edge(first.group(0)) if first else ""
            locator = f"{page} sentence {seq}" if page_tagged else f"sentence {seq}"
            for clause in split_clauses(clean):
                stats["clauses"] += 1
                cue_hit = find_cue(clause)
                if not cue_hit:
                    # entity-only clause: register mentions so later clauses can refer back
                    base = _resolve_overlaps(_known_spans(clause, list(known)) + [])
                    if not base:
                        base = _resolve_overlaps(
                            [s for s in _latin_candidates(clause, "") + _cjk_candidates(clause, "")
                             if _keep_candidate(s[2], list(known), sent_first)])
                    if base:
                        for _, _, name in base:
                            _register(ir, name, clean, hints, source_file, locator, len(base) == 1, {})
                            known.add(name)
                    continue
                cue, rel, pos = cue_hit
                cue_end = pos + len(cue)
                left, right = clause[:pos], clause[cue_end:]
                spans = _resolve_overlaps(
                    _known_spans(clause, list(known)) +
                    _latin_candidates(clause, cue) + _cjk_candidates(clause, cue))
                spans = [s for s in spans if _keep_candidate(s[2], list(known), sent_first)
                         or s[2].lower() in {k.lower() for k in known}]
                if not spans:
                    ir.unresolved.append({"kind": "no_endpoints", "locator": locator,
                                          "clause": clean, "reason": "relation cue without entities"})
                    stats["unresolved"] += 1
                    continue
                left_ids = [s for s in spans if s[1] <= pos]
                right_ids = [s for s in spans if s[0] >= cue_end]
                # passive or ascriptive clause: "B is inhibited by A"
                lower_cue = cue.lower()
                passive = rel != "requirement" and (
                    lower_cue.endswith(" by") or lower_cue.startswith("is ") or
                    lower_cue.startswith("are "))
                if passive and not right_ids and " by " in clause.lower():
                    by_pos = clause.lower().rfind(" by ") + 4
                    left_ids = [s for s in spans if s[1] <= by_pos]
                    right_ids = [s for s in spans if s[0] >= by_pos]
                if not left_ids and right_ids:
                    # clause starts with the object ("KIN2 is inhibited by KIN1")
                    left_ids, right_ids = right_ids, left_ids
                if not left_ids or not right_ids:
                    if last_subject and right_ids:
                        left_ids = [(0, 0, last_subject)]
                    else:
                        ir.unresolved.append({"kind": "single_endpoint", "locator": locator,
                                              "clause": clean,
                                              "reason": "only one endpoint in clause"})
                        stats["unresolved"] += 1
                        continue

                n_mentions = len({n for _, _, n in spans})
                entities = {}
                for _, _, name in spans:
                    ent = _register(ir, name, clean, hints, source_file, locator,
                                    n_mentions == 1, {})
                    entities[name] = ent
                src_txt = left_ids[-1][2]
                tgt_txt = right_ids[0][2]
                if passive or (lower_cue.endswith(" by")):
                    src_txt, tgt_txt = tgt_txt, src_txt
                src_ent, tgt_ent = entities.get(src_txt), entities.get(tgt_txt)
                if not src_ent or not tgt_ent or src_ent.id == tgt_ent.id:
                    ir.unresolved.append({"kind": "ambiguous_endpoints", "locator": locator,
                                          "clause": clean,
                                          "reason": "endpoints could not be resolved to two entities"})
                    stats["unresolved"] += 1
                    continue

                is_neg, double_neg = negated(clause)
                conds = conditions(clause)
                uncertain = any(h.lower() in clause.lower() for h in HEDGES)
                not_req = (rel == "requirement" and
                           any(c in clause.lower() for c in ("not required", "not essential",
                                                             "dispensable")))
                if rel == "requirement":
                    is_neg = False if not_req else is_neg
                    effect = "not_required" if not_req else "positive"
                    directed = True
                elif rel in ("phosphorylation", "ubiquitination", "binding", "transport",
                             "recruitment", "dissociation", "dephosphorylation",
                             "association", "stabilization"):
                    effect = "unknown"
                    directed = rel not in ("binding", "association")
                else:
                    effect = {"activation": "positive", "inhibition": "negative"}.get(rel, "unknown")
                    directed = True
                if is_neg:
                    effect = "negated"
                if not_req:
                    uncertain = False
                modality = ("not_required" if not_req else "negated" if is_neg else
                            "conditional" if conds else "hedged" if uncertain else "asserted")
                confidence = ("negated" if is_neg else "uncertain" if uncertain else "asserted")
                ev = ir.add_evidence(Evidence(
                    id=f"EV-{ir.case_id}-{len(ir.evidence)+1:03d}", file=source_file,
                    locator=locator, quote=clause[:220], confidence=confidence,
                    supports=(f"{src_ent.name} {rel} {tgt_ent.name}"
                              + (" (negated in source)" if is_neg else "")
                              + (" (not required; no causal or inhibitory claim)" if not_req else "")),
                    conditions=conds,
                    reviewed="structure_only",
                    review_note="parsed by deterministic fallback; scientific review pending"))
                inter = Interaction(
                    id=f"R{len(ir.interactions)+1:02d}", src=src_ent.id, tgt=tgt_ent.id, type=rel,
                    directed=directed, effect=effect, evidence=[ev], conditions=conds,
                    uncertain=uncertain and not is_neg and not not_req, negated=is_neg,
                    modality=modality)
                ir.interactions.append(inter)
                stats["relations"] += 1
                if is_neg:
                    stats["negated"] += 1
                    ir.uncertainties.append(UncertaintyRecord(
                        id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                        kind="negated_statement",
                        detail=f"source states that the relation does not hold ({locator})",
                        action="dashed_edge_with_cross", evidence=[ev]))
                if not_req:
                    stats["not_required"] = stats.get("not_required", 0) + 1
                    ir.uncertainties.append(UncertaintyRecord(
                        id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                        kind="not_required_statement",
                        detail=f"source states that the factor is not required ({locator}); "
                               f"drawn as a requirement statement, not as inhibition or negation",
                        action="dotted_edge_with_open_circle", evidence=[ev]))
                if conds:
                    stats["conditional"] += 1
                if double_neg:
                    ir.extraction_notes.append(
                        f"double negation in {locator}; polarity kept unresolved for review")
                    ir.unresolved.append({"kind": "double_negation", "locator": locator,
                                          "clause": clean, "reason": "two negation cues"})
                if uncertain and not is_neg and not not_req:
                    ir.uncertainties.append(UncertaintyRecord(
                        id=f"U{len(ir.uncertainties)+1:02d}", scope=f"interaction:{inter.id}",
                        kind="low_confidence_relation",
                        detail=f"hedged statement in {locator}: {clean[:160]}",
                        action="dotted_edge_with_question_mark", evidence=[ev]))
                last_subject = src_ent.name
    return stats
