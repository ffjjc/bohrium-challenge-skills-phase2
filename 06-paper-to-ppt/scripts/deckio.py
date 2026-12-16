"""Minimal, dependency-free PPTX reader/writer for Paper2Deck.

Design goals
------------
* Keep the template package (masters, layouts, theme, table styles) intact.
* Add slides that use the template's real layout placeholders, so geometry and
  formatting are inherited from the layout instead of being re-invented.
* Support native text, images, tables and speaker notes.
* Run on a plain Python 3.8+ interpreter with only the standard library; the
  official container may or may not ship python-pptx, so we do not depend on it.

The writer edits the OPC package directly. It is deliberately conservative:
unknown parts are copied byte-for-byte, and only presentation.xml, its rels,
[Content_Types].xml and newly created slide/notes parts are rewritten.
"""

import os
import re
import zipfile
from xml.etree import ElementTree as ET

NOTES_MASTER_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:notesMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr><p:sp><p:nvSpPr><p:cNvPr id="2" name="页眉占位符 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="hdr" sz="quarter"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="2971800" cy="458788"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0"/><a:lstStyle><a:lvl1pPr algn="l"><a:defRPr sz="1200"/></a:lvl1pPr></a:lstStyle><a:p><a:endParaRPr lang="zh-CN" altLang="en-US"/></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id="3" name="日期占位符 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="dt" idx="1"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="3884613" y="0"/><a:ext cx="2971800" cy="458788"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0"/><a:lstStyle><a:lvl1pPr algn="r"><a:defRPr sz="1200"/></a:lvl1pPr></a:lstStyle><a:p><a:fld id="{4912AE99-CE04-400C-BA58-7A437A8A571C}" type="datetimeFigureOut"><a:rPr lang="zh-CN" altLang="en-US" smtClean="0"/><a:t>2026/12/12</a:t></a:fld><a:endParaRPr lang="zh-CN" altLang="en-US"/></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id="4" name="幻灯片图像占位符 3"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldImg" idx="2"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="1143000"/><a:ext cx="5486400" cy="3086100"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln w="12700"><a:solidFill><a:prstClr val="black"/></a:solidFill></a:ln></p:spPr><p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0" anchor="ctr"/><a:lstStyle/><a:p><a:endParaRPr lang="zh-CN" altLang="en-US"/></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id="5" name="备注占位符 4"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" sz="quarter" idx="3"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="4400550"/><a:ext cx="5486400" cy="3600450"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0"/><a:lstStyle/><a:p><a:pPr lvl="0"/><a:r><a:rPr lang="zh-CN" altLang="en-US"/><a:t>单击此处编辑母版文本样式</a:t></a:r></a:p><a:p><a:pPr lvl="1"/><a:r><a:rPr lang="zh-CN" altLang="en-US"/><a:t>二级</a:t></a:r></a:p><a:p><a:pPr lvl="2"/><a:r><a:rPr lang="zh-CN" altLang="en-US"/><a:t>三级</a:t></a:r></a:p><a:p><a:pPr lvl="3"/><a:r><a:rPr lang="zh-CN" altLang="en-US"/><a:t>四级</a:t></a:r></a:p><a:p><a:pPr lvl="4"/><a:r><a:rPr lang="zh-CN" altLang="en-US"/><a:t>五级</a:t></a:r></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id="6" name="页脚占位符 5"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="ftr" sz="quarter" idx="4"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="0" y="8685213"/><a:ext cx="2971800" cy="458787"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0" anchor="b"/><a:lstStyle><a:lvl1pPr algn="l"><a:defRPr sz="1200"/></a:lvl1pPr></a:lstStyle><a:p><a:endParaRPr lang="zh-CN" altLang="en-US"/></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id="7" name="灯片编号占位符 6"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldNum" sz="quarter" idx="5"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="3884613" y="8685213"/><a:ext cx="2971800" cy="458787"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0" anchor="b"/><a:lstStyle><a:lvl1pPr algn="r"><a:defRPr sz="1200"/></a:lvl1pPr></a:lstStyle><a:p><a:fld id="{BCF58D59-40F5-4703-A7BD-1ABC2B32B61A}" type="slidenum"><a:rPr lang="zh-CN" altLang="en-US" smtClean="0"/><a:t>‹#›</a:t></a:fld><a:endParaRPr lang="zh-CN" altLang="en-US"/></a:p></p:txBody></p:sp></p:spTree><p:extLst><p:ext uri="{BB962C8B-B14F-4D97-AF65-F5344CB8AC3E}"><p14:creationId xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main" val="103692832"/></p:ext></p:extLst></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:notesStyle><a:lvl1pPr marL="0" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl1pPr><a:lvl2pPr marL="457200" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl2pPr><a:lvl3pPr marL="914400" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl3pPr><a:lvl4pPr marL="1371600" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl4pPr><a:lvl5pPr marL="1828800" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl5pPr><a:lvl6pPr marL="2286000" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl6pPr><a:lvl7pPr marL="2743200" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl7pPr><a:lvl8pPr marL="3200400" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl8pPr><a:lvl9pPr marL="3657600" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl9pPr></p:notesStyle></p:notesMaster>'

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

