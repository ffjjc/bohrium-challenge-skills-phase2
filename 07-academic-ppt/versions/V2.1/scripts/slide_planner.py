"""Slide planning.

Plans are built from the evidence ledger: every claim and bullet is a verbatim
source sentence with an evidence id, so the deck cannot assert anything the
material does not contain. Condensation is limited to word-boundary truncation
and is recorded as a transform.
"""
from __future__ import annotations

import math
import os
import re

BULLET_MAX = 140
CLAIM_MAX = 170
MIN_SENT = 24
MAX_SENT = 300
CLAUSE_BREAKS = (", and ", "; ", ", but ", ", which ", ", whereas ", "; however, ", " and ", ", ")


def split_sentences(text):
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    # section numbers that survived extraction are not part of the sentence
    text = re.sub(r"(?<=[.!?])\s+\d{1,2}\.\s*$", "", text)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\u4e00-\u9fff])|(?<=[\u3002\uff01\uff1f])\s*", text)
    out = []
    for p in parts:
        p = (p or "").strip()
        p = re.sub(r"\s+\d{1,2}\.$", "", p).strip()
        if p:
            out.append(p)
    return out


def claim_score(sent, has_number=False, has_figure=False):
    s = 0.0
    n = len(sent)
    if MIN_SENT <= n <= MAX_SENT:
        s += 1.0
    if has_number:
        s += 1.5
    if re.search(r"(?i)\b(we|our|this study|here|demonstrat|show|reveal|indicat|suggest|conclud|found|observe|\u6211\u4eec|\u672c\u6587|\u8868\u660e|\u53d1\u73b0|\u7ed3\u679c)", sent):
        s += 1.0
    if has_figure:
        s += 1.2
    if re.search(r"(?i)^(abstract|keywords|references|copyright|\u6458\u8981|\u5173\u952e\u8bcd)", sent.strip()):
        s -= 3.0
    if n < MIN_SENT:
        s -= 1.5
    if n > MAX_SENT:
        s -= 1.0
    return s


MATH_CHARS = set("=+-\u2212\u00d7\u00b7/\u2227\u2228^\u222b\u221a\u2264\u2265\u2260<>%~_()[]{}\u03a3\u2202\u2207")
MATH_MARKERS = ("<=", ">=", "= ", "sigma", "phi", "grad ", "rho_", "lambda_", "\u03c3", "\u03c6", "\u2202", "\u222b")


LEAD_IN_TAIL = ("are", "is", "was", "were", "yields", "gives", "by", "of", "the", "and", "or", "with",
                "in", "for", "as", "that", "which", "where", "to", "be", "reads", "follows", "namely")


def _lead_in(text):
    """A clause that announces a formula or list and is not itself a statement."""
    t = (text or "").strip()
    if not t:
        return False
    if t[-1] in ".!?;\u3002":
        return False
    words = re.findall(r"[A-Za-z]+", t)
    return bool(words) and words[-1].lower() in LEAD_IN_TAIL


def _math_dense(text):
    if not text:
        return False
    low = text.lower()
    if any(mk in low for mk in MATH_MARKERS):
        return True
    hits = sum(1 for ch in text if ch in MATH_CHARS or ch.isdigit())
    return hits / float(len(text)) > 0.18


def _fit(text, limit, transforms, field):
    """Fit a sentence to a field without cutting it.

    A source sentence up to MAX_SENT is kept whole; the renderer shrinks the type
    instead. Truncation is reserved for sentences longer than MAX_SENT.
    """
    if len(text) <= limit:
        return text
    if len(text) <= MAX_SENT:
        transforms.append({"field": field, "op": "kept_whole_sentence", "chars": len(text), "limit": limit})
        return text
    if _math_dense(text):
        transforms.append({"field": field, "op": "kept_whole_because_expression", "chars": len(text),
                           "limit": limit})
        return text
    first = split_sentences(text)[0] if split_sentences(text) else ""
    if MIN_SENT <= len(first) <= MAX_SENT:
        transforms.append({"field": field, "op": "first_complete_sentence_of_long_block", "from_chars": len(text),
                           "to_chars": len(first)})
        return first
    return _truncate(text, limit, transforms, field)


def _truncate(text, limit, transforms, field):
    """Cut only when the source sentence is longer than the box can carry.

    The cut is made at a clause boundary when one is available, so a bullet never
    ends mid-phrase if a comma or semicolon would have served.
    """
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut_at = -1
    for brk in CLAUSE_BREAKS:
        idx = window.rfind(brk)
        if idx > cut_at:
            cut_at = idx + len(brk.rstrip())
    if cut_at < limit * 0.5:
        cut_at = window.rfind(" ") if " " in window else limit
    cut = text[:cut_at].rstrip(" ,;:")
    transforms.append({"field": field, "op": "truncate_at_clause_boundary", "from_chars": len(text),
                       "to_chars": len(cut), "omitted_chars": len(text) - len(cut)})
    return cut + "\u2026"


