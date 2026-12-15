"""Build the deck from a slide plan on top of the real template."""

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from deckio import Builder, Template, read_slide_texts, read_notes, NS_A, NS_P  # noqa: E402

EMU_IN = 914400


def structured_notes(s, base=None):
    """Speaker notes: explanation, transition, key terms, limits and timing."""
    parts = []
    if s.get("core_message"):
        parts.append(str(s.get("core_message")))
    core = s.get("notes") or base
    if core:
        parts.append(str(core))
    if s.get("explanation"):
        parts.append("讲解: " + str(s.get("explanation")))
    if s.get("transition"):
        parts.append("过渡: " + str(s.get("transition")))
    kt = s.get("key_terms")
    if kt:
        parts.append("关键术语: " + ("；".join(kt) if isinstance(kt, list) else str(kt)))
    if s.get("uncertainty"):
        parts.append("边界/不确定: " + str(s.get("uncertainty")))
    if s.get("speaking_seconds"):
        parts.append("建议讲解时间: %ss" % s.get("speaking_seconds"))
    return "\n".join(parts) if parts else None


def fit(box, img_w, img_h, pad=0.96):
    """Fit an image inside a box (EMU), preserving aspect ratio, centred."""
    x, y, cx, cy = box
    scale = min(cx * pad / img_w, cy * pad / img_h)
    w, h = int(img_w * scale), int(img_h * scale)
    return {"x": x + (cx - w) // 2, "y": y + (cy - h) // 2, "cx": w, "cy": h}


def eff_rect(t, ph):
    """Resolve a placeholder rectangle through the master when the layout
    leaves the geometry to inheritance."""
    if ph is None:
        return None
    rect = ph.get("rect")
    if rect:
        return rect
    for mp in t.master_placeholders:
        if mp["type"] == ph["type"] or (ph["type"] in ("body", "obj") and mp["type"] == "body"):
            return mp.get("rect")
    return None


def footer_top(t):
    """Top of a footer bar / bottom strip declared by the template master."""
    import zipfile
    from xml.etree import ElementTree as ET
    try:
        z = zipfile.ZipFile(t.path)
    except Exception:
        return None
    top = None
    for n in z.namelist():
        if not re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n):
            continue
        root = ET.fromstring(z.read(n))
        for sp in root.iter("{%s}sp" % NS_P):
            c = sp.find(".//{%s}cNvPr" % NS_P)
            name = (c.get("name") if c is not None else "") or ""
            xf = sp.find(".//{%s}xfrm" % NS_A)
            if xf is None:
                continue
            off, ext = xf.find("{%s}off" % NS_A), xf.find("{%s}ext" % NS_A)
            if off is None or ext is None:
                continue
            x, y, cx, cy = int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))
            if "FOOTER" in name.upper() or "BAR" in name.upper() or (y >= 0.85 * t.cy and cx >= 0.8 * t.cx):
                top = y if top is None else min(top, y)
    return top


def pick_text_layout(t):
    cands = []
    for l in t.layouts:
        bodies = [p for p in l["placeholders"] if p["type"] in ("body", "obj")]
        title = [p for p in l["placeholders"] if p["type"] in ("title", "ctrTitle")]
        if len(bodies) == 1 and title:
            r = eff_rect(t, bodies[0])
            area = r[2] * r[3] if r else 0
            # linear title above the body preferred; body area decides
            cands.append((-area, len(l["placeholders"]), l))
    return sorted(cands, key=lambda c: (c[0], c[1]))[0][2] if cands else t.pick_layout()


def pick_image_layout(t):
    cands = [l for l in t.layouts if len(t.bodies(l)) == 2 and t.placeholder(l, "title")]
    if not cands:
        return None
    return max(cands, key=lambda l: t.bodies(l)[0]["rect"][2] * t.bodies(l)[0]["rect"][3])


