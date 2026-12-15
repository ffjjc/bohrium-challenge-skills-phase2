"""Four-class validation: structure, science, scope, visual.

Structure is checked on the OOXML package. Science is checked against the
evidence ledger. Scope comes from the semantic diff. Visual checks use the
renderer's own layout metrics plus the fonts actually present in the exported
PDF; a geometric check never substitutes for a real render.
"""
from __future__ import annotations

import json
import os
import re
import zipfile

from lxml import etree

from evidence_ledger import NUM_RE, _canon_unit, _num_value, extract_numbers
import omml

REQUIRED_PARTS = ("[Content_Types].xml", "ppt/presentation.xml")
SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
CAPTION_REF = re.compile(r"(?i)\b(figure|fig\.|table|scheme|\u56fe|\u8868)\s*([0-9]+[a-z]?)")
YEAR_RE = re.compile(r"^(19|20)\d{2}$")


# ---------------------------------------------------------------- structure
def check_structure(pptx_path):
    issues = []
    facts = {}
    with zipfile.ZipFile(pptx_path) as zf:
        names = zf.namelist()
        bad = zf.testzip()
        facts["zip_ok"] = bad is None
        if bad:
            issues.append({"class": "structure", "severity": "P0", "code": "zip_corrupt", "detail": bad})
        facts["members"] = len(names)
        for req in REQUIRED_PARTS:
            if req not in names:
                issues.append({"class": "structure", "severity": "P0", "code": "missing_part", "detail": req})
        ct = {}
        try:
            root = etree.fromstring(zf.read("[Content_Types].xml"))
            ns = {"ct": "http://schemas.openxmlformats.org/package/2006/content-types"}
            defaults = {d.get("Extension").lower() for d in root.findall("ct:Default", ns)}
            overrides = {o.get("PartName").lstrip("/") for o in root.findall("ct:Override", ns)}
            ct = {"defaults": sorted(defaults), "overrides": len(overrides)}
            for n in names:
                if n.endswith("/") or n == "[Content_Types].xml":
                    continue
                ext = n.rsplit(".", 1)[-1].lower() if "." in n else ""
                if n not in overrides and ext not in defaults:
                    issues.append({"class": "structure", "severity": "P1", "code": "content_type_undeclared", "detail": n})
        except KeyError:
            pass
        except Exception as exc:
            issues.append({"class": "structure", "severity": "P1", "code": "content_types_unreadable", "detail": str(exc)})
        facts["content_types"] = ct

        slides = sorted(int(SLIDE_RE.match(n).group(1)) for n in names if SLIDE_RE.match(n))
        facts["slide_parts"] = slides
        facts["slide_count"] = len(slides)
        missing = []
        for i in slides:
            for need in ("ppt/slides/slide%d.xml" % i, "ppt/slides/_rels/slide%d.xml.rels" % i):
                if need not in names:
                    missing.append(need)
        if missing:
            issues.append({"class": "structure", "severity": "P0", "code": "slide_rel_missing", "detail": missing})

        # relationships resolve
        dangling = []
        for n in names:
            if not n.endswith(".rels"):
                continue
            base = os.path.dirname(os.path.dirname(n))
            try:
                root = etree.fromstring(zf.read(n))
            except Exception:
                continue
            for rel in root:
                if rel.get("TargetMode") == "External":
                    continue
                tgt = rel.get("Target")
                if not tgt:
                    continue
                if tgt.startswith("/"):
                    resolved = tgt.lstrip("/")
                else:
                    resolved = os.path.normpath(os.path.join(base, tgt)).replace("\\", "/")
                if resolved not in names:
                    dangling.append({"rels": n, "target": tgt})
        facts["dangling_relationships"] = len(dangling)
        if dangling:
            issues.append({"class": "structure", "severity": "P0", "code": "dangling_relationship", "detail": dangling[:10]})

        media = [n for n in names if n.startswith("ppt/media/")]
        facts["media_parts"] = len(media)
        facts["media_bytes"] = sum(zf.getinfo(m).file_size for m in media)

    # readable by the library
    try:
        from pptx import Presentation
        prs = Presentation(pptx_path)
        facts["library_slide_count"] = len(prs.slides)
        facts["editable_text_shapes"] = sum(
            1 for s in prs.slides for sh in s.shapes if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip())
        facts["native_tables"] = sum(1 for s in prs.slides for sh in s.shapes if getattr(sh, "has_table", False))
        facts["native_charts"] = sum(1 for s in prs.slides for sh in s.shapes if getattr(sh, "has_chart", False))
        facts["pictures"] = sum(1 for s in prs.slides for sh in s.shapes
                                if str(getattr(sh, "shape_type", "")).startswith("PICTURE"))
        facts["notes_slides"] = sum(1 for s in prs.slides if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip())
        facts["slide_size"] = [int(prs.slide_width), int(prs.slide_height)]
        eq_total = 0
        eq_slides = 0
        for s in prs.slides:
            n_eq = sum(len(sh._element.findall(".//%sm" % omml.A14)) for sh in s.shapes)
            eq_total += n_eq
            if n_eq:
                eq_slides += 1
        facts["native_equations"] = eq_total
        facts["slides_with_equations"] = eq_slides
        if facts["library_slide_count"] != len(slides):
            issues.append({"class": "structure", "severity": "P0", "code": "slide_count_mismatch",
                           "detail": {"parts": len(slides), "library": facts["library_slide_count"]}})
    except Exception as exc:
        issues.append({"class": "structure", "severity": "P0", "code": "library_open_failed", "detail": str(exc)})
    # full-page image substitution guard
    if facts.get("pictures") and facts.get("editable_text_shapes", 0) == 0:
        issues.append({"class": "structure", "severity": "P0", "code": "no_editable_text",
                       "detail": "deck contains pictures but no editable text shapes"})
    return {"ok": not [i for i in issues if i["severity"] == "P0"], "facts": facts, "issues": issues}


