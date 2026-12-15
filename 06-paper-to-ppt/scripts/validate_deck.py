"""Structural and layout validation of the produced PPTX."""

import argparse
import json
import os
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from deckio import NS_A, NS_P, NS_R, Template  # noqa: E402

EMU_PT = 12700


def text_width_pt(s, size_pt):
    w = 0.0
    for ch in s:
        if ord(ch) > 0x2E80:
            w += size_pt
        elif ch in "ilj.,;:'!|":
            w += 0.28 * size_pt
        elif ch in " ":
            w += 0.3 * size_pt
        elif ch.isupper():
            w += 0.68 * size_pt
        else:
            w += 0.54 * size_pt
    return w


def est_text_height(paras, width_pt, size_pt):
    lines = 0
    for text in paras:
        if not text:
            lines += 1
            continue
        per_line = max(1, int(width_pt / max(1.0, text_width_pt("中", size_pt))))
        # wrap by measured width for latin-heavy strings
        cur, n = 0.0, 1
        for ch in text:
            cw = text_width_pt(ch, size_pt)
            if cur + cw > width_pt:
                n += 1
                cur = 0.0
            cur += cw
        lines += n
    return lines * size_pt * 1.22


def shape_rect(el):
    xfrm = el.find(".//{%s}xfrm" % NS_A)
    if xfrm is None:
        return None
    off = xfrm.find("{%s}off" % NS_A)
    ext = xfrm.find("{%s}ext" % NS_A)
    if off is None or ext is None:
        return None
    return [int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))]


def intersect(a, b):
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2]); y1 = min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return 0
    return (x1 - x0) * (y1 - y0)


