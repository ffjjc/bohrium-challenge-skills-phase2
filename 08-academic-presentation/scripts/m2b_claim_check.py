"""M2b - claim/evidence verification.

Deterministic screen applied to every claim before it may enter any slide (main, backup,
cover statement, closing or Q&A). The screen is explicitly heuristic, but it checks the
things a numeric set comparison misses:

  * comparison operators   - "p < 0.05" is not "p > 0.05"; the operator is checked.
  * effect direction       - "reduced mortality from 20% to 10%" is not "increased ...";
    the direction of the sentence, its "from A to B" order and the direction of the cited
    sentence are compared.
  * topical support        - a number that exists in the source is not evidence for an
    unrelated statement: the sentence carrying the number must share content with the claim.
  * whole claim surface    - headline, message, bullets, caption and conditions are all
    checked, so a correct sentence cannot hide a wrong title.
  * agent review           - the authoring agent's confirmation is accepted only when it
    quotes or names content from the cited passage; a bare string is not a pass.

Verdicts
  supported              locators resolve, numbers/operators/direction consistent, no upgrade
  supported_with_caveat  consistent, but wording needs a qualifier (causal / scope / distant)
  weak_support           resolves, low lexical overlap, no review
  insufficient           no evidence bound at all
  unsupported            broken locator, invented number/statistic, operator or direction
                         conflict, or a number cited from a passage that is not about the claim
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

STOP = set("""a an the of in on for to with by and or as at from that this these those is are was were be been
being we our their its it they them than then which who whom whose not no but if while during between among
can could may might must should would will shall do does did done have has had also more most less least
such other into over under about after before both each few many some any all""".split())


def content_words(text: str) -> set[str]:
    toks = re.findall(r"[A-Za-z][A-Za-z\-]{2,}|[\u4e00-\u9fff]{2,}", text.lower())
    out = {t for t in toks if t not in STOP}
    # Chinese has no spaces: a whole clause would count as one "word" and two sentences
    # on the same topic would look unrelated. Character bigrams give a comparable unit.
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return out


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def stems(words: set[str]) -> set[str]:
    """Crude stem: a five-letter prefix is enough to pair optimum/optima, reduce/reduced."""
    return {w[:5] if len(w) >= 5 else w for w in words}


# Words that appear in almost any study sentence and therefore say nothing about topic.
GENERIC_TOPIC = {
    "mice", "mice", "treated", "treatment", "treat", "group", "groups", "study", "studies",
    "trial", "effect", "effects", "result", "results", "data", "used", "using", "reported",
    "across", "compared", "significant", "significantly", "increase", "increased", "decrease",
    "decreased", "higher", "lower", "found", "observed", "shown",
}


# Meta-statement cues: sentences that talk about the study, its design or the slide
# itself rather than asserting a scientific fact. They are still checked for numbers,
# operators and direction; only the topical test is waived.
META_CUES = re.compile(
    r"(this work|this study|in this work|not a |not the |design|cohort|workflow|literature|"
    r"review|comparison|question|backup|limitation|agenda|note:|label|relative to|one variable|"
    r"everything else|measured once|narrative|provenance|interpretation|future|outlook|"
    r"we |our |below|above|abstract|introduction|discussion|section|aim|assay|method|"
    r"cross-sectional|single cent|single-cent|interpretive|design|time point|conclusion|"
    r"as stated|would be required|required next|recommend|follow-up|what was|what is|"
    r"how we|how the|why the|overview|background|approach|setup|"
    r"本工作|本研究|流程|队列|文献|综述|比较|问题|注意|标签|局限|展望)", re.I)

POPULATION_PAT = [
    ("mouse", re.compile(r"\b(mice|mouse|murine)\b|小鼠", re.I)),
    ("human", re.compile(r"\b(humans?|patients?|adults?|people|children|volunteers?)\b|人类|患者|病人|成人|儿童", re.I)),
    ("rat", re.compile(r"\brats?\b|大鼠", re.I)),
    ("cell", re.compile(r"\b(in vitro|cultured cells?|cell lines?)\b|细胞", re.I)),
    ("zebrafish", re.compile(r"\bzebrafish\b|斑马鱼", re.I)),
    ("pig", re.compile(r"\bpigs?\b|猪", re.I)),
]

NEG_RE = re.compile(
    r"\b(not|no|never|without|fail(?:s|ed)? to|didn'?t|doesn'?t|isn'?t|wasn'?t|weren'?t|"
    r"unable to|cannot|can'?t)\b|未|没有|尚未|不能|无法|并未|不", re.I)

EFFECT_OR_DIRECTION = re.compile(
    r"\b(reduc\w*|lower\w*|increas\w*|rais\w*|improv\w*|decreas\w*|enhanc\w*|prevent\w*|"
    r"protect\w*|benefit\w*|effect\w*|associat\w*|higher|lower|greater|smaller)\b", re.I)


def populations(text: str) -> set[str]:
    return {name for name, rx in POPULATION_PAT if rx.search(text)}


def resolve_locator(ledger: dict, loc: str) -> dict | None:
    """Accept a unit_id or a 'kind:label@pN' locator."""
    units = ledger.get("units", [])
    for u in units:
        if u.get("unit_id") == loc:
            return u
    for u in units:
        if u.get("locator") == loc:
            return u
    return None


def claim_surfaces(claim: dict) -> dict[str, str]:
    """Every piece of prose attached to a claim that an audience could read."""
    bullets = claim.get("bullets") or []
    return {
        "headline": str(claim.get("title") or claim.get("slide_title") or ""),
        "message": str(claim.get("slide_message") or claim.get("text") or claim.get("claim") or ""),
        "bullets": ". ".join(str(b).strip().rstrip(".") for b in bullets if isinstance(b, str)),
        "caption": str(claim.get("caption") or claim.get("figure_caption") or ""),
        "conditions": str(claim.get("conditions") or ""),
        "jargon": " ".join(
            f"{g.get('term','')}: {g.get('explanation','')}".strip()
            for g in (claim.get("jargon") or []) if isinstance(g, dict)),
    }


def review_is_valid(claim: dict, evidence_text: str) -> tuple[bool, str]:
    """agent_review counts only when it is substantive and anchored in the evidence."""
    rev = claim.get("agent_review")
    if not isinstance(rev, str) or len(rev.strip()) < 20:
        return False, "agent_review absent or too short"
    rn = C.normalise_text(rev).lower()
    ev = C.normalise_text(evidence_text).lower()
    if len(ev) >= 12:
        step = max(1, (len(ev) - 12) // 400)
        for i in range(0, max(1, len(ev) - 11), step):
            if ev[i:i + 12] in rn:
                return True, "agent_review quotes the cited passage"
    shared = content_words(rev) & content_words(ev)
    if len(shared) >= 3:
        return True, f"agent_review names cited content ({len(shared)} shared terms)"
    return False, "agent_review is not anchored in the cited passage"


def verify_claim(claim: dict, ledger: dict) -> dict:
    checks: list[dict] = []

    def add(cid: str, ok: bool | None, detail: str, severity: str = "error") -> None:
        checks.append({"id": cid, "ok": ok, "detail": detail, "severity": severity})

    surfaces = claim_surfaces(claim)
    # Surfaces are joined with a full stop: a headline and a bullet are separate
    # sentences, and merging them would let one hide behind the other's wording.
    text = " ".join((v.strip() if v.strip().endswith((".", "!", "?")) else v.strip() + ".")
                    for v in surfaces.values() if v.strip())
    evidence_refs = claim.get("evidence", []) or []

    # 1. resolved units
    resolved: list[dict] = []
    unresolved: list[str] = []
    for ref in evidence_refs:
        unit = resolve_locator(ledger, ref)
        if unit is None:
            unresolved.append(ref)
        else:
            resolved.append(unit)
    add("source_exists", bool(ledger.get("units")), f"ledger units={len(ledger.get('units', []))}")
    add("locator_resolves", not unresolved, f"unresolved={unresolved}")

    if not evidence_refs:
        add("evidence_bound", False, "claim has no evidence reference")
        return {"verdict": "insufficient", "checks": checks, "evidence": [],
                "required_caveat": None, "locators": []}

    evidence_text = " ".join(u.get("text") or u.get("caption") or "" for u in resolved)

    # 2. numbers and units
    claim_q = C.quantities_in(text)
    ev_q: set[tuple[float, str]] = set()
    for u in resolved:
        for q in u.get("quantities", []):
            ev_q.add((round(float(q["value"]), 6), q["unit"]))
    invented = sorted(claim_q - ev_q) if claim_q else []
    add("numbers_traceable", not invented,
        f"invented={invented}")

    # 2b. unitless statistics, value and operator
    claim_s = C.stat_tokens(text)
    ev_s: set[tuple[str, float]] = set()
    for u in resolved:
        ev_s |= C.stat_tokens(u.get("text") or u.get("caption") or "")
    invented_s = sorted(claim_s - ev_s) if claim_s else []
    add("statistics_traceable", not invented_s,
        f"invented={invented_s}")

    claim_ops = C.stat_ops(text)
    ev_ops: set[tuple[str, str, float]] = set()
    for u in resolved:
        ev_ops |= C.stat_ops(u.get("text") or u.get("caption") or "")
    op_conflicts = []
    for name, op, val in sorted(claim_ops):
        if (name, op, val) in ev_ops:
            continue
        same_value = {o for (n, o, v) in ev_ops if n == name and abs(v - val) < 1e-9}
        if same_value:
            op_conflicts.append({"stat": name, "value": val, "claim_op": op,
                                 "evidence_ops": sorted(same_value)})
    add("statistics_operator_match", not op_conflicts,
        f"operator conflicts={op_conflicts}" if op_conflicts else f"{len(claim_ops)} operators matched")

    # 3. direction: internal consistency and agreement with the cited sentence.
    #    Numeric sentences are matched through their numbers; sentences without numbers
    #    (typically the headline) are matched through shared content words, so a wrong
    #    title is caught even when the body sentence below it is correct.
    internal_conflicts: list[str] = []
    direction_conflicts: list[dict] = []
    ev_sentences = C.split_sentences(evidence_text)
    for sentence in C.split_sentences(text):
        words_sign = C.direction_sign(sentence)
        ft_sign = C.from_to_sign(sentence)
        if words_sign and ft_sign and words_sign != ft_sign:
            internal_conflicts.append(f"{sentence[:120]} (word={words_sign}, from-to={ft_sign})")
        if not words_sign:
            continue
        s_words = content_words(sentence)
        qs_here = C.extract_quantities(sentence)
        matched: list[str] = []
        for q in qs_here:
            matched += C.sentences_with(evidence_text, q.value, q.unit)
        for ev_sentence in ev_sentences:
            if ev_sentence in matched:
                continue
            ev_sign = C.direction_sign(ev_sentence)
            if ev_sign and ev_sign != words_sign and len(s_words & content_words(ev_sentence)) >= 2:
                matched.append(ev_sentence)
        for ev_sentence in matched:
            ev_sign = C.direction_sign(ev_sentence)
            if ev_sign and ev_sign != words_sign:
                overlap = s_words & content_words(ev_sentence)
                if overlap:
                    direction_conflicts.append({
                        "claim_direction": words_sign, "evidence_direction": ev_sign,
                        "claim": sentence[:120], "evidence": ev_sentence[:160],
                        "shared_terms": sorted(list(overlap))[:5]})
    # de-duplicate identical pairs
    seen_pairs = set()
    uniq = []
    for d in direction_conflicts:
        key = (d["claim"], d["evidence"])
        if key not in seen_pairs:
            seen_pairs.add(key)
            uniq.append(d)
    direction_conflicts = uniq
    add("direction_consistent", not internal_conflicts,
        f"claim contradicts its own numbers: {internal_conflicts}" if internal_conflicts
        else "word direction agrees with from-to order")
    add("direction_matches_evidence", not direction_conflicts,
        f"{len(direction_conflicts)} sentence(s) reverse the cited direction: "
        f"{direction_conflicts[:2]}" if direction_conflicts else "effect direction agrees with the cited sentence")

    # 4. topical support: every sentence of the claim must be carried by the cited
    #    passage, not only the ones that contain numbers. A claim with no number at all
    #    ("The moon is made of cheese.") is still a claim about the world.
    topical_misses: list[str] = []
    claim_sentences = C.split_sentences(text)
    # the headline and the message are the scientific assertions; bullets may be design
    # notes or provenance remarks and are only checked when they carry numbers
    _head = surfaces["headline"].strip()
    primary = {s.strip().rstrip(".") for s in C.split_sentences(_head if _head else surfaces["message"])}
    ev_stems = stems(content_words(evidence_text))
    all_ev_unit_stems = [stems(content_words(u.get("text") or u.get("caption") or "")) for u in resolved]
    for sentence in claim_sentences:
        qs = C.extract_quantities(sentence)
        stats = C.stat_tokens(sentence)
        words = content_words(sentence)
        is_primary = sentence.strip().rstrip(".") in primary
        is_headline_sentence = bool(surfaces["headline"].strip()) and is_primary
        meta = bool(META_CUES.search(sentence)) and not qs and not stats
        if len(words) < (2 if is_primary else 3):
            continue  # short bullet fragment: the numbers are the content
        sv = stems(words - GENERIC_TOPIC)
        if not sv:
            continue  # only generic study vocabulary: nothing to judge the topic by
        if not qs and not stats:
            if meta:
                continue  # design/provenance remark, sentences with numbers are still checked
            # every scientific sentence, with or without a number, must be about the
            # cited passage; a bullet is a sentence an audience reads
            best_unit = max((len(sv & u) / max(1, len(sv)) for u in all_ev_unit_stems), default=0.0)
            best_sentence = max((len(sv & stems(content_words(s))) / max(1, len(sv))
                                 for s in C.split_sentences(evidence_text)), default=0.0)
            whole = len(sv & ev_stems) / max(1, len(sv))
            if is_primary:
                missed = best_sentence < 0.25 and best_unit < 0.5 and whole < 0.34
            else:
                # a bullet is often a terse paraphrase: it is rejected only when it shares
                # (almost) no vocabulary with the cited passage at all
                missed = best_sentence < 0.12 and whole < 0.12
            if missed:
                topical_misses.append(f"sentence is not about the cited passage: {sentence[:110]}")
            continue
        supporting: list[str] = []
        for q in qs:
            supporting += C.sentences_with(evidence_text, q.value, q.unit)
        for name, val in stats:
            for m in re.finditer(r"[^.]*?\b" + re.escape(name) + r"\b[^.]*?\d", evidence_text, re.I):
                supporting.append(m.group(0))
        if not supporting:
            topical_misses.append(f"no line in the cited passage carries the numbers of: {sentence[:110]}")
            continue
        best_sentence = max((len(sv & stems(content_words(s))) / max(1, len(sv)) for s in supporting), default=0.0)
        # A number and its topic may sit in different sentences of the same cited unit
        # (e.g. a condition naming the method in one sentence and the duration in another),
        # so the unit carrying the number is also allowed to supply the topical words.
        units_with_numbers = []
        for u in resolved:
            vals = {(round(float(q["value"]), 6), q["unit"]) for q in u.get("quantities", [])}
            if any((round(q.value, 6), q.unit) in vals for q in qs) or any(
                    round(v, 6) in {val for val, _ in vals} for _, v in stats):
                units_with_numbers.append(u.get("text") or u.get("caption") or "")
        best_unit = max((len(sv & stems(content_words(t))) / max(1, len(sv))
                         for t in units_with_numbers), default=0.0)
        if best_sentence < 0.25 and best_unit < 0.5 and len(stems(content_words(evidence_text)) & sv) / max(1, len(sv)) < 0.34:
            topical_misses.append(f"numbers occur in a passage not about this sentence: {sentence[:110]}")
    add("evidence_is_topical", not topical_misses,
        "; ".join(topical_misses[:3]) if topical_misses else "each numeric sentence is carried by a passage on the same topic")

    # 4b. population and negation: the same numbers with another subject or the opposite
    #     polarity are a different claim
    pop_claim = populations(text)
    pop_ev = populations(evidence_text)
    pop_conflict = sorted(pop_claim - pop_ev) if (pop_claim and pop_ev and pop_claim - pop_ev) else []
    add("population_matches_evidence", not pop_conflict,
        f"claim names {pop_conflict} while the cited passage reports {sorted(pop_ev)}" if pop_conflict
        else f"claim={sorted(pop_claim)} evidence={sorted(pop_ev)}")
    neg_sentences = [s for s in claim_sentences if NEG_RE.search(s) and EFFECT_OR_DIRECTION.search(s)]
    neg_claim = bool(neg_sentences)
    neg_ev = bool(NEG_RE.search(evidence_text))
    negation_conflict = bool(neg_claim and not neg_ev)
    add("negation_matches_evidence", not negation_conflict,
        f"negated sentence without a negated source: {neg_sentences[0][:110]}" if negation_conflict
        else f"negated_claim={neg_claim} negated_evidence={neg_ev}")

    # 5. causal upgrade
    causal = C.has_causal_language(text)
    ev_corr = C.has_correlation_language(evidence_text)
    ev_interv = C.has_intervention_language(evidence_text)
    # on the evidence side only unambiguous causal wording counts; an adjective such as
    # "lower permeability" is not a causal statement
    ev_causal = bool(C.has_causal_language(C.EFFECT_VERBS.sub(" ", evidence_text)))
    # An effect verb ("reduces", "raises") is causal wording. When the source reports an
    # association only, that is an upgrade; when the source reports no association either,
    # the verb describes the study's own comparison and is left to the semantic review.
    effect = bool(C.EFFECT_VERBS.search(text))
    strong = bool(C.has_causal_language(C.EFFECT_VERBS.sub(" ", text)))
    upgraded = not ev_interv and not ev_causal and (strong or (effect and ev_corr))
    if upgraded:
        why = ("only reports association" if ev_corr
               else "reports values without causal or interventional language")
        add("no_causal_upgrade", False,
            f"claim uses causal language while the cited evidence {why} "
            f"and describes no intervention", "warning")
    else:
        add("no_causal_upgrade", True, f"causal={causal} evidence_intervention={ev_interv}")
    causal_upgrade = upgraded

    # 6. over-generalisation on the assertion surfaces (headline, message, caption);
    #    a generaliser that the source itself states is not an upgrade. Bullets are covered
    #    by the population and topical checks.
    assertion_text = " ".join(v for v in (surfaces["headline"], surfaces["message"], surfaces["caption"]) if v)
    generalises = C.has_generaliser(assertion_text) and not C.has_generaliser(evidence_text)
    if generalises:
        add("no_overgeneralisation", False,
            "claim contains a universal/generalising expression; evidence must state the scope",
            "warning")
    else:
        add("no_overgeneralisation", True, "no universal quantifier detected")
    overgen = generalises

    # 7. lexical overlap (weak signal) and validated agent review
    overlap = jaccard(content_words(text), content_words(evidence_text))
    reviewed, review_note = review_is_valid(claim, evidence_text)
    add("lexical_overlap", overlap >= 0.12, f"jaccard={overlap:.3f} (heuristic floor 0.12)", "warning")
    add("semantic_review", reviewed or overlap >= 0.12,
        review_note if claim.get("agent_review") else "no agent review recorded", "warning")

    # 8. limitation awareness when the claim is strong
    strong = causal or generalises or not C.HEDGE_WORDS.search(text)
    has_limitation_nearby = any(u.get("is_limitation") or "limitation" in (u.get("section") or "").lower()
                                for u in resolved)
    add("scope_stated", (not strong) or has_limitation_nearby or bool(claim.get("conditions")),
        "strong claim without a stated condition or nearby limitation", "warning")

    # verdict
    hard_fail = bool(unresolved or invented or invented_s or op_conflicts or internal_conflicts
                     or direction_conflicts or topical_misses or pop_conflict or negation_conflict)
    if unresolved:
        verdict = "unsupported"
    elif hard_fail:
        verdict = "unsupported"
    elif causal_upgrade or overgen:
        # An association cannot be shown as a causal claim with a footnote: the slide
        # states the claim, so the claim itself has to be rewritten and re-checked.
        verdict = "unsupported"
    elif overlap < 0.12 and not reviewed:
        verdict = "weak_support"
    else:
        verdict = "supported"

    caveats = []
    if causal_upgrade:
        caveats.append("REWRITE REQUIRED: state the association (\"is associated with\"), not causation; "
                       "the source describes no intervention, then re-check the claim.")
    if overgen:
        caveats.append("REWRITE REQUIRED: restrict the scope to the material, model or sample studied, "
                       "then re-check the claim.")
    if overlap < 0.12 and not reviewed:
        caveats.append("REWRITE OR REVIEW REQUIRED: the wording is far from the cited passage; quote it "
                       "or add an agent_review that names what was checked.")

    return {
        "verdict": verdict,
        "checks": checks,
        "evidence": [{"unit_id": u.get("unit_id"), "locator": u.get("locator"),
                      "page": u.get("page"), "quote": (u.get("text") or u.get("caption") or "")[:300]}
                     for u in resolved],
        "required_caveat": " ".join(caveats) if caveats else None,
        "locators": [u.get("locator") for u in resolved],
        "lexical_overlap": round(overlap, 3),
        "hard_failures": {
            "unresolved": unresolved, "invented_numbers": invented, "invented_statistics": invented_s,
            "operator_conflicts": op_conflicts, "internal_direction_conflicts": internal_conflicts,
            "direction_conflicts": direction_conflicts[:3], "topical_misses": topical_misses[:3],
            "causal_upgrade": bool(causal_upgrade), "overgeneralisation": bool(overgen),
            "weak_overlap": bool(overlap < 0.12 and not reviewed),
            "population_conflict": pop_conflict, "negation_conflict": negation_conflict,
        },
    }


def verify_qa(qa_doc: dict | None, ledger: dict, results: list[dict]) -> dict:
    """Q&A answers inherit the evidence admission rules of every other surface.

    An item may stay `answered` only when it is bound to a claim that passed the screen
    and its answer's numbers appear in that claim's cited evidence. Empty evidence or an
    unsupported claim downgrades the item to `insufficient_evidence`.
    """
    if not isinstance(qa_doc, dict):
        return {"checked": 0, "downgraded": [], "note": "no qa-preparation.json present"}
    by_id = {r["claim_id"]: r for r in results}
    item_info = {it.get("claim_id"): it for it in results}
    downgraded = []
    checked = 0
    for i, q in enumerate(qa_doc.get("items", []), 1):
        if q.get("status") != "answered":
            continue
        checked += 1
        cid = q.get("claim_id")
        rec = by_id.get(cid)
        reason = None
        if not cid or rec is None:
            reason = "no bound claim"
        elif rec["verdict"] != "supported":
            reason = f"bound claim verdict is {rec['verdict']} (not fully supported)"
        elif not rec.get("evidence"):
            reason = "bound claim cites no source unit"
        if reason is None:
            ev_text = " ".join(e.get("quote", "") for e in rec.get("evidence", []))
            ev_q = C.quantities_in(ev_text)
            for u in ledger.get("units", []):
                if u.get("unit_id") in {e.get("unit_id") for e in rec["evidence"]}:
                    for qq in u.get("quantities", []):
                        ev_q.add((round(float(qq["value"]), 6), qq["unit"]))
            extra = sorted(C.quantities_in(q.get("answer") or "") - ev_q)
            if extra:
                reason = f"answer introduces numbers not in the cited evidence: {extra}"
            if C.stat_tokens(q.get("answer") or "") - {
                    t for e in rec["evidence"] for t in C.stat_tokens(e.get("quote", ""))} and not reason:
                missing = sorted(C.stat_tokens(q.get("answer") or "") - {
                    t for e in rec["evidence"] for t in C.stat_tokens(e.get("quote", ""))})
                if missing:
                    reason = f"answer introduces statistics not in the cited evidence: {missing}"
        if reason is None:
            # the answer must be about the cited passage, not merely free of new numbers
            ev_text = " ".join(e.get("quote", "") for e in rec.get("evidence", []))
            unit_texts = [u.get("text") or "" for u in ledger.get("units", [])
                          if u.get("unit_id") in {e.get("unit_id") for e in rec["evidence"]}]
            ans_words = content_words(q.get("answer") or "")
            ans = stems(ans_words - GENERIC_TOPIC)
            if len(ans) >= 3:
                ev_stems = stems(content_words(ev_text))
                u_best = max((len(ans & stems(content_words(x))) / max(1, len(ans)) for x in unit_texts), default=0.0)
                if len(ans & ev_stems) / max(1, len(ans)) < 0.34 and u_best < 0.5:
                    reason = "answer is not about the cited evidence"
        if reason:
            q["status"] = "insufficient_evidence"
            q["downgrade_reason"] = reason
            downgraded.append({"index": i, "claim_id": cid, "reason": reason})
    doc = {"checked": checked, "downgraded": downgraded}
    qa_doc["_admission"] = doc
    return doc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--claims", required=True, help="claims JSON authored for this case")
    ap.add_argument("--qa", default=None, help="optional qa-preparation.json to re-check")
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M2b claim verification")

    ledger = C.load_json(work / "evidence-ledger.json")
    claims_doc = C.load_json(args.claims)
    if ledger is None or claims_doc is None:
        log.error("ledger or claims missing")
        return 2

    claims = claims_doc.get("claims", claims_doc if isinstance(claims_doc, list) else [])
    log.kv("claims", len(claims))
    log.kv("check_mode", "deterministic_heuristic+operator+direction+topical")

    results = []
    tally: dict[str, int] = {}
    for cl in claims:
        r = verify_claim(cl, ledger)
        r["claim_id"] = cl.get("claim_id")
        r["text"] = cl.get("text")
        r["strength_declared"] = cl.get("strength")
        r["agent_review"] = cl.get("agent_review")
        # only a fully supported claim reaches a slide; caveated, weak or rejected claims
        # must be rewritten and re-checked first
        r["allowed_on_main_slide"] = r["verdict"] == "supported"
        r["blocked_reason"] = None if r["allowed_on_main_slide"] else r.get("required_caveat") or r["verdict"]
        results.append(r)
        tally[r["verdict"]] = tally.get(r["verdict"], 0) + 1
        log.kv(cl.get("claim_id", "?"), f"{r['verdict']} overlap={r['lexical_overlap']}")

    qa_path = Path(args.qa) if args.qa else (work / "qa-preparation.json")
    qa_doc = C.load_json(qa_path) if qa_path.is_file() else None
    qa_report = verify_qa(qa_doc, ledger, results)
    if qa_doc is not None:
        C.save_json(qa_path, qa_doc)

    covered = sum(1 for r in results if r["evidence"])
    doc = {
        "_schema": "scholar-narrative/claim-evidence-map/v2",
        "_note": "Deterministic screen only. agent_review is the authoring agent's semantic "
                 "confirmation and counts only when anchored in the cited passage.",
        "check_mode": "deterministic_heuristic+operator+direction+topical",
        "material_sha256": ledger["material"]["sha256"],
        "materials": [m["path"] for m in ledger.get("materials", [ledger.get("material", {})])],
        "claims": results,
        "qa_admission": qa_report,
        "summary": {
            "total": len(results),
            "by_verdict": tally,
            "claims_with_evidence": covered,
            "evidence_coverage": round(covered / len(results), 3) if results else 0.0,
            "blocked_from_main": sum(1 for r in results if not r["allowed_on_main_slide"]),
            "qa_downgraded": len(qa_report.get("downgraded", [])),
        },
    }
    C.save_json(work / "claim-evidence-map.json", doc)
    log.info(f"M2b done: {tally}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
