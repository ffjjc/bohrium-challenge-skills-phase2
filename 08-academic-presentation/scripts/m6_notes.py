"""M6 - speaker notes and Q&A preparation.

Notes explain what the evidence shows, under which conditions, and what it does not
show. They are written to add information beyond the on-slide text: a note that merely
restates the bullets is flagged and rewritten around the evidence instead.

Q&A answers are bound to claims and locators. When no claim supports a question, the
answer says so explicitly rather than inventing one.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

QA_TEMPLATES = {
    "mechanism": "What is the proposed mechanism, and which experiment discriminates it from alternatives?",
    "method_choice": "Why was this method chosen over the alternatives?",
    "controls": "Which controls rule out the main confounders?",
    "statistics": "What is the effect size and the statistical basis for this comparison?",
    "effect_size": "How large is the effect, and is it large enough to matter?",
    "confounders": "Could an unmeasured variable explain this result?",
    "limitations": "What are the main limitations of this study?",
    "generalisability": "To what populations or conditions does this result generalise?",
    "reproducibility": "Could another group reproduce this with the reported details?",
    "novelty": "What is genuinely new here compared with prior work?",
    "next_steps": "What is the next experiment, and what would falsify the interpretation?",
    "failure_modes": "Where does the approach break down?",
    "plain_language": "How would you explain the key result to a non-specialist?",
    "significance": "Why does this matter outside this subfield?",
}

TAG_TO_QA = {
    "mechanism": ["mechanism"],
    "method": ["method_choice", "controls"],
    "statistics": ["statistics", "effect_size"],
    "result": ["effect_size"],
    "boundary": ["limitations", "generalisability"],
    "conclusion": ["next_steps"],
    "gap": ["novelty"],
}


def overlap_ratio(a: str, b: str) -> float:
    wa = set(re.findall(r"[a-z]{4,}", a.lower()))
    wb = set(re.findall(r"[a-z]{4,}", b.lower()))
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def compose_note(slide: dict, claim: dict, ev: list[dict]) -> str:
    """Build a note that adds evidence context rather than restating the bullets."""
    authored = claim.get("note")
    bullets_blob = " ".join(slide.get("bullets") or [])
    parts: list[str] = []

    if authored and overlap_ratio(authored, bullets_blob) < 0.75:
        parts.append(authored.strip())
    else:
        msg = (slide.get("message") or "").strip().rstrip(".")
        if msg:
            parts.append(f"What this slide establishes: {msg}.")

    if ev:
        locs = "; ".join(sorted({e.get("locator", "") for e in ev if e.get("locator")}))
        quote = ev[0].get("quote", "")
        quote = re.sub(r"\s+", " ", quote).strip()
        if len(quote) > 220:
            quote = quote[:217].rsplit(" ", 1)[0] + "..."
        parts.append(f"Evidence ({locs}): \"{quote}\"")

    cond = claim.get("conditions")
    if cond:
        parts.append(f"Conditions that bound this statement: {cond}.")
    cav = claim.get("caveat") or claim.get("limitation")
    if cav:
        parts.append(f"Say this caveat out loud: {cav}.")
    if not parts:
        parts.append("No evidence-bound content was recorded for this slide.")
    return " ".join(parts)


def build_qa(claims: list[dict], qa_focus: list[str], ev_by_claim: dict, profile: str,
             verdicts: dict | None = None) -> list[dict]:
    out: list[dict] = []
    asked: set[str] = set()
    verdicts = verdicts or {}

    def add(key: str) -> None:
        if key in asked:
            return
        asked.add(key)
        q = QA_TEMPLATES.get(key, f"Question about {key}?")
        supporting = []
        for c in claims:
            tags = set(c.get("tags") or []) | {c.get("stage", "")}
            if any(t in tags for t in TAG_TO_QA_MAP_REVERSE.get(key, [])):
                supporting.append(c)
        if supporting:
            best = supporting[0]
            ev = ev_by_claim.get(best["claim_id"], [])
            locs = "; ".join(sorted({e.get("locator", "") for e in ev if e.get("locator")}))
            answer = (best.get("qa_answer") or best.get("slide_message") or best.get("text") or "").strip()
            if ev:
                answer += f" Source: {locs}."
            caveat = best.get("caveat") or best.get("limitation")
            if caveat:
                answer += f" Limit to state: {caveat}."
            verdict = verdicts.get(best["claim_id"], "supported")
            # An answer exists only when a source unit backs it and the bound claim passed
            # the evidence screen. Otherwise the question stays open.
            if not ev or verdict not in ("supported", "supported_with_caveat"):
                reason = ("bound claim cites no source unit" if not ev
                          else f"bound claim verdict is {verdict}")
                out.append({"question": q, "focus": key, "status": "insufficient_evidence",
                            "answer": "No admissible evidence in the supplied material answers this. "
                                      "State the limit rather than improvising a mechanism or a number.",
                            "claim_id": best["claim_id"], "evidence": None, "slide_ref": None,
                            "reason": reason})
                return
            out.append({"question": q, "focus": key, "status": "answered",
                        "answer": answer, "claim_id": best["claim_id"],
                        "evidence": locs, "slide_ref": best.get("slide_index")})
        else:
            out.append({"question": q, "focus": key, "status": "insufficient_evidence",
                        "answer": "The supplied material does not contain evidence that answers this. "
                                  "Say so rather than improvising a mechanism or a number.",
                        "claim_id": None, "evidence": None, "slide_ref": None})

    for key in qa_focus:
        if key in QA_TEMPLATES:
            add(key)
    for c in claims:
        for t in (c.get("tags") or []):
            for k in TAG_TO_QA.get(t, []):
                add(k)
    return out


TAG_TO_QA_MAP_REVERSE: dict[str, list[str]] = {}
for _t, _keys in TAG_TO_QA.items():
    for _k in _keys:
        TAG_TO_QA_MAP_REVERSE.setdefault(_k, []).append(_t)
# topical fallbacks so an answer can be found even without exact tag names
TAG_TO_QA_MAP_REVERSE.update({
    "mechanism": ["mechanism"],
    "statistics": ["statistics", "result"],
    "effect_size": ["statistics", "result"],
    "limitations": ["boundary", "limitation"],
    "generalisability": ["boundary", "limitation"],
    "novelty": ["gap", "aim"],
    "next_steps": ["conclusion"],
    "method_choice": ["method"],
    "controls": ["method"],
    "confounders": ["method", "boundary"],
    "reproducibility": ["method"],
    "plain_language": ["result", "conclusion"],
    "significance": ["result", "conclusion"],
    "failure_modes": ["boundary", "limitation"],
})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--claims", required=True)
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M6 notes and Q&A")

    plan = C.load_json(work / "slide-plan.json")
    cmap = C.load_json(work / "claim-evidence-map.json")
    aud = C.load_json(work / "audience-model.json")
    claims_doc = C.load_json(args.claims)
    if not (plan and cmap and aud and claims_doc):
        log.error("missing upstream artifacts")
        return 2

    claims = {c["claim_id"]: c for c in claims_doc.get("claims", [])}
    ev_by_claim = {c["claim_id"]: c.get("evidence", []) for c in cmap["claims"]}
    verdicts = {c["claim_id"]: c["verdict"] for c in cmap["claims"]}
    language = plan.get("language") or "en"

    def estimate_seconds(text: str) -> float:
        if language == "zh":
            units = len(re.findall(r"[\u4e00-\u9fff]", text)) + len(re.findall(r"[A-Za-z]+", text)) * 1.6
            return units / 220.0 * 60.0
        return len(re.findall(r"[A-Za-z0-9]+", text)) / 140.0 * 60.0

    annotations = []
    md_lines = ["# Speaker notes", "",
                f"Audience profile: {aud['profile_label']} (`{aud['profile_key']}`). "
                "Times are estimates. Notes are bound to the evidence ledger, not to the slide bullets.", ""]
    for s in plan["slides"]:
        if s["is_backup"]:
            continue
        claim = claims.get(s.get("claim_id") or "", {})
        if s["role"] != "content":
            note = {
                "title": "Open the talk" if s["role"] == "title" else (
                    "Close and hand over" if s["role"] == "closing" else "Agenda"),
            }.get("title")
            if s["role"] == "title":
                ann = "State the goal of the talk in one sentence, then the question the audience should leave with."
            elif s["role"] == "closing":
                ann = "Restate the single conclusion, the strongest caveat, and what would change the interpretation."
            else:
                ann = "Name the three moves of the talk and the time each takes."
            annotations.append({"index": s["index"], "role": s["role"], "claim_id": None, "note": ann})
            md_lines += [f"## Slide {s['index']} - {s['role']}", "", ann, ""]
            continue
        note = compose_note(s, claim, ev_by_claim.get(s["claim_id"], []))
        est_s = estimate_seconds(note)
        budget_s = s.get("speech_s", s.get("allocated_s")) or 0
        annotations.append({"index": s["index"], "role": "content", "claim_id": s["claim_id"],
                            "note": note, "allocated_s": s["allocated_s"],
                            "estimated_note_s": round(est_s, 1),
                            "fits_allocation": (budget_s <= 0) or (est_s <= budget_s * 1.25 + 3)})
        head = f"## Slide {s['index']} - {s.get('title', '')}"
        md_lines += [head, "",
                     f"*Allocated: {s['allocated_s']} s (estimate, including transition). Claim `{s['claim_id']}`.*", "",
                     note, ""]

    overlong = [a for a in annotations if a.get("fits_allocation") is False]
    C.save_json(work / "speaker-notes.json", {
        "_schema": "scholar-narrative/speaker-notes/v1",
        "slides": annotations,
        "coverage": {
            "main_slides": sum(1 for s in plan["slides"] if not s["is_backup"]),
            "noted_content_slides": sum(1 for a in annotations if a["role"] == "content"),
            "notes_longer_than_slot": [a["index"] for a in overlong],
        },
    })
    if overlong:
        log.warn(f"notes longer than their slot on slides {[a['index'] for a in overlong]}")
    C.save_text(work / "speaker-notes.md", "\n".join(md_lines))

    qa = build_qa(list(claims.values()), aud["policy"]["qa_focus"], ev_by_claim, aud["profile_key"],
                  verdicts=verdicts)
    answered = sum(1 for q in qa if q["status"] == "answered")
    qa_md = ["# Q&A preparation", "",
             f"Audience profile: {aud['profile_label']}. "
             f"{answered}/{len(qa)} questions have evidence-backed answers; the rest are marked "
             "`insufficient_evidence` on purpose.", ""]
    for i, q in enumerate(qa, 1):
        qa_md += [f"## Q{i}. {q['question']}", "",
                  f"- Status: **{q['status']}**",
                  f"- Evidence: {q['evidence'] or 'none'}",
                  f"- Claim: {q['claim_id'] or 'none'}", "",
                  q["answer"], ""]
    C.save_json(work / "qa-preparation.json", {
        "_schema": "scholar-narrative/qa-preparation/v1",
        "items": qa,
        "summary": {"total": len(qa), "answered": answered,
                    "insufficient": len(qa) - answered,
                    "answered_ratio": round(answered / len(qa), 3) if qa else 0.0},
    })
    C.save_text(work / "qa-preparation.md", "\n".join(qa_md))

    # Backup / appendix material is also exported as its own document, so a task that
    # forbids extra slides still keeps the Q&A material available without a hidden slide.
    backup_items = plan.get("backup_material") or [
        {"claim_id": s.get("claim_id"), "stage": s.get("stage"), "text": s.get("message")}
        for s in plan["slides"] if s.get("is_backup")]
    bk_lines = ["# Backup material (answer only if asked)", ""]
    for i, b in enumerate(backup_items, 1):
        c = claims.get(b.get("claim_id") or "", {})
        bk_lines += [f"## B{i}. {c.get('slide_title') or c.get('title') or b.get('claim_id')}", ""]
        for bl in (c.get("bullets") or []):
            bk_lines.append(f"- {bl}")
        ev = ev_by_claim.get(b.get("claim_id") or "", [])
        if ev:
            bk_lines.append("- Evidence: " + "; ".join(sorted({e.get("locator", "") for e in ev if e.get("locator")})))
        if c.get("caveat") or c.get("limitation"):
            bk_lines.append(f"- Limit: {c.get('caveat') or c.get('limitation')}")
        bk_lines.append("")
    if len(bk_lines) <= 2:
        bk_lines.append("No backup material was selected for this case.")
    C.save_text(work / "backup-material.md", "\n".join(bk_lines) + "\n")

    log.kv("content_slides_noted", sum(1 for a in annotations if a["role"] == "content"))
    log.kv("qa_total", len(qa))
    log.kv("qa_answered", answered)
    log.info(f"M6 done in {log.elapsed()}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

