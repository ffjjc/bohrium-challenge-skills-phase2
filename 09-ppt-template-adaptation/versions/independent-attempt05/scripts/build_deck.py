"""Build an editable deck from a real template package.

Design: the template package is the base file. Every output slide points at a real
layout of that template, so master/layout/theme inheritance happens in PowerPoint
rather than being simulated. Text that belongs in a placeholder is written as a
placeholder without geometry (inherits position and style). Native tables, charts
and pictures are copied as XML with their relationships re-mapped, so they stay
editable instead of being flattened to images.
"""
from __future__ import annotations

import copy
import hashlib
import os
import posixpath
from typing import Dict, List, Optional, Tuple

import xml.etree.ElementTree as ET

from ooxml import (CT_CHART, CT_NOTES_MASTER, CT_NOTES_SLIDE, CT_PRESENTATION,
                   CT_SLIDE, CT_THEME, CT_XLSX, NS, Package, REL_TYPE, clamp,
                   parse_emu, parse_xml, qn, serialize_xml)

R_NS = NS["r"]

BUILTIN_PH_TYPE = {
    "title": "title", "ctrTitle": "ctrTitle", "subTitle": "subTitle",
    "body": "body", "obj": "obj", "pic": "pic", "chart": "chart", "tbl": "tbl",
}


def _mk(tag: str, attrib: Optional[Dict[str, str]] = None, children=()) -> ET.Element:
    el = ET.Element(qn(tag), attrib or {})
    for child in children:
        el.append(child)
    return el


def _text_run(text: str, size_pt: Optional[float] = None) -> ET.Element:
    run = _mk("a:r")
    rpr_attrs = {}
    if size_pt:
        rpr_attrs["sz"] = str(int(round(size_pt * 100)))
    rpr = _mk("a:rPr", rpr_attrs)
    t = _mk("a:t")
    t.text = text
    run.append(rpr)
    run.append(t)
    return run


def _paragraph(text: str = "", level: int = 0, size_pt: Optional[float] = None,
               source_para: Optional[ET.Element] = None) -> ET.Element:
    p = _mk("a:p")
    if source_para is not None:
        ppr = source_para.find(qn("a:pPr"))
        if ppr is not None:
            p.append(copy.deepcopy(ppr))
        for child in list(source_para):
            if child.tag in (qn("a:r"), qn("a:br"), qn("a:fld"), qn("a:endParaRPr")):
                p.append(copy.deepcopy(child))
        return p
    ppr = _mk("a:pPr", {"lvl": str(level)}) if level else _mk("a:pPr")
    p.append(ppr)
    if text:
        p.append(_text_run(text, size_pt))
    return p