def pick_title_layout(t):
    for l in t.layouts:
        types = [p["type"] for p in l["placeholders"]]
        if "ctrTitle" in types:
            return l
    return t.layouts[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default=None)
    args = ap.parse_args()
    plan = json.load(open(args.plan, encoding="utf-8"))
    tpl = plan["template"]
    mode = plan.get("mode", "new")
    b = Builder(tpl, mode="edit" if mode == "edit" else "new")
    t = b.tpl

    # 1) edit existing slides first (keeps their identity)
    for ed in plan.get("edit_existing", []):
        b.replace_slide_text(ed["slide"] - 1, title=ed.get("title"), body_lines=ed.get("body"))
        b.add_notes_to_slide(ed["slide"] - 1,
                             structured_notes(ed) or "本页已按新证据改写；数值以原文为准。")

    # 1b) preserved slides get an explicit note when they have none, so the
    # deck-level notes coverage reflects what was and was not rewritten.
    if mode == "edit":
        rewritten = {e["slide"] - 1 for e in plan.get("edit_existing", [])}
        for i in range(len(t.existing_slides)):
            if i in rewritten:
                continue
            b.add_notes_to_slide(i, "保留自原稿，本次未改写；如需更新请核对原文。")

    # 2) append new slides
    built = []
    inserted = 0
    for s in plan.get("slides", []):
        ins = s.get("insert_at")
        if isinstance(ins, int):
            ins = ins + inserted
            inserted += 1
        role = s.get("role", "content")
        notes = structured_notes(s)
        if role == "title":
            lay = pick_title_layout(t)
            b.add_slide(lay, title=s.get("title"), subtitle=s.get("subtitle"), notes=notes,
                        title_size=s.get("title_size", 32), insert_at=ins)
            built.append({"slide": s.get("slide_no"), "layout": lay["name"], "role": role})
            continue
        if s.get("image"):
            lay = pick_image_layout(t)
            if lay is None:
                lay = pick_text_layout(t)
                bullets = s.get("bullets")
                box = [int(t.cx * 0.05), int(t.cy * 0.72), int(t.cx * 0.9), int(t.cy * 0.22)]
                tb = {"box": box, "paragraphs": [(x, 0) for x in bullets or []], "size": s.get("body_size", 16)} if bullets else None
                from PIL import Image
                w, h = Image.open(s["image"]).size
                ib = fit([int(t.cx * 0.05), int(t.cy * 0.16), int(t.cx * 0.9), int(t.cy * 0.52)], w, h)
                b.add_slide(lay, title=s.get("title"), image=dict(path=s["image"], **ib),
                            textbox=tb, notes=notes, title_size=s.get("title_size", 26), insert_at=ins)
            else:
                bodies = t.bodies(lay)
                big, small = bodies[0], bodies[-1]
                bullets = s.get("bullets") or []
                from PIL import Image
                w, h = Image.open(s["image"]).size
                ib = fit(big["rect"], w, h)
                b.add_slide(lay, title=s.get("title"), bullets=bullets, body_ph=small,
                            image=dict(path=s["image"], **ib), notes=notes,
                            body_size=s.get("body_size", 16), title_size=s.get("title_size", 26),
                            insert_at=ins)
            built.append({"slide": s.get("slide_no"), "layout": lay["name"], "role": "image"})
            continue
        if s.get("table"):
            lay = pick_text_layout(t)
            body = t.placeholder(lay, "body")
            rect = eff_rect(t, body) or [int(t.cx * .07), int(t.cy * .3), int(t.cx * .86), int(t.cy * .55)]
            rows = s["table"]["rows"]
            ncol = max(len(r) for r in rows)
            total_w = rect[2]
            widths = [int(total_w / ncol)] * ncol
            margin = int(t.cy * 0.02)
            ftop = footer_top(t)
            safe_bottom = (ftop if ftop else int(t.cy * 0.93)) - margin
            title_ph = t.placeholder(lay, "title")
            trect = eff_rect(t, title_ph)
            top = rect[1]
            if trect and trect[1] + trect[3] <= top + 10000:
                top = max(top, trect[1] + trect[3] + margin // 2)
            top = top + margin
            avail = max(1, safe_bottom - top)
            font = s["table"].get("font_size", 12)
            need_row = int((font * 1.25 + 7.2) * 12700)
            while font > 9 and avail / max(1, len(rows)) < need_row:
                font -= 1
                need_row = int((font * 1.25 + 7.2) * 12700)
            row_h = min(avail // max(1, len(rows)), max(need_row, int(t.cy * 0.07)))
            row_h = max(row_h, need_row)
            if row_h * len(rows) > avail:
                row_h = max(1, avail // max(1, len(rows)))
            tbl = {"rows": rows, "x": rect[0], "y": top,
                   "widths": widths, "row_h": row_h, "font_size": font}
            b.add_slide(lay, title=s.get("title"), table=tbl, notes=notes,
                        title_size=s.get("title_size", 26), insert_at=ins)
            built.append({"slide": s.get("slide_no"), "layout": lay["name"], "role": "table"})
            continue
        lay = pick_text_layout(t)
        b.add_slide(lay, title=s.get("title"), bullets=s.get("bullets") or [],
                    notes=notes, body_size=s.get("body_size", 18),
                    title_size=s.get("title_size", 26), insert_at=ins)
        built.append({"slide": s.get("slide_no"), "layout": lay["name"], "role": "text"})

    out = b.save(args.out)
    slides = read_slide_texts(out)
    notes = read_notes(out)
    secs = [s.get("speaking_seconds") for s in plan.get("slides", [])] + \
           [e.get("speaking_seconds") for e in plan.get("edit_existing", [])]
    secs = [x for x in secs if isinstance(x, (int, float))]
    target = plan.get("duration_minutes")
    target_s = int(target * 60) if isinstance(target, (int, float)) else None
    manifest = {
        "schema": "paper2deck/build-manifest/v1",
        "deck": os.path.abspath(out),
        "deck_sha256": __import__("hashlib").sha256(open(out, "rb").read()).hexdigest(),
        "mode": mode,
        "template": os.path.abspath(tpl),
        "slide_count": len(slides),
        "slides": [{"index": i + 1, "texts": slides[i][:12]} for i in range(len(slides))],
        "built": built,
        "notes_parts": len(notes),
        "speaking_seconds_total": sum(secs) if secs else None,
        "duration_target_seconds": target_s,
        "timing_ok": (abs(sum(secs) - target_s) <= max(30, 0.1 * target_s) if secs and target_s else None),
        "changes": b.changes,
    }
    if args.manifest:
        with open(args.manifest, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(json.dumps({"deck": out, "slides": len(slides), "notes": len(notes)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