def select_layout(inventory, need, slide_w=None, slide_h=None):
    """Score layouts by observed geometry and placeholder kinds; order is a weak tie-breaker only."""
    scored = []
    min_body = float(need.get("min_body_ratio", 0.15))
    for lay in inventory.get("layouts", []):
        kinds = set(lay.get("kinds") or [])
        ratio = lay.get("body_area_ratio") or 0.0
        body_usable = ("body" in kinds) and ratio >= min_body
        score = 0.0
        if "title" in kinds:
            score += 5.0
        if need.get("body"):
            score += 3.0 if body_usable else 0.4
        if need.get("picture") and ("picture" in kinds):
            score += 2.5
        if need.get("figure") and ("picture" in kinds):
            score += 0.5
        if need.get("table") and ("table" in kinds):
            score += 2.0
        if need.get("chart") and ("chart" in kinds):
            score += 2.0
        for k in need.get("avoid", []):
            if k in kinds:
                score -= 6.0
        if need.get("body") and body_usable:
            score += min(ratio * 6.0, 2.0)
        if need.get("layout_name_hint") and need["layout_name_hint"].lower() in (lay.get("name") or "").lower():
            score += 0.4
        score -= lay.get("global_order", 0) * 0.001
        scored.append((score, lay))
    scored.sort(key=lambda x: (-x[0], x[1].get("global_order", 0)))
    if not scored:
        return None, []
    best = scored[0][1]
    return best, [{"layout": l["name"], "score": round(s, 3)} for s, l in scored[:4]]


def _time_allocation(n_slides, duration_min):
    if not duration_min:
        return None
    per = round(float(duration_min) / max(n_slides, 1), 2)
    return {"total_minutes": float(duration_min), "per_slide_minutes": per}