for prefix, uri in (("a", NS_A), ("p", NS_P), ("r", NS_R)):
    ET.register_namespace(prefix, uri)
ET.register_namespace("", NS_CT)

EMU_PER_PT = 12700
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

REL_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
REL_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
REL_NOTES_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"

CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_NOTES_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _esc_attr(s):
    return _esc(s).replace('"', "&quot;")


def _rels_path(part):
    d, f = os.path.split(part)
    return "%s/_rels/%s.rels" % (d, f)


def _read_rels(parts, part):
    p = _rels_path(part)
    if p not in parts:
        return []
    root = ET.fromstring(parts[p])
    out = []
    for r in root:
        out.append({"id": r.get("Id"), "type": r.get("Type"), "target": r.get("Target")})
    return out


def _resolve(base_part, target):
    if target.startswith("/"):
        return target.lstrip("/")
    base_dir = os.path.dirname(base_part)
    return os.path.normpath(os.path.join(base_dir, target)).replace("\\", "/")


def _write_rels(rels):
    body = "".join(
        '<Relationship Id="%s" Type="%s" Target="%s"/>' % (r["id"], r["type"], r["target"])
        for r in rels
    )
    return XML_DECL + '<Relationships xmlns="%s">%s</Relationships>' % (NS_PKG, body)


