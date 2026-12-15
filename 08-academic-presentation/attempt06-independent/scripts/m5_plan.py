"""M5 - joint slide-count and time planning.

Reads the real task flags (does the declared budget include cover, agenda, closing,
backup slides, Q&A time?), allocates speaking time per slide from estimated speech
length, and reports a genuine conflict when the budget cannot be met instead of
scaling numbers until they fit.

All speech rates are estimates. They are labelled as such and are never presented as
measured delivery times.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

FLAG_KEYS = {
    "qa_minutes": ("qa_minutes", "qa_time", "qa_duration", "discussion_minutes", "question_minutes"),
    "cover_counted": ("cover_counted", "include_cover", "count_cover"),
    "agenda_counted": ("agenda_counted", "include_agenda", "include_outline", "outline"),
    "backup_counted": ("backup_counted", "count_backup", "include_backup"),
    "closing_counted": ("closing_counted", "include_closing", "include_thanks"),
    "allow_backup": ("allow_backup", "backup_allowed", "backup_slides", "allow_extra_slides"),
    "backup_hidden": ("backup_hidden", "hide_backup", "hidden_backup"),
}

# words per minute, by language; explicitly an estimate
RATE_WPM = {"en": 140.0, "zh": 220.0}  # zh unit = characters per minute
CHARS_PER_WORD = 1.6
# Time reserved per content slide for the physical act of changing slide and re-orienting
# the audience. It is part of the speaking budget, so it is subtracted, never ignored.
TRANSITION_S = 2.0
# Budget comparison tolerance: 0.05 s is the rounding resolution of one decimal place. A
# plan of 540.1 s against a 540 s budget is over, not "within rounding".
BUDGET_EPS = 0.05


def read_flags(case: dict) -> dict:
    out = {}
    flat = {}
    stack = [((), case)]
    while stack:
        path, obj = stack.pop()
        if isinstance(obj, dict):
            for k, v in obj.items():
                flat[str(k).lower()] = (".".join(path + (str(k),)), v)
                stack.append((path + (str(k),), v))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                stack.append((path + (f"[{i}]",), v))
    for flag, keys in FLAG_KEYS.items():
        found = None
        for k in keys:
            if k in flat:
                path, val = flat[k]
                found = {"value": val, "json_path": path}
                break
        out[flag] = found or {"value": None, "json_path": None, "status": "absent"}
    return out


def speech_units(text: str, language: str) -> float:
    """Return estimated speaking units (words for en, characters for zh)."""
    if language == "zh":
        cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
        latin_words = len(re.findall(r"[A-Za-z]+", text))
        return cjk + latin_words * CHARS_PER_WORD
    return len(re.findall(r"[A-Za-z0-9]+", text))


def estimate_seconds(text: str, language: str) -> float:
    units = speech_units(text, language)
    rate = RATE_WPM.get(language, RATE_WPM["en"])
    return units / rate * 60.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--kept-slides", type=int, default=0,
                    help="slides already present in a starting deck; they count toward "
                         "the declared page count and the speaking budget")
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M5 slide and time plan")

    sel = C.load_json(work / "content-selection-log.json")
    aud = C.load_json(work / "audience-model.json")
    norm = C.load_json(work / "input-normalized.json")
    claims_doc = C.load_json(args.claims)
    if not (sel and aud and norm and claims_doc):
        log.error("missing upstream artifacts")
        return 2

    claims = {c["claim_id"]: c for c in claims_doc.get("claims", [])}
    cmap = C.load_json(work / "claim-evidence-map.json") or {}
    required_caveat = {c["claim_id"]: c.get("required_caveat") for c in cmap.get("claims", [])}
    language = (aud["constraints_from_task"]["language"] or "en")
    language = "zh" if str(language).lower().startswith(("zh", "chi")) else "en"
    duration = aud["constraints_from_task"]["duration_min"] or claims_doc.get("default_duration_min", 12)
    slide_count = aud["constraints_from_task"]["slide_count"] or claims_doc.get("default_slide_count", 10)

    case_path = norm["sources"].get("case_json")
    case = C.load_json(case_path, default={}) if case_path else {}
    flags = read_flags(case)
    for k, v in (norm.get("task_flags") or {}).items():
        if k in flags and flags[k].get("value") is None:
            flags[k] = {"value": v.get("value"), "json_path": "task.md", "source": "task_md"}
    log.kv("flags", {k: v.get("value") for k, v in flags.items()})

    def flag_bool(name: str, default: bool) -> bool:
        v = flags[name].get("value")
        return bool(v) if isinstance(v, (bool, int)) else (str(v).lower() == "true" if isinstance(v, str) else default)

    # defaults when the task is silent
    cover_counted = flag_bool("cover_counted", True)
    agenda_counted = flag_bool("agenda_counted", False)
    closing_counted = flag_bool("closing_counted", True)
    backup_counted = flag_bool("backup_counted", False)
    # Extra slides are opt-in: unless the task says backup/appendix slides are allowed,
    # backup material goes to backup-material.md and the deck keeps the declared page count.
    allow_backup = flag_bool("allow_backup", False)
    backup_hidden = flag_bool("backup_hidden", True)
    qa_raw = flags["qa_minutes"].get("value")
    qa_minutes = (C.parse_minutes(qa_raw) if qa_raw is not None
                  else float(claims_doc.get("default_qa_minutes", 0) or 0)) or 0.0

    total_seconds = duration * 60.0
    qa_seconds = qa_minutes * 60.0
    speaking_budget = max(0.0, total_seconds - qa_seconds)

    fixed_slides = []
    if cover_counted:
        fixed_slides.append({"role": "title", "seconds": 40.0})
    if agenda_counted:
        fixed_slides.append({"role": "agenda", "seconds": 30.0})
    if closing_counted:
        fixed_slides.append({"role": "closing", "seconds": 35.0})
    fixed_seconds = sum(s["seconds"] for s in fixed_slides)
    # A starting deck keeps its slides: they occupy pages and take speaking time. The
    # title slide of the plan is skipped when the kept deck already opens the talk.
    kept = max(0, int(args.kept_slides))
    preserved_s = round(kept * 12.0, 1) if kept else 0.0
    kept_title = bool(kept and cover_counted)

    main_items = sel["main_sequence"]
    reserved_backup = len(sel.get("backup", [])) if backup_counted else 0
    slot_count = (int(slide_count) - len(fixed_slides) - reserved_backup - kept
                  + (1 if kept_title else 0))
    capacity = len(main_items)
    log.kv("slot_count", slot_count)
    log.kv("main_items", capacity)

    conflicts: list[dict] = []
    if capacity > slot_count:
        conflicts.append({
            "type": "slide_overflow",
            "detail": f"{capacity} selected claims exceed {slot_count} available content slots",
            "resolution": "lowest-scoring non-mandatory claims demoted to backup",
        })
        keep = main_items[:slot_count]
        demoted = main_items[slot_count:]
        main_items = keep
        sel["backup"].extend([{**d, "decision": "backup", "reason": "demoted by slide capacity"} for d in demoted])
        capacity = len(main_items)

    fixed_effective = fixed_seconds - (40.0 if kept_title else 0.0) + preserved_s
    content_budget = max(0.0, speaking_budget - fixed_effective)
    transitions_total = TRANSITION_S * capacity
    content_budget = max(0.0, content_budget - transitions_total)
    log.kv("total_seconds", round(total_seconds, 1))
    log.kv("qa_seconds", round(qa_seconds, 1))
    log.kv("fixed_seconds", round(fixed_seconds, 1))
    log.kv("transitions_seconds", round(transitions_total, 1))
    log.kv("content_budget", round(content_budget, 1))

    # weight by estimated speech length and content type
    weights = []
    for item in main_items:
        claim = claims.get(item["claim_id"], {})
        speech_text = " ".join([item.get("text") or "", " ".join(claim.get("bullets", []) or [])])
        est = estimate_seconds(speech_text, language)
        w = 0.55 + 0.45 * min(1.0, est / 45.0)
        if claim.get("figure"):
            w += 0.20
        if item["stage"] in ("problem", "conclusion"):
            w += 0.10
        weights.append(w)

    wsum = sum(weights) or 1.0
    MIN_SLIDE_S = 25.0
    times = [content_budget * w / wsum for w in weights]

    # Round allocations DOWN to 0.1 s and hand the remainder to the longest slots, so the
    # printed numbers always sum to at most the budget. Rounding each slide independently
    # is how 8 x 0.05 s of rounding became a visible 540.2 s against a 540 s budget.
    if times:
        q = [int(t * 10) / 10.0 for t in times]
        remainder = content_budget - sum(q)
        order = sorted(range(len(q)), key=lambda i: -times[i])
        k = 0
        while remainder >= 0.099 and k < 1000:
            i = order[k % len(order)]
            q[i] = round(q[i] + 0.1, 1)
            remainder -= 0.1
            k += 1
        times = q

    if times and min(times) < MIN_SLIDE_S:
        conflicts.append({
            "type": "time_compression",
            "detail": f"minimum allocated slot {min(times):.1f}s is below the {MIN_SLIDE_S:.0f}s floor "
                      f"needed for a comprehensible slide",
            "resolution": "content density must be reduced or the budget renegotiated; not silently scaled",
        })

    slides = []
    idx = 0
    head = [f for f in fixed_slides if f["role"] != "closing"
            and not (f["role"] == "title" and kept_title)]
    tail = [f for f in fixed_slides if f["role"] == "closing"]
    for f in head:
        idx += 1
        slides.append({
            "index": idx, "role": f["role"], "claim_id": None, "is_backup": False,
            "allocated_s": round(f["seconds"], 1), "time_basis": "fixed_role",
        })
    for item, t in zip(main_items, times):
        idx += 1
        claim = claims.get(item["claim_id"], {})
        slides.append({
            "index": idx,
            "role": "content",
            "claim_id": item["claim_id"],
            "stage": item["stage"],
            "title": claim.get("slide_title") or claim.get("title") or item["claim_id"],
            "message": claim.get("slide_message") or item.get("text"),
            "bullets": claim.get("bullets", []),
            "figure": claim.get("figure"),
            "table": claim.get("table"),
            "caveat": claim.get("caveat") or required_caveat.get(item["claim_id"]),
            "limitation": claim.get("limitation") or (
                claim.get("caveat") if item["stage"] == "boundary" else None),
            "transition": claim.get("transition"),
            "speech_s": round(t, 1),
            "transition_s": TRANSITION_S,
            "allocated_s": round(t + TRANSITION_S, 1),
            "time_basis": "estimated_speech_length+transition",
            "is_backup": False,
        })
    for f in tail:
        idx += 1
        slides.append({
            "index": idx, "role": f["role"], "claim_id": None, "is_backup": False,
            "allocated_s": round(f["seconds"], 1), "time_basis": "fixed_role",
        })

    # A closing slide states the one thing the audience should keep. Take it from the
    # conclusion claim when the narrative has one, otherwise from the leading result.
    closing = next((s for s in slides if s["role"] == "closing"), None)
    if closing is not None:
        pick = None
        named = claims_doc.get("closing_claim")
        if named:
            pick = next((it for it in main_items if it["claim_id"] == named), None)
            if pick is None:
                log.warn(f"closing_claim '{named}' is not on the main sequence; falling back")
        if pick is None:
            pick = next((it for it in main_items if it["stage"] == "conclusion"), None)
        if pick is None:
            results = [it for it in main_items if it["stage"] == "result"]
            rank = {"primary": 3, "key": 3, "secondary": 1, "optional": 0}
            pick = (max(results, key=lambda it: (
                rank.get(str(it.get("priority") or "unspecified").lower(), 0),
                it.get("score", 0.0))) if results else None)
        if pick is not None:
            cl = claims.get(pick["claim_id"], {})
            closing["title"] = claims_doc.get("closing_title") or "What to remember"
            closing["message"] = (claims_doc.get("closing_message")
                                  or cl.get("slide_message") or pick.get("text"))
            closing["claim_id"] = pick["claim_id"]
    # If the task forbids extra slides, backup material is not appended to the deck: it
    # stays in the selection log and is exported as a separate Q&A document.
    backup_pool = sel["backup"]
    if allow_backup:
        for b in backup_pool:
            idx += 1
            claim = claims.get(b["claim_id"], {})
            slides.append({
                "index": idx, "role": "backup", "claim_id": b["claim_id"], "stage": b.get("stage"),
                "title": claim.get("slide_title") or claim.get("title") or b["claim_id"],
                "message": claim.get("slide_message") or b.get("text"),
                "bullets": claim.get("bullets", []),
                "figure": claim.get("figure"),
                "allocated_s": 0.0,
                "time_basis": "backup_not_delivered",
                "is_backup": True,
                "hidden": bool(backup_hidden),
            })
        backup_mode = "in_deck_hidden" if backup_hidden else "in_deck_visible"
    else:
        backup_mode = "separate_document"
        if backup_pool:
            log.warn(f"task forbids extra slides: {len(backup_pool)} backup item(s) moved to a separate Q&A document")

    spoken_raw = sum(s["allocated_s"] for s in slides if not s["is_backup"]) + preserved_s
    spoken = round(spoken_raw, 1)
    over = spoken_raw > speaking_budget + BUDGET_EPS
    if over:
        conflicts.append({
            "type": "budget_overrun",
            "detail": f"planned speaking time {spoken:.1f}s exceeds budget {speaking_budget:.1f}s",
            "resolution": "reduce slide count or density",
        })

    plan = {
        "_schema": "scholar-narrative/slide-plan/v1",
        "_note": "Speaking times are estimates derived from text length and a nominal rate, "
                 "not measurements of an actual delivery. allocated_s includes a 2 s transition.",
        "language": language,
        "speech_rate": {"value": RATE_WPM[language], "unit": "words_per_min" if language == "en" else "chars_per_min",
                        "basis": "estimate"},
        "budget": {
            "declared_duration_min": duration,
            "total_s": round(total_seconds, 1),
            "qa_s": round(qa_seconds, 1),
            "fixed_s": round(fixed_seconds, 1),
            "preserved_s": round(preserved_s, 1),
            "kept_slides": kept,
            "transitions_s": round(transitions_total, 1),
            "content_s": round(content_budget, 1),
            "speaking_s": round(speaking_budget, 1),
            "planned_s": spoken,
            "headroom_s": round(speaking_budget - spoken_raw, 1),
        },
        "flags": {k: {"value": v.get("value"), "json_path": v.get("json_path")} for k, v in flags.items()},
        "counting_rules": {
            "cover_counted": cover_counted,
            "agenda_counted": agenda_counted,
            "closing_counted": closing_counted,
            "backup_counted": backup_counted,
            "allow_backup": allow_backup,
            "backup_hidden": backup_hidden,
            "qa_minutes": qa_minutes,
        },
        "declared_slide_count": slide_count,
        "planned_slide_count": sum(1 for s in slides if not s["is_backup"]),
        "backup_slide_count": sum(1 for s in slides if s["is_backup"]),
        "backup_mode": backup_mode,
        "allow_backup": allow_backup,
        "backup_hidden": backup_hidden,
        "physical_slide_count": len(slides),
        "visible_slide_count": sum(1 for s in slides if not s.get("hidden")),
        "backup_material": [
            {"claim_id": b["claim_id"], "stage": b.get("stage"), "text": b.get("text"),
             "reason": b.get("reason")} for b in backup_pool
        ] if backup_mode == "separate_document" else [],
        "slides": slides,
        "conflicts": conflicts,
    }
    C.save_json(work / "slide-plan.json", plan)
    for c in conflicts:
        log.warn(f"conflict {c['type']}: {c['detail']}")
    log.kv("planned_s", plan["budget"]["planned_s"])
    log.kv("headroom_s", plan["budget"]["headroom_s"])
    log.info(f"M5 done in {log.elapsed()}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