def plan_create(ledger, requirements, inventory, constraints, assets=None):
    transforms = []
    lang = (requirements.get("language") or "auto")
    duration = requirements.get("duration_min")
    slide_req = requirements.get("slide_count")
    if slide_req is None:
        if duration:
            n = int(round(float(duration) / 1.5))
        else:
            n = 8
        n = max(6, min(n, 18))
        slide_count_source = "derived_from_duration" if duration else "default_heuristic"
    else:
        try:
            n = max(4, min(int(slide_req), constraints.get("max_slides_hard", 40)))
            slide_count_source = "case_requirement"
        except (TypeError, ValueError):
            n = 8
            slide_count_source = "fallback_after_unparsable_requirement"

    captions = ledger.captions()
    figure_by_label = ledger.figure_labels()
    text_records = [r for r in ledger.records if r["kind"] == "text" and len(r["quote"]) >= MIN_SENT]

    used = set()
    slides = []

    def add(slide):
        slides.append(slide)

    # 1. title slide
    title_recs = [r for r in ledger.records if r.get("block_role") == "title"
                  and "|" not in (r.get("quote") or "") and "synthetic" not in (r.get("quote") or "").lower()]
    title_join = ""
    for r in title_recs:
        cand = (title_join + " " + (r.get("quote") or "").strip()).strip()
        if len(cand) <= 200:
            title_join = cand
        else:
            break
    if requirements.get("topic"):
        topic = requirements.get("topic")
    elif title_join and 12 <= len(title_join) <= 200:
        topic = title_join
    else:
        topic = _infer_topic(text_records, transforms)
    # the document title is a heading, never a claim or a bullet
    text_records = [r for r in text_records if r.get("block_role") != "title"]
    add({
        "index": len(slides), "role": "title", "layout_name_hint": "Title",
        "claim": topic, "title": topic, "bullets": [], "evidence_ids": [],
        "notes": "Opening slide. State the research question in one sentence and the audience takeaway.",
        "figure": None, "needs": {"body": False, "avoid": ["body"]},
    })

    # 2. approach / methods and 3. question: the methods sentence is resolved first so it is
    # not consumed by the framing slide when the paper has only one of them; the question is
    # still placed before the approach in the deck
    m = _best_sentence(text_records, used, prefer=r"(?i)(method|we (?:used|measured|performed|prepared|characteri[sz]ed)|samples?|experimental|\u65b9\u6cd5|\u5b9e\u9a8c|\u5236\u5907)", exclude=APPROACH_EXCLUDE, require_prefer=True)
    if m:
        _mark(used, m["quote"])
    q = _best_sentence(text_records, used, prefer=r"(?i)(aim|objective|question|here we|we (?:report|investigate|ask)|\u76ee\u7684|\u95ee\u9898|\u6211\u4eec)", exclude=LIMITATION_CUE)
    if q:
        add(_text_slide(len(slides), "question", "Research question", q, [q], transforms, "Framing the question the deck answers.", used))
    if m:
        add(_text_slide(len(slides), "approach", "Approach", m, [m], transforms, "How the study was done; keep units and conditions verbatim.", used))

    # 3b. theory: a relation stated in the source is a slide of its own, with its definitions
    math_recs = [r for r in text_records
                 if _has_unused(r, used) and MIN_SENT <= len(r["quote"]) <= MAX_SENT
                 and _math_dense(r["quote"]) and re.search(r"[=<>\u2264\u2265]", r["quote"])
                 and not _lead_in(r["quote"])]
    if math_recs and len(slides) < n:
        math_recs.sort(key=lambda r: (0 if re.search(r"<=|>=|\u2264|\u2265", r["quote"]) else 1,
                                      len(r["quote"]) - sum(1 for c in r["quote"] if c.isalpha())))
        f = math_recs[0]
        defs = []
        for r in text_records:
            if r["evidence_id"] == f["evidence_id"] or not _has_unused(r, used):
                continue
            if re.search(r"(?i)\b(where|denotes|is the|are the|denote)\b", r["quote"]) and len(r["quote"]) <= MAX_SENT:
                defs.append(r)
                break
        add(_text_slide(len(slides), "result", "Core relation", f, [f] + defs, transforms,
                        "Present the relation and the symbols it uses; read the formula as written in the source.", used))
        _mark(used, f["quote"])

    # 4..k results, one per figure/table caption with supporting sentences
    result_budget = max(1, n - 4)
    body_slides = []
    for cap in captions:
        if len(body_slides) >= result_budget:
            break
        support = _support_for(cap, text_records, used)
        if not support and not cap.get("caption_body"):
            continue
        _mark(used, cap.get("caption_body") or "")
        body_slides.append(_result_slide(len(slides) + len(body_slides), cap, support, transforms, used, assets))

    if not body_slides:
        pool = [r for r in text_records if _has_unused(r, used)]
        pool.sort(key=lambda r: (-claim_score(r["quote"], bool(r.get("values"))), r["evidence_id"]))
        for rec in pool[:result_budget]:
            body_slides.append(_text_slide(len(slides) + len(body_slides), "result", _title_from_claim(rec), rec, [rec],
                                           transforms, "Key finding with its source location.", used))

    slides.extend(body_slides)

    # limitations / uncertainty
    lim = _best_sentence(text_records, used, prefer=LIMITATION_CUE.pattern)
    if lim:
        add(_text_slide(len(slides), "limitations", "Limitations and uncertainty", lim, [lim], transforms,
                        "State what the evidence does not establish; do not upgrade a correlation to a mechanism.", used))

    # conclusion
    con = _best_sentence(text_records, used, prefer=r"(?i)(conclusion|in summary|we conclude|taken together|\u7ed3\u8bba|\u603b\u4e4b)",
                         prefer_section=r"(?i)(conclusion|summary|outlook|abstract)",
                         exclude_section=r"(?i)(method|experimental|procedure|reference)",
                         avoid_math=True)
    if con:
        add(_text_slide(len(slides), "conclusion", "Take-home message", con, [con], transforms,
                        "One sentence the audience should remember.", used))

    # trim / pad to the requested count without inventing content
    while len(slides) > n and len(slides) > 4:
        removable = [s for s in slides if s["role"] == "result"]
        if not removable:
            break
        slides.remove(removable[-1])
    if len(slides) < n:
        spare = [r for r in text_records if _has_unused(r, used)]
        spare.sort(key=lambda r: (-claim_score(r["quote"], bool(r.get("values"))), r["evidence_id"]))
        for rec in spare:
            if len(slides) >= n:
                break
            slides.append(_text_slide(len(slides), "supporting", "Supporting evidence", rec, [rec], transforms,
                                      "Supporting detail, kept because the source states it directly.", used))

    for i, s in enumerate(slides):
        s["index"] = i
    alloc = _time_allocation(len(slides), duration)
    for s in slides:
        if alloc:
            s["notes"] = (s.get("notes") or "") + " Budget about %.2f min." % alloc["per_slide_minutes"]

    for s in slides:
        need = s.pop("needs", {})
        need.setdefault("body", bool(s.get("bullets")))
        # A figure slide needs a body area first; a dedicated picture placeholder is a
        # bonus, not a requirement, because caption-style layouts leave no room for text.
        need["figure"] = bool(s.get("figure"))
        layout, ranking = select_layout(inventory, need, None, None)
        s["layout"] = {"name": layout["name"], "global_order": layout["global_order"],
                       "master_index": layout["master_index"], "layout_index": layout["layout_index"],
                       "selection": ranking[:3]}
    return {
        "schema": "scislideguard/slide-plan/v1",
        "mode": "create",
        "language": lang,
        "audience": requirements.get("audience"),
        "duration_minutes": duration,
        "slide_count": len(slides),
        "slide_count_source": slide_count_source,
        "slide_count_requested": slide_req,
        "time_allocation": alloc,
        "transforms": transforms,
        "claim_policy": "claims are verbatim source sentences selected by scoring; no paraphrase or extrapolation",
        "slides": slides,
    }


PAGE_EN_RE = re.compile(r"(?i)\b(?:slide|page)\s*(?:number\s*)?#?\s*(\d{1,3})\b")
PAGE_CN_RE = re.compile(r"\u7b2c\s*(\d{1,3})\s*\u9875")
BODY_MARK_RE = re.compile(r"(?i)(content\s+(?:slide|page)|body\s+(?:slide|page)|\u6b63\u6587\u7b2c|\u6b63\u6587\u9875)")


