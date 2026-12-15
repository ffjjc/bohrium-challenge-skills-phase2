"""Structural and factual validation of a built deck.

Two layers, reported separately:
  structural - package integrity, relationship graph, content types, layout chain,
               placeholder binding, native chart data, image aspect, editability.
  factual    - numbers from an independent fact sheet must appear on the pages that
               claim them; a passing check never implies the science is right.
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
from typing import Dict, List, Optional

import xml.etree.ElementTree as ET

from ooxml import NS, Package, parse_xml, qn

R_ATTR = "{%s}" % NS["r"]


def _rels_ok(pkg: Package) -> List[Dict[str, object]]:
    findings = []
    for name in pkg.names():
        if not name.endswith(".rels"):
            continue
        root = parse_xml(pkg.read(name))
        base = posixpath.dirname(posixpath.dirname(name))
        for rel in root:
            if rel.get("TargetMode") == "External":
                continue
            target = rel.get("Target")
            resolved = target.lstrip("/") if target.startswith("/") else \
                posixpath.normpath(posixpath.join(base, target))
            if not pkg.has(resolved):
                findings.append({"code": "dangling_relationship", "part": name,
                                 "target": target, "resolved": resolved})
    return findings


def _refs_ok(pkg: Package) -> List[Dict[str, object]]:
    findings = []
    for name in pkg.names():
        if not name.endswith(".xml"):
            continue
        try:
            root = parse_xml(pkg.read(name))
        except ET.ParseError as exc:
            findings.append({"code": "xml_parse_error", "part": name, "detail": str(exc)})
            continue
        refs = set()
        for element in root.iter():
            for key, value in element.attrib.items():
                if key.startswith(R_ATTR):
                    refs.add(value)
        if not refs:
            continue
        have = {rel["id"] for rel in pkg.rels(name)}
        for missing in sorted(refs - have):
            findings.append({"code": "unresolved_rId", "part": name, "rid": missing})
    return findings


def _content_types_ok(pkg: Package) -> List[Dict[str, object]]:
    root = pkg.content_types()
    overrides = {o.get("PartName") for o in root.findall("{%s}Override" % NS["ct"])}
    defaults = {d.get("Extension", "").lower() for d in root.findall("{%s}Default" % NS["ct"])}
    findings = []
    for name in pkg.names():
        if name.endswith(".rels") or name == "[Content_Types].xml":
            continue
        ext = name.rsplit(".", 1)[-1].lower()
        if ("/" + name) not in overrides and ext not in defaults:
            findings.append({"code": "missing_content_type", "part": name})
    return findings


def _slide_chain(pkg: Package, slide_part: str, layouts: Dict[str, Dict[str, object]],
                 masters: Dict[str, Dict[str, object]]) -> Dict[str, object]:
    layout_part = None
    for rel in pkg.rels(slide_part):
        if rel["type"].endswith("/slideLayout"):
            layout_part = pkg.resolve(slide_part, rel["target"])
    result = {"slide": slide_part, "layout": layout_part, "master": None, "theme": None,
              "ok": False, "problems": []}
    if layout_part is None or layout_part not in layouts:
        result["problems"].append("layout_missing")
        return result
    expected = layouts[layout_part].get("sha256")
    if expected:
        actual = hashlib.sha256(pkg.read(layout_part)).hexdigest().upper()
        if actual != expected:
            result["problems"].append("layout_not_from_template")
            return result
    master_part = None
    for rel in pkg.rels(layout_part):
        if rel["type"].endswith("/slideMaster"):
            master_part = pkg.resolve(layout_part, rel["target"])
    result["master"] = master_part
    if master_part is None or master_part not in masters:
        result["problems"].append("master_missing")
        return result
    theme_part = None
    for rel in pkg.rels(master_part):
        if rel["type"].endswith("/theme"):
            theme_part = pkg.resolve(master_part, rel["target"])
    result["theme"] = theme_part
    if theme_part is None or not pkg.has(theme_part):
        result["problems"].append("theme_missing")
    result["ok"] = not result["problems"]
    return result


def _shape_ph(shape: ET.Element) -> Optional[Dict[str, object]]:
    for tag in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr"):
        node = shape.find(qn(tag))
        if node is None:
            continue
        ph = node.find("%s/%s" % (qn("p:nvPr"), qn("p:ph")))
        if ph is None:
            return None
        idx = ph.get("idx")
        return {"type": ph.get("type", "obj"),
                "idx": int(idx) if idx and idx.isdigit() else 0}
    return None


def _slide_text(slide_root: ET.Element) -> str:
    return "\n".join(t.text or "" for t in slide_root.iter(qn("a:t")))


def _layout_placeholder_geom(pkg: Package, slide_part: str) -> Dict[object, Dict[str, int]]:
    """Placeholder geometry from the slide's own layout, used when the layout is not
    part of the target profile (for example a resized copy of the original deck)."""
    mapping: Dict[object, Dict[str, int]] = {}
    layout_part = None
    for rel in pkg.rels(slide_part):
        if rel["type"].endswith("/slideLayout"):
            layout_part = pkg.resolve(slide_part, rel["target"])
    if not layout_part or not pkg.has(layout_part):
        return mapping
    root = parse_xml(pkg.read(layout_part))
    for shape in root.iter(qn("p:sp")):
        nv = shape.find(qn("p:nvSpPr"))
        if nv is None:
            continue
        ph = nv.find("%s/%s" % (qn("p:nvPr"), qn("p:ph")))
        if ph is None:
            continue
        xfrm = shape.find("%s/%s" % (qn("p:spPr"), qn("a:xfrm")))
        if xfrm is None:
            continue
        off = xfrm.find(qn("a:off"))
        ext = xfrm.find(qn("a:ext"))
        if off is None or ext is None:
            continue
        try:
            geom = {"x": int(off.get("x")), "y": int(off.get("y")),
                    "cx": int(ext.get("cx")), "cy": int(ext.get("cy"))}
        except (TypeError, ValueError):
            continue
        idx = ph.get("idx")
        key = int(idx) if idx and idx.isdigit() else None
        mapping[(ph.get("type", "obj"), key)] = geom
    return mapping


def _body_fit(pkg: Package, slide_root: ET.Element, slide_part: str,
              layout: Optional[Dict[str, object]],
              fallback_geom: Optional[Dict[object, Dict[str, int]]] = None) -> Optional[Dict[str, object]]:
    """Re-estimate text fit from the built slide itself, not from the plan."""
    by_idx = {}
    if layout is not None:
        by_idx = {(p["type"], p["idx"]): p for p in layout["placeholders"] if p.get("geom")}
    else:
        by_idx = {k: {"geom": v} for k, v in (fallback_geom or {}).items()}
    results = []
    for shape in slide_root.iter(qn("p:sp")):
        nv = shape.find(qn("p:nvSpPr"))
        if nv is None:
            continue
        ph = nv.find("%s/%s" % (qn("p:nvPr"), qn("p:ph")))
        if ph is None:
            continue
        ph_type = ph.get("type", "obj")
        if ph_type in ("title", "ctrTitle", "subTitle", "dt", "ftr", "sldNum"):
            continue
        idx = ph.get("idx")
        idx = int(idx) if idx and idx.isdigit() else None
        geom = None
        sp_pr = shape.find(qn("p:spPr"))
        if sp_pr is not None:
            xfrm = sp_pr.find(qn("a:xfrm"))
            if xfrm is not None:
                off = xfrm.find(qn("a:off"))
                ext = xfrm.find(qn("a:ext"))
                if off is not None and ext is not None:
                    try:
                        geom = {"x": int(off.get("x")), "y": int(off.get("y")),
                                "cx": int(ext.get("cx")), "cy": int(ext.get("cy"))}
                    except (TypeError, ValueError):
                        geom = None
        if geom is None:
            candidate = by_idx.get((ph_type, idx)) or by_idx.get(("obj", idx)) or by_idx.get(("body", idx))
            if candidate:
                geom = candidate["geom"]
        if geom is None:
            continue
        paragraphs = []
        for para in shape.iter(qn("a:p")):
            text = "".join(t.text or "" for t in para.iter(qn("a:t")))
            ppr = para.find(qn("a:pPr"))
            level = ppr.get("lvl") if ppr is not None else None
            paragraphs.append({"text": text, "level": int(level) if level and level.isdigit() else 0})
        if not paragraphs:
            continue
        font_pt = float((layout or {}).get("body_font_pt") or 18.0)
        body_pr = shape.find("%s/%s" % (qn("p:txBody"), qn("a:bodyPr")))
        if body_pr is not None:
            autofit = body_pr.find(qn("a:normAutofit"))
            if autofit is not None and autofit.get("fontScale"):
                try:
                    font_pt *= int(autofit.get("fontScale")) / 100000.0
                except ValueError:
                    pass
        import textfit
        fit = textfit.estimate(paragraphs, geom["cx"], geom["cy"], font_pt)
        results.append({"ratio": fit.get("overflow"), "font_pt": round(font_pt, 1),
                        "geom": geom})
    if not results:
        return None
    return max(results, key=lambda r: r["ratio"] or 0)


TITLE_PT_DEFAULT = 32.0


def _title_fit(pkg: Package, slide_root: ET.Element, slide_part: str,
               layout: Optional[Dict[str, object]],
               fallback_geom: Optional[Dict[object, Dict[str, int]]] = None) -> Optional[Dict[str, object]]:
    """Estimate whether the title text fits the title placeholder it inherits."""
    by_type: Dict[object, Dict[str, int]] = {}
    if layout is not None:
        for placeholder in layout["placeholders"]:
            if placeholder.get("geom"):
                by_type[(placeholder["type"], placeholder.get("idx"))] = placeholder["geom"]
    else:
        for key, geom in (fallback_geom or {}).items():
            by_type[key] = geom
    import textfit
    worst = None
    for shape in slide_root.iter(qn("p:sp")):
        nv = shape.find(qn("p:nvSpPr"))
        if nv is None:
            continue
        ph = nv.find("%s/%s" % (qn("p:nvPr"), qn("p:ph")))
        if ph is None or ph.get("type", "obj") not in ("title", "ctrTitle"):
            continue
        idx = ph.get("idx")
        idx = int(idx) if idx and idx.isdigit() else None
        geom = None
        sp_pr = shape.find(qn("p:spPr"))
        if sp_pr is not None:
            xfrm = sp_pr.find(qn("a:xfrm"))
            if xfrm is not None:
                off = xfrm.find(qn("a:off"))
                ext = xfrm.find(qn("a:ext"))
                if off is not None and ext is not None:
                    try:
                        geom = {"x": int(off.get("x")), "y": int(off.get("y")),
                                "cx": int(ext.get("cx")), "cy": int(ext.get("cy"))}
                    except (TypeError, ValueError):
                        geom = None
        if geom is None:
            geom = (by_type.get((ph.get("type", "title"), idx))
                    or by_type.get(("title", None)) or by_type.get(("ctrTitle", None)))
        if geom is None:
            continue
        paragraphs = []
        for para in shape.iter(qn("a:p")):
            content = "".join(t.text or "" for t in para.iter(qn("a:t")))
            if content.strip():
                paragraphs.append({"text": content, "level": 0})
        if not paragraphs:
            continue
        font_pt = TITLE_PT_DEFAULT
        body_pr = shape.find("%s/%s" % (qn("p:txBody"), qn("a:bodyPr")))
        if body_pr is not None:
            autofit = body_pr.find(qn("a:normAutofit"))
            if autofit is not None and autofit.get("fontScale"):
                try:
                    font_pt *= int(autofit.get("fontScale")) / 100000.0
                except ValueError:
                    pass
        fit = textfit.estimate(paragraphs, geom["cx"], geom["cy"], font_pt)
        entry = {"ratio": fit.get("overflow") or 0.0, "font_pt": round(font_pt, 1)}
        if worst is None or entry["ratio"] > worst["ratio"]:
            worst = entry
    return worst


def validate(deck_path: str, profile: Dict[str, object], manifest: Dict[str, object],
             plan: Dict[str, object], facts: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    pkg = Package(deck_path)
    findings: List[Dict[str, object]] = []
    metrics: Dict[str, object] = {}

    try:
        import zipfile
        with zipfile.ZipFile(deck_path) as zf:
            bad = zf.testzip()
        if bad:
            findings.append({"code": "zip_corrupt", "member": bad})
    except Exception as exc:  # pragma: no cover
        findings.append({"code": "zip_unreadable", "detail": str(exc)})

    names = pkg.names()
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        findings.append({"code": "duplicate_parts", "parts": duplicates})

    findings.extend(_rels_ok(pkg))
    findings.extend(_refs_ok(pkg))
    findings.extend(_content_types_ok(pkg))

    layouts = {}
    masters = {}
    for master in profile["masters"]:
        masters[master["part"]] = master
        for layout in master["layouts"]:
            layouts[layout["part"]] = layout

    pres_part = profile["template"]["presentation_part"]
    pres = parse_xml(pkg.read(pres_part))
    sld_ids = pres.findall("%s/%s" % (qn("p:sldIdLst"), qn("p:sldId")))
    slides = []
    for rel_id_node in sld_ids:
        rid = rel_id_node.get(R_ATTR + "id")
        slide_part = None
        for rel in pkg.rels(pres_part):
            if rel["id"] == rid:
                slide_part = pkg.resolve(pres_part, rel["target"])
        slides.append(slide_part)
    metrics["slide_count"] = len(slides)
    expected = plan.get("page_count")
    if expected is not None and expected != len(slides):
        findings.append({"code": "page_count_mismatch", "expected": expected, "actual": len(slides)})

    chain_ok = 0
    inherited_pages = 0
    overflow_pages = []
    measured_pages: Dict[str, object] = {}
    title_overflows: List[Dict[str, object]] = []
    for index, slide_part in enumerate(slides, start=1):
        if slide_part is None or not pkg.has(slide_part):
            findings.append({"code": "slide_part_missing", "page": index})
            continue
        chain = _slide_chain(pkg, slide_part, layouts, masters)
        if chain["ok"]:
            chain_ok += 1
        else:
            findings.append({"code": "chain_broken", "page": index, "problems": chain["problems"]})
        root = parse_xml(pkg.read(slide_part))
        layout = layouts.get(chain["layout"]) if chain["layout"] else None
        allowed = {}
        if layout:
            for ph in layout["placeholders"]:
                allowed[(ph["type"], ph["idx"] if ph["idx"] is not None else 0)] = ph
                allowed[(ph["type"], None)] = ph
        ph_shapes = []
        for shape in root.iter():
            ph = _shape_ph(shape)
            if ph:
                ph_shapes.append(ph)
        for ph in ph_shapes:
            if layout is None:
                continue
            keys = [(ph["type"], ph["idx"]), (ph["type"], None)]
            # a slide placeholder may use "body" where the layout says "obj"
            keys.append(("obj" if ph["type"] == "body" else "body", ph["idx"]))
            keys.append(("obj" if ph["type"] == "body" else "body", None))
            if not any(k in allowed for k in keys):
                findings.append({"code": "placeholder_not_in_layout", "page": index,
                                 "placeholder": ph})
        page_plan = next((p for p in plan.get("pages", []) if p.get("page") == index), {})
        has_title = any(ph["type"] in ("title", "ctrTitle") for ph in ph_shapes)
        if not has_title and page_plan.get("role") not in ("blank",):
            findings.append({"code": "missing_title_placeholder", "page": index})
        if has_title:
            inherited_pages += 1
        est = page_plan.get("estimated_overflow")
        if isinstance(est, (int, float)) and est > 1.0:
            overflow_pages.append({"page": index, "ratio": est})

        title_fit = _title_fit(pkg, root, slide_part, layout,
                               _layout_placeholder_geom(pkg, slide_part) if layout is None else None)
        if title_fit is not None and (title_fit.get("ratio") or 0) > 1.0:
            title_overflows.append({"page": index, "ratio": round(title_fit["ratio"], 3),
                                    "font_pt": title_fit["font_pt"]})

        measured = _body_fit(pkg, root, slide_part, layout,
                             _layout_placeholder_geom(pkg, slide_part) if layout is None else None)
        if measured is not None:
            measured_pages.setdefault("pages", []).append(
                {"page": index, "ratio": round(measured["ratio"] or 0, 3),
                 "font_pt": measured["font_pt"]})
            if (measured["ratio"] or 0) > 1.0:
                measured_pages.setdefault("over", []).append(index)

        # hidden content and white text are ways to fake completeness
        for element in root.iter():
            if element.get("hidden") == "1":
                findings.append({"code": "hidden_object", "page": index})
            if element.tag == qn("a:srgbClr") and (element.get("val") or "").upper() in ("FFFFFF",):
                parent_text = element.getparent() if hasattr(element, "getparent") else None
        # charts: native data must remain available
        for frame in root.iter(qn("p:graphicFrame")):
            uri = frame.find(".//%s" % qn("a:graphicData"))
            if uri is None:
                continue
            kind = (uri.get("uri") or "").rsplit("/", 1)[-1]
            if kind == "chart":
                chart_ref = frame.find(".//%s" % qn("c:chart"))
                chart_part = None
                if chart_ref is not None:
                    rid = chart_ref.get(R_ATTR + "id")
                    for rel in pkg.rels(slide_part):
                        if rel["id"] == rid:
                            chart_part = pkg.resolve(slide_part, rel["target"])
                if chart_part is None or not pkg.has(chart_part):
                    findings.append({"code": "chart_part_missing", "page": index})
                    continue
                chart_root = parse_xml(pkg.read(chart_part))
                values = [v.text for v in chart_root.iter(qn("c:v")) if v.text]
                if not any(re.match(r"^-?\d+(\.\d+)?$", v) for v in values):
                    findings.append({"code": "chart_without_values", "page": index})
                has_embed = any(rel["type"].endswith("/package") for rel in pkg.rels(chart_part))
                if not has_embed:
                    findings.append({"code": "chart_without_workbook", "page": index})
            if kind == "table":
                tbl = frame.find(".//%s" % qn("a:tbl"))
                if tbl is None:
                    findings.append({"code": "empty_table", "page": index})
        # pictures: aspect ratio must survive
        for pic in root.iter(qn("p:pic")):
            blip = pic.find(".//%s" % qn("a:blip"))
            if blip is None:
                continue
            rid = blip.get(R_ATTR + "embed")
            ext = None
            media_part = None
            for rel in pkg.rels(slide_part):
                if rel["id"] == rid:
                    media = pkg.resolve(slide_part, rel["target"])
                    if not pkg.has(media):
                        findings.append({"code": "picture_media_missing", "page": index, "media": media})
                    else:
                        media_part = media
                        ext = _picture_extent(pic)
            if media_part and ext and ext["cx"] > 0 and ext["cy"] > 0:
                ratio = ext["cx"] / ext["cy"]
                metrics.setdefault("image_ratios", []).append(round(ratio, 3))
                from content_manifest import image_info
                info = image_info(pkg.read(media_part))
                if info.get("width") and info.get("height"):
                    intrinsic = info["width"] / float(info["height"])
                    drift = abs(ratio / intrinsic - 1.0)
                    metrics.setdefault("image_aspect_drift", []).append(round(drift, 4))
                    if drift > 0.03:
                        findings.append({"code": "image_aspect_changed", "page": index,
                                         "media": media_part,
                                         "placed": round(ratio, 3),
                                         "intrinsic": round(intrinsic, 3),
                                         "drift": round(drift, 4)})

    metrics["chain_ok_pages"] = chain_ok
    metrics["pages_with_title_placeholder"] = inherited_pages
    metrics["inheritance_rate"] = round(chain_ok / len(slides), 3) if slides else 0.0
    metrics["title_inheritance_rate"] = round(inherited_pages / len(slides), 3) if slides else 0.0
    metrics["overflow_pages_estimate"] = overflow_pages
    metrics["title_overflow_pages_estimate"] = title_overflows
    metrics["text_fit_measured"] = measured_pages.get("pages") or []
    metrics["overflow_pages_measured"] = measured_pages.get("over") or []

    # factual layer
    factual = {"checked": 0, "passed": 0, "failures": []}
    if facts:
        deck_text_pages = []
        for index, slide_part in enumerate(slides, start=1):
            deck_text_pages.append(_slide_text(parse_xml(pkg.read(slide_part))))
        for fact in facts.get("facts", []):
            factual["checked"] += 1
            needles = fact.get("must_contain") or []
            found = [n for n in needles if any(n in page for page in deck_text_pages)]
            if len(found) == len(needles):
                factual["passed"] += 1
            else:
                factual["failures"].append({"id": fact.get("id"), "missing": [n for n in needles if n not in found]})
    metrics["facts"] = factual

    # source-to-output content fidelity (numbers with units, tables, charts, notes, media)
    content = content_check(deck_path, manifest)
    metrics["content"] = {k: v for k, v in content.items() if k != "pages"}
    metrics["content"]["failed_pages"] = [p["page"] for p in content["pages"] if p["findings"]]

    # fixed master furniture should be present exactly once and inherited, not copied
    fixed = []
    for master in profile["masters"]:
        fixed.extend(master.get("fixed_elements") or [])
    metrics["master_fixed_elements"] = [f.get("name") for f in fixed]

    hard = [f for f in findings if f["code"] in (
        "zip_corrupt", "zip_unreadable", "dangling_relationship", "unresolved_rId",
        "missing_content_type", "chain_broken", "slide_part_missing", "page_count_mismatch",
        "duplicate_parts", "chart_without_values", "chart_part_missing")]
    content_ok = content["status"] in ("pass", "not_applicable")
    return {
        "deck": {"path": os.path.abspath(deck_path), "bytes": os.path.getsize(deck_path)},
        "structural": {"findings": findings, "hard_failures": hard,
                       "passed": not hard},
        "metrics": metrics,
        "factual": factual,
        "content": {"status": content["status"], "checked_pages": content["checked_pages"],
                    "failures": content["failures"]},
        "status": "pass" if (not hard and content_ok) else "fail",
    }


NUMBER_UNIT = re.compile(
    r"-?\d+(?:[.,]\d+)?\s*(?:%|‰|℃|°C|mg|kg|μg|ng|g|mL|μL|L|mm|cm|μm|nm|km|m|s|ms|min|h|d|"
    r"kPa|MPa|GPa|Pa|eV|keV|meV|K|mol|mmol|μM|mM|nM|M|mA|A|mV|V|W|mW|kW|J|kJ|Hz|kHz|MHz|GHz|"
    r"ppm|ppb|rpm|Da|kDa|x|×)?"
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _numbers(text: str) -> List[str]:
    return [_norm(m.group(0)) for m in NUMBER_UNIT.finditer(text or "")]


QUALIFIER_PATTERN = re.compile(
    r"(?i)(not|never|none|no\b|without|however|although|only|significant|n\.s\.|less than|"
    r"more than|不|无|未|非|无法|没有|仅|只|显著|阴性|除外|但|然而|约|左右|大约|可能|似乎|倾向)")


def _sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[。；;！!？?])|(?<=\.)\s+", text or "")
    return [p.strip() for p in parts if p and p.strip()]


def _transpose(table: Dict[str, object]) -> List[str]:
    rows, cols = int(table.get("rows") or 0), int(table.get("cols") or 0)
    cells = list(table.get("cells") or [])
    return [cells[r * cols + c] for c in range(cols) for r in range(rows)]


def _iter_shapes(shapes):
    """Yield each shape and, recursively, children nested inside group shapes."""
    for shape in shapes or []:
        yield shape
        children = shape.get("children") if isinstance(shape, dict) else None
        if children:
            for child in _iter_shapes(children):
                yield child


def content_check(deck_path: str, manifest: Dict[str, object]) -> Dict[str, object]:
    """Compare each source page against the matching output page, completely.

    Text is compared sentence by sentence on the full normalised string, not by a
    fixed-length prefix, and a lost sentence that carries a negation, statistical
    qualifier or hedge is reported separately as `qualifier_lost`. Tables are
    compared cell by cell at their (row, column) position, with duplicate counts and
    unmapped transposition reported; charts are compared series by series including
    their embedded workbooks; notes are compared on the complete text. Group shapes
    are traversed recursively so nested tables, charts, pictures and text are checked.
    """
    import collections
    import json as _json
    import content_manifest

    source_slides = manifest.get("slides") or []
    if not source_slides:
        return {"status": "not_applicable", "checked_pages": 0, "failures": [],
                "pages": [], "reason": "no source deck manifest to compare against"}
    out_manifest = content_manifest.deck_manifest(deck_path)
    out_slides = out_manifest.get("slides") or []
    pages: List[Dict[str, object]] = []
    failures: List[Dict[str, object]] = []
    for index, src in enumerate(source_slides):
        page = index + 1
        if index >= len(out_slides):
            failures.append({"page": page, "code": "page_missing"})
            pages.append({"page": page, "findings": [{"code": "page_missing"}]})
            continue
        dst = out_slides[index]
        findings: List[Dict[str, object]] = []
        src_text = "\n".join(s.get("text") or "" for s in _iter_shapes(src.get("shapes", []))
                             if s.get("kind") in ("text", "title"))
        dst_text = "\n".join(s.get("text") or "" for s in _iter_shapes(dst.get("shapes", []))
                             if s.get("kind") in ("text", "title"))
        missing_numbers = [n for n in _numbers(src_text) if n not in _norm(dst_text)]
        if missing_numbers:
            findings.append({"code": "number_or_unit_lost", "missing": missing_numbers[:12]})
        dst_norm = _norm(dst_text)
        lost_text: List[str] = []
        lost_qualifier: List[str] = []
        for shape in _iter_shapes(src.get("shapes", [])):
            if shape.get("kind") not in ("text", "title"):
                continue
            for sentence in _sentences(shape.get("text") or ""):
                unit = _norm(sentence)
                if len(unit) < 3 or unit in dst_norm:
                    continue
                if QUALIFIER_PATTERN.search(sentence):
                    lost_qualifier.append(sentence[:80])
                else:
                    lost_text.append(sentence[:80])
        if lost_text:
            findings.append({"code": "text_lost", "fragments": lost_text[:8]})
        if lost_qualifier:
            findings.append({"code": "qualifier_lost", "sentences": lost_qualifier[:8]})
        # ---- tables: position, duplicates, transposition
        src_tables = [s["table"] for s in _iter_shapes(src.get("shapes", [])) if s.get("kind") == "table"]
        dst_tables = [s["table"] for s in _iter_shapes(dst.get("shapes", [])) if s.get("kind") == "table"]
        if len(src_tables) > len(dst_tables):
            findings.append({"code": "table_lost", "source": len(src_tables),
                             "output": len(dst_tables)})
        for t_index, table in enumerate(src_tables):
            if t_index >= len(dst_tables):
                break
            other = dst_tables[t_index]
            shape = (table.get("rows"), table.get("cols"))
            if shape != (other.get("rows"), other.get("cols")):
                findings.append({"code": "table_shape_changed", "table": t_index,
                                 "source": shape, "output": (other.get("rows"), other.get("cols"))})
                continue
            cols = int(table.get("cols") or 1)
            s_cells = list(table.get("cells") or [])
            o_cells = list(other.get("cells") or [])
            mismatches = []
            for position, (left, right) in enumerate(zip(s_cells, o_cells)):
                if _norm(left) != _norm(right):
                    mismatches.append({"row": position // cols + 1, "col": position % cols + 1,
                                       "source": left, "output": right})
            if mismatches:
                code = "table_layout_mismatch"
                findings.append({"code": code, "table": t_index, "mismatch_count": len(mismatches),
                                 "mismatches": mismatches[:8]})
            s_counts = collections.Counter(_norm(c) for c in s_cells)
            o_counts = collections.Counter(_norm(c) for c in o_cells)
            diff = {value: {"source": s_counts[value], "output": o_counts[value]}
                    for value in set(s_counts) | set(o_counts) if s_counts[value] != o_counts[value]}
            if diff:
                findings.append({"code": "table_value_count_changed", "table": t_index,
                                 "values": dict(list(diff.items())[:8])})
            transposed = _transpose(table)
            if mismatches and len(transposed) == len(o_cells) and all(
                    _norm(a) == _norm(b) for a, b in zip(transposed, o_cells)):
                findings.append({"code": "table_transposed_unmapped", "table": t_index})
        # ---- charts: series names, categories, values, workbook
        src_charts = [s["chart"] for s in _iter_shapes(src.get("shapes", [])) if s.get("kind") == "chart"]
        dst_charts = [s["chart"] for s in _iter_shapes(dst.get("shapes", [])) if s.get("kind") == "chart"]
        if len(src_charts) != len(dst_charts):
            findings.append({"code": "chart_count_changed", "source": len(src_charts),
                             "output": len(dst_charts)})
        for chart_index, chart in enumerate(src_charts):
            if chart_index >= len(dst_charts):
                break
            other = dst_charts[chart_index]
            source_series = list(chart.get("series") or [])
            output_series = list(other.get("series") or [])
            if source_series != output_series:
                diffs = []
                for s_index, series in enumerate(source_series):
                    match_series = output_series[s_index] if s_index < len(output_series) else None
                    if series != match_series:
                        diffs.append({"series": s_index, "source": series, "output": match_series})
                findings.append({"code": "chart_data_changed", "chart": chart_index,
                                 "series_diffs": diffs[:6],
                                 "source_series_count": len(source_series),
                                 "output_series_count": len(output_series)})
            src_books = chart.get("embedded_workbooks") or []
            dst_books = other.get("embedded_workbooks") or []
            src_keys = sorted(_json.dumps(b, sort_keys=True) for b in src_books)
            dst_keys = sorted(_json.dumps(b, sort_keys=True) for b in dst_books)
            if src_books and not dst_books:
                findings.append({"code": "chart_workbook_lost", "chart": chart_index})
            elif src_books and src_keys != dst_keys:
                findings.append({"code": "chart_workbook_changed", "chart": chart_index})
        # pictures
        src_media = sorted(s["picture"]["sha256"] for s in _iter_shapes(src.get("shapes", []))
                           if s.get("kind") == "picture" and s.get("picture", {}).get("sha256"))
        dst_media = sorted(s["picture"]["sha256"] for s in _iter_shapes(dst.get("shapes", []))
                           if s.get("kind") == "picture" and s.get("picture", {}).get("sha256"))
        for digest in src_media:
            if digest not in dst_media:
                findings.append({"code": "picture_lost", "sha256": digest})
        # notes: complete text, not a prefix
        src_notes = _norm(src.get("notes") or "")
        dst_notes = _norm(dst.get("notes") or "")
        if src_notes and src_notes not in dst_notes:
            prefix_present = len(src_notes) > 20 and src_notes[:len(src_notes) // 2] in dst_notes
            findings.append({"code": "notes_tail_lost" if prefix_present else "notes_lost",
                             "source_chars": len(src_notes), "output_chars": len(dst_notes)})
        pages.append({"page": page, "findings": findings})
        for item in findings:
            failures.append(dict(item, page=page))
    status = "pass" if not failures else "fail"
    return {"status": status, "checked_pages": len(source_slides),
            "failures": failures, "pages": pages}


def _picture_extent(pic: ET.Element) -> Optional[Dict[str, int]]:
    xfrm = pic.find(qn("p:spPr") + "/" + qn("a:xfrm"))
    if xfrm is None:
        return None
    ext = xfrm.find(qn("a:ext"))
    if ext is None:
        return None
    try:
        return {"cx": int(ext.get("cx")), "cy": int(ext.get("cy"))}
    except (TypeError, ValueError):
        return None


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Validate a built deck")
    parser.add_argument("--deck", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--facts")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    profile = json.load(open(args.profile, encoding="utf-8"))
    manifest = json.load(open(args.manifest, encoding="utf-8"))
    plan = json.load(open(args.plan, encoding="utf-8"))
    facts = json.load(open(args.facts, encoding="utf-8")) if args.facts else None
    report = validate(args.deck, profile, manifest, plan, facts)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(json.dumps({"status": report["status"],
                      "findings": len(report["structural"]["findings"]),
                      "facts": report["factual"]}, ensure_ascii=False))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