# ---------------------------------------------------------------- science
def _convert(value, unit, conversions):
    if unit is None:
        return value, None
    for c in conversions:
        if c["from"] == unit:
            return value * c["factor"], c["to"]
    return value, unit


def _supported(value, unit, ledger_values, conversions, rel_tol=1e-9):
    v, u = _convert(value, unit, conversions)
    for lv in ledger_values:
        lvv, lu = _convert(lv["value"], lv.get("unit"), conversions)
        if u == lu and (abs(v - lvv) <= max(rel_tol * max(abs(lvv), 1e-12), 1e-12)):
            return True, lv
    return False, None


def _in_baseline(value, unit, baseline):
    """A number already present in the supplied deck needs no external source."""
    for bvalue, bunit in baseline:
        if abs(bvalue - value) <= 1e-9 and (bunit or None) == (unit or None):
            return True
    return False


def check_science(deck_index, ledger_records, conversions, claim_map=None, roles=None, baseline_numbers=None,
                  claim_texts=None):
    roles = roles or {}
    baseline = baseline_numbers or set()
    issues = []
    ledger_values = []
    for r in ledger_records:
        for v in r.get("values", []):
            ledger_values.append({"value": v["value"], "unit": v.get("unit"), "evidence_id": r["evidence_id"],
                                  "raw": v.get("raw")})
    by_id = {r["evidence_id"]: r for r in ledger_records}
    checked = 0
    supported = 0
    inherited = 0
    unsupported = []
    per_slide = []
    for slide in deck_index["slides"]:
        texts = []
        for sh in slide["shapes"]:
            if sh.get("text"):
                texts.append(sh["text"])
        notes = slide.get("notes") or ""
        slide_report = {"slide_index": slide["index"], "numbers_checked": 0, "unsupported": [], "citations": []}
        for text in texts:
            for item in extract_numbers(text):
                value = item["value"]
                unit = item["unit"]
                raw = item["raw"]
                if not unit and YEAR_RE.match(str(int(value)) if float(value).is_integer() else ""):
                    continue
                prefix = text[max(0, item["start"] - 12):item["start"]].lower()
                if not unit and re.search(r"(figure|fig\.|table|scheme|\u56fe|\u8868)\s*$", prefix):
                    continue
                checked += 1
                slide_report["numbers_checked"] += 1
                ok, src = _supported(value, unit, ledger_values, conversions)
                if not ok and baseline and _in_baseline(value, unit, baseline):
                    ok = True
                    src = "supplied_deck"
                    inherited += 1
                if ok:
                    supported += 1
                else:
                    unsupported.append({"slide_index": slide["index"], "raw": raw, "value": value, "unit": unit})
                    slide_report["unsupported"].append({"raw": raw, "value": value, "unit": unit})
        if claim_map:
            for ev in claim_map.get(str(slide["index"]), []):
                if ev in by_id:
                    slide_report["citations"].append(ev)
                else:
                    issues.append({"class": "science", "severity": "P0", "code": "unknown_evidence_id",
                                   "detail": {"slide_index": slide["index"], "evidence_id": ev}})
        per_slide.append(slide_report)
    for u in unsupported:
        issues.append({"class": "science", "severity": "P0", "code": "unsupported_number",
                       "detail": u, "note": "number in slide text has no matching value in the evidence ledger"})

    # caption/figure references must exist in the ledger
    caps = {r.get("figure", {}).get("label") for r in ledger_records if r.get("figure")}
    caps.discard(None)
    for slide in deck_index["slides"]:
        joined = " ".join(sh.get("text") or "" for sh in slide["shapes"])
        for m in CAPTION_REF.finditer(joined):
            label = ("Figure " if m.group(1).lower().startswith(("fig", "\u56fe")) else "Table ") + m.group(2)
            if caps and label not in caps:
                issues.append({"class": "science", "severity": "P1", "code": "caption_not_in_source",
                               "detail": {"slide_index": slide["index"], "label": label,
                                          "known": sorted(caps)[:12]}})
    # numbers in a slide's claims must be present in the evidence that slide cites:
    # a global number pool would accept a value swapped from another sample or condition
    if claim_texts:
        for slide in deck_index["slides"]:
            text = claim_texts.get(str(slide["index"])) or ""
            cited = (claim_map or {}).get(str(slide["index"])) or []
            if not text.strip() or not cited:
                continue
            allowed = []
            for ev in cited:
                r = by_id.get(ev)
                if r:
                    allowed.extend({"value": v["value"], "unit": v.get("unit")} for v in r.get("values", []))
            for item in extract_numbers(text):
                value, unit, raw = item["value"], item["unit"], item["raw"]
                if not unit and YEAR_RE.match(str(int(value)) if float(value).is_integer() else ""):
                    continue
                ok, _ = _supported(value, unit, allowed, conversions)
                if not ok and baseline and _in_baseline(value, unit, baseline):
                    ok = True
                if not ok:
                    issues.append({"class": "science", "severity": "P1",
                                   "code": "claim_number_not_in_cited_evidence",
                                   "detail": {"slide_index": slide["index"], "raw": raw, "citations": cited},
                                   "note": "number is absent from the evidence this slide cites; possible swap of "
                                           "sample, condition or object (needs_review)"})
    coverage = round(sum(1 for s in per_slide if s["citations"]) / max(len(per_slide), 1), 4)
    content_slides = [s for s in per_slide if roles.get(str(s["slide_index"])) not in ("title",)]
    content_coverage = (round(sum(1 for s in content_slides if s["citations"]) / len(content_slides), 4)
                        if content_slides else None)
    uncited = [s["slide_index"] for s in content_slides if not s["citations"]]
    if uncited and claim_map:
        issues.append({"class": "science", "severity": "P1", "code": "claim_without_citation",
                       "detail": {"slides": uncited},
                       "note": "content slide has no evidence_id; a reader cannot trace the claim"})
    return {
        "ok": not [i for i in issues if i["severity"] == "P0"],
        "numbers_checked": checked,
        "numbers_supported": supported,
        "numbers_supported_by_supplied_deck": inherited,
        "number_support_rate": round(supported / checked, 4) if checked else None,
        "unsupported_numbers": unsupported,
        "evidence_coverage": coverage,
        "evidence_coverage_content_slides": content_coverage,
        "slides_without_citation": uncited,
        "slides": per_slide,
        "issues": issues,
    }