def parse_page_hint(instruction):
    """Slide reference in the instruction, or (None, None, note).

    Physical page N maps to index N-1. A body-numbered reference (explicitly marked
    "content slide N" or the Chinese form) maps to index N, because the body starts on
    the second physical page. Nothing else is tried: no cover offset, no neighbour page.
    """
    text = instruction or ""
    m = PAGE_CN_RE.search(text) or PAGE_EN_RE.search(text)
    if not m:
        return None, None, "no page reference in the instruction"
    n = int(m.group(1))
    if BODY_MARK_RE.search(text):
        return n, "body_numbered", "instruction numbers the body explicitly: body page %d is physical page %d (index %d)" % (n, n + 1, n)
    return n - 1, "physical", "instruction numbers physical pages: page %d is index %d" % (n, n - 1)


def _extract_text_pair(instruction):
    quoted = re.findall(r"[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]", instruction)
    arrow_q = re.search(r"[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]\s*"
                        r"(?:\u2192|\u21d2|->|=>)\s*"
                        r"[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]\s*$", instruction)
    arrow_bare = re.search(r"[:\uff1a]\s*([^\"\u201c\u300c\n]{1,160}?)\s*(?:\u2192|\u21d2|->|=>)\s*"
                           r"([^\"\u201d\u300d\n]{1,160}?)\s*$", instruction)
    replace_with = re.search(r"(?i)replace\s+[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]\s+"
                             r"(?:with|by)\s+[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]", instruction)
    cn_replace = re.search(r"[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]\s*(?:\u6539\u4e3a|\u6539\u6210|\u66ff\u6362\u4e3a)\s*"
                           r"[\"\u201c\u300c](.{1,160}?)[\"\u201d\u300d]", instruction)
    find_text = replace_text = None
    for cand in (replace_with, cn_replace):
        if cand:
            find_text, replace_text = cand.group(1).strip(), cand.group(2).strip()
            break
    if find_text is None and arrow_q:
        find_text, replace_text = arrow_q.group(1).strip(), arrow_q.group(2).strip()
    if find_text is None and arrow_bare:
        find_text, replace_text = arrow_bare.group(1).strip(), arrow_bare.group(2).strip()
    if find_text is None and len(quoted) >= 2:
        find_text, replace_text = quoted[0], quoted[1]
    return find_text, replace_text


NOTES_RE = re.compile(r"(?i)(speaker\s+notes?|notes|\u5907\u6ce8|\u8bb2\u7a3f|\u6f14\u8bb2\u8005\u5907\u6ce8)")
CLAUSE_SPLIT_RE = re.compile(
    r"\n+|;\s*|\uff1b|\u3002|\band\s+(?=(?:slide|page|content\s+slide)\s*\d+|"
    r"(?:set|change|replace|update|modify)\b)", re.I)
CLAUSE_COMMA_SPLIT_RE = re.compile(
    r"(?<=[^\s,\uff0c])\s*[\uff0c,]\s*(?=(?:set|change|replace|update|modify|make|write|add|"
    r"\u5c06|\u628a|\u4fee\u6539|\u66f4\u6539|\u66ff\u6362|\u66f4\u6362|\u8bbe\u7f6e|\u66f4\u65b0|"
    r"\u7b2c\s*\d+\s*\u9875|slide\s*\d+|page\s*\d+|content\s+slide\s*\d+))", re.I)


def _split_edit_clauses(instruction):
    out = []
    for part in CLAUSE_SPLIT_RE.split(instruction or ""):
        for sub in CLAUSE_COMMA_SPLIT_RE.split(part):
            sub = (sub or "").strip(" ,\uff0c")
            if sub:
                out.append(sub)
    return out


def _extract_notes_text(clause):
    if not NOTES_RE.search(clause):
        return None
    quoted = re.findall(r"[\"\u201c\u300c](.{2,300}?)[\"\u201d\u300d]", clause)
    if quoted:
        return quoted[-1].strip()
    m = re.search(r"(?i)(?:notes?|\u5907\u6ce8|\u8bb2\u7a3f|\u6f14\u8bb2\u8005\u5907\u6ce8)\s*"
                  r"(?:to|as|\u4e3a|\u8bbe\u4e3a|\u6539\u4e3a|\u5199\u6210|\u5185\u5bb9\u4e3a)\s*[:\uff1a]?\s*(.+)$", clause)
    if m:
        t = m.group(1).strip().strip("\"\u201c\u201d\u300c\u300d")
        if 2 <= len(t) <= 400:
            return t
    return None