def validate(pptx, template_path=None, expected_slides=None):
    issues = []
    metrics = {}
    try:
        z = zipfile.ZipFile(pptx)
    except Exception as e:
        return {"schema": "paper2deck/layout-validation/v1", "deck": os.path.abspath(pptx),
                "metrics": {"slide_count": 0, "issue_counts": {"P0": 1, "P1": 0, "P2": 0}},
                "issues": [{"level": "P0", "code": "zip_corrupt", "detail": "%s: %s" % (type(e).__name__, e)}],
                "status": "fail"}
    bad = z.testzip()
    if bad:
        issues.append({"level": "P0", "code": "zip_corrupt", "detail": bad})

    names = set(z.namelist())
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
    relmap = {r.get("Id"): r.get("Target") for r in rels}
    lst = pres.find("{%s}sldIdLst" % NS_P)
    slide_parts = []
    for sld in (lst if lst is not None else []):
        rid = sld.get("{%s}id" % NS_R)
        target = relmap.get(rid)
        if not target:
            issues.append({"level": "P0", "code": "slide_rel_missing", "detail": rid})
            continue
        slide_parts.append(os.path.normpath(os.path.join("ppt", target)).replace("\\", "/"))
    metrics["slide_count"] = len(slide_parts)
    if expected_slides is not None and len(slide_parts) != expected_slides:
        issues.append({"level": "P0", "code": "slide_count_mismatch",
                       "detail": "expected %s got %s" % (expected_slides, len(slide_parts))})

    tpl = Template(template_path) if template_path else None
    layout_ph = {}
    if tpl:
        for l in tpl.layouts:
            layout_ph[os.path.basename(l["part"])] = {str(p["idx"]): p for p in l["placeholders"]}

    sz = pres.find("{%s}sldSz" % NS_P)
    sw, sh = int(sz.get("cx")), int(sz.get("cy"))
    metrics["slide_size_emu"] = [sw, sh]

    # footer bar / decorative strip from the template master, if any
    footer_top = None
    if template_path and os.path.isfile(template_path):
        try:
            tz = zipfile.ZipFile(template_path)
            for n in tz.namelist():
                if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n):
                    mroot = ET.fromstring(tz.read(n))
                    for sp in mroot.iter("{%s}sp" % NS_P):
                        c = sp.find(".//{%s}cNvPr" % NS_P)
                        if c is not None:
                            name = c.get("name") or ""
                        r2 = shape_rect(sp)
                        if not r2:
                            continue
                        if "FOOTER" in name.upper() or ("BAR" in name.upper()) or (
                                r2[1] >= 0.85 * sh and r2[2] >= 0.8 * sw):
                            footer_top = r2[1] if footer_top is None else min(footer_top, r2[1])
        except Exception:
            footer_top = None
    metrics["footer_bar_top_emu"] = footer_top

    notes_refs = set()
    for part in slide_parts:
        if part not in names:
            issues.append({"level": "P0", "code": "slide_part_missing", "detail": part})
            continue
        root = ET.fromstring(z.read(part))
        rp = "ppt/slides/_rels/%s.rels" % os.path.basename(part)
        srels = {}
        if rp in names:
            srels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read(rp))}
        layout_target = None
        for rid, target in srels.items():
            full = os.path.normpath(os.path.join("ppt/slides", target)).replace("\\", "/")
            if "slideLayout" in full:
                layout_target = os.path.basename(full)
            if "notesSlide" in full:
                notes_refs.add(full)

        # placeholder geometry: slide -> layout -> master
        ph_rects = {}
        if tpl and layout_target:
            for pidx, ph_ in (layout_ph.get(layout_target) or {}).items():
                rect_ = ph_.get("rect")
                if not rect_:
                    for mp in tpl.master_placeholders:
                        if mp["type"] == ph_["type"] or (ph_["type"] in ("body", "obj") and mp["type"] == "body"):
                            rect_ = mp["rect"]
                            break
                if rect_:
                    ph_rects[str(pidx)] = rect_

        shapes = []
        sid = 0
        for sp in root.iter("{%s}sp" % NS_P):
            sid += 1
            ph = sp.find(".//{%s}nvPr/{%s}ph" % (NS_P, NS_P))
            rect = shape_rect(sp)
            if rect is None and ph is not None and ph_rects:
                rect = ph_rects.get(str(ph.get("idx")))
                if rect is None:
                    typ_ = ph.get("type", "title")
                    for mp in (tpl.master_placeholders if tpl else []):
                        if mp["type"] == typ_:
                            rect = mp["rect"]
                            break
            tx = sp.find("{%s}txBody" % NS_P)
            texts, sizes = [], []
            if tx is not None:
                for p in tx.findall("{%s}p" % NS_A):
                    t = "".join(x.text or "" for x in p.iter("{%s}t" % NS_A))
                    texts.append(t)
                    for rpr in p.iter("{%s}rPr" % NS_A):
                        if rpr.get("sz"):
                            sizes.append(int(rpr.get("sz")) / 100.0)
            kind = "placeholder" if ph is not None else "textbox"
            shapes.append({"kind": kind, "ph": ph, "rect": rect, "texts": texts,
                           "size": max(sizes) if sizes else None})
            if ph is not None and layout_target and layout_target in layout_ph:
                idx = ph.get("idx")
                typ = ph.get("type", "body")
                if typ not in ("title", "ctrTitle") and idx is not None and str(idx) not in layout_ph[layout_target]:
                    issues.append({"level": "P1", "code": "placeholder_idx_not_in_layout",
                                   "detail": "%s idx=%s type=%s" % (os.path.basename(part), idx, typ)})
            if rect:
                if rect[0] < -10000 or rect[1] < -10000 or rect[0] + rect[2] > sw + 10000 or rect[1] + rect[3] > sh + 10000:
                    issues.append({"level": "P1", "code": "shape_out_of_bounds",
                                   "detail": "%s %s" % (os.path.basename(part), rect)})
                if footer_top and rect[1] + rect[3] > footer_top + 0.004 * sh:
                    issues.append({"level": "P1", "code": "footer_overlap",
                                   "detail": "%s bottom=%d footer_top=%d" % (os.path.basename(part), rect[1] + rect[3], footer_top)})
                if kind == "textbox" and texts and sizes:
                    wpt = rect[2] / EMU_PT - 14
                    hpt = rect[3] / EMU_PT - 9
                    need = est_text_height(texts, wpt, max(sizes))
                    if need > hpt * 1.05:
                        issues.append({"level": "P2", "code": "text_overflow_estimated",
                                       "detail": "%s need=%.0fpt box=%.0fpt" % (os.path.basename(part), need, hpt)})

        for pic in root.iter("{%s}pic" % NS_P):
            blip = pic.find(".//{%s}blip" % NS_A)
            rid = blip.get("{%s}embed" % NS_R) if blip is not None else None
            target = srels.get(rid)
            rect = shape_rect(pic)
            if not target:
                issues.append({"level": "P0", "code": "image_rel_missing", "detail": os.path.basename(part)})
                continue
            full = os.path.normpath(os.path.join("ppt/slides", target)).replace("\\", "/")
            if full not in names:
                issues.append({"level": "P0", "code": "image_part_missing", "detail": full})
                continue
            try:
                from PIL import Image
                import io
                im = Image.open(io.BytesIO(z.read(full)))
                if rect:
                    ar_img = im.width / im.height
                    ar_box = rect[2] / rect[3]
                    if abs(ar_img - ar_box) / ar_img > 0.02:
                        issues.append({"level": "P1", "code": "image_aspect_changed",
                                       "detail": "%s img=%.3f box=%.3f" % (os.path.basename(part), ar_img, ar_box)})
            except Exception as e:
                issues.append({"level": "P2", "code": "image_unreadable", "detail": str(e)})

        # native tables / charts: geometry participates in footer and overlap checks
        table_rects = []
        for gf in root.iter("{%s}graphicFrame" % NS_P):
            gx = gf.find("{%s}xfrm" % NS_P)
            grect = None
            if gx is not None:
                off = gx.find("{%s}off" % NS_A)
                ext = gx.find("{%s}ext" % NS_A)
                if off is not None and ext is not None:
                    grect = [int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))]
            if grect:
                if footer_top and grect[1] + grect[3] > footer_top + 0.004 * sh:
                    issues.append({"level": "P1", "code": "footer_overlap",
                                   "detail": "%s table bottom=%d footer_top=%d" % (os.path.basename(part), grect[1] + grect[3], footer_top)})
                table_rects.append(grect)

        # overlap among text-bearing shapes and pictures
        boxes = []
        for s2 in shapes:
            if s2["rect"] and s2["texts"]:
                boxes.append(("text", s2["rect"]))
        for tr in table_rects:
            boxes.append(("table", tr))
        for pic in root.iter("{%s}pic" % NS_P):
            r2 = shape_rect(pic)
            if r2:
                boxes.append(("picture", r2))
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i][1], boxes[j][1]
                inter = intersect(a, b)
                if inter <= 0:
                    continue
                smaller = min(a[2] * a[3], b[2] * b[3])
                if smaller and inter / smaller > 0.15:
                    issues.append({"level": "P1", "code": "overlap",
                                   "detail": "%s %s/%s ratio=%.2f" % (os.path.basename(part), boxes[i][0], boxes[j][0], inter / smaller)})

    metrics["notes_slides"] = len(notes_refs)
    for n in notes_refs:
        if n not in names:
            issues.append({"level": "P0", "code": "notes_part_missing", "detail": n})
    # orphan note parts: a notesSlide part that no slide references means the
    # real slide->notes relationship was removed while the part stayed behind.
    orphan_notes = sorted(n for n in names
                          if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n) and n not in notes_refs)
    metrics["orphan_notes_parts"] = len(orphan_notes)
    for n in orphan_notes:
        issues.append({"level": "P0", "code": "orphan_notes_part",
                       "detail": "%s is not referenced by any slide" % n})
    level_count = {"P0": 0, "P1": 0, "P2": 0}
    for i in issues:
        level_count[i["level"]] = level_count.get(i["level"], 0) + 1
    metrics["issue_counts"] = level_count
    return {"schema": "paper2deck/layout-validation/v1", "deck": os.path.abspath(pptx),
            "metrics": metrics, "issues": issues,
            "status": "pass" if level_count["P0"] == 0 else "fail"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--template", default=None)
    ap.add_argument("--expected-slides", type=int, default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    res = validate(args.pptx, args.template, args.expected_slides)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps({"status": res["status"], "slides": res["metrics"]["slide_count"],
                      "issues": res["metrics"]["issue_counts"]}, ensure_ascii=False))
    sys.exit(0 if res["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