class DeckBuilder:
    def __init__(self, template_path: str, profile: Dict[str, object], policy: Dict[str, object]):
        self.template_path = template_path
        self.profile = profile
        self.policy = policy
        self.pkg = Package(template_path)
        self.presentation_part = profile["template"]["presentation_part"]
        self.slide_w = int(profile["template"]["slide_width_emu"])
        self.slide_h = int(profile["template"]["slide_height_emu"])
        self.layouts = {}
        for master in profile["masters"]:
            for layout in master["layouts"]:
                self.layouts[layout["part"]] = layout
        self.change_log: List[Dict[str, object]] = []
        self.unsupported: List[Dict[str, object]] = []
        self._media_by_hash: Dict[str, str] = {}
        self._notes_master: Optional[str] = None
        self._shape_id = 100
        self._page_area_cache: Dict[str, Dict[str, int]] = {}
        self.src_pkg: Optional[Package] = None

    def set_source(self, package: Package) -> None:
        self.src_pkg = package

    # ------------------------------------------------------------------ setup
    def prepare(self) -> None:
        self.pkg.ensure_override(self.presentation_part, CT_PRESENTATION)
        pres = parse_xml(self.pkg.read(self.presentation_part))
        sld_ids = pres.find(qn("p:sldIdLst"))
        removed = []
        if sld_ids is not None:
            for node in list(sld_ids):
                rid = node.get(qn("r:id"))
                for rel in self.pkg.rels(self.presentation_part):
                    if rel["id"] == rid:
                        target = self.pkg.resolve(self.presentation_part, rel["target"])
                        removed.append(target)
                        self._drop_slide_rels(target)
                sld_ids.remove(node)
            self.pkg.write_part(self.presentation_part, serialize_xml(pres))
            self.change_log.append({"stage": "prepare", "action": "removed_sample_slides",
                                    "count": len(removed), "parts": removed})
        for rel in self.pkg.rels(self.presentation_part):
            if rel["type"].endswith("/notesMaster"):
                self._notes_master = self.pkg.resolve(self.presentation_part, rel["target"])

    def _drop_slide_rels(self, slide_part: str) -> None:
        for rel in self.pkg.rels(self.presentation_part):
            pass
        rels = [r for r in self.pkg.rels(self.presentation_part)
                if not (r["type"].endswith("/slide") and
                        self.pkg.resolve(self.presentation_part, r["target"]) == slide_part)]
        self.pkg.set_rels(self.presentation_part, rels)
        if self.pkg.has(slide_part):
            for rel in self.pkg.rels(slide_part):
                if rel["type"].endswith("/notesSlide"):
                    notes_part = self.pkg.resolve(slide_part, rel["target"])
                    self.pkg.remove_part(notes_part)
                    self.pkg.remove_override(notes_part)
            self.pkg.remove_part(slide_part)
            self.pkg.remove_override(slide_part)

    # ------------------------------------------------------------------ helpers
    def _next_shape_id(self) -> int:
        self._shape_id += 1
        return self._shape_id

    def _layout(self, part: str) -> Dict[str, object]:
        if part not in self.layouts:
            raise KeyError("layout not found in template: %s" % part)
        return self.layouts[part]

    def _placeholder(self, layout: Dict[str, object], role: str) -> Optional[Dict[str, object]]:
        for ph in layout["placeholders"]:
            if ph["role"] == role:
                return ph
        return None

    def _body_placeholder(self, layout: Dict[str, object]) -> Optional[Dict[str, object]]:
        """The body slot that can actually hold the text: the largest one.

        Caption strips share the body role in many templates; picking the first body
        placeholder would pour bullets into a 0.7-inch strip and overflow the page.
        """
        candidates = [p for p in layout["placeholders"] if p["role"] == "body"]
        if not candidates:
            return None
        def area(ph):
            geom = ph.get("geom") or {}
            return geom.get("cx", 0) * geom.get("cy", 0)
        return max(candidates, key=area)

    def _new_slide_part(self) -> str:
        part = self.pkg.unique_name("ppt/slides/slide{}.xml")
        return part

    def _slide_skeleton(self) -> ET.Element:
        root = _mk("p:sld")
        c_sld = _mk("p:cSld")
        tree = _mk("p:spTree")
        nv = _mk("p:nvGrpSpPr")
        nv.append(_mk("p:cNvPr", {"id": "1", "name": ""}))
        nv.append(_mk("p:cNvGrpSpPr"))
        nv.append(_mk("p:nvPr"))
        tree.append(nv)
        grp = _mk("p:grpSpPr")
        xfrm = _mk("a:xfrm")
        for tag in ("a:off", "a:ext", "a:chOff", "a:chExt"):
            xfrm.append(_mk(tag, {"x": "0", "y": "0"} if tag.startswith("a:off") or tag.startswith("a:chOff")
                            else {"cx": "0", "cy": "0"}))
        grp.append(xfrm)
        tree.append(grp)
        c_sld.append(tree)
        root.append(c_sld)
        root.append(_mk("p:clrMapOvr", children=[_mk("a:masterClrMapping")]))
        return root

    def _placeholder_shape(self, ph: Dict[str, object], name: str,
                           paragraphs: List[ET.Element],
                           autofit: Optional[int] = None) -> ET.Element:
        sp = _mk("p:sp")
        nv = _mk("p:nvSpPr")
        nv.append(_mk("p:cNvPr", {"id": str(self._next_shape_id()), "name": name}))
        nv.append(_mk("p:cNvSpPr", children=[_mk("a:spLocks", {"noGrp": "1"})]))
        nv_pr = _mk("p:nvPr")
        attrs = {"type": str(ph["type"])}
        if ph.get("idx") is not None:
            attrs["idx"] = str(ph["idx"])
        nv_pr.append(_mk("p:ph", attrs))
        nv.append(nv_pr)
        sp.append(nv)
        sp.append(_mk("p:spPr"))
        body = _mk("p:txBody")
        body_pr = _mk("a:bodyPr")
        if str(ph.get("type")) in ("title", "ctrTitle"):
            # layouts often inherit wrap="none"; a long title would be clipped at one line
            body_pr.set("wrap", "square")
        if autofit:
            body_pr.append(_mk("a:normAutofit", {"fontScale": str(int(autofit))}))
        body.append(body_pr)
        body.append(_mk("a:lstStyle"))
        for para in paragraphs:
            body.append(para)
        sp.append(body)
        return sp

    def _import_media(self, path: str) -> Optional[Dict[str, object]]:
        """Copy an image file into the package and return its part and pixel size."""
        try:
            data = open(path, "rb").read()
        except OSError:
            self.unsupported.append({"kind": "figure_unreadable", "path": path})
            return None
        from content_manifest import image_info
        info = image_info(data)
        ext = posixpath.splitext(path)[1].lower() or ".png"
        target = self._unique_media_name(ext)
        self.pkg.write_part(target, data)
        self.pkg.ensure_default(ext.lstrip("."), _image_content_type(ext))
        return {"target": target, "info": info}

    def _picture_element(self, rid: str, name: str, geom: Dict[str, int]) -> ET.Element:
        pic = _mk("p:pic")
        nv = _mk("p:nvPicPr")
        nv.append(_mk("p:cNvPr", {"id": str(self._next_shape_id()), "name": name}))
        nv.append(_mk("p:cNvPicPr", children=[_mk("a:picLocks", {"noChangeAspect": "1"})]))
        nv.append(_mk("p:nvPr"))
        pic.append(nv)
        blip_fill = _mk("p:blipFill")
        blip = _mk("a:blip")
        blip.set(qn("r:embed"), rid)
        blip_fill.append(blip)
        stretch = _mk("a:stretch")
        stretch.append(_mk("a:fillRect"))
        blip_fill.append(stretch)
        pic.append(blip_fill)
        sp_pr = _mk("p:spPr")
        xfrm = _mk("a:xfrm")
        xfrm.append(_mk("a:off", {"x": str(geom["x"]), "y": str(geom["y"])}))
        xfrm.append(_mk("a:ext", {"cx": str(geom["cx"]), "cy": str(geom["cy"])}))
        sp_pr.append(xfrm)
        geom_el = _mk("a:prstGeom", {"prst": "rect"})
        geom_el.append(_mk("a:avLst"))
        sp_pr.append(geom_el)
        pic.append(sp_pr)
        return pic

    # ------------------------------------------------------------------ geometry
    def _autofit(self, spec: Dict[str, object], key: str) -> Optional[int]:
        autofit = spec.get("autofit") or {}
        if isinstance(autofit, dict):
            value = autofit.get(key)
            if value:
                return int(value)
        return None

    def _bbox(self, shapes: List[Dict[str, object]]) -> Optional[Dict[str, int]]:
        boxes = [s["geom"] for s in shapes if s.get("geom")]
        if not boxes:
            return None
        x0 = min(b["x"] for b in boxes)
        y0 = min(b["y"] for b in boxes)
        x1 = max(b["x"] + b["cx"] for b in boxes)
        y1 = max(b["y"] + b["cy"] for b in boxes)
        return {"x": x0, "y": y0, "cx": max(1, x1 - x0), "cy": max(1, y1 - y0)}

    def _map_geometry(self, geom: Dict[str, int], bbox: Dict[str, int],
                      area: Dict[str, int], scale_hint: Optional[float] = None) -> Tuple[Dict[str, int], float]:
        if bbox is None:
            return geom, 1.0
        sx = area["cx"] / bbox["cx"]
        sy = area["cy"] / bbox["cy"]
        # prefer filling the width when the resulting block still fits vertically;
        # this avoids shrinking every 4:3 page to 60% inside a 16:9 frame
        if bbox["cy"] * sx <= area["cy"] * 1.02:
            scale = sx
        else:
            scale = min(sx, sy)
        if scale_hint is not None:
            scale = min(scale, scale_hint)
        scale = clamp(scale, 0.15, 2.5)
        # centre the mapped block inside the content area
        new_cx = bbox["cx"] * scale
        new_cy = bbox["cy"] * scale
        ox = area["x"] + (area["cx"] - new_cx) / 2.0
        oy = area["y"] + (area["cy"] - new_cy) / 2.0
        mapped = {
            "x": int(round(ox + (geom["x"] - bbox["x"]) * scale)),
            "y": int(round(oy + (geom["y"] - bbox["y"]) * scale)),
            "cx": int(round(geom["cx"] * scale)),
            "cy": int(round(geom["cy"] * scale)),
        }
        return mapped, scale

    def _apply_xfrm(self, element: ET.Element, geom: Dict[str, int]) -> bool:
        containers = []
        for path in ("p:spPr", "p:grpSpPr"):
            node = element.find(qn(path))
            if node is not None:
                containers.append(node)
        target = None
        for container in containers:
            xfrm = container.find(qn("a:xfrm"))
            if xfrm is not None:
                target = (xfrm, container)
                break
        if target is None:
            direct = element.find(qn("p:xfrm"))
            if direct is not None:
                target = (direct, element)
        if target is None:
            return False
        xfrm, parent = target
        off = xfrm.find(qn("a:off"))
        ext = xfrm.find(qn("a:ext"))
        if off is None or ext is None:
            if parent is element:
                return False
            off = _mk("a:off")
            ext = _mk("a:ext")
            xfrm.insert(0, off)
            xfrm.insert(1, ext)
        off.set("x", str(geom["x"]))
        off.set("y", str(geom["y"]))
        ext.set("cx", str(geom["cx"]))
        ext.set("cy", str(geom["cy"]))
        if element.tag == qn("p:grpSp"):
            ch_off = xfrm.find(qn("a:chOff"))
            ch_ext = xfrm.find(qn("a:chExt"))
            if ch_ext is not None and ch_off is not None:
                # keep child coordinate space; the group box scales the children
                pass
        return True

    def _scale_fonts(self, element: ET.Element, scale: float) -> int:
        if 0.9 <= scale <= 1.1:
            return 0
        changed = 0
        for tag in ("a:rPr", "a:defRPr", "a:endParaRPr"):
            for rpr in element.iter(qn(tag)):
                size = rpr.get("sz")
                if not size:
                    continue
                try:
                    value = int(size) * scale
                except ValueError:
                    continue
                new = int(clamp(value, 800, 4000))
                if new != int(size):
                    rpr.set("sz", str(new))
                    changed += 1
        return changed

    # ------------------------------------------------------------------ relationships
    def _copy_media(self, src_part: str, slide_part: str) -> Optional[str]:
        if self.src_pkg is None or not self.src_pkg.has(src_part):
            return None
        data = self.src_pkg.read(src_part)
        digest = hashlib.sha256(data).hexdigest()
        if digest in self._media_by_hash:
            target = self._media_by_hash[digest]
            return self.pkg.add_rel(slide_part, REL_TYPE["image"], self._relpath(slide_part, target))
        ext = posixpath.splitext(src_part)[1] or ".png"
        target = self._unique_media_name(ext)
        self.pkg.write_part(target, data)
        self._media_by_hash[digest] = target
        self.pkg.ensure_default(ext.lstrip("."), _image_content_type(ext))
        return self.pkg.add_rel(slide_part, REL_TYPE["image"], self._relpath(slide_part, target))

    def _unique_media_name(self, ext: str) -> str:
        index = 1
        while True:
            candidate = "ppt/media/image%d%s" % (index, ext)
            if not self.pkg.has(candidate):
                return candidate
            index += 1

    def _unique_embedding_name(self) -> str:
        index = 1
        while True:
            candidate = "ppt/embeddings/Microsoft_Excel_Sheet%d.xlsx" % index
            if not self.pkg.has(candidate):
                return candidate
            index += 1

    @staticmethod
    def _relpath(part: str, target: str) -> str:
        base = posixpath.dirname(part)
        return posixpath.relpath(target, base) if base else target

    def _copy_chart(self, src_chart: str, slide_part: str) -> Optional[str]:
        if self.src_pkg is None or not self.src_pkg.has(src_chart):
            return None
        new_chart = self.pkg.unique_name("ppt/charts/chart{}.xml")
        self.pkg.write_part(new_chart, self.src_pkg.read(src_chart))
        self.pkg.ensure_override(new_chart, CT_CHART)
        new_rels = []
        for rel in self.src_pkg.rels(src_chart):
            if rel.get("mode") == "External":
                new_rels.append(rel)
                continue
            target = self.src_pkg.resolve(src_chart, rel["target"])
            if not self.src_pkg.has(target):
                self.unsupported.append({"kind": "chart_rel", "part": src_chart,
                                         "target": rel["target"], "reason": "missing part"})
                continue
            ext = posixpath.splitext(target)[1].lower()
            if ext in (".xlsx", ".xlsm"):
                new_target = self._unique_embedding_name()
                self.pkg.write_part(new_target, self.src_pkg.read(target))
                self.pkg.ensure_default("xlsx", CT_XLSX)
            else:
                # chart style/colour parts are optional; skipping them keeps the chart valid
                self.unsupported.append({"kind": "chart_aux_part_skipped",
                                         "part": target, "ext": ext})
                continue
            new_rels.append({"id": rel["id"], "type": rel["type"],
                             "target": self._relpath(new_chart, new_target),
                             "mode": "Internal"})
        self.pkg.set_rels(new_chart, new_rels)
        return self.pkg.add_rel(slide_part, REL_TYPE["chart"], self._relpath(slide_part, new_chart))

    def _clone_shape(self, element: ET.Element, src_slide_part: str, slide_part: str,
                     geom_map: Dict[str, int], scale: float) -> Optional[ET.Element]:
        clone = copy.deepcopy(element)
        # a copied shape must not bind to a target placeholder with the same index
        for parent in list(clone.iter()):
            for ph in list(parent):
                if ph.tag == qn("p:ph"):
                    parent.remove(ph)
        unsupported = False
        for node in list(clone.iter()):
            for attr, value in list(node.attrib.items()):
                if not attr.startswith("{%s}" % R_NS):
                    continue
                src_type = None
                src_target = None
                for rel in (self.src_pkg.rels(src_slide_part) if self.src_pkg else []):
                    if rel["id"] == value:
                        src_type = rel["type"]
                        src_target = self.src_pkg.resolve(src_slide_part, rel["target"]) if rel.get("mode") != "External" else None
                if src_type is None:
                    del node.attrib[attr]
                    self.unsupported.append({"kind": "dangling_rid", "rid": value,
                                             "shape": node.tag})
                    continue
                if src_type.endswith("/image") and src_target:
                    if not self.src_pkg.has(src_target):
                        del node.attrib[attr]
                        unsupported = True
                        self.unsupported.append({"kind": "missing_image", "part": src_target,
                                                 "shape": node.tag})
                        continue
                    new_rid = self._copy_media(src_target, slide_part)
                    if new_rid:
                        node.set(attr, new_rid)
                elif src_type.endswith("/chart") and src_target:
                    new_rid = self._copy_chart(src_target, slide_part)
                    if new_rid:
                        node.set(attr, new_rid)
                    else:
                        unsupported = True
                elif src_type.endswith("/hyperlink"):
                    del node.attrib[attr]
                    self.unsupported.append({"kind": "hyperlink_dropped", "rid": value})
                else:
                    del node.attrib[attr]
                    unsupported = True
                    self.unsupported.append({"kind": "unsupported_rel", "type": src_type,
                                             "shape": node.tag})
        if unsupported and element.tag == qn("p:graphicFrame"):
            return None
        self._apply_xfrm(clone, geom_map)
        self._scale_fonts(clone, scale)
        return clone

    # ------------------------------------------------------------------ pages
    def _textbox(self, name: str, paragraphs: List[ET.Element],
                 area: Dict[str, int]) -> ET.Element:
        """Editable text box used when the chosen layout has no placeholder for a role."""
        sp = _mk("p:sp")
        nv = _mk("p:nvSpPr")
        nv.append(_mk("p:cNvPr", {"id": str(self._next_shape_id()), "name": name}))
        nv.append(_mk("p:cNvSpPr", {"txBox": "1"}))
        nv.append(_mk("p:nvPr"))
        sp.append(nv)
        sp_pr = _mk("p:spPr")
        xfrm = _mk("a:xfrm")
        xfrm.append(_mk("a:off", {"x": str(area["x"]), "y": str(area["y"])}))
        xfrm.append(_mk("a:ext", {"cx": str(area["cx"]), "cy": str(area["cy"])}))
        sp_pr.append(xfrm)
        sp.append(sp_pr)
        body = _mk("p:txBody")
        body.append(_mk("a:bodyPr"))
        body.append(_mk("a:lstStyle"))
        for item in paragraphs:
            body.append(item)
        sp.append(body)
        return sp

    def add_page(self, spec: Dict[str, object], source_slide_part: Optional[str] = None,
                 source_shapes: Optional[List[ET.Element]] = None) -> Dict[str, object]:
        layout = self._layout(spec["layout"])
        slide_part = self._new_slide_part()
        root = self._slide_skeleton()
        tree = root.find("%s/%s" % (qn("p:cSld"), qn("p:spTree")))
        rels = [{"id": "rId1", "type": REL_TYPE["slideLayout"],
                 "target": self._relpath(slide_part, layout["part"]), "mode": "Internal"}]
        self.pkg.write_part(slide_part, b"")
        self.pkg.set_rels(slide_part, rels)
        self.pkg.ensure_override(slide_part, CT_SLIDE)

        inherited = {"title": False, "subtitle": False, "body": False, "picture": False}
        title_ph = self._placeholder(layout, "title")
        subtitle_ph = self._placeholder(layout, "subtitle")
        body_ph = self._body_placeholder(layout)
        title_text = spec.get("title") or ""
        subtitle_text = spec.get("subtitle") or ""
        body_paras = spec.get("body") or []

        if title_ph is not None and title_text:
            p = _paragraph(title_text, source_para=spec.get("title_para"))
            tree.append(self._placeholder_shape(title_ph, "Title", [p],
                                                autofit=self._autofit(spec, "title")))
            inherited["title"] = True
        elif title_text:
            sp = _mk("p:sp")
            nv = _mk("p:nvSpPr")
            nv.append(_mk("p:cNvPr", {"id": str(self._next_shape_id()), "name": "Title Box"}))
            nv.append(_mk("p:cNvSpPr", {"txBox": "1"}))
            nv.append(_mk("p:nvPr"))
            sp.append(nv)
            sp_pr = _mk("p:spPr")
            area = layout["content_area"]
            xfrm = _mk("a:xfrm")
            xfrm.append(_mk("a:off", {"x": str(area["x"]), "y": str(int(area["y"] * 0.35))}))
            xfrm.append(_mk("a:ext", {"cx": str(area["cx"]), "cy": str(int(area["cy"] * 0.18))}))
            sp_pr.append(xfrm)
            sp.append(sp_pr)
            body = _mk("p:txBody")
            body.append(_mk("a:bodyPr"))
            body.append(_mk("a:lstStyle"))
            body.append(_paragraph(title_text, size_pt=28))
            sp.append(body)
            tree.append(sp)

        if subtitle_ph is not None and subtitle_text:
            tree.append(self._placeholder_shape(subtitle_ph, "Subtitle",
                                                [_paragraph(subtitle_text)]))
            inherited["subtitle"] = True
        elif subtitle_text:
            # no subtitle placeholder in this layout: keep the words in an editable box
            area = layout["content_area"]
            band = {"x": area["x"], "y": area["y"], "cx": area["cx"],
                    "cy": max(1, int(area["cy"] * 0.12))}
            tree.append(self._textbox("Subtitle Box", [_paragraph(subtitle_text)], band))
            inherited["subtitle"] = False

        if body_ph is not None and body_paras:
            paras = []
            for item in body_paras:
                if isinstance(item, ET.Element):
                    paras.append(_paragraph(source_para=item))
                else:
                    text = item.get("text") if isinstance(item, dict) else str(item)
                    level = int(item.get("level", 0)) if isinstance(item, dict) else 0
                    paras.append(_paragraph(text, level=level))
            tree.append(self._placeholder_shape(body_ph, "Content", paras,
                                                autofit=self._autofit(spec, "body")))
            inherited["body"] = True
        elif body_paras:
            # no body placeholder in this layout: keep the text in an editable text box
            paras = []
            for item in body_paras:
                if isinstance(item, ET.Element):
                    paras.append(_paragraph(source_para=item))
                else:
                    text = item.get("text") if isinstance(item, dict) else str(item)
                    level = int(item.get("level", 0)) if isinstance(item, dict) else 0
                    paras.append(_paragraph(text, level=level))
            offset = int(layout["content_area"]["cy"] * 0.16) if subtitle_text else 0
            area = dict(layout["content_area"])
            area = {"x": area["x"], "y": area["y"] + offset, "cx": area["cx"],
                    "cy": max(1, area["cy"] - offset)}
            tree.append(self._textbox("Body Text Box", paras, area))
            inherited["body"] = False

        for index, figure in enumerate(spec.get("figures") or [], start=1):
            media = self._import_media(figure)
            if media is None:
                continue
            area = dict(layout["content_area"])
            if body_paras and layout["role"] == "two_content":
                # text keeps the left column; figures take the right column
                half = int(area["cx"] * 0.48)
                area = {"x": area["x"] + half, "y": area["y"],
                        "cx": area["cx"] - half, "cy": area["cy"]}
            elif body_paras:
                # otherwise text fills the upper band and figures take the rest
                reserve = int(area["cy"] * 0.46)
                area = {"x": area["x"], "y": area["y"] + reserve, "cx": area["cx"],
                        "cy": max(1, area["cy"] - reserve)}
            count = len(spec.get("figures") or [])
            if count == 1:
                slot = {"x": area["x"] + int(area["cx"] * 0.05), "y": area["y"],
                        "cx": int(area["cx"] * 0.9), "cy": int(area["cy"] * 0.92)}
            else:
                slot_w = int(area["cx"] / count * 0.92)
                slot = {"x": area["x"] + int((index - 1) * area["cx"] / count) + int(slot_w * 0.04),
                        "y": area["y"], "cx": slot_w, "cy": int(area["cy"] * 0.92)}
            rid = self.pkg.add_rel(slide_part, REL_TYPE["image"],
                                   self._relpath(slide_part, media["target"]))
            tree.append(self._picture_element(rid, "Figure %d" % index,
                                              _contain(media.get("info") or {}, slot)))

        object_outcomes: Dict[str, str] = {}
        placed = [shape for shape in (source_shapes or []) if shape.get("geometry")]
        if placed:
            area = layout["content_area"]
            bbox = self._bbox(placed)
            captions = [s for s in placed if _is_caption(s, bbox)]
            main = [s for s in placed if s not in captions]
            cap_band = None
            if captions and main:
                # a full-width caption belongs under the figure, not inside its scaling box
                caption_h = min(int(area["cy"] * 0.16),
                                max(int(area["cy"] * 0.06), int(bbox["cy"] * 0.16)))
                gap = int(area["cy"] * 0.02)
                main_area = {"x": area["x"], "y": area["y"], "cx": area["cx"],
                             "cy": max(1, area["cy"] - caption_h - gap)}
                cap_band = {"x": area["x"], "y": area["y"] + area["cy"] - caption_h,
                            "cx": area["cx"], "cy": caption_h}
            else:
                main_area = area
            main_bbox = self._bbox(main) if main else None
            pic_ph = self._placeholder(layout, "picture")
            used_pic_ph = False
            for shape in main:
                mapped, scale = self._map_geometry(shape["geometry"], main_bbox, main_area)
                element = shape["element"]
                if element.tag == qn("p:pic") and pic_ph is not None and not used_pic_ph and \
                        not body_paras and not captions and \
                        not spec.get("disable_picture_placeholder"):
                    clone = self._rebind_rels(copy.deepcopy(element), shape, slide_part)
                    if clone is not None:
                        for parent in list(clone.iter()):
                            for child in list(parent):
                                if child.tag == qn("p:ph"):
                                    parent.remove(child)
                        sp_pr = clone.find(qn("p:spPr"))
                        if sp_pr is not None:
                            xfrm = sp_pr.find(qn("a:xfrm"))
                            if xfrm is not None:
                                sp_pr.remove(xfrm)
                        nv_pic = clone.find(qn("p:nvPicPr"))
                        if nv_pic is not None:
                            nv_pr = nv_pic.find(qn("p:nvPr"))
                            if nv_pr is None:
                                nv_pr = _mk("p:nvPr")
                                nv_pic.append(nv_pr)
                            nv_pr.append(_mk("p:ph", {"type": "pic", "idx": str(pic_ph["idx"])}))
                        tree.append(clone)
                        used_pic_ph = True
                        inherited["picture"] = True
                        object_outcomes[str(shape.get("shape_id"))] = "picture_placeholder"
                    else:
                        object_outcomes[str(shape.get("shape_id"))] = "dropped:rebind_failed"
                    continue
                clone = self._clone_shape(element, shape["src_part"], slide_part, mapped, scale)
                if clone is not None:
                    tree.append(clone)
                    object_outcomes[str(shape.get("shape_id"))] = "copied_native"
                else:
                    object_outcomes[str(shape.get("shape_id"))] = "dropped:clone_failed"

            for shape in captions:
                mapped, scale = self._map_geometry(shape["geometry"], shape["geometry"],
                                                   cap_band or area)
                clone = self._clone_shape(shape["element"], shape["src_part"], slide_part,
                                          mapped, scale)
                if clone is not None:
                    tree.append(clone)
                    object_outcomes[str(shape.get("shape_id"))] = "copied_caption"
                else:
                    object_outcomes[str(shape.get("shape_id"))] = "dropped:clone_failed"

        self.pkg.write_part(slide_part, serialize_xml(root))
        self._append_to_presentation(slide_part)

        notes_text = spec.get("notes") or ""
        if notes_text:
            self._add_notes(slide_part, notes_text)

        dispositions = []
        for item in spec.get("source_shapes") or []:
            key = str(item.get("id"))
            plan = item.get("plan")
            entry = {"id": item.get("id"), "name": item.get("name"),
                     "kind": item.get("kind"), "plan": plan}
            if plan == "title":
                entry["disposition"] = ("title_placeholder" if (title_ph and title_text)
                                        else ("textbox_fallback" if title_text else "empty_title"))
            elif plan == "subtitle":
                entry["disposition"] = ("subtitle_placeholder" if (subtitle_ph and subtitle_text)
                                        else ("textbox_fallback" if subtitle_text else "empty_subtitle"))
            elif plan == "body":
                entry["disposition"] = ("body_placeholder" if (body_ph and body_paras)
                                        else ("textbox_fallback" if body_paras else "empty_body"))
            elif plan == "object":
                entry["disposition"] = object_outcomes.get(key, "dropped:not_attempted")
            else:
                entry["disposition"] = "dropped:%s" % plan
            dispositions.append(entry)

        record = {
            "page": spec.get("page"),
            "part": slide_part,
            "layout": layout["part"],
            "layout_name": layout["name"],
            "inherited": inherited,
            "objects_placed": len(placed),
            "notes": bool(notes_text),
            "dispositions": dispositions,
        }
        self.change_log.append({"stage": "build", "action": "add_page", **record})
        return record

    def _rebind_rels(self, clone: ET.Element, shape: Dict[str, object],
                     slide_part: str) -> Optional[ET.Element]:
        """Re-map relationships for a copied picture element."""
        for node in list(clone.iter()):
            for attr, value in list(node.attrib.items()):
                if not attr.startswith("{%s}" % R_NS):
                    continue
                for rel in (self.src_pkg.rels(shape["src_part"]) if self.src_pkg else []):
                    if rel["id"] == value and rel["type"].endswith("/image"):
                        target = self.pkg.resolve(shape["src_part"], rel["target"])
                        if not self.pkg.has(target):
                            return None
                        new_rid = self._copy_media(target, slide_part)
                        if new_rid:
                            node.set(attr, new_rid)
                        break
                else:
                    del node.attrib[attr]
        return clone

    def _append_to_presentation(self, slide_part: str) -> None:
        rid = self.pkg.add_rel(self.presentation_part, REL_TYPE["slide"],
                               self._relpath(self.presentation_part, slide_part))
        pres = parse_xml(self.pkg.read(self.presentation_part))
        sld_list = pres.find(qn("p:sldIdLst"))
        if sld_list is None:
            sld_list = _mk("p:sldIdLst")
            # CT_Presentation requires sldIdLst after the master id lists and before p:sldSz
            anchor = pres.find(qn("p:sldSz"))
            if anchor is not None:
                index = list(pres).index(anchor)
                pres.insert(index, sld_list)
            else:
                pres.append(sld_list)
        used = [int(n.get("id")) for n in sld_list.findall(qn("p:sldId")) if n.get("id", "").isdigit()]
        new_id = (max(used) + 1) if used else 256
        node = _mk("p:sldId", {"id": str(new_id)})
        node.set(qn("r:id"), rid)
        sld_list.append(node)
        self.pkg.write_part(self.presentation_part, serialize_xml(pres))

    def _ensure_notes_master(self) -> bool:
        """Templates authored without notes carry no notesMaster; borrow or synthesize one."""
        if self._notes_master:
            return True
        if self.src_pkg is not None:
            src_pres = None
            for rel in self.src_pkg.rels(""):
                if rel["type"].endswith("/officeDocument"):
                    src_pres = self.src_pkg.resolve("", rel["target"])
            src_notes = None
            if src_pres:
                for rel in self.src_pkg.rels(src_pres):
                    if rel["type"].endswith("/notesMaster"):
                        src_notes = self.src_pkg.resolve(src_pres, rel["target"])
            if src_notes and self.src_pkg.has(src_notes):
                new_notes = self.pkg.unique_name("ppt/notesMasters/notesMaster{}.xml")
                self.pkg.write_part(new_notes, self.src_pkg.read(src_notes))
                self.pkg.ensure_override(new_notes, CT_NOTES_MASTER)
                new_rels = []
                for rel in self.src_pkg.rels(src_notes):
                    target = self.src_pkg.resolve(src_notes, rel["target"])
                    if not self.src_pkg.has(target):
                        continue
                    if rel["type"].endswith("/theme"):
                        theme_target = self.pkg.unique_name("ppt/theme/theme{}.xml")
                        self.pkg.write_part(theme_target, self.src_pkg.read(target))
                        self.pkg.ensure_override(theme_target, CT_THEME)
                        new_rels.append({"id": rel["id"], "type": rel["type"],
                                         "target": self._relpath(new_notes, theme_target),
                                         "mode": "Internal"})
                self.pkg.set_rels(new_notes, new_rels)
                self._register_notes_master(new_notes, "borrowed_notes_master")
                return True
        return self._synthesize_notes_master()

    def _register_notes_master(self, part: str, action: str) -> None:
        self.pkg.add_rel(self.presentation_part, REL_TYPE["notesMaster"],
                         self._relpath(self.presentation_part, part))
        self._notes_master = part
        self.change_log.append({"stage": "prepare", "action": action, "part": part})

    def _synthesize_notes_master(self) -> bool:
        """A minimal notes master when neither template nor source provides one."""
        theme = None
        for rel in self.pkg.rels(self.presentation_part):
            if rel["type"].endswith("/theme"):
                theme = self.pkg.resolve(self.presentation_part, rel["target"])
        if theme is None:
            return False
        part = self.pkg.unique_name("ppt/notesMasters/notesMaster{}.xml")
        root = _mk("p:notesMaster")
        c_sld = _mk("p:cSld")
        tree = _mk("p:spTree")
        nv = _mk("p:nvGrpSpPr")
        nv.append(_mk("p:cNvPr", {"id": "1", "name": ""}))
        nv.append(_mk("p:cNvGrpSpPr"))
        nv.append(_mk("p:nvPr"))
        tree.append(nv)
        grp = _mk("p:grpSpPr")
        xfrm = _mk("a:xfrm")
        xfrm.append(_mk("a:off", {"x": "0", "y": "0"}))
        xfrm.append(_mk("a:ext", {"cx": "0", "cy": "0"}))
        xfrm.append(_mk("a:chOff", {"x": "0", "y": "0"}))
        xfrm.append(_mk("a:chExt", {"cx": "0", "cy": "0"}))
        grp.append(xfrm)
        tree.append(grp)
        sp = _mk("p:sp")
        nv_sp = _mk("p:nvSpPr")
        nv_sp.append(_mk("p:cNvPr", {"id": "2", "name": "Notes Placeholder"}))
        nv_sp.append(_mk("p:cNvSpPr", children=[_mk("a:spLocks", {"noGrp": "1"})]))
        nv_pr = _mk("p:nvPr")
        nv_pr.append(_mk("p:ph", {"type": "body", "idx": "1"}))
        nv_sp.append(nv_pr)
        sp.append(nv_sp)
        sp_pr = _mk("p:spPr")
        xfrm = _mk("a:xfrm")
        xfrm.append(_mk("a:off", {"x": "685800", "y": "4400550"}))
        xfrm.append(_mk("a:ext", {"cx": "5486400", "cy": "3600450"}))
        sp_pr.append(xfrm)
        geom_el = _mk("a:prstGeom", {"prst": "rect"})
        geom_el.append(_mk("a:avLst"))
        sp_pr.append(geom_el)
        sp.append(sp_pr)
        body = _mk("p:txBody")
        body.append(_mk("a:bodyPr"))
        body.append(_mk("a:lstStyle"))
        body.append(_mk("a:p"))
        sp.append(body)
        tree.append(sp)
        c_sld.append(tree)
        root.append(c_sld)
        clr = _mk("p:clrMap", {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2",
                               "accent1": "accent1", "accent2": "accent2",
                               "accent3": "accent3", "accent4": "accent4",
                               "accent5": "accent5", "accent6": "accent6",
                               "hlink": "hlink", "folHlink": "folHlink"})
        root.append(clr)
        self.pkg.write_part(part, serialize_xml(root))
        self.pkg.set_rels(part, [{"id": "rId1", "type": REL_TYPE["theme"],
                                  "target": self._relpath(part, theme), "mode": "Internal"}])
        self.pkg.ensure_override(part, CT_NOTES_MASTER)
        self._register_notes_master(part, "synthesized_notes_master")
        return True

    def _add_notes(self, slide_part: str, text: str) -> None:
        if not self._ensure_notes_master():
            self.unsupported.append({"kind": "notes_master_missing", "slide": slide_part})
            return
        notes_part = self.pkg.unique_name("ppt/notesSlides/notesSlide{}.xml")
        root = _mk("p:notes")
        c_sld = _mk("p:cSld")
        tree = _mk("p:spTree")
        nv = _mk("p:nvGrpSpPr")
        nv.append(_mk("p:cNvPr", {"id": "1", "name": ""}))
        nv.append(_mk("p:cNvGrpSpPr"))
        nv.append(_mk("p:nvPr"))
        tree.append(nv)
        grp = _mk("p:grpSpPr")
        xfrm = _mk("a:xfrm")
        xfrm.append(_mk("a:off", {"x": "0", "y": "0"}))
        xfrm.append(_mk("a:ext", {"cx": "0", "cy": "0"}))
        xfrm.append(_mk("a:chOff", {"x": "0", "y": "0"}))
        xfrm.append(_mk("a:chExt", {"cx": "0", "cy": "0"}))
        grp.append(xfrm)
        tree.append(grp)
        sp = _mk("p:sp")
        nv_sp = _mk("p:nvSpPr")
        nv_sp.append(_mk("p:cNvPr", {"id": "2", "name": "Notes Placeholder"}))
        nv_sp.append(_mk("p:cNvSpPr", children=[_mk("a:spLocks", {"noGrp": "1"})]))
        nv_pr = _mk("p:nvPr")
        nv_pr.append(_mk("p:ph", {"type": "body", "idx": "1"}))
        nv_sp.append(nv_pr)
        sp.append(nv_sp)
        sp.append(_mk("p:spPr"))
        body = _mk("p:txBody")
        body.append(_mk("a:bodyPr"))
        body.append(_mk("a:lstStyle"))
        for line in text.split("\n"):
            body.append(_paragraph(line))
        sp.append(body)
        tree.append(sp)
        c_sld.append(tree)
        root.append(c_sld)
        root.append(_mk("p:clrMapOvr", children=[_mk("a:masterClrMapping")]))
        self.pkg.write_part(notes_part, serialize_xml(root))
        self.pkg.set_rels(notes_part, [
            {"id": "rId1", "type": REL_TYPE["notesMaster"],
             "target": self._relpath(notes_part, self._notes_master), "mode": "Internal"},
            {"id": "rId2", "type": REL_TYPE["slide"],
             "target": self._relpath(notes_part, slide_part), "mode": "Internal"},
        ])
        self.pkg.ensure_override(notes_part, CT_NOTES_SLIDE)
        self.pkg.add_rel(slide_part, REL_TYPE["notesSlide"], self._relpath(slide_part, notes_part))

    # ------------------------------------------------------------------ output
    def save(self, out_path: str) -> Dict[str, object]:
        self.pkg.save(out_path)
        return {
            "path": os.path.abspath(out_path),
            "bytes": os.path.getsize(out_path),
            "sha256": hashlib.sha256(open(out_path, "rb").read()).hexdigest().upper(),
            "pages": len([c for c in self.change_log if c.get("action") == "add_page"]),
            "change_log": self.change_log,
            "unsupported": self.unsupported,
        }