# ---------------------------------------------------------------- visual
def check_visual(render_report, pptx_path, thresholds):
    issues = []
    if not render_report or not render_report.get("ok"):
        return {"ok": False, "status": "BLOCKED", "reason": "no renderer produced a PDF/PNG",
                "issues": [{"class": "visual", "severity": "P1", "code": "render_unavailable",
                            "detail": (render_report or {}).get("errors")}]}
    tol = float(thresholds.get("text_overflow_tolerance", 1.02))
    bounds_tol = float(thresholds.get("bounds_tolerance_emu", 9144)) / 12700.0  # EMU -> pt
    occ_ratio = float(thresholds.get("occlusion_overlap_ratio", 0.6))
    aspect_tol = float(thresholds.get("aspect_distortion_tolerance", 0.02))

    page_w = render_report.get("page_width_pt")
    page_h = render_report.get("page_height_pt")
    overflow = []
    out_of_bounds = []
    occlusion = []
    for slide in render_report.get("slide_metrics") or []:
        shapes = slide["shapes"]
        for sh in shapes:
            if sh.get("bound_height") and sh.get("height"):
                if sh["bound_height"] > sh["height"] * tol:
                    overflow.append({"slide_index": slide["index"], "shape": sh["name"],
                                     "bound_height": sh["bound_height"], "height": sh["height"],
                                     "ratio": round(sh["bound_height"] / sh["height"], 3)})
            if sh.get("bound_width") and sh.get("width"):
                if sh["bound_width"] > sh["width"] * tol:
                    overflow.append({"slide_index": slide["index"], "shape": sh["name"],
                                     "bound_width": sh["bound_width"], "width": sh["width"],
                                     "ratio": round(sh["bound_width"] / sh["width"], 3)})
            if None not in (sh.get("left"), sh.get("top"), sh.get("width"), sh.get("height")) and page_w and page_h:
                if (sh["left"] < -bounds_tol or sh["top"] < -bounds_tol
                        or sh["left"] + sh["width"] > page_w + bounds_tol
                        or sh["top"] + sh["height"] > page_h + bounds_tol):
                    out_of_bounds.append({"slide_index": slide["index"], "shape": sh["name"],
                                          "box": [sh["left"], sh["top"], sh["width"], sh["height"]],
                                          "page": [page_w, page_h]})
        # occlusion: a text shape substantially covered by an opaque shape above it
        for sh in shapes:
            if not sh.get("has_text") or not sh.get("text", "").strip():
                continue
            if None in (sh.get("left"), sh.get("top"), sh.get("width"), sh.get("height")):
                continue
            area = sh["width"] * sh["height"]
            if area <= 0:
                continue
            for other in shapes:
                if other is sh or other.get("z") is None or sh.get("z") is None:
                    continue
                if other["z"] <= sh["z"]:
                    continue
                if not other.get("fill_visible"):
                    continue
                if None in (other.get("left"), other.get("top"), other.get("width"), other.get("height")):
                    continue
                ix = max(0.0, min(sh["left"] + sh["width"], other["left"] + other["width"]) - max(sh["left"], other["left"]))
                iy = max(0.0, min(sh["top"] + sh["height"], other["top"] + other["height"]) - max(sh["top"], other["top"]))
                if ix * iy / area >= occ_ratio:
                    occlusion.append({"slide_index": slide["index"], "text_shape": sh["name"],
                                      "covered_by": other["name"], "ratio": round(ix * iy / area, 3)})
                    break

    # aspect distortion of pictures, from the PPTX itself
    distortion = []
    try:
        from pptx import Presentation
        prs = Presentation(pptx_path)
        for si, slide in enumerate(prs.slides):
            for sh in slide.shapes:
                try:
                    if not str(sh.shape_type).startswith("PICTURE"):
                        continue
                    iw, ih = sh.image.size
                    src_ar = iw / float(ih)
                    box_ar = sh.width / float(sh.height)
                    if abs(src_ar - box_ar) / src_ar > aspect_tol:
                        covered = abs(1 - (1 - sh.crop_left - sh.crop_right)) < 1e-6 and abs(1 - (1 - sh.crop_top - sh.crop_bottom)) < 1e-6
                        if covered:
                            distortion.append({"slide_index": si, "shape": sh.name,
                                               "source_aspect": round(src_ar, 4), "box_aspect": round(box_ar, 4)})
                except Exception:
                    continue
    except Exception:
        pass

    # font substitution: declared fonts vs fonts embedded in the exported PDF
    declared = set(render_report.get("slide_fonts_declared") or [])
    pdf_fonts = set(render_report.get("pdf_fonts") or [])
    substituted = []
    if declared and pdf_fonts:
        pdf_norm = {f.lower().replace("-", "").replace("+", "") for f in pdf_fonts}
        for f in declared:
            key = f.lower().replace(" ", "").replace("-", "")
            if not any(key in p or p in key for p in pdf_norm):
                substituted.append(f)

    for o in overflow:
        issues.append({"class": "visual", "severity": "P0", "code": "text_overflow", "detail": o})
    for o in out_of_bounds:
        issues.append({"class": "visual", "severity": "P0", "code": "out_of_page", "detail": o})
    for o in occlusion:
        issues.append({"class": "visual", "severity": "P1", "code": "possible_occlusion", "detail": o})
    for o in distortion:
        issues.append({"class": "visual", "severity": "P1", "code": "aspect_distortion", "detail": o})
    for f in substituted:
        issues.append({"class": "visual", "severity": "P1", "code": "font_substitution", "detail": f})
    metrics = render_report.get("slide_metrics") or []
    if not metrics:
        issues.append({"class": "visual", "severity": "P1", "code": "no_object_metrics",
                       "detail": {"backend": render_report.get("backend")},
                       "note": "the renderer produced a PDF/PNG but no per-shape text-extent metrics; "
                               "overflow could not be verified, so the verdict is not a full PASS"})

    return {
        "ok": not [i for i in issues if i["severity"] == "P0"],
        "status": "PASS" if not issues else ("FAIL_P0" if any(i["severity"] == "P0" for i in issues)
                                             else ("WARN" if metrics else "PARTIAL")),
        "metrics_checked": bool(metrics),
        "backend": render_report.get("backend"),
        "previews": len(render_report.get("previews") or []),
        "overflow": overflow,
        "out_of_page": out_of_bounds,
        "occlusion": occlusion,
        "aspect_distortion": distortion,
        "declared_fonts": sorted(declared),
        "pdf_fonts": sorted(pdf_fonts),
        "substituted_fonts": substituted,
        "issues": issues,
        "method_note": "overflow and bounds use the PowerPoint layout engine's own BoundWidth/BoundHeight and shape geometry; "
                       "font substitution compares declared fonts with fonts embedded in the exported PDF; "
                       "rendered PNGs are produced for human review and are not classified by a pixel model",
    }