def _resolve_edit_clause(clause, slides, case):
    """Resolve one edit clause strictly: no cover offset, no neighbour page, no first-candidate fallback."""
    n = len(slides)
    slide_hint, hint_mode, hint_note = parse_page_hint(clause)
    page_ref = {"mode": hint_mode, "hint_index": slide_hint, "note": hint_note}
    out = {"op": None, "target": None, "ambiguity": None, "page_reference": page_ref,
           "clause": clause, "resolved_by": None}

    def fail(msg):
        out["ambiguity"] = msg
        return out

    notes_text = _extract_notes_text(clause)
    if notes_text is not None:
        if slide_hint is None:
            return fail("speaker-notes edit names no page; refusing to guess which slide carries the notes")
        if not (0 <= slide_hint < n):
            return fail("the page reference resolves to index %d, outside the deck of %d slides; nothing was changed"
                        % (slide_hint, n))
        out["op"] = {"op": "set_notes", "slide_index": slide_hint, "text": notes_text,
                     "resolved_by": "notes_on_target_slide"}
        out["target"] = {"slide_index": slide_hint, "shape_id": None, "shape_name": "(speaker notes)",
                         "resolved_by": "notes_on_target_slide", "slide_hint": slide_hint, "slide_hint_offset": 0,
                         "page_reference": {"mode": hint_mode, "note": hint_note}}
        out["resolved_by"] = "notes_on_target_slide"
        return out

    if slide_hint is None:
        candidate_idx = list(range(n))
    elif 0 <= slide_hint < n:
        candidate_idx = [slide_hint]
    else:
        return fail("the page reference resolves to index %d, outside the deck of %d slides; nothing was changed"
                    % (slide_hint, n))

    find_text, replace_text = _extract_text_pair(clause)
    wants_image = bool(re.search(r"(?i)(figure|image|picture|\u56fe|\u56fe\u7247|\u56fe\u50cf)", clause))
    replacement_image = None
    if wants_image:
        figures = [p for p in (case.materials.get("figure") or []) if str(p).lower().endswith((".png", ".jpg", ".jpeg"))]
        named = [p for p in figures if os.path.basename(p).lower() in clause.lower()]
        if len(figures) == 1:
            replacement_image = figures[0]
        elif len(named) == 1:
            replacement_image = named[0]
        elif len(figures) > 1:
            return fail("the instruction does not identify one replacement image among %d supplied figures" % len(figures))

    best = None
    how = None
    if find_text and candidate_idx:
        hits = []
        for idx in candidate_idx:
            for sh in slides[idx]["shapes"]:
                if find_text in (sh.get("text") or ""):
                    hits.append((slides[idx], sh))
        if len(hits) == 1:
            best = (hits[0][0], hits[0][1], "text_fragment_on_target_slide")
        elif len(hits) > 1:
            return fail("the text fragment %r appears in %d objects%s; refusing to choose one"
                        % (find_text, len(hits),
                           " on the referenced slide" if slide_hint is not None else " across the deck"))
    if best is None and wants_image and candidate_idx:
        pics = []
        for idx in candidate_idx:
            for sh in slides[idx]["shapes"]:
                if "PICTURE" in str(sh.get("type") or "").upper():
                    pics.append((slides[idx], sh))
        if len(pics) == 1:
            best = (pics[0][0], pics[0][1], "picture_on_target_slide")
        elif len(pics) > 1:
            return fail("%d pictures on the referenced slide; refusing to choose one" % len(pics))
    if best is None:
        return fail("no object matching the instruction exists on the referenced slide; nothing was changed")
    slide, shape, how = best
    if wants_image and find_text is None:
        if replacement_image is None:
            return fail("no single replacement image could be resolved")
        out["op"] = {"op": "replace_image", "slide_index": slide["index"], "shape_id": shape["shape_id"],
                     "shape_name": shape["name"], "image": replacement_image, "resolved_by": how}
    elif find_text and replace_text:
        out["op"] = {"op": "replace_text", "slide_index": slide["index"], "shape_id": shape["shape_id"],
                     "shape_name": shape["name"], "find": find_text, "replace": replace_text, "resolved_by": how}
    else:
        return fail("the instruction states no explicit replacement text or replacement image; no destructive edit was planned")
    out["target"] = {"slide_index": slide["index"], "shape_id": shape["shape_id"], "shape_name": shape["name"],
                     "resolved_by": how, "slide_hint": slide_hint, "slide_hint_offset": 0,
                     "page_reference": {"mode": hint_mode, "note": hint_note}}
    out["resolved_by"] = how
    return out


