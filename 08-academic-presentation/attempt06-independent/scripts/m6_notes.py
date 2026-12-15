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


def compose_note(slide: dict, claim: dict, ev: list[dict], language: str = "en",
                 plain: bool = False) -> tuple[str, str]:
    """Return (spoken script, source note).

    The spoken script is the sentence(s) the presenter says out loud, built only from
    the claim's verified message and its stated condition/caveat; source checking
    (locators and the quoted passage) is kept in a separate note so it is not read out.
    """
    msg = (slide.get("message") or "").strip()
    authored = claim.get("note")
    if authored and overlap_ratio(authored, " ".join(slide.get("bullets") or [])) < 0.75:
        msg = authored.strip()
    if not msg:
        msg = "No evidence-bound content was recorded for this slide."
    if language == "zh":
        script = f"这一页说明：{msg.rstrip('。')}。"
    else:
        script = msg.rstrip(".") + "."
    glosses = claim.get("jargon") or []
    if plain and glosses:
        for g in glosses:
            if isinstance(g, dict) and g.get("term") and g.get("explanation"):
                if language == "zh":
                    script += f"这里的{g['term']}指的是{g['explanation'].rstrip('。')}。"
                else:
                    script += f" Here, {g['term']} means {g['explanation'].rstrip('.')}."
    cond = claim.get("conditions")
    if cond:
        script += (f" 需要说明的条件是：{cond.rstrip('。')}。" if language == "zh"
                   else f" The condition is that {cond.rstrip('.')}.")
    cav = claim.get("caveat") or claim.get("limitation")
    if cav:
        script += (f" 需要保留的限定：{cav.rstrip('。')}。" if language == "zh"
                   else f" One limitation to keep in view: {cav.rstrip('.')}.")
    source_parts = []
    if ev:
        locs = "; ".join(sorted({e.get("locator", "") for e in ev if e.get("locator")}))
        quote = re.sub(r"\s+", " ", ev[0].get("quote", "")).strip()
        if len(quote) > 220:
            quote = quote[:217].rsplit(" ", 1)[0] + "..."
        source_parts.append(f"Evidence ({locs}): \"{quote}\"")
    if cond:
        source_parts.append(f"Condition: {cond}")
    if cav:
        source_parts.append(f"Caveat: {cav}")
    return script, " | ".join(source_parts)


def title_script(plan: dict, claims: dict, language: str) -> str:
    """A real opening line built from the supported claims on the main sequence."""
    contents = [s for s in plan["slides"] if s.get("role") == "content" and s.get("claim_id")]
    first = claims.get(contents[0]["claim_id"], {}) if contents else {}
    closing = next((s for s in plan["slides"]
                    if s.get("role") == "closing" and s.get("claim_id")), None)
    closing_id = closing.get("claim_id") if closing else (contents[-1]["claim_id"] if contents else None)
    last = claims.get(closing_id, {}) if closing_id else {}
    topic = (plan.get("deck_title") or first.get("slide_title") or first.get("title") or "").strip()
    minutes = plan["budget"].get("declared_duration_min") or 0
    n = len(contents)
    if language == "zh":
        line = f"各位老师、同学，大家好。我汇报的题目是{topic or '本项工作'}。"
        if first.get("slide_message"):
            line += f"核心结论先行：{first['slide_message'].rstrip('。')}。"
        if last.get("slide_message") and last is not first:
            line += f"最后我会回到{last.get('slide_title') or last['slide_message']}。"
        line += f"汇报大约{minutes:g}分钟，请各位批评指正。"
        return line
    line = f"Good morning. This talk is about {topic or 'this work'}. "
    if first.get("slide_message"):
        line += f"The main point first: {first['slide_message'].rstrip('.')}. "
    if last.get("slide_message") and last is not first:
        line += f"I will close on {(last.get('slide_title') or 'the take-home message')}. "
    line += f"It takes about {minutes:g} minutes; questions are welcome."
    return line