def check_charts(deck_index, assets, conversions):
    """Bind every native chart point back to its source data; check error-bar honesty."""
    issues = []
    bound = 0
    points = 0
    expected = []
    for label, asset in (assets or {}).items():
        data = (asset or {}).get("data")
        if isinstance(data, dict) and data.get("categories") is not None:
            expected.append({"label": label, "categories": [str(c) for c in data["categories"]],
                             "series": data.get("series") or []})
    for slide in deck_index["slides"]:
        texts = " ".join(sh.get("text") or "" for sh in slide["shapes"])
        for sh in slide["shapes"]:
            ch = sh.get("chart")
            if not ch:
                continue
            cats = [str(c) for c in (ch.get("categories") or [])]
            act_series = ch.get("series") or []
            act_names = [str(s.get("name") or "") for s in act_series]
            match = None
            for exp in expected:
                if exp["categories"] == cats:
                    names = [str(s.get("name") or "") for s in exp["series"]]
                    if len(names) == len(act_names) and all(a == b for a, b in zip(names, act_names)):
                        match = exp
                        break
                    if match is None:
                        match = exp
            if match is None:
                issues.append({"class": "science", "severity": "P0", "code": "chart_unbound",
                               "detail": {"slide_index": slide["index"], "categories": cats},
                               "note": "native chart categories do not match any supplied data source"})
                continue
            exp_series = match["series"]
            exp_names = [str(s.get("name") or "") for s in exp_series]
            if len(exp_series) != len(act_series):
                issues.append({"class": "science", "severity": "P0", "code": "chart_series_count_mismatch",
                               "detail": {"slide_index": slide["index"], "source_series": exp_names,
                                          "chart_series": act_names},
                               "note": "the chart does not plot the same number of series as the data source"})
            else:
                for si, (en, an) in enumerate(zip(exp_names, act_names)):
                    if en.strip().lower() != an.strip().lower():
                        issues.append({"class": "science", "severity": "P0", "code": "chart_series_name_mismatch",
                                       "detail": {"slide_index": slide["index"], "source_name": en, "chart_name": an},
                                       "note": "series name differs from the data source"})
            bound += 1
            eb_detail = sh.get("chart", {}).get("error_bar_detail") or []
            for si, s in enumerate(act_series):
                ref = exp_series[si] if si < len(exp_series) else None
                if ref is None:
                    issues.append({"class": "science", "severity": "P0", "code": "chart_series_unbound",
                                   "detail": {"slide_index": slide["index"], "series_index": si}})
                    continue
                ref_vals = [float(v) for v in (ref.get("values") or [])]
                act_vals = [None if v is None else float(v) for v in (s.get("values") or [])]
                for pi, (a, b) in enumerate(zip(ref_vals, act_vals)):
                    points += 1
                    if b is None or abs(a - b) > 1e-9 * max(abs(a), 1.0):
                        issues.append({"class": "science", "severity": "P0", "code": "chart_data_mismatch",
                                       "detail": {"slide_index": slide["index"], "series": s.get("name"),
                                                  "category": cats[pi] if pi < len(cats) else None,
                                                  "source_value": a, "chart_value": b},
                                       "note": "native chart point differs from the supplied data"})
                if len(act_vals) != len(ref_vals):
                    issues.append({"class": "science", "severity": "P0", "code": "chart_point_count_mismatch",
                                   "detail": {"slide_index": slide["index"], "source": len(ref_vals),
                                              "chart": len(act_vals)}})
                # --- spread: draw only what the data supplies, and draw all of it
                ref_spread = ref.get("spread") if isinstance(ref, dict) else None
                act_eb = eb_detail[si] if si < len(eb_detail) else None
                if ref_spread and ref_spread.get("values") is not None:
                    ref_spread_vals = [float(v) for v in ref_spread["values"]]
                    if not act_eb or not act_eb.get("error_bars"):
                        issues.append({"class": "science", "severity": "P0", "code": "chart_error_bars_missing",
                                       "detail": {"slide_index": slide["index"], "series": s.get("name"),
                                                  "spread_kind": ref_spread.get("kind")},
                                       "note": "the supplied data has a spread column for this series but the chart draws no error bars"})
                    else:
                        vt = act_eb.get("val_type")
                        plus = act_eb.get("plus")
                        minus = act_eb.get("minus")
                        if vt != "cust" or not isinstance(plus, list) or not isinstance(minus, list):
                            issues.append({"class": "science", "severity": "P0", "code": "chart_error_bar_unbound",
                                           "detail": {"slide_index": slide["index"], "series": s.get("name"),
                                                      "val_type": vt},
                                           "note": "error bars do not reference the supplied spread values"})
                        else:
                            bad = False
                            if len(plus) != len(ref_spread_vals) or len(minus) != len(ref_spread_vals):
                                bad = True
                            else:
                                for a, b, c in zip(ref_spread_vals, plus, minus):
                                    if b is None or c is None or abs(float(b) - a) > 1e-9 * max(abs(a), 1.0) \
                                            or abs(float(c) - a) > 1e-9 * max(abs(a), 1.0):
                                        bad = True
                                        break
                            if bad:
                                issues.append({"class": "science", "severity": "P0", "code": "chart_error_bar_value_mismatch",
                                               "detail": {"slide_index": slide["index"], "series": s.get("name"),
                                                          "source": ref_spread_vals, "plus": plus, "minus": minus},
                                               "note": "drawn error bars differ from the supplied spread values"})
                else:
                    if act_eb and act_eb.get("error_bars"):
                        issues.append({"class": "science", "severity": "P0", "code": "fabricated_error_bars",
                                       "detail": {"slide_index": slide["index"], "series": s.get("name"),
                                                  "bar_type": act_eb.get("bar_type"), "val_type": act_eb.get("val_type")},
                                       "note": "the source caption or chart may mention error bars/spread; the supplied data has no spread column, so error bars must not be drawn"})
            claims_error_bars = re.search(r"(?i)(error\s*bars?|standard\s+deviation|\u6807\u51c6\u5dee|\u8bef\u5dee\u6761|\u00b1)", texts)
            disclosed_absent = re.search(r"(?i)(no\s+(?:standard\s+deviation|error\s*bars?)|"
                                         r"(?:so|therefore)\s+no\s+error\s+bars?\s+(?:are|is)\s+drawn|"
                                         r"error\s*bars?\s+(?:are|is)\s+not\s+(?:drawn|provided))", texts)
            drawn = bool(sh.get("chart", {}).get("error_bars"))
            if claims_error_bars and not drawn and not disclosed_absent:
                issues.append({"class": "science", "severity": "P1", "code": "caption_claims_error_bars_not_drawn",
                               "detail": {"slide_index": slide["index"],
                                          "data_has_stdev": any("stdev" in json.dumps(s, ensure_ascii=False).lower()
                                                                or "std" in json.dumps(s, ensure_ascii=False).lower()
                                                                for s in exp_series)},
                               "note": "the slide text mentions error bars / spread but the chart draws none; "
                                       "not fabricated because the supplied data has no spread column"})
    return {"ok": not [i for i in issues if i["severity"] == "P0"], "charts_bound": bound,
            "points_checked": points, "expected_sources": [e["label"] for e in expected], "issues": issues}