def plan_edit(case, deck_index, ledger, constraints):
    """Resolve the authorised edit target(s), or state honestly that there is none.

    Strict targeting:
      * physical page numbers by default; body numbering only when the instruction says so;
      * no cover offset, no neighbouring page, no first-candidate fallback;
      * a text fragment or picture must resolve to exactly one object;
      * the replacement must be exactly one stated text pair or one identified image;
      * several clauses may be edited together only if every clause resolves cleanly;
        one ambiguous clause refuses the whole multi-clause edit.
    Any absence or ambiguity produces zero operations and an explicit ambiguity record.
    """
    instruction = str(case.instruction or case.requirements.get("instruction") or case.task or "")
    slides = deck_index["slides"]
    n = len(slides)

    def no_edit(reason, extra=None):
        payload = {"schema": "scislideguard/slide-plan/v1", "mode": "edit", "instruction": instruction,
                   "target": None, "operations": [], "protected_slide_masters": True,
                   "ambiguities": [reason],
                   "claim_policy": "edits touch only the authorised object; all other objects are protected and checked by diff"}
        if extra:
            payload.update(extra)
        return payload

    clauses = [c for c in _split_edit_clauses(instruction) if c.strip()]
    informative = []
    for c in clauses:
        has_page = parse_page_hint(c)[0] is not None
        pair = _extract_text_pair(c)[0] is not None
        has_notes = _extract_notes_text(c) is not None
        has_image = bool(re.search(r"(?i)(figure|image|picture|\u56fe|\u56fe\u7247|\u56fe\u50cf)", c))
        if (has_page and (pair or has_notes or has_image)) or pair:
            informative.append(c)
    if len(informative) >= 2:
        results = [_resolve_edit_clause(c, slides, case) for c in informative]
        ambiguities = [r["ambiguity"] for r in results if r.get("ambiguity")]
        ops = [r["op"] for r in results if r.get("op")]
        if ambiguities or not ops:
            return no_edit("multi-clause edit refused: " + "; ".join(ambiguities or ["no clause resolved"]),
                           {"clauses": [{"clause": r["clause"], "resolved_by": r.get("resolved_by"),
                                         "ambiguity": r.get("ambiguity")} for r in results]})
        seen = {}
        for o in ops:
            if o["op"] == "replace_text":
                key = (o["slide_index"], o["shape_id"])
                if key in seen and seen[key] != (o.get("find"), o.get("replace")):
                    return no_edit("multi-clause edit refused: two clauses change the same object differently")
                seen[key] = (o.get("find"), o.get("replace"))
        targets = [r["target"] for r in results if r.get("op")]
        allowed_keys = {(o.get("slide_index"), o.get("shape_id")) for o in ops if o.get("shape_id") is not None}
        protected = []
        for s in slides:
            for sh in s["shapes"]:
                if (s["index"], sh["shape_id"]) not in allowed_keys:
                    protected.append({"slide_index": s["index"], "shape_id": sh["shape_id"], "name": sh["name"]})
        return {
            "schema": "scislideguard/slide-plan/v1",
            "mode": "edit",
            "instruction": instruction,
            "target": targets[0],
            "targets": targets,
            "operations": ops,
            "clauses": [{"clause": r["clause"], "resolved_by": r.get("resolved_by"), "ambiguity": None}
                        for r in results if r.get("op")],
            "protected_objects": protected,
            "protected_slide_masters": True,
            "ambiguities": [],
            "claim_policy": "edits touch only the authorised object(s); all other objects are protected and checked by diff",
        }

    res = _resolve_edit_clause(instruction, slides, case)
    if res.get("ambiguity"):
        return no_edit(res["ambiguity"])
    target, op = res["target"], res["op"]
    protected = []
    for s in slides:
        for sh in s["shapes"]:
            if not (op.get("shape_id") is not None and s["index"] == op["slide_index"]
                    and sh["shape_id"] == op["shape_id"]):
                protected.append({"slide_index": s["index"], "shape_id": sh["shape_id"], "name": sh["name"]})
    return {
        "schema": "scislideguard/slide-plan/v1",
        "mode": "edit",
        "instruction": instruction,
        "target": target,
        "operations": [op],
        "protected_objects": protected,
        "protected_slide_masters": True,
        "ambiguities": [],
        "claim_policy": "edits touch only the authorised object; all other objects are protected and checked by diff",
    }


def _replacement_from_instruction(instruction, find):
    m = re.search(r"(?:\u6539\u4e3a|\u6539\u6210|\u66ff\u6362\u4e3a|replace(?:d)?\s+with|to)\s*[:\uff1a]?\s*[\"\u201c\u300c]?([^\"\u201d\u300d\n]{2,160})", instruction, re.I)
    if m:
        return m.group(1).strip()
    if ":" in instruction or "\uff1a" in instruction:
        tail = re.split(r"[:\uff1a]", instruction, maxsplit=1)[1].strip().strip("\"\u201c\u300d")
        if 2 <= len(tail) <= 200:
            return tail
    return None


def _norm_text(text):
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _mark(used, sentence):
    if sentence:
        used.add(_norm_text(sentence))


def _has_unused(rec, used):
    for s in split_sentences(rec.get("quote") or ""):
        s = s.strip()
        if len(s) < MIN_SENT or len(s) > MAX_SENT:
            continue
        if _norm_text(s) not in used and not _reference_like(s):
            return True
    return False


LIMITATION_CUE = re.compile(
    r"(?i)(limitation|caveat|limited by|is limited|are limited|was limited|not controlled|not establish|"
    r"remains? unclear|further work|future work|"
    r"cannot be excluded|statistical power|only total|were excluded|"
    r"assumes|does not apply|do not apply|not apply to|under the assumption|neglect|"
    r"only valid|valid only|does not include|cannot capture|\u5c40\u9650|\u4e0d\u8db3|\u5c1a\u4e0d\u6e05\u695a)")

ERRORBAR_CLAIM = re.compile(
    r"(?i)(error\s*bars?|standard\s+deviation|std\.?\s*dev|\u6807\u51c6\u5dee|\u8bef\u5dee\u6761|\u00b1)")

# an approach slide reports what was done; a limitation, a recommendation or a hypothesis is not that
APPROACH_EXCLUDE = re.compile(LIMITATION_CUE.pattern[:-1] + r"|\bwould\b|\bshould\b|recommend|hypothes)")


def _sentence_record(rec, sentence):
    """A record view whose quote is one verbatim sentence of the source paragraph."""
    out = dict(rec)
    out["full_quote"] = rec.get("quote")
    out["quote"] = sentence
    out["sentence_of_paragraph"] = True
    return out