class Template:
    """Read-only view of a template PPTX package."""

    def __init__(self, path):
        self.path = path
        self.parts = {}
        with zipfile.ZipFile(path, "r") as z:
            for n in z.namelist():
                if n.endswith("/"):
                    continue
                self.parts[n] = z.read(n)
        self.pres_part = "ppt/presentation.xml"
        if self.pres_part not in self.parts:
            raise ValueError("not a pptx package: %s" % path)
        self.pres = ET.fromstring(self.parts[self.pres_part])
        sz = self.pres.find("{%s}sldSz" % NS_P)
        self.cx = int(sz.get("cx"))
        self.cy = int(sz.get("cy"))
        self.pres_rels = _read_rels(self.parts, self.pres_part)

        self.master_part = None
        self.layouts = []
        for r in self.pres_rels:
            part = _resolve(self.pres_part, r["target"])
            if r["type"].endswith("/slideMaster") and self.master_part is None:
                self.master_part = part
        if self.master_part is None:
            raise ValueError("template has no slideMaster")
        self.master = ET.fromstring(self.parts[self.master_part])
        self.master_shapes = self._shape_names(self.master)
        self.master_placeholders = self._placeholders(self.master)

        for r in _read_rels(self.parts, self.master_part):
            if r["type"].endswith("/slideLayout"):
                part = _resolve(self.master_part, r["target"])
                if part in self.parts:
                    self.layouts.append(self._parse_layout(part))
        self.theme = self._parse_theme()
        self.existing_slides = self._existing_slides()

    # ---------- parsing helpers ----------
    def _shape_names(self, root):
        names = []
        for el in root.iter("{%s}cNvPr" % NS_P):
            if el.get("name"):
                names.append(el.get("name"))
        return names

    def _placeholders(self, root):
        out = []
        for sp in root.iter("{%s}sp" % NS_P):
            ph = sp.find(".//{%s}nvPr/{%s}ph" % (NS_P, NS_P))
            if ph is None:
                continue
            idx = ph.get("idx")
            typ = ph.get("type", "body")
            xfrm = sp.find("./{%s}spPr/{%s}xfrm" % (NS_P, NS_A))
            rect = None
            if xfrm is not None:
                off = xfrm.find("{%s}off" % NS_A)
                ext = xfrm.find("{%s}ext" % NS_A)
                if off is not None and ext is not None:
                    rect = [int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))]
            name = None
            cnv = sp.find("./{%s}nvSpPr/{%s}cNvPr" % (NS_P, NS_P))
            if cnv is not None:
                name = cnv.get("name")
            out.append({"type": typ, "idx": idx, "rect": rect, "name": name})
        return out

    def _parse_layout(self, part):
        root = ET.fromstring(self.parts[part])
        csld = root.find("{%s}cSld" % NS_P)
        name = csld.get("name") if csld is not None else ""
        typ = root.get("type", "custom")
        return {"part": part, "name": name, "type": typ,
                "placeholders": self._placeholders(root), "shapes": self._shape_names(root)}

    def _parse_theme(self):
        theme_part = None
        for r in _read_rels(self.parts, self.master_part):
            if r["type"].endswith("/theme"):
                theme_part = _resolve(self.master_part, r["target"])
        out = {"part": theme_part, "major_font": None, "minor_font": None, "colors": {}}
        if theme_part and theme_part in self.parts:
            root = ET.fromstring(self.parts[theme_part])
            for tag in ("majorFont", "minorFont"):
                el = root.find(".//{%s}%s/{%s}latin" % (NS_A, tag, NS_A))
                if el is not None:
                    out["major_font" if tag == "majorFont" else "minor_font"] = el.get("typeface")
            for c in root.iter("{%s}srgbClr" % NS_A):
                pass
            scheme = root.find(".//{%s}clrScheme" % NS_A)
            if scheme is not None:
                for child in scheme:
                    name = child.tag.split("}")[1]
                    val = child.find("{%s}srgbClr" % NS_A)
                    if val is not None:
                        out["colors"][name] = val.get("val")
        return out

    def _existing_slides(self):
        out = []
        lst = self.pres.find("{%s}sldIdLst" % NS_P)
        if lst is None:
            return out
        for sld in lst:
            rid = sld.get("{%s}id" % NS_R)
            target = None
            for r in self.pres_rels:
                if r["id"] == rid:
                    target = _resolve(self.pres_part, r["target"])
            texts = []
            if target and target in self.parts:
                root = ET.fromstring(self.parts[target])
                texts = [t.text or "" for t in root.iter("{%s}t" % NS_A)]
            out.append({"part": target, "rel_id": rid, "texts": texts})
        return out

    # ---------- selection ----------
    def pick_layout(self, want=("title", "body")):
        best, score = None, -1
        for lay in self.layouts:
            types = [p["type"] for p in lay["placeholders"]]
            s = 0
            if "title" in types or "ctrTitle" in types:
                s += 2
            if "body" in types or "obj" in types:
                s += 3
            if "subTitle" in types:
                s += 1
            if lay["type"] in ("title", "obj", "tx"):
                s += 1
            if "sldNum" in types or "ftr" in types:
                s += 0
            if s > score:
                best, score = lay, s
        return best

    def layout_by_index(self, index):
        return self.layouts[index]

    def placeholder(self, layout, kind):
        for p in layout["placeholders"]:
            if kind == "title" and p["type"] in ("title", "ctrTitle"):
                return self._with_rect(p)
            if kind == "body" and p["type"] in ("body", "obj"):
                return self._with_rect(p)
            if kind == "subtitle" and p["type"] == "subTitle":
                return self._with_rect(p)
        return None

    def _with_rect(self, ph):
        if ph.get("rect"):
            return ph
        for m in self.master_placeholders:
            if m["type"] == ph["type"] or (ph["type"] in ("body", "obj") and m["type"] == "body"):
                out = dict(ph)
                out["rect"] = m["rect"]
                return out
        return ph

    def bodies(self, layout):
        """Body placeholders with effective geometry, largest first."""
        out = []
        for p in layout["placeholders"]:
            if p["type"] in ("body", "obj"):
                q = self._with_rect(p)
                if q.get("rect"):
                    out.append(q)
        out.sort(key=lambda p: p["rect"][2] * p["rect"][3], reverse=True)
        return out