STOPWORDS = {"this", "that", "with", "from", "were", "which", "their", "have", "been", "using", "shows", "show",
             "also", "than", "then", "into", "over", "such", "more", "most", "only", "between", "study", "paper",
             "results", "result", "these", "those", "there", "where", "when", "each", "both", "same", "used"}


def _pdf_page_texts(pdf_path, limit=60):
    """Text of each PDF page via pdftotext, or None when the tool is unavailable."""
    if not pdf_path or not os.path.exists(pdf_path):
        return None
    try:
        import subprocess
        proc = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", pdf_path, "-"],
                              capture_output=True, timeout=60)
        if proc.returncode != 0:
            return None
        raw = proc.stdout.decode("utf-8", "replace")
    except Exception:
        return None
    pages = raw.split("\f")
    return [p for p in pages if p.strip()][:limit]


def check_content(deck_index, expected_texts, roles=None, pdf_path=None):
    """Plan -> PPTX object -> rendered PDF reconciliation for each content slide."""
    issues = []
    per_slide = []
    pages = _pdf_page_texts(pdf_path)
    for slide in deck_index["slides"]:
        idx = str(slide["index"])
        exp = (expected_texts or {}).get(idx) or ""
        role = (roles or {}).get(idx)
        actual = " ".join(sh.get("text") or "" for sh in slide["shapes"] if sh.get("placeholder_kind") != "title")
        if not actual.strip():
            actual = ""
        joined = " ".join(actual.split()).lower()
        rec = {"slide_index": slide["index"], "role": role, "expected_chars": len(exp), "actual_chars": len(actual)}
        if role != "title":
            if not joined:
                issues.append({"class": "content", "severity": "P0", "code": "slide_body_empty",
                               "detail": {"slide_index": slide["index"], "role": role},
                               "note": "content slide has a title but no body text in the PPTX"})
            elif exp:
                actual_items = extract_numbers(actual)
                missing_nums = []
                for it in extract_numbers(exp):
                    hit = False
                    for ai in actual_items:
                        try:
                            if abs(float(ai["value"]) - float(it["value"])) <= 1e-9 * max(1.0, abs(float(it["value"]))):
                                hit = True
                                break
                        except (TypeError, ValueError):
                            continue
                    if not hit:
                        missing_nums.append(it["raw"])
                if missing_nums:
                    issues.append({"class": "content", "severity": "P0", "code": "content_number_missing",
                                   "detail": {"slide_index": slide["index"], "missing": missing_nums}})
                words = [w for w in re.findall(r"[A-Za-z]{4,}", exp) if w.lower() not in STOPWORDS]
                if words:
                    cov = round(len({w for w in words if w.lower() in joined}) / len(set(w.lower() for w in words)), 3)
                    rec["word_coverage"] = cov
                    if cov < 0.5:
                        issues.append({"class": "content", "severity": "P0", "code": "content_words_missing",
                                       "detail": {"slide_index": slide["index"], "coverage": cov}})
            if pages is not None:
                if slide["index"] >= len(pages):
                    issues.append({"class": "content", "severity": "P0", "code": "rendered_page_missing",
                                   "detail": {"slide_index": slide["index"], "pdf_pages": len(pages)}})
                elif exp:
                    page_norm = " ".join(pages[slide["index"]].split()).lower()
                    page_items = extract_numbers(page_norm)
                    lost = []
                    for it in extract_numbers(exp):
                        if not any(abs(float(pi["value"]) - float(it["value"])) <= 1e-9 * max(1.0, abs(float(it["value"])))
                                   for pi in page_items):
                            lost.append(it["raw"])
                    if lost:
                        issues.append({"class": "content", "severity": "P0", "code": "rendered_content_missing",
                                       "detail": {"slide_index": slide["index"], "missing_numbers": lost},
                                       "note": "the PPTX object exists but the number is absent from the rendered PDF page"})
        per_slide.append(rec)
    return {"ok": not [i for i in issues if i["severity"] == "P0"], "pdf_pages": len(pages) if pages is not None else None,
            "slides": per_slide, "issues": issues}