def closing_script(slide: dict, claim: dict, language: str) -> str:
    msg = (slide.get("message") or claim.get("slide_message") or "").strip().rstrip(".")
    caveat = claim.get("caveat") or claim.get("limitation")
    if language == "zh":
        line = f"总结一下：{msg}。"
        if caveat:
            line += f"这个结论的适用范围是：{caveat.rstrip('。')}。"
        line += "谢谢各位，欢迎提问。"
        return line
    line = f"To summarise: {msg}. "
    if caveat:
        line += f"It holds within this scope: {caveat.rstrip('.')}. "
    line += "Thank you, I am happy to take questions."
    return line


def trim_script(script: str, budget_s: float, estimate_seconds, language: str) -> tuple[str, bool]:
    """Trim trailing sentences (never the leading assertion) until the estimate fits."""
    if budget_s <= 0 or estimate_seconds(script) <= budget_s:
        return script, False
    import re as _re
    sentences = _re.split(r"(?<=[.!?。！？])\s*", script.strip())
    sentences = [s for s in sentences if s.strip()]
    while len(sentences) > 1 and estimate_seconds(" ".join(sentences)) > budget_s:
        sentences.pop()
    out = " ".join(sentences)
    return out, estimate_seconds(out) > budget_s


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
    jargon_policy = (aud.get("policy") or {}).get("jargon_policy") or ""
    _jp = str(jargon_policy).lower()
    plain = _jp.startswith("define") or _jp in ("plain", "explain", "explained")
    for s in plan["slides"]:
        if s["is_backup"]:
            continue
        claim = claims.get(s.get("claim_id") or "", {})
        if s["role"] == "title":
            script = title_script(plan, claims, language)
            note = "Opening built from the supported claims on the main sequence."
        elif s["role"] == "closing":
            script = closing_script(s, claim, language)
            note = "Closing restates the supported conclusion message and its stated caveat."
        elif s["role"] == "content":
            script, note = compose_note(s, claim, ev_by_claim.get(s["claim_id"], []), language, plain)
        else:
            topic = "; ".join(x.get("title", "") for x in plan["slides"]
                              if x.get("role") == "content" and x.get("title"))[:200]
            script = (("今天的内容包括：" if language == "zh" else "The talk covers: ")
                      + (topic or "the main sequence") + ("。" if language == "zh" else "."))
            note = "Agenda generated from the slide titles of the main sequence."
        budget_s = s.get("speech_s", s.get("allocated_s")) or 0
        script, trimmed = trim_script(script, budget_s, estimate_seconds, language)
        est_s = estimate_seconds(script)
        annotations.append({"index": s["index"], "role": s["role"], "claim_id": s.get("claim_id"),
                            "script": script, "note": note, "allocated_s": s.get("allocated_s"),
                            "timing_basis": "estimate_from_script_not_recording",
                            "estimated_note_s": round(est_s, 1),
                            "fits_allocation": (budget_s <= 0) or (est_s <= budget_s + 0.5),
                            "trimmed_to_fit": trimmed})
        head = f"## Slide {s['index']} - {s.get('title', '')}"
        md_lines += [head, "",
                     f"*Allocated: {s['allocated_s']} s (estimate, including transition). "
                     f"Claim `{s.get('claim_id')}`.*", "", f"**Say:** {script}", "",
                     f"*Source note:* {note}", ""]

    overlong = [a for a in annotations if a.get("fits_allocation") is False]
    C.save_json(work / "speaker-notes.json", {
        "_schema": "scholar-narrative/speaker-notes/v1",
        "slides": annotations,
        "coverage": {
            "main_slides": sum(1 for s in plan["slides"] if not s["is_backup"]),
            "noted_content_slides": sum(1 for a in annotations if a["role"] == "content"),
            "scripted_slides": sum(1 for a in annotations if a.get("script")),
            "jargon_gloss_audience": plain,
            "notes_longer_than_slot": [a["index"] for a in overlong],
            "timing_basis": "estimate_from_script_not_recording",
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

