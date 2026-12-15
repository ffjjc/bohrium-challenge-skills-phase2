"""M7 - template-aware editable deck builder.

Opens the organizer-supplied template or starting deck and fills its real layouts and
placeholders. Text stays in text frames, pictures stay in picture placeholders, and
notes go into the real notes part. A page is never flattened into an image.

When no template is supplied the builder creates a plain deck and records that fact;
it never presents a look-alike deck as reuse of an organizer template.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

from pptx import Presentation
from pptx.util import Emu, Pt
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.dml.color import RGBColor

BODY_FLOOR_PT = {"title": 20, "content": 12, "caption": 9}
BODY_MAX_PT = 22


def place_picture_contained(slide, path: Path, left: int, top: int, width: int, height: int):
    """Insert a picture scaled to fit inside the box without cropping it.

    Filling a placeholder by crop is the default PowerPoint behaviour and silently cuts
    data off a chart, so the image is fitted (contain) and centred instead.
    """
    from PIL import Image
    iw, ih = Image.open(path).size
    ar = iw / ih
    box_ar = width / height
    if ar >= box_ar:
        w = width
        h = int(width / ar)
    else:
        h = height
        w = int(height * ar)
    l = left + (width - w) // 2
    t = top + (height - h) // 2
    return slide.shapes.add_picture(str(path), Emu(l), Emu(t), Emu(w), Emu(h))


def kind_of(ph) -> str:
    """Normalise a placeholder type to a bare token ('center_title', 'picture', ...)."""
    raw = str(ph.placeholder_format.type).split(".")[-1]
    return re.sub(r"\s*\(\d+\)\s*$", "", raw).strip().lower()


def placeholder_kinds(slide) -> dict[str, object]:
    out = {}
    for ph in slide.placeholders:
        try:
            k = kind_of(ph)
        except Exception:
            continue
        out.setdefault(k, ph)
        out.setdefault(f"idx{ph.placeholder_format.idx}", ph)
    return out


def classify_layout(prs) -> dict[str, int]:
    """Pick layouts by their actual placeholder signature, not by their names."""
    mapping: dict[str, int] = {}
    for i, layout in enumerate(prs.slide_layouts):
        kinds = {kind_of(ph) for ph in layout.placeholders}
        has_title = bool(kinds & {"title", "center_title"})
        has_pic = "picture" in kinds
        has_sub = "subtitle" in kinds
        has_body = bool(kinds & {"body", "object", "text"})
        if has_title and has_pic and "picture" not in mapping:
            mapping["picture"] = i
        if has_title and has_sub and "title" not in mapping:
            mapping["title"] = i
        if has_title and has_body and not has_pic and "content" not in mapping:
            mapping["content"] = i
        if has_title and not has_body and not has_pic and not has_sub and "section" not in mapping:
            mapping["section"] = i
    mapping.setdefault("title", mapping.get("content", 0))
    mapping.setdefault("content", 0)
    mapping.setdefault("section", mapping.get("content", 0))
    mapping.setdefault("picture", mapping.get("content", 0))
    return mapping


def set_paragraph(tf, text: str, size: int, bold: bool = False, color: RGBColor | None = None,
                  level: int = 0, space_after: int = 6, first: bool = False):
    p = tf.paragraphs[0] if first and not tf.paragraphs[0].runs else tf.add_paragraph()
    p.level = level
    p.space_after = Pt(space_after)
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    return p


def estimate_lines(text: str, chars_per_line: int) -> int:
    return max(1, math.ceil(len(text) / max(12, chars_per_line)))


def fit_bullets(tf, bullets: list[str], width_emu: int, height_emu: int) -> dict:
    """Shrink font until the estimated line count fits; report what happened."""
    width_in = max(1.0, (width_emu or 0) / 914400)
    height_in = max(1.0, (height_emu or 0) / 914400)
    floor = BODY_FLOOR_PT["content"]
    size = BODY_MAX_PT
    cpl = lines = max_lines = 0
    while size >= floor:
        cpl = max(18, int(width_in * 96 / (size * 0.52)))
        lines = sum(estimate_lines(b, cpl) for b in bullets) + max(0, len(bullets) - 1) * 0.4
        max_lines = max(3, int(height_in * 72 / (size * 1.35)))
        if lines <= max_lines * 0.85:
            break
        size -= 1
    chosen = max(floor, size)
    tf.clear()
    for i, b in enumerate(bullets[:5]):
        set_paragraph(tf, b, chosen, first=(i == 0), space_after=8)
    return {"font_pt": chosen, "shrunk": chosen < 18, "bullets": len(bullets[:5]),
            "chars_per_line": cpl, "est_lines": round(lines, 1), "max_lines": max_lines,
            "box_in": [round(width_in, 2), round(height_in, 2)]}


def add_notes(slide, text: str) -> None:
    slide.notes_slide.notes_text_frame.text = text


def colour_for(stage: str) -> RGBColor:
    return {
        "boundary": RGBColor(0xA6, 0x3D, 0x00),
        "conclusion": RGBColor(0x1F, 0x3B, 0x63),
    }.get(stage, RGBColor(0x33, 0x33, 0x33))


def apply_font(prs, name: str) -> int:
    """Set an explicit font on every run so the deck does not depend on theme fallback."""
    n = 0
    for slide in prs.slides:
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    run.font.name = name
                    n += 1
    return n


def build(work: Path, out: Path, template: Path | None, plan: dict, claims: dict,
          notes: dict, log: C.RunLog, case_dir: Path | None = None,
          starting_deck: Path | None = None, request_font: str | None = None) -> dict:
    preserved: dict = {"used": False}
    if starting_deck and starting_deck.is_file():
        prs = Presentation(str(starting_deck))
        before = [hashlib.sha256(s.shapes._spTree.xml.encode("utf-8")).hexdigest() for s in prs.slides]
        preserved = {
            "used": True,
            "path": starting_deck.name,
            "sha256": C.sha256_file(starting_deck),
            "existing_slides": len(prs.slides),
            "slide_hashes_before": before,
            "titles_before": [(s.shapes.title.text if s.shapes.title is not None else None)
                              for s in prs.slides],
        }
        template_info = {"source": "starting_deck", "path": starting_deck.name,
                         "sha256": C.sha256_file(starting_deck),
                         "slide_width": prs.slide_width, "slide_height": prs.slide_height,
                         "layout_count": len(prs.slide_layouts),
                         "preserved_slides": len(prs.slides)}
    elif template and template.is_file():
        prs = Presentation(str(template))
        template_info = {"source": "organizer_template", "path": template.name,
                         "sha256": C.sha256_file(template),
                         "slide_width": prs.slide_width, "slide_height": prs.slide_height,
                         "layout_count": len(prs.slide_layouts)}
    else:
        prs = Presentation()
        prs.slide_width = Emu(12192000)
        prs.slide_height = Emu(6858000)
        template_info = {"source": "builtin_fallback", "path": None, "sha256": None,
                         "slide_width": prs.slide_width, "slide_height": prs.slide_height,
                         "layout_count": len(prs.slide_layouts),
                         "warning": "No organizer template supplied; a plain deck was created. "
                                    "This is not template reuse."}

    mapping = classify_layout(prs)
    log.kv("layout_map", mapping)
    used_layouts: list[dict] = []
    notes_by_index = {n["index"]: n for n in notes.get("slides", [])}
    repairs: list[dict] = []
    hidden_backups: list[int] = []

    for s in plan["slides"]:
        if preserved["used"] and s["role"] == "title":
            # the starting deck already has a title slide that must be kept unchanged
            continue
        layout_idx = mapping.get("title" if s["role"] == "title" else
                                 "section" if s["role"] in ("section", "agenda") else
                                 "picture" if s.get("figure") else "content")
        layout = prs.slide_layouts[layout_idx]
        slide = prs.slides.add_slide(layout)
        used_layouts.append({"slide": len(prs.slides), "layout_index": layout_idx, "layout_name": layout.name})
        if s["role"] == "backup" and s.get("hidden", True):
            # A real PowerPoint hidden-slide flag, so a projector run never shows it.
            slide._element.set("show", "0")
            hidden_backups.append(len(prs.slides))

        title_text = s.get("title") or ""
        if s["role"] == "title":
            title_text = plan.get("deck_title") or title_text or "Presentation"
        if slide.shapes.title is not None:
            slide.shapes.title.text = title_text
            for p in slide.shapes.title.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(32 if s["role"] == "title" else 26)

        if s["role"] == "title" and plan.get("deck_subtitle"):
            for ph in slide.placeholders:
                if kind_of(ph) == "subtitle":
                    ph.text = plan["deck_subtitle"]
                    for p in ph.text_frame.paragraphs:
                        for r in p.runs:
                            r.font.size = Pt(16)
                    break

        if s["role"] == "closing" and s.get("message"):
            body = None
            for ph in slide.placeholders:
                if kind_of(ph) in ("body", "object") and ph is not slide.shapes.title:
                    body = ph
                    break
            if body is not None:
                body.text_frame.clear()
                set_paragraph(body.text_frame, s["message"], 20, first=True, space_after=0)
            else:
                box = slide.shapes.add_textbox(Emu(609600), Emu(1828800), Emu(10972800), Emu(2743200))
                box.text_frame.word_wrap = True
                set_paragraph(box.text_frame, s["message"], 20, first=True, space_after=0)

        if s["role"] in ("content", "backup"):
            body_ph = None
            for ph in slide.placeholders:
                kind = kind_of(ph)
                if kind in ("body", "object") and ph is not slide.shapes.title:
                    body_ph = ph
                    break
            bullets = list(s.get("bullets") or [])
            msg = s.get("message")
            if msg and msg not in bullets:
                bullets = bullets or [msg]
            if bullets and body_ph is not None:
                fit = fit_bullets(body_ph.text_frame, bullets, body_ph.width, body_ph.height)
                if fit["shrunk"]:
                    repairs.append({"slide": len(prs.slides), "type": "font_shrink",
                                    "detail": f"body font reduced to {fit['font_pt']} pt "
                                              f"(box {fit['box_in']} in, ~{fit['chars_per_line']} chars/line, "
                                              f"{fit['est_lines']} lines vs {fit['max_lines']} available)"})
            elif bullets:
                # no body placeholder: add a textbox inside the safe area
                left, top = Emu(609600), Emu(1600200)
                box = slide.shapes.add_textbox(left, top, Emu(10972800), Emu(4200000))
                box.text_frame.word_wrap = True
                fit_bullets(box.text_frame, bullets, box.width, box.height)
                repairs.append({"slide": len(prs.slides), "type": "textbox_fallback",
                                "detail": "layout had no body placeholder; a textbox was used inside the safe area"})

            fig = s.get("figure")
            if fig:
                fp = Path(fig)
                if fp.is_absolute():
                    candidates = [fp]
                else:
                    candidates = []
                    if case_dir is not None:
                        candidates.append(case_dir / fp)
                    candidates.append(work / fp)
                fig_path = next((c for c in candidates if c.is_file()), candidates[0])
                if fig_path.is_file():
                    pic_ph = None
                    for ph in slide.placeholders:
                        if kind_of(ph) == "picture":
                            pic_ph = ph
                            break
                    from PIL import Image
                    iw, ih = Image.open(fig_path).size
                    if iw < 600 or ih < 400:
                        repairs.append({"slide": len(prs.slides), "type": "low_resolution_figure",
                                        "detail": f"{iw}x{ih} px source image; may print poorly"})
                    img_ar = iw / ih
                    try:
                        if pic_ph is not None:
                            box = (pic_ph.left, pic_ph.top, pic_ph.width, pic_ph.height)
                        else:
                            box = (Emu(6400800), Emu(1600200), Emu(5000000), Emu(4200000))
                        box_ar = box[2] / box[3]
                        skew = abs(img_ar - box_ar) / box_ar
                        if pic_ph is not None and skew < 0.12:
                            pic_ph.insert_picture(str(fig_path))
                        else:
                            place_picture_contained(slide, fig_path, *box)
                            repairs.append({
                                "slide": len(prs.slides), "type": "picture_contained",
                                "detail": f"image aspect {img_ar:.2f} vs placeholder {box_ar:.2f}; "
                                          f"fitted inside the box to avoid cropping, "
                                          f"{'placeholder kept empty' if pic_ph is not None else 'no picture placeholder'}"})
                    except Exception as exc:
                        repairs.append({"slide": len(prs.slides), "type": "picture_failed",
                                        "detail": str(exc)[:160]})
                else:
                    repairs.append({"slide": len(prs.slides), "type": "figure_missing",
                                    "detail": f"figure not found: {fig}"})

            caveat = s.get("caveat") or s.get("limitation")
            if caveat:
                box = slide.shapes.add_textbox(Emu(609600), Emu(5943600), Emu(10972800), Emu(600000))
                tf = box.text_frame
                tf.word_wrap = True
                set_paragraph(tf, caveat, 11, color=colour_for("boundary"), first=True)

        entry = notes_by_index.get(s["index"], {})
        script = entry.get("script")
        note = entry.get("note")
        if script or note:
            prefix = "BACKUP SLIDE - not delivered unless asked.\n" if s["is_backup"] else ""
            body = script or ""
            if note:
                body = (body + "\n\n[Source note: not read aloud] " + note).strip()
            add_notes(slide, prefix + body)
        elif s["is_backup"]:
            add_notes(slide, "BACKUP SLIDE - not delivered unless asked.")

    if request_font:
        caps = C.load_json(work / "capabilities.json") or {}
        installed = caps.get("fonts", [])
        use = request_font if (not installed or C.font_available(request_font, installed)) else "Calibri"
        n_runs = apply_font(prs, use)
        if use != request_font:
            repairs.append({"slide": 0, "type": "font_missing",
                            "detail": f"requested font '{request_font}' is not installed; "
                                      f"substituted '{use}' on {n_runs} runs"})
            log.warn(f"font '{request_font}' unavailable; substituted '{use}'")

    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))

    if preserved["used"]:
        check = Presentation(str(out))
        after = [hashlib.sha256(s.shapes._spTree.xml.encode("utf-8")).hexdigest()
                 for s in list(check.slides)[:preserved["existing_slides"]]]
        intact = after == preserved["slide_hashes_before"]
        preserved["verified_intact"] = intact
        preserved["verification"] = ("preserved slides byte-identical" if intact
                                     else "PRESERVED SLIDES CHANGED")
        if not intact:
            repairs.append({"slide": 0, "type": "preserved_slide_drift",
                            "detail": "existing slides differ after build"})

    return {
        "template": template_info,
        "preserved": preserved,
        "layout_map": mapping,
        "layouts_used": used_layouts,
        "slide_count": len(prs.slides),
        "hidden_backup_slides": hidden_backups,
        "visible_slide_count": len(prs.slides) - len(hidden_backups),
        "repairs": repairs,
        "output": out.name,
        "output_sha256": C.sha256_file(out),
        "output_bytes": out.stat().st_size,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--template", default=None)
    ap.add_argument("--starting-deck", default=None)
    ap.add_argument("--font", default=None)
    ap.add_argument("--claims", required=True)
    args = ap.parse_args()

    work = Path(args.work).resolve()
    out = Path(args.out).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M7 deck build")

    plan = C.load_json(work / "slide-plan.json")
    notes = C.load_json(work / "speaker-notes.json")
    claims_doc = C.load_json(args.claims)
    if not (plan and notes and claims_doc):
        log.error("missing upstream artifacts")
        return 2

    claims = {c["claim_id"]: c for c in claims_doc.get("claims", [])}
    plan["deck_title"] = claims_doc.get("deck_title")
    plan["deck_subtitle"] = claims_doc.get("deck_subtitle")

    # Cover title, closing message and example wording are checked with the same
    # assertion screen as the claims themselves: a free-text title that the cited
    # evidence does not carry is replaced by the title of the first supported claim.
    from m2b_claim_check import verify_claim  # local import (same dir)
    ledger = C.load_json(work / "evidence-ledger.json") or {}
    units = {u.get("unit_id"): (u.get("text") or u.get("caption") or "") for u in ledger.get("units", [])}
    _ledger = {"units": ledger.get("units", [])}

    def _screened(text: str, evidence_ids: list[str]) -> bool:
        if not text or not text.strip():
            return True
        claim_like = {"slide_message": text, "evidence": evidence_ids or []}
        r = verify_claim(claim_like, _ledger)
        return r["verdict"] == "supported"

    content_claims = [s for s in plan["slides"] if s.get("role") == "content" and s.get("claim_id")]
    ev_all = []
    for s in content_claims:
        ev_all += (claims.get(s["claim_id"], {}).get("evidence") or [])
    title_fix = None
    if not _screened(plan.get("deck_title") or "", ev_all):
        first = content_claims[0] if content_claims else None
        repl = (claims.get(first["claim_id"], {}).get("slide_title") or first.get("title")) if first else None
        title_fix = {"from": plan.get("deck_title"), "to": repl}
        plan["deck_title"] = repl or plan.get("deck_title")
        log.warn(f"cover title was not supported by the cited evidence; replaced by '{plan['deck_title']}'")
    closing_fix = None
    for s in plan["slides"]:
        if s.get("role") == "closing" and s.get("message"):
            cid = s.get("claim_id")
            ev = claims.get(cid, {}).get("evidence") or []
            if not _screened(s["message"], ev):
                repl = claims.get(cid, {}).get("slide_message")
                if repl:
                    closing_fix = {"from": s["message"], "to": repl}
                    s["message"] = repl
                    log.warn("closing message was not supported by the cited evidence; replaced by the claim message")
    template = Path(args.template).resolve() if args.template else None
    starting_deck = Path(args.starting_deck).resolve() if args.starting_deck else None

    norm = C.load_json(work / "input-normalized.json") or {}
    case_dir = Path(norm.get("case_dir")).resolve() if norm.get("case_dir") else None
    try:
        info = build(work, out, template, plan, claims, notes, log, case_dir=case_dir,
                     starting_deck=starting_deck, request_font=args.font)
    except Exception as exc:
        log.error(f"deck build failed: {exc}")
        C.save_json(work / "template-usage.json", {"status": "failed", "error": str(exc)[:400]})
        return 3

    if title_fix:
        info["repairs"].append({"slide": 1, "type": "title_rewritten", "detail": str(title_fix)})
    if closing_fix:
        info["repairs"].append({"slide": 0, "type": "closing_message_rewritten", "detail": str(closing_fix)})
    C.save_json(work / "template-usage.json", {
        "_schema": "scholar-narrative/template-usage/v1",
        **info,
        "status": "ok",
    })
    for r in info["repairs"]:
        log.warn(f"repair: {r['type']} slide {r['slide']}: {r['detail']}")
    log.kv("slides", info["slide_count"])
    log.kv("template_source", info["template"]["source"])
    log.kv("pptx_sha256", info["output_sha256"][:16])
    log.info(f"M7 done in {log.elapsed()}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