def _reference_like(text):
    """Sentences that are citation/reference furniture, not findings."""
    if re.search(r"^\s*\[\d+\]", text):
        return True
    if re.search(r"(?i)\bet al\.?\s*,?\s*(19|20)\d{2}", text):
        return True
    if re.search(r"\b(19|20)\d{2}\s*,\s*\d+\s*,\s*\d{4,}", text):
        return True
    if re.search(r"(?i)\bdoi:|\bhttps?://|www\.", text):
        return True
    return False


def _bullets_from(records, transforms, n=2, used=None, avoid=None):
    """Pick n complete source sentences; only over-long sentences are cut.

    Sentences matching `avoid` are used only when nothing else is available, so a figure
    slide does not lead with a caveat that belongs on the limitations slide.
    """
    used = used if used is not None else set()
    picked = []
    for allow in (False, True):
        for r in records:
            for s in split_sentences(r.get("quote") or ""):
                s = s.strip()
                if len(s) < MIN_SENT or len(s) > MAX_SENT or _reference_like(s):
                    continue
                if _norm_text(s) in used:
                    continue
                if avoid is not None and not allow and avoid.search(s):
                    continue
                if not allow and _lead_in(s):
                    continue
                picked.append(_fit(s, BULLET_MAX, transforms, "bullet"))
                _mark(used, s)
                if len(picked) >= n:
                    return picked
    return picked


def _text_slide(index, role, title, rec, support, transforms, note, used=None):
    claim = _fit(rec["quote"], CLAIM_MAX, transforms, "claim")
    claim = re.sub(r"\s+\d{1,2}\.\s+[A-Z][A-Za-z ]{2,40}$", "", claim).strip()
    support_bullets = [b for b in _bullets_from(support or [rec], transforms, 2, used) if b != claim]
    extra = support_bullets[: (1 if len(claim) > 170 else 2)]
    bullets = ([claim] + extra) if claim else support_bullets
    if not bullets and claim:
        bullets = [claim]
        transforms.append({"field": "bullet", "op": "claim_shown_as_bullet", "slide": index})
    return {
        "index": index, "role": role, "title": title, "claim": claim, "bullets": bullets,
        "evidence_ids": [r["evidence_id"] for r in support],
        "source_locator": [{"evidence_id": r["evidence_id"], "page": r.get("page"), "section": r["locator"].get("section")} for r in support],
        "notes": note, "figure": None, "needs": {"body": True},
    }


def _title_from_claim(rec):
    """Short, content-bearing title for a slide that has no figure caption."""
    section = (rec.get("locator") or {}).get("section")
    text = re.split(r"(?<=[.!?])\s", rec.get("quote") or "")[0]
    words = text.split()
    head = " ".join(words[:7]).strip(" ,;:")
    if len(head) < 12 and len(words) > 7:
        head = " ".join(words[:10]).strip(" ,;:")
    if len(head) > 88:
        head = head[:88].rsplit(" ", 1)[0]
    if section and re.search(r"(?i)result|finding|discussion", section):
        return head or section
    return head or (section or "Key finding")


def _result_slide(index, cap, support, transforms, used=None, assets=None):
    label = cap.get("figure", {}).get("label") or cap["locator"].get("label") or "Result"
    body = (cap.get("caption_body") or "").strip()
    claim = _fit(body or cap["quote"], CLAIM_MAX, transforms, "claim")
    cap_section = (cap.get("locator") or {}).get("section") or ""
    avoid = None if re.search(r"(?i)(limitation|caveat|\u5c40\u9650)", cap_section) else LIMITATION_CUE
    bullets = _bullets_from(support, transforms, 2, used, avoid)
    asset = ((assets or {}).get(label) or {})
    if not (asset.get("image") or asset.get("data") or asset.get("table")) and claim:
        # without a figure asset the caption text is the only carrier of the finding
        bullets = [claim] + [b for b in bullets if b != claim][:1]
    headline = label + (": " + body.split(".")[0].strip() if body else "")
    figure = {"label": label, "caption": body, "evidence_id": cap["evidence_id"],
              "redrawable": _redrawable(cap, support, assets), "use_original_image": True}
    notes = "Present %s; state the measured quantity, its unit and the condition it holds under." % label
    # A caption that promises error bars while the plotted data has means only must not be
    # repeated over a mean-only chart: disclose the gap instead of inventing spread bars.
    if figure["redrawable"] and ERRORBAR_CLAIM.search(claim):
        asset = ((assets or {}).get(label) or {}).get("data") or {}
        series = asset.get("series") or []
        has_spread = any(isinstance(s, dict) and s.get("spread") for s in series) if series else False
        if not series:
            blob = str(asset).lower()
            has_spread = any(k in blob for k in ("stdev", "std_dev", "stderr", "'std'", "err", "uncertaint", "sigma"))
        if not has_spread:
            claim = ("%s: native chart drawn from the supplied data file, which contains the plotted mean of each "
                     "condition only. The source caption mentions spread, but no standard deviation is provided, "
                     "so no error bars are drawn." % label)
            figure["original_caption"] = body
            figure["caption"] = claim
            figure["error_bars"] = {"claimed_in_source_caption": True, "data_has_spread": False, "drawn": False}
            transforms.append({"field": "claim", "op": "caption_replaced_by_data_disclosure",
                               "reason": "source caption claims error bars; data file holds means only"})
            notes = ("Show the mean-only native chart. Say that the caption in the paper mentions error bars but "
                     "the data file has no standard deviation, so none are drawn.")
        else:
            kinds = sorted({s["spread"].get("kind") for s in series if isinstance(s, dict) and s.get("spread")})
            figure["error_bars"] = {"claimed_in_source_caption": True, "data_has_spread": True,
                                    "spread_kind": kinds[0] if kinds else None, "drawn": True}
            notes = ("Present %s with native error bars drawn from the supplied %s column; state what the "
                     "spread represents." % (label, kinds[0] if kinds else "spread"))
    return {
        "index": index, "role": "result", "title": _truncate(headline, 88, transforms, "title"),
        "claim": claim, "bullets": bullets,
        "evidence_ids": [cap["evidence_id"]] + [s["evidence_id"] for s in support],
        "source_locator": [{"evidence_id": cap["evidence_id"], "page": cap.get("page"),
                            "label": label, "bbox": cap["locator"].get("bbox")}],
        "notes": notes,
        "figure": figure,
        "needs": {"body": True, "picture": True},
        "claim_kind": ("data_disclosure" if figure.get("error_bars") else "verbatim_source"),
    }