def _eq_signature(text):
    return [t.lower() for t in re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?", text or "")]


def check_equations(deck_index, generation_report):
    """Every native equation recorded at generation time must still exist in the PPTX.

    The comparison is on the linearised text signature (letters and numbers), so an
    equation rewritten to a different formula or silently dropped is caught.
    """
    expected = []
    for s in (generation_report or {}).get("slides") or []:
        for e in s.get("equations") or []:
            if e.get("kind") == "native_omml":
                expected.append({"slide_index": s.get("index"), "text": e.get("text")})
    actual = []
    for slide in deck_index.get("slides") or []:
        for sh in slide.get("shapes") or []:
            for e in sh.get("equations") or []:
                actual.append({"slide_index": slide["index"], "text": e.get("text"), "shape": sh.get("name")})
    issues = []
    for exp in expected:
        hit = any(a["slide_index"] == exp["slide_index"]
                  and _eq_signature(a["text"]) == _eq_signature(exp["text"])
                  for a in actual)
        if not hit:
            issues.append({"class": "content", "severity": "P0", "code": "equation_missing",
                           "detail": exp,
                           "note": "a native OMML equation recorded in the generation report is absent from the PPTX"})
    return {"ok": not issues, "expected": len(expected), "native_in_deck": len(actual), "issues": issues}


# ---------------------------------------------------------------- driver
def validate(pptx_path, deck_index, ledger_records, conversions, render_report, thresholds, claim_map=None,
             scope_report=None, roles=None, baseline_numbers=None, assets=None, claim_texts=None,
             generation_report=None):
    structure = check_structure(pptx_path)
    science = check_science(deck_index, ledger_records, conversions, claim_map, roles, baseline_numbers, claim_texts)
    charts = check_charts(deck_index, assets, conversions)
    science["issues"].extend(charts["issues"])
    science["charts"] = {k: v for k, v in charts.items() if k != "issues"}
    science["ok"] = science["ok"] and charts["ok"]
    content = (check_content(deck_index, claim_texts, roles, (render_report or {}).get("pdf")) if claim_texts
               else {"ok": True, "skipped": "no slide plan (edit task): content reconciliation applies to generation",
                     "slides": [], "issues": []})
    visual = check_visual(render_report, pptx_path, thresholds)
    scope = scope_report or {"status": "NOT_RUN", "reason": "generation task: no pre-existing deck to protect"}
    equations = (check_equations(deck_index, generation_report) if generation_report is not None
                 else {"ok": True, "expected": 0, "native_in_deck": int(structure.get("facts", {}).get("native_equations") or 0),
                       "issues": [], "skipped": "no generation report (edit task)"})
    issues = (structure["issues"] + science["issues"] + visual.get("issues", []) + content["issues"]
              + equations.get("issues", []))
    p0 = [i for i in issues if i["severity"] == "P0"]
    return {
        "schema": "scislideguard/validation-report/v1",
        "structure": structure,
        "content": content,
        "science": science,
        "scope": scope,
        "visual": visual,
        "equations": {k: v for k, v in equations.items() if k != "issues"},
        "counts": {"P0": len(p0), "P1": len([i for i in issues if i["severity"] == "P1"]),
                   "total": len(issues)},
        "ok": not p0 and (scope.get("clean") is not False if isinstance(scope, dict) else True),
    }