class Builder:
    """Build or edit a deck on top of a template package."""

    def __init__(self, template_path, mode="new"):
        self.tpl = Template(template_path)
        self.parts = dict(self.tpl.parts)
        self.mode = mode
        self.pres = ET.fromstring(self.parts[self.tpl.pres_part])
        self.pres_rels = list(self.tpl.pres_rels)
        self.ct = ET.fromstring(self.parts["[Content_Types].xml"])
        self.next_slide_no = self._max_slide_no() + 1
        self.next_notes_no = self._max_part_no("ppt/notesSlides/notesSlide") + 1
        self.next_media_no = self._max_part_no("ppt/media/image") + 1
        self.next_notes_master_no = 1
        self.slides = []
        self.changes = []
        self._ensure_notes_master()
        if mode == "new":
            self._drop_existing_slides()

    # ---------- package bookkeeping ----------
    def _max_part_no(self, prefix):
        nos = [0]
        for n in self.parts:
            m = re.match(re.escape(prefix) + r"(\d+)\.", n)
            if m:
                nos.append(int(m.group(1)))
        return max(nos)

    def _max_slide_no(self):
        return self._max_part_no("ppt/slides/slide")

    def _next_rid(self):
        used = set()
        for r in self.pres_rels:
            m = re.match(r"rId(\d+)$", r["id"] or "")
            if m:
                used.add(int(m.group(1)))
        n = 1
        while n in used:
            n += 1
        return "rId%d" % n

    def _add_override(self, part, ctype):
        for el in self.ct:
            if el.get("PartName") == "/" + part:
                el.set("ContentType", ctype)
                return
        el = ET.SubElement(self.ct, "{%s}Override" % NS_CT)
        el.set("PartName", "/" + part)
        el.set("ContentType", ctype)

    def _ensure_default(self, ext, ctype):
        for el in self.ct:
            if el.tag.endswith("Default") and el.get("Extension") == ext:
                return
        el = ET.SubElement(self.ct, "{%s}Default" % NS_CT)
        el.set("Extension", ext)
        el.set("ContentType", ctype)

    def _drop_existing_slides(self):
        lst = self.pres.find("{%s}sldIdLst" % NS_P)
        if lst is None:
            return
        for sld in list(lst):
            lst.remove(sld)
        keep = []
        for r in self.pres_rels:
            if r["type"].endswith("/slide"):
                self.parts.pop(_resolve(self.tpl.pres_part, r["target"]), None)
                self.parts.pop(_rels_path(_resolve(self.tpl.pres_part, r["target"])), None)
            else:
                keep.append(r)
        self.pres_rels = keep

    def _ensure_notes_master(self):
        """Add a notesMaster part when the template has none."""
        has = any(r["type"].endswith("/notesMaster") for r in self.pres_rels)
        if has:
            return
        xml = NOTES_MASTER_XML
        part = "ppt/notesMasters/notesMaster1.xml"
        self.parts[part] = xml.encode("utf-8")
        self.parts[_rels_path(part)] = _write_rels([
            {"id": "rId1", "type": REL_THEME, "target": "../theme/theme1.xml"}
        ]).encode("utf-8")
        rid = self._next_rid()
        self.pres_rels.append({"id": rid, "type": REL_NOTES_MASTER, "target": "notesMasters/notesMaster1.xml"})
        self._add_override(part, CT_NOTES_MASTER)
        self.notes_master_part = part
        self.changes.append({"change": "notes_master_injected",
                             "detail": "template had no notesMaster; built-in notesMaster injected so speaker notes render"})
        # NOTE: inserting <p:notesMasterIdLst> into presentation.xml made
        # PowerPoint 2016 report the package as corrupted in this environment,
        # while the same package without it opens and shows speaker notes.
        # The notes master is therefore bound only by the package relationship.
        self.notes_master_id_inserted = False

    def _insert_notes_master_id(self, rid):
        pres = self.pres
        if pres.find("{%s}notesMasterIdLst" % NS_P) is not None:
            return
        el = ET.Element("{%s}notesMasterIdLst" % NS_P)
        mid = ET.SubElement(el, "{%s}notesMasterId" % NS_P)
        mid.set("{%s}id" % NS_R, rid)
        # schema order: sldMasterIdLst, notesMasterIdLst, handoutMasterIdLst, sldIdLst, sldSz ...
        children = list(pres)
        pos = 0
        for i, child in enumerate(children):
            tag = child.tag.split("}")[1]
            if tag in ("sldMasterIdLst",):
                pos = i + 1
            elif tag in ("handoutMasterIdLst", "sldIdLst", "sldSz"):
                break
        pres.insert(pos, el)

    def _sld_id_list(self):
        pres = self.pres
        lst = pres.find("{%s}sldIdLst" % NS_P)
        if lst is not None:
            return lst
        lst = ET.Element("{%s}sldIdLst" % NS_P)
        pos = 0
        for i, child in enumerate(list(pres)):
            tag = child.tag.split("}")[1]
            if tag == "sldSz":
                pos = i
                break
        pres.insert(pos, lst)
        return lst

    def _notes_master_part(self):
        for r in self.pres_rels:
            if r["type"].endswith("/notesMaster"):
                return _resolve(self.tpl.pres_part, r["target"])
        return None

    # ---------- slide XML ----------
    def _ph_sp(self, shape_id, name, ph_type, idx, paragraphs, size, bold=False, align=None):
        ph_attrs = ' type="%s"' % ph_type if ph_type else ""
        if idx is not None:
            ph_attrs += ' idx="%s"' % idx
        ppr = ""
        if align:
            ppr = '<a:pPr algn="%s"/>' % align
        ps = []
        for text, lvl in paragraphs:
            p_attr = ' lvl="%d"' % lvl if lvl else ""
            rpr = '<a:rPr lang="zh-CN" altLang="en-US" sz="%d"%s dirty="0"/>' % (
                size, ' b="1"' if bold else "")
            ps.append('<a:p>%s<a:r>%s<a:t>%s</a:t></a:r></a:p>' % (ppr if not lvl else "", rpr, _esc(text)))
        return (
            '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph%s/></p:nvPr></p:nvSpPr>'
            '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>'
            % (shape_id, _esc_attr(name), ph_attrs, "".join(ps))
        )

    def _textbox(self, shape_id, spec):
        x, y, cx, cy = spec["box"]
        size = spec.get("size", 18) * 100
        ps = []
        for text, lvl in spec["paragraphs"]:
            bullet = '<a:buChar char="&#8226;"/>' if lvl == 0 else ""
            ps.append(
                '<a:p><a:pPr marL="%d" indent="-228600">%s</a:pPr><a:r>'
                '<a:rPr lang="zh-CN" altLang="en-US" sz="%d" dirty="0"/><a:t>%s</a:t></a:r></a:p>'
                % (lvl * 228600, bullet, size, _esc(text)))
        return (
            '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="Text %d"/><p:cNvSpPr txBox="1"/><p:nvPr/>'
            '</p:nvSpPr><p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
            '<p:txBody><a:bodyPr wrap="square"><a:normAutofit/></a:bodyPr><a:lstStyle/>%s</p:txBody></p:sp>'
            % (shape_id, shape_id, x, y, cx, cy, "".join(ps))
        )

    def _pic(self, shape_id, rid, name, x, y, cx, cy):
        return (
            '<p:pic><p:nvPicPr><p:cNvPr id="%d" name="%s"/><p:cNvPicPr>'
            '<a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
            '<p:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
            '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
            % (shape_id, _esc_attr(name), rid, x, y, cx, cy)
        )

    def _table(self, shape_id, rows, x, y, widths_emu, row_h_emu, font_size=12):
        grid = "".join('<a:gridCol w="%d"/>' % w for w in widths_emu)
        trs = []
        for r_i, row in enumerate(rows):
            tcs = []
            for c_i, cell in enumerate(row):
                bold = ' b="1"' if r_i == 0 else ""
                fill = '<a:solidFill><a:srgbClr val="DCE6F1"/></a:solidFill>' if r_i == 0 else ""
                tcpr = '<a:tcPr marL="54864" marR="54864" marT="27432" marB="27432" anchor="ctr">%s</a:tcPr>' % fill
                tcs.append(
                    '<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>'
                    '<a:rPr lang="zh-CN" altLang="en-US" sz="%d"%s dirty="0"/><a:t>%s</a:t>'
                    '</a:r></a:p></a:txBody>%s</a:tc>' % (font_size * 100, bold, _esc(cell), tcpr))
            trs.append('<a:tr h="%d">%s</a:tr>' % (row_h_emu, "".join(tcs)))
        cx = sum(widths_emu)
        cy = row_h_emu * len(rows)
        return (
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="Table %d"/>'
            '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr>'
            '<p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></p:xfrm>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            '<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>%s</a:tblGrid>%s</a:tbl>'
            '</a:graphicData></a:graphic></p:graphicFrame>'
            % (shape_id, shape_id, x, y, cx, cy, grid, "".join(trs))
        )

    def add_slide(self, layout, title=None, bullets=None, body=None, image=None,
                  table=None, notes=None, title_size=28, body_size=18, subtitle=None,
                  textbox=None, body_ph=None, insert_at=None):
        """Append a slide. Geometry comes from layout placeholders (no xfrm)."""
        no = self.next_slide_no
        self.next_slide_no += 1
        part = "ppt/slides/slide%d.xml" % no
        rels = [{"id": "rId1", "type": REL_LAYOUT,
                 "target": "../slideLayouts/%s" % os.path.basename(layout["part"])}]

        def add_rel(rtype, target):
            rid = "rId%d" % (len(rels) + 1)
            rels.append({"id": rid, "type": rtype, "target": target})
            return rid

        shapes = []
        sid = 2

        title_ph = self.tpl.placeholder(layout, "title")
        body_ph = body_ph or self.tpl.placeholder(layout, "body")
        sub_ph = self.tpl.placeholder(layout, "subtitle")

        if title is not None and title_ph is not None:
            typ = "ctrTitle" if title_ph["type"] == "ctrTitle" else "title"
            shapes.append(self._ph_sp(sid, "Title", typ, title_ph["idx"],
                                      [(title, 0)], title_size * 100, bold=False))
            sid += 1
        if subtitle is not None and sub_ph is not None:
            shapes.append(self._ph_sp(sid, "Subtitle", "subTitle", sub_ph["idx"],
                                      [(subtitle, 0)], 16 * 100))
            sid += 1

        lines = []
        if body:
            for b in body.split("\n"):
                if b.strip():
                    lines.append((b.strip(), 0))
        for b in (bullets or []):
            if isinstance(b, tuple):
                lines.append((b[0], b[1]))
            else:
                lines.append((b, 0))
        if lines and body_ph is not None:
            shapes.append(self._ph_sp(sid, "Content", body_ph["type"], body_ph["idx"],
                                      lines, body_size * 100))
            sid += 1

        if textbox and textbox.get("paragraphs"):
            shapes.append(self._textbox(sid, textbox))
            sid += 1

        media = []
        if image:
            path = image["path"]
            with open(path, "rb") as f:
                data = f.read()
            ext = os.path.splitext(path)[1].lower().lstrip(".") or "png"
            media_name = "image%d.%s" % (self.next_media_no, ext)
            self.next_media_no += 1
            self.parts["ppt/media/" + media_name] = data
            rid = add_rel(REL_IMAGE, "../media/" + media_name)
            self._ensure_default(ext, "image/" + ("jpeg" if ext in ("jpg", "jpeg") else ext))
            shapes.append(self._pic(sid, rid, "Figure %d" % no,
                                    image["x"], image["y"], image["cx"], image["cy"]))
            sid += 1

        if table:
            shapes.append(self._table(sid, table["rows"], table["x"], table["y"],
                                      table["widths"], table["row_h"], table.get("font_size", 11)))
            sid += 1

        body_xml = (
            XML_DECL + '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            '%s</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
            % (NS_A, NS_R, NS_P, "".join(shapes))
        )
        self.parts[part] = body_xml.encode("utf-8")
        self._add_override(part, CT_SLIDE)

        if notes:
            notes_part = self._add_notes(part, notes)
            add_rel(REL_NOTES, "../notesSlides/%s" % os.path.basename(notes_part))

        self.parts[_rels_path(part)] = _write_rels(rels).encode("utf-8")

        rid = self._next_rid()
        self.pres_rels.append({"id": rid, "type": REL_SLIDE, "target": "slides/slide%d.xml" % no})
        lst = self._sld_id_list()
        sld = ET.SubElement(lst, "{%s}sldId" % NS_P)
        sld.set("id", str(255 + no))
        sld.set("{%s}id" % NS_R, rid)
        if insert_at is not None:
            lst.remove(sld)
            lst.insert(max(0, min(insert_at, len(lst))), sld)
        self.slides.append({"no": no, "part": part, "layout": layout["name"], "notes": bool(notes)})
        return no

    def _notes_xml(self, text):
        paras = "".join(
            '<a:p><a:r><a:rPr lang="zh-CN" altLang="en-US" sz="1200" dirty="0"/><a:t>%s</a:t></a:r></a:p>'
            % _esc(t) for t in str(text).split("\n") if t.strip()
        ) or "<a:p/>"
        xml = (
            XML_DECL + '<p:notes xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr>'
            '</p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>'
            % (NS_A, NS_R, NS_P, paras)
        )
        return xml.encode("utf-8")

    def _add_notes(self, slide_part, text):
        no = self.next_notes_no
        self.next_notes_no += 1
        part = "ppt/notesSlides/notesSlide%d.xml" % no
        self.parts[part] = self._notes_xml(text)
        self._add_override(part, CT_NOTES)
        nrid = "rId2"
        rels = [
            {"id": "rId1", "type": REL_NOTES_MASTER,
             "target": "../notesMasters/%s" % os.path.basename(self._notes_master_part())},
            {"id": nrid, "type": REL_SLIDE, "target": "../slides/%s" % os.path.basename(slide_part)},
        ]
        self.parts[_rels_path(part)] = _write_rels(rels).encode("utf-8")
        return part

    # ---------- edit existing slides ----------
    def replace_slide_text(self, slide_index, title=None, body_lines=None, body_size=18):
        """Replace title/body text of an existing slide (edit mode)."""
        slides = self.tpl.existing_slides
        if slide_index >= len(slides):
            raise IndexError("no such slide")
        part = slides[slide_index]["part"]
        root = ET.fromstring(self.parts[part])
        touched = []
        for sp in root.iter("{%s}sp" % NS_P):
            ph = sp.find(".//{%s}nvPr/{%s}ph" % (NS_P, NS_P))
            if ph is None:
                continue
            typ = ph.get("type", "body")
            tx = sp.find("{%s}txBody" % NS_P)
            if tx is None:
                continue
            if typ in ("title", "ctrTitle") and title is not None:
                self._set_txbody(tx, [(title, 0)], 28 * 100)
                touched.append("title")
            elif typ in ("body", "obj") and body_lines is not None:
                self._set_txbody(tx, [(b, 0) for b in body_lines], body_size * 100)
                touched.append("body")
        self.parts[part] = XML_DECL.encode() + ET.tostring(root, encoding="utf-8")
        # ET adds its own declaration? tostring without xml_declaration -> none
        self.changes.append({"slide": slide_index + 1, "touched": touched})
        return touched

    def add_notes_to_slide(self, slide_index, text):
        """Attach speaker notes to an existing slide (edit mode)."""
        slides = self.tpl.existing_slides
        if slide_index >= len(slides):
            raise IndexError("no such slide")
        part = slides[slide_index]["part"]
        rels_path = _rels_path(part)
        rels = self.parts.get(rels_path, b"").decode("utf-8")
        m = re.search(r'<Relationship Id="(rId\d+)" Type="[^"]*notesSlide" Target="([^"]+)"', rels)
        if m:
            target = os.path.normpath(os.path.join("ppt/slides", m.group(2))).replace("\\", "/")
            if target in self.parts:
                self.parts[target] = self._notes_xml(text)
                self.changes.append({"slide": slide_index + 1, "notes": "updated"})
                return target
        notes_part = self._add_notes(part, text)
        if not rels:
            rels = _write_rels([])
        used = [int(x) for x in re.findall(r'Id="rId(\d+)"', rels)] or [0]
        rid = "rId%d" % (max(used) + 1)
        rel_xml = ('<Relationship Id="%s" Type="%s" Target="../notesSlides/%s"/>'
                   % (rid, REL_NOTES, os.path.basename(notes_part)))
        rels = rels.replace("</Relationships>", rel_xml + "</Relationships>")
        self.parts[rels_path] = rels.encode("utf-8")
        self.changes.append({"slide": slide_index + 1, "notes": "added"})
        return notes_part

    def _set_txbody(self, tx, paragraphs, size):
        for p in tx.findall("{%s}p" % NS_A):
            tx.remove(p)
        for text, lvl in paragraphs:
            p = ET.SubElement(tx, "{%s}p" % NS_A)
            r = ET.SubElement(p, "{%s}r" % NS_A)
            rpr = ET.SubElement(r, "{%s}rPr" % NS_A)
            rpr.set("lang", "zh-CN")
            rpr.set("sz", str(size))
            t = ET.SubElement(r, "{%s}t" % NS_A)
            t.text = text

    # ---------- save ----------
    def save(self, path):
        self.parts[self.tpl.pres_part] = XML_DECL.encode() + ET.tostring(self.pres, encoding="utf-8")
        self.parts[_rels_path(self.tpl.pres_part)] = _write_rels(self.pres_rels).encode("utf-8")
        self.parts["[Content_Types].xml"] = XML_DECL.encode() + ET.tostring(self.ct, encoding="utf-8")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in self.parts.items():
                z.writestr(name, data)
        return path


def slide_parts_in_order(z):
    """Slide parts in presentation order (sldIdLst), not part-name order."""
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
    relmap = {r.get("Id"): r.get("Target") for r in rels}
    lst = pres.find("{%s}sldIdLst" % NS_P)
    parts = []
    for sld in (lst if lst is not None else []):
        target = relmap.get(sld.get("{%s}id" % NS_R))
        if target:
            parts.append(os.path.normpath(os.path.join("ppt", target)).replace("\\", "/"))
    if not parts:
        parts = sorted([n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)],
                       key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    return parts


def read_slide_texts(path):
    """Return a list of slide texts in presentation order."""
    out = []
    with zipfile.ZipFile(path) as z:
        for n in slide_parts_in_order(z):
            root = ET.fromstring(z.read(n))
            texts = [t.text or "" for t in root.iter("{%s}t" % NS_A)]
            out.append(texts)
    return out


def read_notes(path):
    out = {}
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)]
        for n in names:
            root = ET.fromstring(z.read(n))
            out[n] = [t.text or "" for t in root.iter("{%s}t" % NS_A)]
    return out