def _image_content_type(ext: str) -> str:
    ext = ext.lower().lstrip(".")
    return {
        "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "gif": "image/gif", "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff",
        "emf": "image/x-emf", "wmf": "image/x-wmf", "svg": "image/svg+xml",
    }.get(ext, "application/octet-stream")


def _is_caption(shape: Dict[str, object], bbox: Optional[Dict[str, int]]) -> bool:
    """A wide, shallow text block under a figure is treated as its caption."""
    geom = shape.get("geometry") or {}
    if not geom or bbox is None:
        return False
    element = shape.get("element")
    if element is None or element.tag != qn("p:sp"):
        return False
    return geom["cx"] >= 0.8 * bbox["cx"] and geom["cy"] <= 0.3 * bbox["cy"]


def _contain(info: Dict[str, object], slot: Dict[str, int]) -> Dict[str, int]:
    """Fit an image inside a slot without changing its aspect ratio."""
    width = info.get("width")
    height = info.get("height")
    if not width or not height:
        return dict(slot)
    scale = min(slot["cx"] / float(width), slot["cy"] / float(height))
    cx = int(width * scale)
    cy = int(height * scale)
    return {"x": slot["x"] + (slot["cx"] - cx) // 2,
            "y": slot["y"] + (slot["cy"] - cy) // 2,
            "cx": cx, "cy": cy}
