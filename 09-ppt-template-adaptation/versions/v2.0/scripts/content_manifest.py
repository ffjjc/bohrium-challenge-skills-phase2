"""Content manifest: object-level inventory of a source deck or a PDF material.

The manifest is what the build stage migrates from, and what validation compares
against. Every entry keeps a source reference (slide index, shape name, chart part)
so that page-level evidence can be traced back later.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from typing import Dict, List, Optional

import xml.etree.ElementTree as ET

from ooxml import NS, Package, parse_emu, parse_xml, qn

UNSUPPORTED_TYPES = {
    "diagram": "SmartArt diagram data is not migrated",
    "ole": "OLE object is not migrated",
    "media": "audio/video media is not migrated",
    "animation": "timing/animation is not migrated",
}


def _text_of(tx_body: ET.Element) -> List[Dict[str, object]]:
    paragraphs = []
    if tx_body is None:
        return paragraphs
    for para in tx_body.findall(qn("a:p")):
        runs = []
        for child in list(para):
            if child.tag == qn("a:r"):
                text_node = child.find(qn("a:t"))
                rpr = child.find(qn("a:rPr"))
                runs.append({
                    "text": text_node.text if text_node is not None and text_node.text else "",
                    "size_pt": int(rpr.get("sz")) / 100 if rpr is not None and rpr.get("sz") else None,
                    "bold": (rpr.get("b") == "1") if rpr is not None else None,
                    "italic": (rpr.get("i") == "1") if rpr is not None else None,
                    "baseline": rpr.get("baseline") if rpr is not None else None,
                    "font": (rpr.find(qn("a:latin")).get("typeface")
                             if rpr is not None and rpr.find(qn("a:latin")) is not None else None),
                })
            elif child.tag == qn("a:br"):
                runs.append({"text": "\n", "break": True})
            elif child.tag == qn("a:fld"):
                text_node = child.find(qn("a:t"))
                runs.append({"text": text_node.text if text_node is not None else "",
                             "field": child.get("type")})
        ppr = para.find(qn("a:pPr"))
        level = int(ppr.get("lvl")) if ppr is not None and ppr.get("lvl") else 0
        paragraphs.append({
            "level": level,
            "runs": runs,
            "text": "".join(r.get("text", "") for r in runs),
        })
    return paragraphs


def _shape_geom(shape: ET.Element) -> Optional[Dict[str, int]]:
    for path in ("p:spPr", "p:grpSpPr"):
        container = shape.find(qn(path))
        if container is not None:
            xfrm = container.find(qn("a:xfrm"))
            if xfrm is not None:
                off, ext = xfrm.find(qn("a:off")), xfrm.find(qn("a:ext"))
                if off is not None and ext is not None:
                    vals = [parse_emu(off.get("x")), parse_emu(off.get("y")),
                            parse_emu(ext.get("cx")), parse_emu(ext.get("cy"))]
                    if all(v is not None for v in vals):
                        return dict(zip(("x", "y", "cx", "cy"), vals))
    xfrm = shape.find(qn("p:xfrm"))
    if xfrm is not None:
        off, ext = xfrm.find(qn("a:off")), xfrm.find(qn("a:ext"))
        if off is not None and ext is not None:
            vals = [parse_emu(off.get("x")), parse_emu(off.get("y")),
                    parse_emu(ext.get("cx")), parse_emu(ext.get("cy"))]
            if all(v is not None for v in vals):
                return dict(zip(("x", "y", "cx", "cy"), vals))
    return None


def _nv(shape: ET.Element) -> Dict[str, object]:
    out = {"id": None, "name": "", "ph": None}
    for tag in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr", "p:nvGrpSpPr", "p:nvCxnSpPr"):
        node = shape.find(qn(tag))
        if node is None:
            continue
        c = node.find(qn("p:cNvPr"))
        if c is not None:
            out["id"] = c.get("id")
            out["name"] = c.get("name", "")
        ph = node.find("%s/%s" % (qn("p:nvPr"), qn("p:ph")))
        if ph is not None:
            idx = ph.get("idx")
            out["ph"] = {"type": ph.get("type", "obj"),
                         "idx": int(idx) if idx is not None and idx.isdigit() else None}
        break
    return out


def image_info(data: bytes) -> Dict[str, object]:
    out = {"width": None, "height": None, "format": None}
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        out["format"] = "png"
        if len(data) >= 24:
            out["width"] = int.from_bytes(data[16:20], "big")
            out["height"] = int.from_bytes(data[20:24], "big")
    elif data[:2] == b"\xff\xd8":
        out["format"] = "jpeg"
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                out["height"] = int.from_bytes(data[i + 5:i + 7], "big")
                out["width"] = int.from_bytes(data[i + 7:i + 9], "big")
                break
            if marker in (0xD8, 0xD9):
                i += 2
                continue
            seg = int.from_bytes(data[i + 2:i + 4], "big")
            i += 2 + seg
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        out["format"] = "gif"
        out["width"] = int.from_bytes(data[6:8], "little")
        out["height"] = int.from_bytes(data[8:10], "little")
    elif data[:4] == b"\x01\x00\x00\x00":
        out["format"] = "emf"
    elif data[:4] == b"\xd7\xcd\xc6\x9a":
        out["format"] = "wmf"
    elif data[:4] == b"%PDF":
        out["format"] = "pdf"
    return out


def _chart_summary(pkg: Package, chart_part: str) -> Dict[str, object]:
    root = parse_xml(pkg.read(chart_part))
    series = []
    for ser in root.findall(".//%s" % qn("c:ser")):
        entry = {"name": None, "categories": [], "values": [], "has_external_data": False}
        tx = ser.find("%s/%s" % (qn("c:tx"), qn("c:v")))
        if tx is not None and tx.text:
            entry["name"] = tx.text
        else:
            str_ref = ser.find(".//%s/%s/%s" % (qn("c:tx"), qn("c:strRef"), qn("c:strCache")))
            if str_ref is not None:
                pts = str_ref.findall(".//%s" % qn("c:pt"))
                if pts:
                    entry["name"] = pts[0].findtext(qn("c:v"))
        for pt in ser.findall(".//%s/%s/%s" % (qn("c:cat"), qn("c:numRef"), qn("c:numCache")) + "/" + qn("c:pt")):
            entry["categories"].append(pt.findtext(qn("c:v")))
        for pt in ser.findall(".//%s/%s/%s" % (qn("c:cat"), qn("c:strRef"), qn("c:strCache")) + "/" + qn("c:pt")):
            entry["categories"].append(pt.findtext(qn("c:v")))
        for pt in ser.findall(".//%s/%s/%s" % (qn("c:val"), qn("c:numRef"), qn("c:numCache")) + "/" + qn("c:pt")):
            entry["values"].append(pt.findtext(qn("c:v")))
        series.append(entry)
    external = root.find(".//%s" % qn("c:externalData"))
    has_external = external is not None and external.get(qn("r:id")) is not None
    embedded = []
    for rel in pkg.rels(chart_part):
        if rel["type"].endswith("/package") or rel["target"].endswith(".xlsx"):
            embedded.append(rel["target"])
    chart_type = None
    plot = root.find(".//%s" % qn("c:plotArea"))
    if plot is not None:
        for child in list(plot):
            name = child.tag.split("}")[-1]
            if name.endswith("Chart"):
                chart_type = name
                break
    return {"series": series, "has_external_data": has_external,
            "embedded_workbooks": embedded, "chart_type": chart_type,
            "series_count": len(series)}


def _table_summary(frame: ET.Element) -> Dict[str, object]:
    tbl = frame.find(".//%s" % qn("a:tbl"))
    if tbl is None:
        return {"rows": 0, "cols": 0, "cells": []}
    grid = tbl.findall("%s/%s" % (qn("a:tblGrid"), qn("a:gridCol")))
    rows = []
    for tr in tbl.findall(qn("a:tr")):
        cells = []
        for tc in tr.findall(qn("a:tc")):
            text = "".join(t.text or "" for t in tc.findall(".//%s" % qn("a:t")))
            cells.append({
                "text": text,
                "grid_span": tc.get("gridSpan"),
                "row_span": tc.get("rowSpan"),
                "h_merge": tc.get("hMerge"),
                "v_merge": tc.get("vMerge"),
            })
        rows.append({"height_emu": parse_emu(tr.get("h")), "cells": cells})
    return {"rows": len(rows), "cols": len(grid),
            "grid_widths": [parse_emu(g.get("w")) for g in grid],
            "rows_data": rows,
            "cells": [c["text"] for r in rows for c in r["cells"]]}


def _walk_shapes(container: ET.Element, pkg: Package, part: str, slide_index: int,
                 depth: int = 0) -> List[Dict[str, object]]:
    out = []
    for shape in list(container):
        tag = shape.tag
        if tag == qn("p:grpSp"):
            nv = _nv(shape)
            # child shapes live directly under p:grpSp; their coordinates are in the
            # group's child coordinate space (a:chOff/a:chExt of p:grpSpPr).
            children = _walk_shapes(shape, pkg, part, slide_index, depth + 1)
            out.append({
                "kind": "group", "name": nv["name"], "id": nv["id"], "ph": nv["ph"],
                "geom": _shape_geom(shape), "children": children,
                "source_ref": {"slide": slide_index, "shape": nv["name"]},
            })
            continue
        if tag not in (qn("p:sp"), qn("p:pic"), qn("p:graphicFrame"), qn("p:cxnSp")):
            continue
        nv = _nv(shape)
        entry = {
            "name": nv["name"], "id": nv["id"], "ph": nv["ph"],
            "geom": _shape_geom(shape),
            "source_ref": {"slide": slide_index, "shape": nv["name"]},
            "kind": "unknown", "text": "",
        }
        if tag == qn("p:sp"):
            body = shape.find(qn("p:txBody"))
            paragraphs = _text_of(body) if body is not None else []
            entry["kind"] = "text"
            entry["paragraphs"] = paragraphs
            entry["text"] = "\n".join(p["text"] for p in paragraphs)
            if nv["ph"] and nv["ph"]["type"] in ("title", "ctrTitle"):
                entry["kind"] = "title"
        elif tag == qn("p:pic"):
            blip = shape.find(".//%s" % qn("a:blip"))
            embed = blip.get(qn("r:embed")) if blip is not None else None
            src = None
            if embed:
                for rel in pkg.rels(part):
                    if rel["id"] == embed and rel.get("mode") != "External":
                        src = pkg.resolve(part, rel["target"])
            crop = shape.find(".//%s/%s" % (qn("a:blipFill"), qn("a:srcRect")))
            info = {"media_part": src, "sha256": None, "width": None, "height": None,
                    "crop": None, "missing": False}
            if src and pkg.has(src):
                data = pkg.read(src)
                info.update(image_info(data))
                info["sha256"] = hashlib.sha256(data).hexdigest().upper()
                info["bytes"] = len(data)
            else:
                info["missing"] = True
            if crop is not None:
                info["crop"] = {k: crop.get(k) for k in ("l", "t", "r", "b") if crop.get(k)}
            entry["kind"] = "picture"
            entry["picture"] = info
        elif tag == qn("p:graphicFrame"):
            uri = shape.find(".//%s" % qn("a:graphicData"))
            uri_val = uri.get("uri", "") if uri is not None else ""
            if uri_val.endswith("/table"):
                entry["kind"] = "table"
                entry["table"] = _table_summary(shape)
            elif uri_val.endswith("/chart"):
                entry["kind"] = "chart"
                chart_ref = shape.find(".//%s" % qn("c:chart"))
                chart_part = None
                if chart_ref is not None:
                    rid = chart_ref.get(qn("r:id"))
                    for rel in pkg.rels(part):
                        if rel["id"] == rid:
                            chart_part = pkg.resolve(part, rel["target"])
                entry["chart_part"] = chart_part
                entry["chart"] = _chart_summary(pkg, chart_part) if chart_part and pkg.has(chart_part) else {"missing": True}
            elif uri_val.endswith("/diagram"):
                entry["kind"] = "diagram"
                entry["unsupported"] = UNSUPPORTED_TYPES["diagram"]
            else:
                entry["kind"] = "unsupported"
                entry["unsupported"] = "graphicFrame with uri=%s" % uri_val
        elif tag == qn("p:cxnSp"):
            entry["kind"] = "connector"
        # media / ole detection inside any shape
        if shape.find(".//%s" % qn("a:videoFile")) is not None or shape.find(".//%s" % qn("a:audioFile")) is not None:
            entry["unsupported"] = UNSUPPORTED_TYPES["media"]
        if shape.find(".//%s" % qn("p:oleObj")) is not None:
            entry["unsupported"] = UNSUPPORTED_TYPES["ole"]
        out.append(entry)
    return out


def deck_manifest(path: str) -> Dict[str, object]:
    pkg = Package(path)
    pres_part = None
    for rel in pkg.rels(""):
        if rel["type"].endswith("/officeDocument"):
            pres_part = pkg.resolve("", rel["target"])
    pres = parse_xml(pkg.read(pres_part))
    sld_ids = pres.findall("%s/%s" % (qn("p:sldIdLst"), qn("p:sldId")))
    slides = []
    for order, sld in enumerate(sld_ids, start=1):
        rid = sld.get(qn("r:id"))
        target = None
        for rel in pkg.rels(pres_part):
            if rel["id"] == rid:
                target = pkg.resolve(pres_part, rel["target"])
        if target is None or not pkg.has(target):
            slides.append({"order": order, "part": target, "missing": True})
            continue
        root = parse_xml(pkg.read(target))
        tree = root.find("%s/%s" % (qn("p:cSld"), qn("p:spTree")))
        shapes = _walk_shapes(tree, pkg, target, order) if tree is not None else []
        layout_part = None
        for rel in pkg.rels(target):
            if rel["type"].endswith("/slideLayout"):
                layout_part = pkg.resolve(target, rel["target"])
        notes_text = ""
        for rel in pkg.rels(target):
            if rel["type"].endswith("/notesSlide"):
                notes_part = pkg.resolve(target, rel["target"])
                if pkg.has(notes_part):
                    notes_root = parse_xml(pkg.read(notes_part))
                    for sp in notes_root.findall(".//%s" % qn("p:sp")):
                        ph = sp.find(".//%s" % qn("p:ph"))
                        if ph is not None and ph.get("type") == "body":
                            notes_text = "".join(t.text or "" for t in sp.findall(".//%s" % qn("a:t")))
        slides.append({
            "order": order, "part": target, "layout_part": layout_part,
            "shapes": shapes, "notes": notes_text,
            "title": next((s.get("text") for s in shapes if s.get("kind") == "title"), ""),
            "counts": {
                "text": sum(1 for s in shapes if s.get("kind") in ("text", "title")),
                "picture": sum(1 for s in shapes if s.get("kind") == "picture"),
                "table": sum(1 for s in shapes if s.get("kind") == "table"),
                "chart": sum(1 for s in shapes if s.get("kind") == "chart"),
                "group": sum(1 for s in shapes if s.get("kind") == "group"),
                "unsupported": sum(1 for s in shapes if s.get("unsupported")),
            },
        })
    size = pres.find(qn("p:sldSz"))
    return {
        "source": {"path": os.path.abspath(path),
                   "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest().upper(),
                   "bytes": os.path.getsize(path)},
        "slide_width_emu": parse_emu(size.get("cx")) if size is not None else None,
        "slide_height_emu": parse_emu(size.get("cy")) if size is not None else None,
        "slide_count": len(slides),
        "slides": slides,
        "media_index": sorted({s["picture"]["media_part"] for sl in slides for s in sl["shapes"]
                               if s.get("kind") == "picture" and s.get("picture", {}).get("media_part")}),
    }


def pdf_text(path: str, timeout: int = 60) -> Dict[str, object]:
    tool = shutil.which("pdftotext") or shutil.which("pdftotext.exe")
    if not tool:
        return {"available": False, "pages": [], "reason": "pdftotext not found"}
    out_txt = path + ".txt"
    try:
        proc = subprocess.run([tool, "-layout", path, out_txt], capture_output=True, timeout=timeout)
        if proc.returncode != 0 or not os.path.exists(out_txt):
            return {"available": False, "pages": [], "reason": proc.stderr.decode("utf-8", "replace")[:400]}
        raw = open(out_txt, "r", encoding="utf-8", errors="replace").read()
        pages = raw.split("\f")
        return {"available": True, "pages": [p.strip() for p in pages if p.strip()],
                "tool": tool, "chars": len(raw)}
    finally:
        if os.path.exists(out_txt):
            os.unlink(out_txt)


def material_manifest(paths: List[str]) -> Dict[str, object]:
    entries = []
    for path in paths:
        entry = {"path": os.path.abspath(path), "bytes": os.path.getsize(path),
                 "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest().upper()}
        lowered = path.lower()
        if lowered.endswith(".pdf"):
            entry["kind"] = "pdf"
            entry["text"] = pdf_text(path)
        elif lowered.endswith((".pptx", ".potx", ".ppsx")):
            entry["kind"] = "deck"
            entry["deck"] = deck_manifest(path)
        elif lowered.endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp", ".emf", ".wmf", ".svg")):
            entry["kind"] = "image"
            entry["image"] = image_info(open(path, "rb").read())
        elif lowered.endswith((".csv", ".tsv")):
            entry["kind"] = "table"
            entry["preview"] = open(path, "r", encoding="utf-8", errors="replace").read()[:2000]
        else:
            entry["kind"] = "text"
            entry["preview"] = open(path, "r", encoding="utf-8", errors="replace").read()[:4000]
        entries.append(entry)
    return {"materials": entries}


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Build a content manifest")
    parser.add_argument("--deck")
    parser.add_argument("--materials", nargs="*", default=[])
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.deck:
        data = deck_manifest(args.deck)
    else:
        data = material_manifest(args.materials)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    summary = {"slides": data.get("slide_count"), "materials": len(data.get("materials", []))}
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