def _redrawable(cap, support, assets=None):
    """A figure is redrawable when numeric data for it exists as a chart payload or table."""
    label = (cap.get("figure") or {}).get("label") or ""
    asset = (assets or {}).get(label) or {}
    if asset.get("data") or asset.get("table"):
        return True
    for s in support:
        if s.get("kind") == "table_row":
            return True
    return False


def _support_for(cap, text_records, used, limit=3):
    """Records that belong to the figure: same page, same section, nearest vertically."""
    page = cap.get("page")
    cap_box = (cap.get("locator") or {}).get("bbox")
    cap_section = (cap.get("locator") or {}).get("section")
    label = (cap.get("figure") or {}).get("label") or ""
    num = re.sub(r"[^0-9]", "", label)
    scored = []
    for r in text_records:
        if not _has_unused(r, used):
            continue
        same_page = page is not None and r.get("page") == page
        section_diff = 0 if (cap_section and r["locator"].get("section") == cap_section) else 1
        box = (r.get("locator") or {}).get("bbox")
        page_gap = abs((r.get("page") or 0) - (page or 0))
        if same_page and box and cap_box:
            dist = abs((box[1] + box[3]) / 2.0 - (cap_box[1] + cap_box[3]) / 2.0)
        elif same_page:
            dist = 500.0
        else:
            dist = 500.0 + 100.0 * page_gap
        mention = 1 if (num and re.search(r"(?i)figure\s*%s\b" % re.escape(num), r.get("quote") or "")) else 0
        forward = 0 if (r.get("page") or 0) > (page or 0) else 1
        scored.append((0 if same_page else 1, section_diff, forward, -mention, dist, r["evidence_id"], r))
    scored.sort(key=lambda x: x[:6])
    return [s[6] for s in scored[:limit]]


def _best_sentence(records, used, prefer=None, exclude=None, prefer_section=None, exclude_section=None,
                   avoid_math=False, require_prefer=False):
    """Best single sentence, scored on its own length and content rather than the paragraph's."""
    best, best_score = None, -1e9
    for r in records:
        for s in split_sentences(r.get("quote") or ""):
            s = s.strip()
            if len(s) < MIN_SENT or len(s) > MAX_SENT:
                continue
            if _norm_text(s) in used:
                continue
            score = claim_score(s, bool(r.get("values")))
            if len(s) < 40:
                score -= 2.0
            if _reference_like(s):
                score -= 4.0
            if _lead_in(s) or re.match(r"(?i)^where\b", s.strip()):
                continue  # an announcement or a formula continuation is not a claim
            if not re.search(r"[.!?\u3002\uff01\uff1f][\"'\u201d\u2019)]?$", s.strip()):
                score -= 2.5  # a line broken by extraction is not a usable sentence
            if _lead_in(s):
                score -= 2.0
            if LIMITATION_CUE.search(s):
                score -= 1.2
            if exclude is not None and exclude.search(s):
                # a limitation or recommendation on an approach slide is the wrong narrative role
                if require_prefer:
                    continue
                score -= 6.0
            if _math_dense(s):
                score -= (4.0 if avoid_math else 0.8)
            if prefer_section and re.search(prefer_section, (r.get("locator") or {}).get("section") or "", re.I):
                score += 2.5
            if exclude_section and re.search(exclude_section, (r.get("locator") or {}).get("section") or "", re.I):
                score -= 6.0
            if prefer and re.search(prefer, s):
                score += 3.0
            elif require_prefer:
                continue
            if score > best_score:
                best, best_score = _sentence_record(r, s), score
    return best if best_score > -1e8 else None


def _infer_topic(records, transforms=None):
    for r in records:
        for s in split_sentences(r["quote"]):
            if len(s) >= 16:
                return _truncate(s, 110, transforms if transforms is not None else [], "topic")
    return "Academic presentation"
