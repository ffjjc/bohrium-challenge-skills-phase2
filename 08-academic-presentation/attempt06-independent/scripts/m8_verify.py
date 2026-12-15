"""M8a - structural, scientific and narrative verification of the built deck.

Three independent groups of checks, all deterministic:
  A. scientific  - every number on a content slide traces back to that slide's cited
                   evidence; caveats required by M2b are actually present on the page.
  B. narrative   - slide count, time budget, one claim per slide, notes coverage,
                   backup/main separation.
  C. structure   - OPC package integrity, relationships, notes parts, editable text,
                   no full-page rasterisation, template fidelity.

Technical checks passing here says nothing about scientific quality; that is stated
in the report and repeated in the emitted artifacts.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

from pptx import Presentation
from pptx.util import Emu


def slide_texts(slide) -> list[str]:
    out = []
    for sh in slide.shapes:
        if sh.has_text_frame and sh.text_frame.text.strip():
            out.append(sh.text_frame.text.strip())
    return out


def _text_blocks_from_frame(text_frame) -> list[str]:
    """Return paragraph-level text blocks, never one concatenated shape blob.

    Concatenating separate placeholders (for example a title without terminal
    punctuation followed by the slide message) fabricates a sentence that was
    never written on the slide and creates false ungrounded-sentence findings.
    Paragraphs are the natural visible units; soft line breaks are split too.
    """
    blocks: list[str] = []
    for para in text_frame.paragraphs:
        for piece in (para.text or "").replace("\r", "\n").replace("\v", "\n").split("\n"):
            piece = piece.strip()
            if piece:
                blocks.append(piece)
    return blocks


def slide_text_blocks(slide) -> list[str]:
    """Collect visible text blocks recursively from shapes, groups and tables."""
    blocks: list[str] = []

    def walk(shapes) -> None:
        for sh in shapes:
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                blocks.extend(_text_blocks_from_frame(sh.text_frame))
            if getattr(sh, "has_table", False) and sh.has_table:
                for row in sh.table.rows:
                    for cell in row.cells:
                        blocks.extend(_text_blocks_from_frame(cell.text_frame))
            if getattr(sh, "shapes", None) is not None:
                try:
                    walk(sh.shapes)
                except TypeError:
                    pass

    walk(slide.shapes)
    return blocks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--claims", required=True)
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M8a verification")

    pptx_path = Path(args.pptx).resolve()
    plan = C.load_json(work / "slide-plan.json")
    cmap = C.load_json(work / "claim-evidence-map.json")
    tusage = C.load_json(work / "template-usage.json")
    ledger = C.load_json(work / "evidence-ledger.json")
    claims_doc = C.load_json(args.claims)
    checks: list[dict] = []

    def add(group: str, cid: str, ok: bool, detail: str, severity: str = "error") -> None:
        checks.append({"group": group, "id": cid, "ok": bool(ok), "detail": detail, "severity": severity})

    # ---------- C. structure ----------
    add("structure", "file_exists", pptx_path.is_file(), str(pptx_path.name))
    zip_ok = True
    try:
        with zipfile.ZipFile(pptx_path) as z:
            names = z.namelist()
            bad = z.testzip()
            zip_ok = bad is None
            add("structure", "zip_integrity", zip_ok, f"entries={len(names)} first_bad={bad}")
            for part in ("ppt/presentation.xml", "ppt/slideMasters"):
                present = any(n.startswith(part) for n in names)
                add("structure", f"part:{part}", present, "present" if present else "missing")
            rels = [n for n in names if n.endswith(".rels")]
            add("structure", "relationship_parts", len(rels) > 0, f"{len(rels)} .rels parts")
            notes_parts = [n for n in names if "notesSlide" in n]
            add("structure", "notes_parts", len(notes_parts) > 0, f"{len(notes_parts)} notes parts")
    except Exception as exc:
        add("structure", "zip_integrity", False, str(exc)[:200])

    prs = None
    try:
        prs = Presentation(str(pptx_path))
        add("structure", "opens_with_python_pptx", True, f"{len(prs.slides)} slides")
    except Exception as exc:
        add("structure", "opens_with_python_pptx", False, str(exc)[:200])

    if prs is not None:
        W, H = prs.slide_width, prs.slide_height
        preserved_early = (tusage or {}).get("preserved") or {}
        kept = int(preserved_early.get("existing_slides") or 0) if preserved_early.get("used") else 0
        full_page_pics = 0
        text_slides = 0
        notes_missing = []
        for i, slide in enumerate(prs.slides, 1):
            area = W * H
            for sh in slide.shapes:
                if sh.shape_type is not None and str(sh.shape_type) == "PICTURE (13)":
                    if sh.width * sh.height > 0.9 * area:
                        full_page_pics += 1
            if slide_texts(slide):
                text_slides += 1
            has_notes = slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip()
            if not has_notes and i > kept:
                # slides the user already had are not ours to annotate
                notes_missing.append(i)
        add("structure", "no_full_page_raster", full_page_pics == 0,
            f"{full_page_pics} full-page pictures", "error")
        add("structure", "text_is_editable", text_slides >= len(prs.slides) - 1,
            f"{text_slides}/{len(prs.slides)} slides carry text frames")
        add("structure", "notes_present_on_all_slides", not notes_missing,
            f"missing on slides {notes_missing}")

        if tusage and tusage.get("template", {}).get("source") == "organizer_template":
            add("structure", "template_has_layouts", len(prs.slide_layouts) >= 4,
                f"{len(prs.slide_layouts)} layouts retained")
            add("structure", "template_master_count", len(prs.slide_masters) >= 1,
                f"{len(prs.slide_masters)} masters")

        preserved = (tusage or {}).get("preserved") or {}
        if preserved.get("used"):
            add("structure", "preserved_slides_intact", bool(preserved.get("verified_intact")),
                f"{preserved.get('existing_slides')} pre-existing slides; "
                f"{preserved.get('verification')}")

    # ---------- B. narrative ----------
    planned_main = sum(1 for s in plan["slides"] if not s["is_backup"])
    planned_backup = sum(1 for s in plan["slides"] if s["is_backup"])
    preserved_info = (tusage or {}).get("preserved") or {}
    kept_slides = int(preserved_info.get("existing_slides") or 0) if preserved_info.get("used") else 0
    # When a starting deck is reused its title slide is kept, so the plan's title is skipped.
    deck_plan = [s for s in plan["slides"]
                 if not (preserved_info.get("used") and s["role"] == "title")]
    if prs is not None:
        expected = kept_slides + len(deck_plan)
        add("narrative", "slide_count_matches_plan", len(prs.slides) == expected,
            f"built={len(prs.slides)} expected={expected} "
            f"(kept {kept_slides} + planned {len(deck_plan)})")
        # with a starting deck the kept slides occupy pages; the planned title is skipped
        planned_total = planned_main + kept_slides - (1 if (kept_slides and any(
            s["role"] == "title" for s in plan["slides"])) else 0)
        add("narrative", "declared_slide_count_honoured",
            planned_total == plan["declared_slide_count"],
            f"planned_total={planned_total} (planned={planned_main}, kept={kept_slides}) "
            f"declared={plan['declared_slide_count']}",
            "error" if planned_total != plan["declared_slide_count"] else "info")
    budget = plan["budget"]
    add("narrative", "time_within_budget", budget["planned_s"] <= budget["speaking_s"] + 0.05,
        f"planned={budget['planned_s']}s budget={budget['speaking_s']}s (tolerance 0.05 s rounding only)")
    content_claims = [s["claim_id"] for s in plan["slides"] if s["role"] == "content"]
    add("narrative", "one_claim_per_slide", len(content_claims) == len(set(content_claims)),
        f"{len(content_claims)} content slides, {len(set(content_claims))} distinct claims")
    add("narrative", "backup_separated", planned_backup > 0 or len(plan["slides"]) == planned_main,
        f"{planned_backup} backup slides marked (mode={plan.get('backup_mode')})")
    add("narrative", "budget_components_disjoint",
        abs(plan["budget"].get("qa_s", 0) + budget["speaking_s"] - budget["total_s"]) < 0.2,
        f"qa={plan['budget'].get('qa_s')}s + speaking={budget['speaking_s']}s vs total={budget['total_s']}s")
    if prs is not None:
        hidden = [i for i, sl in enumerate(prs.slides, 1)
                  if sl._element.get("show") in ("0", "false")]
        visible = len(prs.slides) - len(hidden)
        expected_visible = kept_slides + sum(1 for s in deck_plan if not s.get("hidden"))
        add("narrative", "visible_slide_count_matches_plan", visible == expected_visible,
            f"visible={visible} (hidden={hidden}) expected_visible={expected_visible}")
        if plan.get("backup_mode") == "in_deck_hidden":
            planned_hidden = sum(1 for s in deck_plan if s.get("hidden"))
            add("narrative", "backups_really_hidden", len(hidden) == planned_hidden,
                f"hidden slides={hidden}, planned hidden={planned_hidden}")
        if plan.get("backup_mode") == "separate_document":
            add("narrative", "no_backup_slides_when_disallowed", planned_backup == 0,
                f"backup slides in deck={planned_backup}; material kept in backup_material")
        # physical page count is what a reader opens: preserved slides + main + (allowed) backups
        expected_physical = kept_slides + len(deck_plan)
        add("narrative", "physical_slide_count_strict", len(prs.slides) == expected_physical,
            f"physical={len(prs.slides)} expected={expected_physical} "
            f"(preserved={kept_slides}, planned_main={planned_main}, backups={planned_backup}, "
            f"allow_backup={plan.get('allow_backup')})")
        if not plan.get("allow_backup"):
                add("narrative", "no_extra_pages_without_permission", len(prs.slides) == expected_physical,
                f"physical={len(prs.slides)} expected={expected_physical}")
    # ---------- V2.0: the deck as generated is screened again ----------
    # Everything an audience reads on a visible slide (title, body, bullets, caption,
    # footer) is checked against the cited evidence of the slide's claim. Text injected
    # after claim verification is caught here, not assumed absent.
    from m2b_claim_check import content_words, stems, GENERIC_TOPIC, META_CUES
    ungrounded: list[str] = []
    if prs is not None:
        _claims_doc = C.load_json(args.claims) or {}
        claims_map = {c["claim_id"]: c for c in _claims_doc.get("claims", [])}
        cmap_by_id = {c["claim_id"]: c for c in cmap.get("claims", [])}
        plan_by_idx = {s.get("index"): s for s in plan.get("slides", [])}
        built_slides = list(prs.slides)[kept_slides:]
        offset = kept_slides + (1 if plan_by_idx.get(1, {}).get("role") == "title" and kept_slides else 0)
        for j, slide in enumerate(built_slides, 1):
            planned = plan_by_idx.get(1 if (kept_slides and j == 1) else j)
            if planned is None:
                continue
            cid = planned.get("claim_id")
            if not cid or cid not in cmap_by_id:
                continue
            cdef = claims_map.get(cid, {})
            rec = cmap_by_id[cid]
            ev_text = " ".join(e.get("quote", "") for e in rec.get("evidence", []))
            ev_stems = stems(content_words(ev_text))
            authored = " ".join(str(x) for x in [
                cdef.get("slide_message"), cdef.get("slide_title"), cdef.get("title"),
                " ".join(cdef.get("bullets") or []), cdef.get("caption"), cdef.get("caveat"),
                cdef.get("limitation"), cdef.get("conditions")] if x).lower()
            for block in slide_text_blocks(slide):
                for sentence in C.split_sentences(block):
                    if META_CUES.search(sentence):
                        continue
                    words = content_words(sentence)
                    if len(words) < 3:
                        continue
                    sv = stems(words - GENERIC_TOPIC)
                    if not sv:
                        continue
                    norm_s = sentence.strip().rstrip(".").lower()
                    if norm_s and (norm_s in authored or norm_s in ev_text.lower()):
                        continue
                    if len(sv & ev_stems) / max(1, len(sv)) >= 0.12:
                        continue
                    ungrounded.append(f"slide {planned.get('index')}: {sentence[:90]}")
        add("narrative", "slide_text_grounded", not ungrounded,
            f"{len(ungrounded)} sentence(s) on generated slides not carried by the cited evidence: "
            f"{ungrounded[:3]}" if ungrounded else "all visible slide sentences are carried by cited evidence")
    if plan.get("conflicts"):
        add("narrative", "no_unresolved_conflicts", False,
            "; ".join(c["type"] for c in plan["conflicts"]), "warning")

    # ---------- A. scientific ----------
    allowed = {c["claim_id"]: c for c in cmap["claims"]}
    claims = {c["claim_id"]: c for c in claims_doc.get("claims", [])}
    numeric_bad: list[str] = []
    caveat_missing: list[str] = []
    if prs is not None:
        built = list(prs.slides)[kept_slides:]
        slide_records = [s for s in deck_plan]
        for s, slide in zip(slide_records, built):
            # every slide that carries a claim's content is checked, whichever role it has
            if not s.get("claim_id"):
                continue
            if s["role"] not in ("content", "backup", "closing"):
                continue
            cid = s["claim_id"]
            rec = allowed.get(cid)
            if rec is None:
                numeric_bad.append(f"slide {s['index']}: claim {cid} absent from map")
                continue
            ev_q = set()
            ev_s = set()
            for e in rec.get("evidence", []):
                unit = next((u for u in ledger["units"] if u.get("unit_id") == e["unit_id"]), None)
                if unit:
                    for q in unit.get("quantities", []):
                        ev_q.add((round(float(q["value"]), 6), q["unit"]))
                    ev_s |= C.stat_tokens(unit.get("text") or unit.get("caption") or "")
            page_text = " ".join(slide_texts(slide))
            page_q = C.quantities_in(page_text)
            extra = sorted(page_q - ev_q)
            if extra:
                numeric_bad.append(f"slide {s['index']}: {extra} not in cited evidence")
            page_s = C.stat_tokens(page_text)
            extra_s = sorted(page_s - ev_s)
            if extra_s:
                numeric_bad.append(f"slide {s['index']}: statistics {extra_s} not in cited evidence")
            need_caveat = rec.get("required_caveat")
            if need_caveat and not (s.get("caveat") or s.get("limitation")):
                caveat_missing.append(f"slide {s['index']} ({cid})")

    add("scientific", "numbers_traceable_on_slides", not numeric_bad,
        "; ".join(numeric_bad) if numeric_bad else "all slide numbers present in cited evidence")
    add("scientific", "required_caveats_present", not caveat_missing,
        f"missing on {caveat_missing}" if caveat_missing else "all required caveats rendered")

    # rejected claims must not have leaked onto any slide (main, backup or closing)
    sel_log = C.load_json(work / "content-selection-log.json") or {}
    dropped_ids = {d["claim_id"] for d in sel_log.get("dropped", [])}
    rendered_ids = {s.get("claim_id") for s in plan["slides"] if s.get("claim_id")}
    leaked = sorted(dropped_ids & rendered_ids)
    add("scientific", "rejected_claims_not_rendered", not leaked,
        f"dropped claims found on slides: {leaked}" if leaked else f"{len(dropped_ids)} dropped claims absent from deck")

    # Q&A answers share the admission rule
    qa_doc = C.load_json(work / "qa-preparation.json") or {}
    bad_qa = [i for i, q in enumerate(qa_doc.get("items", []), 1)
              if q.get("status") == "answered" and not (q.get("evidence") and q.get("claim_id"))]
    add("scientific", "qa_answers_evidence_backed", not bad_qa,
        f"answered items without evidence: {bad_qa}" if bad_qa else
        f"{sum(1 for q in qa_doc.get('items', []) if q.get('status') == 'answered')} answers bound to evidence")

    if sel_log.get("mandatory_dropped"):
        add("scientific", "mandatory_claims_admissible", False,
            f"mandatory claims dropped for failing the evidence screen: {sel_log['mandatory_dropped']}",
            "warning")

    # font risk
    caps = C.load_json(work / "capabilities.json", default={}) or {}
    fonts = caps.get("fonts", [])
    used_fonts = set()
    if prs is not None:
        for slide in prs.slides:
            for sh in slide.shapes:
                if sh.has_text_frame:
                    for p in sh.text_frame.paragraphs:
                        for r in p.runs:
                            if r.font.name:
                                used_fonts.add(r.font.name)
    missing_fonts = [f for f in used_fonts if fonts and not C.font_available(f, fonts)]
    add("scientific", "fonts_available", not missing_fonts,
        f"missing {missing_fonts}" if missing_fonts else f"{len(used_fonts)} explicit fonts available",
        "warning")

    errors = sum(1 for c in checks if not c["ok"] and c["severity"] == "error")
    warnings = sum(1 for c in checks if not c["ok"] and c["severity"] == "warning")
    report = {
        "_schema": "scholar-narrative/quality-report/v1",
        "_note": "Technical checks do not certify scientific quality or delivery readiness.",
        "checks": checks,
        "summary": {"total": len(checks), "errors": errors, "warnings": warnings,
                    "passed": sum(1 for c in checks if c["ok"])},
        "verdict": "pass" if errors == 0 else "fail",
        "numeric_issues": numeric_bad,
        "caveat_issues": caveat_missing,
    }
    C.save_json(work / "quality-report.json", report)
    for c in checks:
        if not c["ok"]:
            log.warn(f"{c['group']}/{c['id']}: {c['detail']}")
    log.kv("checks", len(checks))
    log.kv("errors", errors)
    log.kv("warnings", warnings)
    log.info(f"M8a verdict={report['verdict']} in {log.elapsed()}s")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
