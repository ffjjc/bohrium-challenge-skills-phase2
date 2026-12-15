"""Native deck generation on a real template.

Slides are built on the template's own layouts and placeholders. Text stays
editable, figures are the original source images, tables and charts are native
Office objects built from source data. No full-page image is ever used as a
slide.
"""
from __future__ import annotations

import copy
import json
import os
import re

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

import omml

BODY_SIZES = {1: 26, 2: 24, 3: 22, 4: 20, 5: 18, 6: 17}
MIN_BODY_AREA_RATIO = 0.05
EMU_PER_PT = 12700.0
LINE_FACTOR = 1.22
AVG_CHAR_EM = 0.52


def _choose_font_size(texts, box_w_emu, box_h_emu, max_pt, min_pt=10.0, spacing_pt=8.0):
    """Largest point size at which the estimated wrapped height fits the box."""
    box_w_pt = max(box_w_emu / EMU_PER_PT, 1.0)
    box_h_pt = max(box_h_emu / EMU_PER_PT, 1.0)
    best = min_pt
    size = float(max_pt)
    while size >= min_pt:
        total = 0.0
        for t in texts:
            chars_per_line = max(box_w_pt / (AVG_CHAR_EM * size), 1.0)
            lines = max(1, int(-(-len(t) // int(chars_per_line))))
            total += lines * size * LINE_FACTOR + spacing_pt
        if total <= box_h_pt:
            best = size
            break
        size -= 1.0
    return best


def _layouts_of_master(prs, master_index):
    return prs.slide_masters[master_index].slide_layouts


def _find_layout(prs, spec):
    mi = int(spec.get("master_index") or 0)
    li = int(spec.get("layout_index") or 0)
    masters = list(prs.slide_masters)
    if mi >= len(masters):
        mi = 0
    layouts = list(_layouts_of_master(prs, mi))
    if li >= len(layouts):
        li = 0
    return layouts[li]


def _ph_by_kind(slide, kind):
    for ph in slide.placeholders:
        try:
            t = str(ph.placeholder_format.type)
        except Exception:
            continue
        key = t.split(" ")[0].split(".")[-1].upper()
        mapped = {"TITLE": "title", "CENTER_TITLE": "title", "SUBTITLE": "subtitle", "BODY": "body",
                  "OBJECT": "body", "PICTURE": "picture", "TABLE": "table", "CHART": "chart"}.get(key, "other")
        if mapped == kind:
            return ph
    return None


def _clear_text_frame(tf):
    tf.clear()
    omml.remove_math(tf._txBody)
    for p in list(tf.paragraphs)[1:]:
        p._p.getparent().remove(p._p)


def _fill_paragraph(p, text, size):
    """Write text into one paragraph, turning safe formula spans into native OMML.

    Returns the equation records created for this paragraph. The text outside a
    converted span is written as ordinary editable runs with the same size; a span
    that cannot be converted stays an ordinary run, so no character is dropped.
    """
    equations = []
    try:
        p.font.size = Pt(size)
    except Exception:
        pass
    spans = omml.find_formula_spans(text)
    if not spans:
        run = p.add_run()
        run.text = text
        run.font.size = Pt(size)
        return equations
    pos = 0
    for sp in spans:
        if sp["start"] > pos:
            run = p.add_run()
            run.text = text[pos:sp["start"]]
            run.font.size = Pt(size)
        math_el = omml.formula_to_omml(sp["text"])
        if math_el is not None:
            p._p.append(math_el)
            equations.append({"text": sp["text"], "linear": omml.linearize_omml(math_el), "kind": "native_omml"})
        else:
            run = p.add_run()
            run.text = sp["text"]
            run.font.size = Pt(size)
        pos = sp["end"]
    if pos < len(text):
        run = p.add_run()
        run.text = text[pos:]
        run.font.size = Pt(size)
    return equations


def _write_bullets(tf, bullets, base_size=None, box_w=None, box_h=None):
    _clear_text_frame(tf)
    tf.word_wrap = True
    n = max(len(bullets), 1)
    if base_size is None and box_w and box_h:
        base_size = _choose_font_size(bullets or [""], box_w, box_h, BODY_SIZES.get(n, 22), 11.0)
    size = base_size or BODY_SIZES.get(n, 16)
    first = True
    equations = []
    for b in bullets:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        eq = _fill_paragraph(p, b, size)
        for e in eq:
            e["bullet_index"] = len(equations)
            equations.append(e)
        p.level = 0
        p.space_after = Pt(8)
    return equations


def _effective_body_box(prs, body_ph, title_ph, min_ratio=0.05):
    """Content box for body content, widening a placeholder that is far too small.

    Foreign templates often carry a placeholder sized for a different page geometry.
    When its area is below min_ratio of the slide, the box is derived from the slide
    and the title instead, so the layout is still the template's but the text is not
    squeezed into a sliver.
    """
    W, H = int(prs.slide_width), int(prs.slide_height)
    bw = int(body_ph.width or 0)
    bh = int(body_ph.height or 0)
    ratio = (bw * bh) / float(W * H) if W and H else 0.0
    if ratio >= min_ratio:
        return {"left": int(body_ph.left), "top": int(body_ph.top), "width": bw, "height": bh,
                "source": "placeholder", "placeholder_area_ratio": round(ratio, 4)}
    margin_x = int(W * 0.055)
    margin_bottom = int(H * 0.07)
    if title_ph is not None and title_ph.top is not None and title_ph.height is not None:
        top = int(title_ph.top) + int(title_ph.height) + int(H * 0.04)
    else:
        top = int(H * 0.16)
    height = max(int(H * 0.25), H - margin_bottom - top)
    return {"left": margin_x, "top": top, "width": W - 2 * margin_x, "height": height,
            "source": "derived_from_slide", "placeholder_area_ratio": round(ratio, 4)}


def _content_regions(box):
    """Split the body box into a text region and a visual region (both editable)."""
    left, top, width, height = box["left"], box["top"], box["width"], box["height"]
    text_w = int(width * 0.52)
    gap = int(width * 0.03)
    return {
        "text": {"left": left, "top": top, "width": text_w, "height": height},
        "visual": {"left": left + text_w + gap, "top": top, "width": width - text_w - gap, "height": height},
    }


def _natural_size(image_path):
    from PIL import Image
    with Image.open(image_path) as im:
        return im.size


def _caption_box(slide, region, text, name, y_ratio=0.82, h_ratio=0.16, max_pt=11.0):
    top = region["top"] + int(region["height"] * y_ratio)
    height = int(region["height"] * h_ratio)
    tb = slide.shapes.add_textbox(Emu(region["left"]), Emu(top), Emu(region["width"]), Emu(height))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    r = p.add_run()
    r.text = text
    r.font.italic = True
    r.font.size = Pt(_choose_font_size([text], region["width"], height, max_pt, 7.0, 0.0))
    tb.name = name
    return tb


def _place_picture(slide, region, image_path, caption=None, caption_size=11):
    w, h = _natural_size(image_path)
    src_ar = w / float(h) if h else 1.0
    box_ar = region["width"] / float(region["height"]) if region["height"] else 1.0
    cap_h = int(region["height"] * 0.12) if caption else 0
    avail_h = region["height"] - cap_h
    if src_ar >= box_ar:
        pw = region["width"]
        ph = int(pw / src_ar)
    else:
        ph = avail_h
        pw = int(ph * src_ar)
    px = region["left"] + int((region["width"] - pw) / 2)
    py = region["top"] + int((avail_h - ph) / 2)
    pic = slide.shapes.add_picture(image_path, Emu(px), Emu(py), Emu(pw), Emu(ph))
    pic.name = "SourceFigure"
    if caption:
        cap_region = {"left": region["left"], "top": region["top"] + avail_h,
                      "width": region["width"], "height": max(cap_h, int(region["height"] * 0.16))}
        _caption_box(slide, cap_region, caption, "FigureCaption", y_ratio=0.0, h_ratio=1.0, max_pt=caption_size)
    return pic


def _add_native_table(slide, region, table_rows, caption=None):
    if not table_rows or not table_rows[0]:
        return None
    rows, cols = len(table_rows), len(table_rows[0])
    shape = slide.shapes.add_table(rows, cols, Emu(region["left"]), Emu(region["top"]),
                                   Emu(region["width"]), Emu(int(region["height"] * (0.8 if caption else 1.0))))
    tbl = shape.table
    for ri, row in enumerate(table_rows):
        for ci in range(cols):
            cell = tbl.cell(ri, ci)
            cell.text = str(row[ci]) if ci < len(row) else ""
            for p in cell.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(12 if ri else 13)
    shape.name = "SourceTable"
    if caption:
        _caption_box(slide, region, caption, "TableCaption")
    return shape


C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
SPREAD_KEYS = ("stdev", "std_dev", "stddev", "sd", "std", "stderr", "std_error", "sem",
               "error", "err", "yerr", "uncertainty")


def _spread_from_series(spec, n_points):
    """Spread values supplied with a series, if a complete numeric spread array exists.

    A spread array with any missing value is not drawn: a partial error bar would
    misstate the uncertainty of the missing point.
    """
    if not isinstance(spec, dict):
        return None
    for key in SPREAD_KEYS:
        vals = spec.get(key)
        if isinstance(vals, (list, tuple)) and vals:
            nums = [None if v is None else float(v) for v in vals]
            if len(nums) == n_points and all(v is not None and v >= 0 for v in nums):
                return {"kind": key, "values": [round(v, 12) for v in nums]}
    return None


def _errbars_xml(values):
    def numlit(vals):
        pts = "".join('<c:pt idx="%d"><c:v>%s</c:v></c:pt>' % (i, repr(float(v))) for i, v in enumerate(vals))
        return ('<c:numLit><c:formatCode>General</c:formatCode><c:ptCount val="%d"/>%s</c:numLit>'
                % (len(vals), pts))
    return ('<c:errBars xmlns:c="%s"><c:errBarType val="both"/><c:errValType val="cust"/>'
            '<c:noEndCap val="0"/><c:plus>%s</c:plus><c:minus>%s</c:minus></c:errBars>'
            % (C_NS, numlit(values), numlit(values)))


def _apply_custom_error_bars(chart, series_specs):
    """Draw native custom error bars from supplied spread values; returns series count."""
    from lxml import etree
    applied = 0
    for plot in chart.plots:
        for idx, s in enumerate(list(plot.series)):
            spec = series_specs[idx] if idx < len(series_specs) else {}
            spread = _spread_from_series(spec, len(list(s.values)))
            if not spread:
                continue
            ser_el = s._element
            for old in ser_el.findall("{%s}errBars" % C_NS):
                ser_el.remove(old)
            err = etree.fromstring(_errbars_xml(spread["values"]))
            anchor = ser_el.find("{%s}cat" % C_NS)
            if anchor is None:
                anchor = ser_el.find("{%s}val" % C_NS)
            if anchor is not None:
                anchor.addprevious(err)
            else:
                ser_el.append(err)
            applied += 1
    return applied


def _add_native_chart(slide, region, data, caption=None):
    cats = data.get("categories") or []
    series = data.get("series") or []
    if not cats or not series:
        return 0
    cd = CategoryChartData()
    cd.categories = [str(c) for c in cats]
    for s in series:
        cd.add_series(str(s.get("name") or "series"), [float(v) if v is not None else None for v in s.get("values") or []])
    ctype = XL_CHART_TYPE.COLUMN_CLUSTERED
    if data.get("chart_type") == "line":
        ctype = XL_CHART_TYPE.LINE_MARKERS
    gf = slide.shapes.add_chart(ctype, Emu(region["left"]), Emu(region["top"]),
                                Emu(region["width"]), Emu(int(region["height"] * (0.8 if caption else 1.0))), cd)
    chart = gf.chart
    chart.has_title = False
    try:
        axis_label = str(data.get("y_title") or series[0].get("name") or "").strip()
        if axis_label and re.search(r"[A-Za-z\u00b0%]", axis_label):
            chart.value_axis.has_title = True
            chart.value_axis.axis_title.text_frame.text = axis_label
            for p in chart.value_axis.axis_title.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(11)
        if data.get("x_title"):
            chart.category_axis.has_title = True
            chart.category_axis.axis_title.text_frame.text = str(data["x_title"])
    except Exception:
        pass
    if len(series) > 1:
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    drawn = 0
    try:
        drawn = _apply_custom_error_bars(chart, series)
    except Exception:
        drawn = 0
    gf.name = "SourceChart"
    if caption:
        _caption_box(slide, region, caption, "ChartCaption")
    return drawn


def generate(template_path, plan, out_path, assets=None):
    prs = Presentation(template_path)
    assets = assets or {}
    if len(prs.slides) > 0:
        # a template may carry sample slides; they are removed so the deck matches the plan exactly
        sldIdLst = prs.slides._sldIdLst
        for sldId in list(sldIdLst):
            rId = sldId.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            prs.part.drop_rel(rId)
            sldIdLst.remove(sldId)

    report = []
    for spec in plan["slides"]:
        layout = _find_layout(prs, spec.get("layout") or {})
        slide = prs.slides.add_slide(layout)
        entry = {"index": spec["index"], "role": spec.get("role"), "layout": layout.name,
                 "placeholders_filled": [], "objects_added": [], "figure": None, "warnings": [],
                 "equations": []}

        title_ph = _ph_by_kind(slide, "title")
        if title_ph is not None:
            title_text = spec.get("title") or ""
            title_ph.text_frame.text = title_text
            title_ph.text_frame.word_wrap = True
            limit = 30.0 if spec.get("role") == "title" else 26.0
            size = _choose_font_size([title_text], int(title_ph.width), int(title_ph.height), limit, 14.0, 0.0)
            for p in title_ph.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(size)
            entry["placeholders_filled"].append("title")
            entry["title_pt"] = size

        body_ph = _ph_by_kind(slide, "body")
        bullets = spec.get("bullets") or []
        fig = spec.get("figure")
        asset = assets.get((fig or {}).get("label") or "") if fig else None

        # a layout without a body placeholder must not swallow the planned content
        if body_ph is None and spec.get("role") != "title":
            fresh = {"left": int(prs.slide_width * 0.055), "top": int(prs.slide_height * 0.28),
                     "width": int(prs.slide_width * 0.89), "height": int(prs.slide_height * 0.60)}
            if bullets or asset:
                tb = slide.shapes.add_textbox(Emu(fresh["left"]), Emu(fresh["top"]),
                                              Emu(fresh["width"]), Emu(fresh["height"]))
                tb.name = "BodyText"
                tb.text_frame.word_wrap = True
                entry["equations"].extend(
                    _write_bullets(tb.text_frame, bullets, box_w=fresh["width"], box_h=fresh["height"]))
                entry["objects_added"].append("BodyText")
                entry["placeholders_filled"].append("body(fallback_textbox)")
                entry["warnings"].append(
                    "layout %r has no body placeholder; content placed in a plain text box, "
                    "which is editable but not where the template designer put the body area" % layout.name)

        if body_ph is not None:
            if spec.get("role") == "title":
                _clear_text_frame(body_ph.text_frame)
                entry["placeholders_filled"].append("body(cleared)")
            else:
                box = _effective_body_box(prs, body_ph, title_ph, MIN_BODY_AREA_RATIO)
                entry["body_box"] = box
                has_visual = bool(asset and (asset.get("image") or asset.get("table") or asset.get("data")))
                if box["source"] == "placeholder" and not has_visual:
                    # keep the template placeholder so outline/placeholder semantics survive
                    body_ph.text_frame.word_wrap = True
                    entry["equations"].extend(
                        _write_bullets(body_ph.text_frame, bullets, box_w=box["width"], box_h=box["height"]))
                    entry["placeholders_filled"].append("body")
                else:
                    regions = _content_regions(box)
                    pic_ph = _ph_by_kind(slide, "picture")
                    use_pic_ph = bool(asset and asset.get("image") and not asset.get("data")
                                      and not asset.get("table") and pic_ph is not None
                                      and box["source"] == "placeholder")
                    if use_pic_ph:
                        # template-faithful: image goes into the layout's picture placeholder
                        try:
                            pic = pic_ph.insert_picture(asset["image"])
                            pic.name = "SourceFigure"
                            entry["objects_added"].append("SourceFigure(placeholder)")
                            entry["figure"] = {"kind": "image", "path": asset["image"],
                                               "redrawable": bool((fig or {}).get("redrawable")),
                                               "via": "picture_placeholder"}
                            if bullets:
                                body_ph.text_frame.word_wrap = True
                                entry["equations"].extend(
                                    _write_bullets(body_ph.text_frame, bullets,
                                                   box_w=int(body_ph.width), box_h=int(body_ph.height)))
                                entry["placeholders_filled"].append("body")
                            cap = (fig or {}).get("caption")
                            if cap:
                                cap_top = int(pic_ph.top) + int(pic_ph.height)
                                cap_region = {"left": int(pic_ph.left), "top": cap_top,
                                              "width": int(pic_ph.width), "height": int(prs.slide_height) - cap_top - 45720}
                                if cap_region["height"] > 0:
                                    _caption_box(slide, cap_region, cap, "FigureCaption")
                        except Exception as exc:
                            entry["warnings"].append("picture_placeholder_insert_failed:%s" % exc)
                            use_pic_ph = False
                    if not use_pic_ph:
                        text_box = regions["text"] if has_visual else {"left": box["left"], "top": box["top"],
                                                                       "width": box["width"], "height": box["height"]}
                        if box["source"] == "placeholder":
                            # keep the placeholder as the text container: outline view and
                            # placeholder semantics survive, only its geometry is narrowed
                            body_ph.left = Emu(text_box["left"])
                            body_ph.top = Emu(text_box["top"])
                            body_ph.width = Emu(text_box["width"])
                            body_ph.height = Emu(text_box["height"])
                            body_ph.text_frame.word_wrap = True
                            entry["equations"].extend(
                                _write_bullets(body_ph.text_frame, bullets,
                                               box_w=text_box["width"], box_h=text_box["height"]))
                            entry["placeholders_filled"].append("body")
                            entry["body_geometry_adjusted"] = True
                        else:
                            ph_el = body_ph._element
                            if ph_el.getparent() is not None:
                                ph_el.getparent().remove(ph_el)
                            tb = slide.shapes.add_textbox(Emu(text_box["left"]), Emu(text_box["top"]),
                                                          Emu(text_box["width"]), Emu(text_box["height"]))
                            tb.name = "BodyText"
                            tb.text_frame.word_wrap = True
                            entry["equations"].extend(
                                _write_bullets(tb.text_frame, bullets, box_w=text_box["width"], box_h=text_box["height"]))
                            entry["objects_added"].append("BodyText")
                        if has_visual:
                            region = regions["visual"]
                            cap_text = (fig or {}).get("caption") or ""
                            # numeric data wins over a picture: a native chart stays editable
                            if asset.get("data"):
                                drawn = _add_native_chart(slide, region, asset["data"], caption=cap_text or None)
                                entry["objects_added"].append("SourceChart")
                                entry["figure"] = {"kind": "chart", "redrawable": True,
                                                   "error_bars_drawn": drawn}
                            elif asset.get("table"):
                                _add_native_table(slide, region, asset["table"], caption=cap_text or None)
                                entry["objects_added"].append("SourceTable")
                                entry["figure"] = {"kind": "table", "redrawable": True}
                            elif asset.get("image"):
                                _place_picture(slide, region, asset["image"], caption=cap_text or None)
                                entry["objects_added"].append("SourceFigure")
                                entry["figure"] = {"kind": "image", "path": asset["image"],
                                                   "redrawable": bool((fig or {}).get("redrawable"))}

        # secondary body placeholders (two-column layouts) stay empty but editable
        for ph in slide.placeholders:
            if ph is body_ph or ph is title_ph:
                continue
            try:
                kind = str(ph.placeholder_format.type).split(" ")[0].split(".")[-1].upper()
            except Exception:
                continue
            if kind in ("DATE", "FOOTER", "SLIDE_NUMBER"):
                continue
            if ph.has_text_frame and not ph.text_frame.text and spec.get("role") != "title":
                entry["warnings"].append("empty_secondary_placeholder:%s" % ph.name)

        if spec.get("notes"):
            notes_tf = slide.notes_slide.notes_text_frame
            notes_tf.text = spec["notes"]
            entry["objects_added"].append("SpeakerNotes")
        report.append(entry)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    prs.save(out_path)
    return {
        "schema": "scislideguard/generation-report/v1",
        "template": os.path.abspath(template_path),
        "output": os.path.abspath(out_path),
        "slide_count": len(prs.slides),
        "native_equations": sum(len(s.get("equations") or []) for s in report),
        "slides": report,
    }


def build_assets(ledger, material_paths):
    """Map figure labels to real assets, using only files supplied with the case."""
    assets = {}
    for p in material_paths or []:
        if not p or not os.path.exists(p):
            continue
        low = p.lower()
        stem = os.path.splitext(os.path.basename(p))[0]
        if low.endswith((".png", ".jpg", ".jpeg")):
            key = _asset_key_from_name(stem)
            if key:
                assets.setdefault(key, {})["image"] = os.path.abspath(p)
        elif low.endswith(".json"):
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:
                continue
            if isinstance(data, dict) and ("series" in data or "chart" in data):
                key = data.get("figure") or _asset_key_from_name(stem)
                if key:
                    payload = data.get("chart") or data
                    raw_series = payload.get("series") or data.get("series") or []
                    series_copy = []
                    top_yerr = payload.get("yerr") or payload.get("errors") or data.get("yerr") or data.get("errors")
                    for si, s in enumerate(raw_series):
                        if not isinstance(s, dict):
                            continue
                        item = dict(s)
                        n_points = len(item.get("values") or [])
                        spread = _spread_from_series(item, n_points)
                        if spread:
                            item["spread"] = spread
                        elif any(k in item for k in SPREAD_KEYS):
                            item["spread_incomplete"] = True
                        elif isinstance(top_yerr, list) and len(raw_series) == len(top_yerr) \
                                and isinstance(top_yerr[si], list) and len(top_yerr[si]) == n_points:
                            vals = [None if v is None else float(v) for v in top_yerr[si]]
                            if n_points and all(v is not None and v >= 0 for v in vals):
                                item["spread"] = {"kind": "yerr", "values": vals}
                        series_copy.append(item)
                    assets.setdefault(key, {})["data"] = {
                        "categories": payload.get("categories") or data.get("categories") or [],
                        "series": series_copy,
                        "chart_type": payload.get("chart_type") or data.get("chart_type") or "column",
                        "x_title": payload.get("x_title") or data.get("x_title"),
                        "y_title": payload.get("y_title") or data.get("y_title"),
                    }
            elif isinstance(data, dict) and isinstance(data.get("table"), list):
                key = data.get("figure") or _asset_key_from_name(stem)
                if key:
                    assets.setdefault(key, {})["table"] = data["table"]
    return assets


def _asset_key_from_name(stem):
    import re
    m = re.match(r"(?i)^(fig(?:ure)?|table|tab)[_\-\s]*([0-9]+[a-z]?)", stem)
    if not m:
        return None
    prefix = "Figure" if m.group(1).lower().startswith("fig") else "Table"
    return "%s %s" % (prefix, m.group(2))
