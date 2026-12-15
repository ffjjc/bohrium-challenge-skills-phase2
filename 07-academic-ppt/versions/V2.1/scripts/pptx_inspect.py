"""Template and deck inspection.

Produces the template inventory, the object index and semantic fingerprints used
by planning, editing, diffing and scope validation. Layout order is recorded as
observed and never assumed to follow a conventional sequence.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile

from lxml import etree
from pptx import Presentation
from pptx.util import Emu

import omml

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
STRUCTURAL_PARTS = ("ppt/presentation.xml", "ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/",
                    "ppt/notesMasters/")


def _structural_parts(path):
    """Canonical-XML hashes of the deck's structural parts (masters, layouts, theme, notes master).

    Slide content is compared semantically in the object index; these parts must not
    change during a targeted edit, so they are hashed separately for the scope check.
    """
    out = {}
    try:
        with zipfile.ZipFile(path) as zf:
            for name in sorted(zf.namelist()):
                if not name.endswith(".xml"):
                    continue
                if not any(name == p or (p.endswith("/") and name.startswith(p)) for p in STRUCTURAL_PARTS):
                    continue
                raw = zf.read(name)
                try:
                    root = etree.fromstring(raw)
                    raw = etree.tostring(root, method="c14n")
                except Exception:
                    pass
                out[name] = sha_bytes(raw)
    except Exception:
        pass
    return out

PH_KIND = {
    "TITLE": "title", "CENTER_TITLE": "title", "SUBTITLE": "subtitle", "BODY": "body",
    "OBJECT": "body", "PICTURE": "picture", "TABLE": "table", "CHART": "chart",
    "DATE": "date", "FOOTER": "footer", "SLIDE_NUMBER": "number", "HEADER": "header",
    "MEDIA_CLIP": "media", "ORG_CHART": "diagram", "NOTES": "notes", "VERTICAL_TITLE": "title",
    "VERTICAL_BODY": "body", "VERTICAL_OBJECT": "body",
}


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ph_kind(ph):
    try:
        t = str(ph.placeholder_format.type)
    except Exception:
        t = "NONE"
    key = t.split(" ")[0].split(".")[-1].upper()
    return PH_KIND.get(key, "other"), key


def _part_xml_hash(part):
    try:
        blob = part.blob
    except Exception:
        return None
    return sha_bytes(blob)


def _theme_summary(prs):
    out = []
    for i, master in enumerate(prs.slide_masters):
        try:
            theme_part = master.part.part_related_by(
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme")
        except Exception:
            out.append({"index": i, "theme": None})
            continue
        root = etree.fromstring(theme_part.blob)
        major = root.find(".//a:themeElements/a:fontScheme/a:majorFont/a:latin", NS)
        minor = root.find(".//a:themeElements/a:fontScheme/a:minorFont/a:latin", NS)
        ea_major = root.find(".//a:themeElements/a:fontScheme/a:majorFont/a:ea", NS)
        colors = {}
        for c in root.findall(".//a:themeElements/a:clrScheme/*", NS):
            child = c[0] if len(c) else None
            if child is None:
                continue
            colors[c.tag.split("}")[-1]] = child.get("val") or child.get("lastClr")
        name = root.get("name")
        out.append({
            "index": i,
            "name": name,
            "major_font": major.get("typeface") if major is not None else None,
            "minor_font": minor.get("typeface") if minor is not None else None,
            "east_asian_major": ea_major.get("typeface") if ea_major is not None else None,
            "colors": colors,
            "theme_sha256": _part_xml_hash(theme_part),
        })
    return out


def _placeholder_record(ph):
    kind, raw = _ph_kind(ph)
    rec = {
        "name": ph.name,
        "idx": None,
        "type_raw": raw,
        "kind": kind,
        "left": int(ph.left) if ph.left is not None else None,
        "top": int(ph.top) if ph.top is not None else None,
        "width": int(ph.width) if ph.width is not None else None,
        "height": int(ph.height) if ph.height is not None else None,
    }
    try:
        rec["idx"] = int(ph.placeholder_format.idx)
    except Exception:
        pass
    return rec


def inspect_template(path):
    prs = Presentation(path)
    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)
    area = float(slide_w) * float(slide_h)
    masters = []
    layouts = []
    for mi, master in enumerate(prs.slide_masters):
        m = {
            "index": mi,
            "name": getattr(master, "name", None),
            "xml_sha256": _part_xml_hash(master.part),
            "placeholders": [_placeholder_record(p) for p in master.placeholders],
            "layout_count": len(master.slide_layouts),
        }
        masters.append(m)
        for li, layout in enumerate(master.slide_layouts):
            phs = [_placeholder_record(p) for p in layout.placeholders]
            body = [p for p in phs if p["kind"] == "body" and p["width"] and p["height"]]
            body_ratio = (sum(float(p["width"]) * float(p["height"]) for p in body) / area) if area else 0.0
            layouts.append({
                "global_order": len(layouts),
                "master_index": mi,
                "layout_index": li,
                "name": layout.name,
                "xml_sha256": _part_xml_hash(layout.part),
                "placeholders": phs,
                "kinds": sorted({p["kind"] for p in phs}),
                "body_area_ratio": round(body_ratio, 4),
                "content_box": _content_box(phs),
            })
    inv = {
        "schema": "scislideguard/template-inventory/v1",
        "path": os.path.abspath(path),
        "sha256": sha_file(path),
        "bytes": os.path.getsize(path),
        "slide_size": {"width_emu": slide_w, "height_emu": slide_h,
                       "width_in": round(slide_w / 914400.0, 3), "height_in": round(slide_h / 914400.0, 3),
                       "aspect": round(slide_w / float(slide_h), 4),
                       "is_16_9": abs(slide_w / float(slide_h) - 16 / 9.0) < 0.01},
        "master_count": len(masters),
        "layout_count": len(layouts),
        "masters": masters,
        "layouts": layouts,
        "themes": _theme_summary(prs),
        "notes_master_present": getattr(prs, "notes_master", None) is not None,
        "declared_slide_count": len(prs.slides),
    }
    inv["template_fingerprint"] = sha_bytes(
        json.dumps({
            "size": inv["slide_size"],
            "masters": [(m["xml_sha256"], m["name"]) for m in masters],
            "layouts": [(l["xml_sha256"], l["name"]) for l in layouts],
            "themes": [(t.get("theme_sha256"), t.get("name")) for t in inv["themes"]],
        }, sort_keys=True, ensure_ascii=False).encode("utf-8")
    )
    return inv


def _content_box(phs):
    bodies = [p for p in phs if p["kind"] in ("body", "picture", "table", "chart") and p["width"] and p["height"]]
    if not bodies:
        return None
    left = min(p["left"] for p in bodies)
    top = min(p["top"] for p in bodies)
    right = max(p["left"] + p["width"] for p in bodies)
    bottom = max(p["top"] + p["height"] for p in bodies)
    return {"left": left, "top": top, "width": right - left, "height": bottom - top}


def _iter_runs(text_frame):
    out = []
    for pi, para in enumerate(text_frame.paragraphs):
        for ri, run in enumerate(para.runs):
            out.append({
                "para": pi,
                "run": ri,
                "text": run.text,
                "bold": run.font.bold,
                "italic": run.font.italic,
                "size_pt": run.font.size.pt if run.font.size is not None else None,
                "name": run.font.name,
                "color": (str(run.font.color.rgb) if run.font.color and run.font.color.type is not None and str(run.font.color.type).startswith("RGB") else None),
            })
        if not para.runs:
            out.append({"para": pi, "run": None, "text": para.text, "bold": None, "italic": None,
                        "size_pt": None, "name": None, "color": None})
    return out


def _chart_error_bar_detail(chart):
    """Per-series error-bar records: type, value type and custom plus/minus arrays."""
    detail = []
    try:
        for plot in chart.plots:
            for ser in plot.series:
                rec = {"name": ser.name, "error_bars": False}
                bars = ser._element.findall(".//{%s}errBars" % C_NS)
                if bars:
                    eb = bars[0]
                    bt = eb.find("{%s}errBarType" % C_NS)
                    vt = eb.find("{%s}errValType" % C_NS)
                    rec["error_bars"] = True
                    rec["bar_type"] = bt.get("val") if bt is not None else None
                    rec["val_type"] = vt.get("val") if vt is not None else None
                    for side in ("plus", "minus"):
                        side_el = eb.find("{%s}%s" % (C_NS, side))
                        vals = None
                        if side_el is not None:
                            lit = side_el.find("{%s}numLit" % C_NS)
                            if lit is not None:
                                vals = [None] * int((lit.find("{%s}ptCount" % C_NS).get("val")
                                                     if lit.find("{%s}ptCount" % C_NS) is not None else 0))
                                for pt in lit.findall("{%s}pt" % C_NS):
                                    try:
                                        vals[int(pt.get("idx"))] = float(pt.find("{%s}v" % C_NS).text)
                                    except Exception:
                                        pass
                            else:
                                ref = side_el.find("{%s}numRef" % C_NS)
                                if ref is not None:
                                    vals = ["ref"]
                        rec[side] = vals
                detail.append(rec)
    except Exception:
        return detail
    return detail


def _chart_has_error_bars(chart):
    """True when any plotted series carries an errBars element."""
    try:
        ns = "{%s}" % C_NS
        for plot in chart.plots:
            for ser in plot.series:
                if ser._element.findall(".//%serrBars" % ns):
                    return True
    except Exception:
        return False
    return False


def _shape_record(shape, slide_index):
    rec = {
        "shape_id": shape.shape_id,
        "name": shape.name,
        "type": str(shape.shape_type),
        "is_placeholder": shape.is_placeholder,
        "left": int(shape.left) if shape.left is not None else None,
        "top": int(shape.top) if shape.top is not None else None,
        "width": int(shape.width) if shape.width is not None else None,
        "height": int(shape.height) if shape.height is not None else None,
        "rotation": float(getattr(shape, "rotation", 0.0) or 0.0),
        "z": None,
    }
    if rec["is_placeholder"]:
        try:
            rec["placeholder_idx"] = int(shape.placeholder_format.idx)
            rec["placeholder_kind"] = _ph_kind(shape)[0]
        except Exception:
            pass
    if shape.has_text_frame:
        tf = shape.text_frame
        rich_text = "\n".join(omml.paragraph_text_with_math(p._p) for p in tf.paragraphs)
        rec["text"] = rich_text
        rec["runs"] = _iter_runs(tf)
        rec["text_hash"] = sha_bytes(rich_text.encode("utf-8"))
        # run-level formatting (font, size, colour, weight) so a style-only change on any
        # object is visible to the diff, not only a text change
        rec["style_hash"] = sha_bytes(json.dumps(
            [{"p": r["para"], "r": r["run"], "b": r["bold"], "i": r["italic"], "s": r["size_pt"],
              "n": r["name"], "c": r["color"]} for r in rec["runs"]],
            sort_keys=True, ensure_ascii=False).encode("utf-8"))
        rec["autofit"] = str(getattr(tf, "auto_size", None))
        rec["word_wrap"] = getattr(tf, "word_wrap", None)
        m_els = shape._element.findall(".//%sm" % omml.A14)
        if m_els:
            rec["equations"] = [{"text": omml.linearize_omml(m),
                                 "hash": sha_bytes(etree.tostring(m, method="c14n"))} for m in m_els]
            rec["equations_hash"] = sha_bytes(json.dumps(
                [e["hash"] for e in rec["equations"]], sort_keys=True).encode("utf-8"))
    if getattr(shape, "has_table", False):
        tbl = shape.table
        grid = [[cell.text for cell in row.cells] for row in tbl.rows]
        rec["table"] = {"rows": len(tbl.rows), "cols": len(tbl.columns), "grid": grid,
                        "table_hash": sha_bytes(json.dumps(grid, ensure_ascii=False).encode("utf-8"))}
    if getattr(shape, "has_chart", False):
        ch = shape.chart
        cats, series = [], []
        try:
            plot = ch.plots[0]
            cats = [str(c) for c in plot.categories]
            for s in plot.series:
                series.append({"name": s.name, "values": [None if v is None else float(v) for v in s.values]})
        except Exception as exc:
            series.append({"error": str(exc)})
        rec["chart"] = {
            "chart_type": str(ch.chart_type),
            "categories": cats,
            "series": series,
            "has_title": bool(ch.has_title),
            "error_bars": _chart_has_error_bars(ch),
            "error_bar_detail": _chart_error_bar_detail(ch),
            "data_hash": sha_bytes(json.dumps({"c": cats, "s": series}, sort_keys=True, ensure_ascii=False).encode("utf-8")),
        }
    try:
        if shape.shape_type is not None and str(shape.shape_type).startswith("PICTURE"):
            img = shape.image
            rec["image"] = {
                "sha256": sha_bytes(img.blob),
                "bytes": len(img.blob),
                "ext": img.ext,
                "crop": {"l": round(shape.crop_left, 4), "t": round(shape.crop_top, 4),
                         "r": round(shape.crop_right, 4), "b": round(shape.crop_bottom, 4)},
                "src_px": list(img.size) if hasattr(img, "size") else None,
            }
            try:
                rec["image"]["part_name"] = str(shape.part.related_part(shape._element.blip_rId).partname)
            except Exception:
                pass
    except Exception:
        pass
    return rec


def inspect_deck(path, include_notes=True):
    prs = Presentation(path)
    slides = []
    for si, slide in enumerate(prs.slides):
        layout = slide.slide_layout
        try:
            master_name = layout.slide_master.name
            layout_name = layout.name
            layout_sha = _part_xml_hash(layout.part)
        except Exception:
            master_name, layout_name, layout_sha = None, None, None
        shapes = []
        for zi, shape in enumerate(slide.shapes):
            rec = _shape_record(shape, si)
            rec["z"] = zi
            shapes.append(rec)
        notes = ""
        if include_notes and slide.has_notes_slide:
            try:
                notes = slide.notes_slide.notes_text_frame.text
            except Exception:
                notes = ""
        slides.append({
            "index": si,
            "slide_id": slide.slide_id,
            "layout_name": layout_name,
            "master_name": master_name,
            "layout_sha256": layout_sha,
            "shapes": shapes,
            "notes": notes,
            "notes_hash": sha_bytes(notes.encode("utf-8")),
            "title_text": _slide_title(slide),
        })
    deck = {
        "schema": "scislideguard/object-index/v1",
        "path": os.path.abspath(path),
        "sha256": sha_file(path),
        "bytes": os.path.getsize(path),
        "slide_size": {"width_emu": int(prs.slide_width), "height_emu": int(prs.slide_height)},
        "slide_count": len(slides),
        "slides": slides,
        "image_parts": _image_parts(path),
        "structural_parts": _structural_parts(path),
    }
    deck["deck_fingerprint"] = sha_bytes(
        json.dumps([{ "l": s["layout_sha256"], "sh": [(x["name"], x.get("text_hash"), x.get("image", {}).get("sha256"),
                                                       x.get("chart", {}).get("data_hash"), x.get("table", {}).get("table_hash")) for x in s["shapes"]]}
                    for s in slides], sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return deck


def _slide_title(slide):
    try:
        if slide.shapes.title is not None:
            return slide.shapes.title.text_frame.text
    except Exception:
        pass
    for sh in slide.shapes:
        if sh.has_text_frame and sh.text_frame.text.strip():
            return sh.text_frame.text.strip().splitlines()[0][:120]
    return ""


def _image_parts(path):
    """Map media part -> how many slide/shape references point at it (shared-resource detection)."""
    counts = {}
    with zipfile.ZipFile(path) as zf:
        media = [n for n in zf.namelist() if n.startswith("ppt/media/")]
        rels = [n for n in zf.namelist() if n.endswith(".rels") and n.startswith("ppt/slides/")]
        targets = []
        for r in rels:
            root = etree.fromstring(zf.read(r))
            for rel in root:
                t = rel.get("Target")
                if t and "media/" in t:
                    targets.append((r, t.split("media/")[-1]))
    for media_name in media:
        counts[media_name] = sum(1 for _, t in targets if t == media_name.split("media/")[-1])
    return {"parts": counts, "shared": {k: v for k, v in counts.items() if v > 1}}


def object_path(shape_records, name_or_id):
    """Resolve a target object by name, shape_id, or 'slide:name' path."""
    hits = []
    for sh in shape_records:
        if str(sh["shape_id"]) == str(name_or_id) or sh["name"] == name_or_id:
            hits.append(sh)
    if len(hits) > 1:
        return None, "ambiguous", hits
    if not hits:
        return None, "not_found", []
    return hits[0], "resolved", hits


def fingerprint_of(path):
    prs = Presentation(path)
    parts = {}
    for name, part in [("presentation", prs.part)] + [("master%d" % i, m.part) for i, m in enumerate(prs.slide_masters)]:
        parts[name] = _part_xml_hash(part)
    theme = _theme_summary(prs)
    return {
        "sha256": sha_file(path),
        "bytes": os.path.getsize(path),
        "parts": parts,
        "themes": [t.get("theme_sha256") for t in theme],
        "slide_count": len(prs.slides),
        "slide_size": [int(prs.slide_width), int(prs.slide_height)],
    }


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Inspect a PPTX template or deck.")
    ap.add_argument("path")
    ap.add_argument("--mode", choices=("template", "deck"), default="deck")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    data = inspect_template(args.path) if args.mode == "template" else inspect_deck(args.path)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
