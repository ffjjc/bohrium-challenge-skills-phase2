"""Template profile: masters, layouts, placeholders, theme and fixed elements.

Only the standard library is used. The profile is the single source of truth for
"which layouts exist, which placeholders they own, and how large the usable area is".
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
from typing import Dict, List, Optional, Tuple

import xml.etree.ElementTree as ET

from ooxml import NS, Package, REL_TYPE, parse_emu, parse_xml, qn

PH_TYPE_ROLE = {
    "title": "title",
    "ctrTitle": "title",
    "subTitle": "subtitle",
    "body": "body",
    "obj": "body",
    "pic": "picture",
    "chart": "chart",
    "tbl": "table",
    "ftr": "footer",
    "sldNum": "slide_number",
    "dt": "date",
    "hdr": "header",
}

LAYOUT_ROLE_HINTS = [
    ("title", ["title slide", "封面", "标题幻灯片", "title page", "/title"]),
    ("section", ["section", "章节", "节标题", "section header"]),
    ("two_content", ["two content", "两栏", "双栏", "comparison", "对比"]),
    ("image", ["picture", "image", "图片", "photo", "caption", "图"]),
    ("chart", ["chart", "图表", "data"]),
    ("quote", ["quote", "引言", "引文"]),
    ("blank", ["blank", "空白"]),
    ("content", ["content", "标题和内容", "正文", "text", "bullet"]),
]


def _xfrm(element: ET.Element) -> Optional[Dict[str, int]]:
    xfrm = element.find("./%s" % qn("a:xfrm"))
    if xfrm is None:
        return None
    off = xfrm.find(qn("a:off"))
    ext = xfrm.find(qn("a:ext"))
    if off is None or ext is None:
        return None
    x, y = parse_emu(off.get("x")), parse_emu(off.get("y"))
    cx, cy = parse_emu(ext.get("cx")), parse_emu(ext.get("cy"))
    if None in (x, y, cx, cy):
        return None
    return {"x": x, "y": y, "cx": cx, "cy": cy}


def _shape_xfrm(shape: ET.Element) -> Optional[Dict[str, int]]:
    """Geometry for p:sp / p:grpSp, which keep a:xfrm inside their properties."""
    for path in ("p:spPr", "p:grpSpPr"):
        container = shape.find(qn(path))
        if container is not None:
            found = _xfrm(container)
            if found:
                return found
    return None


def _direct_xfrm(shape: ET.Element) -> Optional[Dict[str, int]]:
    xfrm = shape.find(qn("p:xfrm"))
    if xfrm is None:
        return None
    off = xfrm.find(qn("a:off"))
    ext = xfrm.find(qn("a:ext"))
    if off is None or ext is None:
        return None
    values = [parse_emu(off.get("x")), parse_emu(off.get("y")),
              parse_emu(ext.get("cx")), parse_emu(ext.get("cy"))]
    if any(v is None for v in values):
        return None
    return {"x": values[0], "y": values[1], "cx": values[2], "cy": values[3]}


def _body_style_pt(master_root: ET.Element) -> Optional[float]:
    """Body text size declared by the master, used to estimate overflow honestly."""
    node = master_root.find("./%s/%s/%s" % (qn("p:txStyles"), qn("p:bodyStyle"), qn("a:lvl1pPr")))
    if node is None:
        return None
    rpr = node.find(qn("a:defRPr"))
    if rpr is None:
        return None
    size = rpr.get("sz")
    if size and size.isdigit():
        return int(size) / 100.0
    return None


def _placeholder(shape: ET.Element) -> Optional[Dict[str, object]]:
    nv = None
    for tag in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr", "p:nvGrpSpPr", "p:nvCxnSpPr"):
        node = shape.find(qn(tag))
        if node is not None:
            nv = node
            break
    if nv is None:
        return None
    ph = nv.find("%s/%s" % (qn("p:nvPr"), qn("p:ph")))
    if ph is None:
        return None
    ph_type = ph.get("type", "obj")
    idx = ph.get("idx")
    vertical = False
    body_pr = shape.find("%s/%s" % (qn("p:txBody"), qn("a:bodyPr")))
    if body_pr is not None:
        vertical = (body_pr.get("vert") or "horz") not in ("horz", "")
    return {
        "type": ph_type,
        "role": PH_TYPE_ROLE.get(ph_type, "other"),
        "idx": int(idx) if idx is not None and idx.isdigit() else None,
        "vertical_text": vertical,
    }


def _shape_name(shape: ET.Element) -> str:
    for tag in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr", "p:nvGrpSpPr", "p:nvCxnSpPr"):
        node = shape.find(qn(tag))
        if node is not None:
            c = node.find(qn("p:cNvPr"))
            if c is not None:
                return c.get("name", "")
    return ""


def _iter_shapes(container: ET.Element):
    for child in list(container):
        name = child.tag
        if name == qn("p:sp") or name == qn("p:pic") or name == qn("p:graphicFrame") \
                or name == qn("p:grpSp") or name == qn("p:cxnSp"):
            yield child


def _sp_tree(root: ET.Element) -> Optional[ET.Element]:
    c_sld = root.find(qn("p:cSld"))
    if c_sld is None:
        return None
    return c_sld.find(qn("p:spTree"))


def _load_shapes(part: str, pkg: Package):
    root = parse_xml(pkg.read(part))
    tree = _sp_tree(root)
    if tree is None:
        return []
    return list(_iter_shapes(tree))


def _theme_info(pkg: Package, theme_part: str) -> Dict[str, object]:
    root = parse_xml(pkg.read(theme_part))
    fonts = {}
    for name in ("majorFont", "minorFont"):
        node = root.find(".//%s/%s" % (qn("a:fontScheme"), qn("a:" + name)))
        if node is None:
            continue
        entry = {}
        latin = node.find(qn("a:latin"))
        ea = node.find(qn("a:ea"))
        cs = node.find(qn("a:cs"))
        entry["latin"] = latin.get("typeface") if latin is not None else None
        entry["ea"] = ea.get("typeface") if ea is not None else None
        entry["cs"] = cs.get("typeface") if cs is not None else None
        entry["scripts"] = [
            {"script": f.get("script"), "typeface": f.get("typeface")}
            for f in node.findall(qn("a:font")) if f.get("typeface")
        ][:12]
        fonts[name] = entry
    colors = {}
    scheme = root.find(".//%s/%s" % (qn("a:clrScheme"), qn("a:clrScheme")))
    if scheme is None:
        scheme = root.find(".//%s" % qn("a:clrScheme"))
    if scheme is not None:
        for child in list(scheme):
            label = child.tag.split("}")[-1]
            value = None
            srgb = child.find(qn("a:srgbClr"))
            sys = child.find(qn("a:sysClr"))
            if srgb is not None:
                value = srgb.get("val")
            elif sys is not None:
                value = sys.get("lastClr") or sys.get("val")
            colors[label] = value
    return {"part": theme_part, "fonts": fonts, "colors": colors,
            "name": (root.get("name") or "")}


def _layout_role(name: str, layout_type: str) -> str:
    haystack = (name or "").lower()
    for role, keys in LAYOUT_ROLE_HINTS:
        for key in keys:
            if key in haystack:
                return role
    if layout_type in ("title", "blank"):
        return layout_type
    return "content"


def build_profile(template_path: str, work_dir: Optional[str] = None) -> Dict[str, object]:
    pkg = Package(template_path)
    pres_rels = pkg.rels("")
    presentation_part = None
    for rel in pres_rels:
        if rel["type"].endswith("/officeDocument"):
            presentation_part = pkg.resolve("", rel["target"])
    if presentation_part is None:
        raise ValueError("no officeDocument relationship in package root")

    pres = parse_xml(pkg.read(presentation_part))
    size = pres.find(qn("p:sldSz"))
    slide_w = parse_emu(size.get("cx")) if size is not None else 9144000
    slide_h = parse_emu(size.get("cy")) if size is not None else 6858000
    if not slide_w or not slide_h:
        slide_w, slide_h = 9144000, 6858000

    masters = []
    master_parts = pkg.related(presentation_part, REL_TYPE["slideMaster"])
    if not master_parts:
        master_parts = [r for r in pkg.related(presentation_part, REL_TYPE["slideMaster"])]

    for master_part in master_parts:
        master_theme = None
        for rel in pkg.rels(master_part):
            if rel["type"].endswith("/theme"):
                master_theme = pkg.resolve(master_part, rel["target"])
        master_shapes = _load_shapes(master_part, pkg)
        master_root = parse_xml(pkg.read(master_part))
        master_body_pt = _body_style_pt(master_root)
        master_ph = {}
        fixed = []
        for shape in master_shapes:
            ph = _placeholder(shape)
            geom = _direct_xfrm(shape) or _shape_xfrm(shape)
            name = _shape_name(shape)
            if ph:
                master_ph[ph["idx"] if ph["idx"] is not None else -1] = {
                    "type": ph["type"], "role": ph["role"], "geom": geom, "name": name}
            elif shape.tag in (qn("p:pic"),) or "logo" in name.lower() or "brand" in name.lower():
                fixed.append({"name": name, "kind": "picture" if shape.tag == qn("p:pic") else "shape",
                              "geom": geom})
        layouts = []
        for rel in pkg.rels(master_part):
            if not rel["type"].endswith("/slideLayout"):
                continue
            layout_part = pkg.resolve(master_part, rel["target"])
            layout_root = parse_xml(pkg.read(layout_part))
            c_sld = layout_root.find(qn("p:cSld"))
            name = c_sld.get("name") if c_sld is not None else posixpath.basename(layout_part)
            layout_type = layout_root.get("type", "")
            placeholders = []
            for shape in _load_shapes(layout_part, pkg):
                ph = _placeholder(shape)
                if not ph:
                    continue
                geom = _direct_xfrm(shape) or _shape_xfrm(shape)
                inherited = False
                if geom is None:
                    parent = master_ph.get(ph["idx"] if ph["idx"] is not None else -1)
                    if parent and parent.get("geom"):
                        geom = parent["geom"]
                        inherited = True
                placeholders.append({
                    "idx": ph["idx"], "type": ph["type"], "role": ph["role"],
                    "vertical_text": ph.get("vertical_text", False),
                    "geom": geom, "inherited_from_master": inherited,
                    "name": _shape_name(shape),
                })
            body = next((p for p in placeholders if p["role"] == "body" and p["geom"]), None)
            if body is None:
                body = next((p for p in placeholders if p["geom"] and p["role"] in ("picture", "chart", "table")), None)
            content_area = None
            # the content area is the union of every body-like slot: a two-column layout
            # must report both columns, not only the left one
            slots = [p["geom"] for p in placeholders
                     if p["role"] in ("body", "picture", "chart", "table") and p.get("geom")]
            if slots:
                x0 = min(s["x"] for s in slots)
                y0 = min(s["y"] for s in slots)
                x1 = max(s["x"] + s["cx"] for s in slots)
                y1 = max(s["y"] + s["cy"] for s in slots)
                content_area = {"x": x0, "y": y0, "cx": max(1, x1 - x0), "cy": max(1, y1 - y0)}
            elif body and body["geom"]:
                content_area = dict(body["geom"])
            else:
                for idx, parent in master_ph.items():
                    if parent["role"] == "body" and parent.get("geom"):
                        content_area = dict(parent["geom"])
                        break
            if content_area is None:
                content_area = {"x": int(slide_w * 0.06), "y": int(slide_h * 0.16),
                                "cx": int(slide_w * 0.88), "cy": int(slide_h * 0.74)}
            layouts.append({
                "part": layout_part,
                "name": name,
                "type": layout_type or "cust",
                "role": _layout_role(name, layout_type),
                "placeholders": placeholders,
                "content_area": content_area,
                "body_font_pt": master_body_pt,
                "sha256": hashlib.sha256(pkg.read(layout_part)).hexdigest().upper(),
                "has_picture_placeholder": any(p["role"] == "picture" for p in placeholders),
                "placeholder_count": len(placeholders),
            })
        masters.append({
            "part": master_part,
            "theme": master_theme,
            "theme_info": _theme_info(pkg, master_theme) if master_theme else None,
            "placeholders": [dict(idx=k, **v) for k, v in master_ph.items()],
            "fixed_elements": fixed,
            "layouts": layouts,
        })

    fonts = set()
    for master in masters:
        info = master.get("theme_info") or {}
        for kind in ("majorFont", "minorFont"):
            entry = (info.get("fonts") or {}).get(kind) or {}
            for key in ("latin", "ea", "cs"):
                if entry.get(key):
                    fonts.add(entry[key])

    profile = {
        "template": {
            "path": os.path.abspath(template_path),
            "presentation_part": presentation_part,
            "slide_width_emu": slide_w,
            "slide_height_emu": slide_h,
            "aspect": round(slide_w / slide_h, 4),
            "master_count": len(masters),
            "layout_count": sum(len(m["layouts"]) for m in masters),
            "theme_fonts": sorted(fonts),
        },
        "masters": masters,
        "diagnostics": {
            "multi_master": len(masters) > 1,
            "part_names": [m["part"] for m in masters],
            "non_contiguous_idx": any(
                p["idx"] is not None and p["idx"] > 10
                for m in masters for l in m["layouts"] for p in l["placeholders"]),
        },
    }
    return profile


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Build a template profile from a pptx/potx package")
    parser.add_argument("template")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    profile = build_profile(args.template)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(profile, handle, ensure_ascii=False, indent=2)
    print(json.dumps({
        "masters": profile["template"]["master_count"],
        "layouts": profile["template"]["layout_count"],
        "aspect": profile["template"]["aspect"],
        "theme_fonts": profile["template"]["theme_fonts"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
