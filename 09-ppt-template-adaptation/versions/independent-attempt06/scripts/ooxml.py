"""Minimal OOXML package utilities built on the standard library only.

The runtime environment may not provide python-pptx or lxml. Everything here uses
zipfile plus xml.etree.ElementTree so that the Skill can run on a bare Python 3.
"""
from __future__ import annotations

import io
import os
import posixpath
import re
import tempfile
import zipfile
from typing import Dict, Iterable, List, Optional, Tuple

import xml.etree.ElementTree as ET

EMU_PER_INCH = 914400
EMU_PER_CM = 360000

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}

for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)

REL_TYPE = {
    "slide": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
    "slideLayout": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout",
    "slideMaster": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster",
    "notesSlide": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide",
    "notesMaster": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster",
    "theme": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme",
    "image": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
    "chart": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart",
    "package": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/package",
    "hyperlink": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
    "diagramData": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData",
    "diagramLayout": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramLayout",
    "diagramQuickStyle": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramQuickStyle",
    "diagramColors": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramColors",
    "oleObject": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject",
    "video": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/video",
    "audio": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/audio",
    "media": "http://schemas.microsoft.com/office/2007/relationships/media",
    "chartColorStyle": "http://schemas.microsoft.com/office/2011/relationships/chartColorStyle",
    "chartStyle": "http://schemas.microsoft.com/office/2011/relationships/chartStyle",
    "customXml": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml",
}

CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_NOTES_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
CT_CHART = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
CT_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CT_PRESENTATION = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
CT_TEMPLATE = "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml"
CT_SLIDESHOW = "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml"

REL_NS = NS["pr"]


def qn(tag: str) -> str:
    prefix, _, local = tag.partition(":")
    if not local:
        return tag
    return "{%s}%s" % (NS[prefix], local)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_xml(data: bytes) -> ET.Element:
    return ET.fromstring(data)


def serialize_xml(element: ET.Element, with_declaration: bool = True) -> bytes:
    """Serialize XML, normalizing the two OPC package parts to a default namespace.

    [Content_Types].xml and *.rels are conventionally written with a default
    namespace. ElementTree would otherwise emit ``ct:Types`` / ``pr:Relationships``.
    That form is well-formed but is rejected or mis-read by several consumers
    (LibreOffice import filters, strict OOXML validators), so the package parts are
    always normalized here, at the single point where they are written.
    """
    uri = element.tag[1:].split("}")[0] if element.tag.startswith("{") else None
    prefix = "ct" if uri == NS["ct"] else ("pr" if uri == NS["pr"] else None)
    if prefix:
        ET.register_namespace("", uri)
    try:
        body = ET.tostring(element, encoding="utf-8", xml_declaration=False)
    finally:
        if prefix:
            ET.register_namespace(prefix, uri)
    if with_declaration:
        return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n' + body
    return body


class Package:
    """A zip-backed OOXML package with relationship helpers."""

    def __init__(self, path: Optional[str] = None):
        self.path = path
        self._parts: Dict[str, bytes] = {}
        self._order: List[str] = []
        if path:
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    self._parts[info.filename] = zf.read(info.filename)
                    self._order.append(info.filename)

    # -- basic part access -------------------------------------------------
    def names(self) -> List[str]:
        return list(self._order)

    def has(self, name: str) -> bool:
        return name in self._parts

    def read(self, name: str) -> bytes:
        return self._parts[name]

    def write_part(self, name: str, data: bytes) -> None:
        if name not in self._parts:
            self._order.append(name)
        self._parts[name] = data

    def remove_part(self, name: str) -> None:
        self._parts.pop(name, None)
        if name in self._order:
            self._order.remove(name)
        rels = self.rels_name(name)
        self._parts.pop(rels, None)
        if rels in self._order:
            self._order.remove(rels)

    @staticmethod
    def rels_name(part: str) -> str:
        folder, filename = posixpath.split(part)
        return posixpath.join(folder, "_rels", filename + ".rels")

    @staticmethod
    def base_dir(part: str) -> str:
        return posixpath.dirname(part)

    def unique_name(self, template: str) -> str:
        """template like 'ppt/slides/slide{}.xml'"""
        index = 1
        while True:
            candidate = template.format(index)
            if candidate not in self._parts:
                return candidate
            index += 1

    # -- relationships -----------------------------------------------------
    def rels(self, part: str) -> List[dict]:
        rels_part = self.rels_name(part)
        if rels_part not in self._parts:
            return []
        root = parse_xml(self._parts[rels_part])
        out = []
        for rel in root.findall("{%s}Relationship" % REL_NS):
            out.append({
                "id": rel.get("Id"),
                "type": rel.get("Type"),
                "target": rel.get("Target"),
                "mode": rel.get("TargetMode", "Internal"),
            })
        return out

    def set_rels(self, part: str, rels: Iterable[dict]) -> None:
        root = ET.Element("{%s}Relationships" % REL_NS)
        for rel in rels:
            attrs = {"Id": rel["id"], "Type": rel["type"], "Target": rel["target"]}
            if rel.get("mode") == "External":
                attrs["TargetMode"] = "External"
            ET.SubElement(root, "{%s}Relationship" % REL_NS, attrs)
        self.write_part(self.rels_name(part), serialize_xml(root))

    def add_rel(self, part: str, rel_type: str, target: str, mode: str = "Internal") -> str:
        rels = self.rels(part)
        used = {r["id"] for r in rels}
        index = 1
        while "rId%d" % index in used:
            index += 1
        rid = "rId%d" % index
        rels.append({"id": rid, "type": rel_type, "target": target, "mode": mode})
        self.set_rels(part, rels)
        return rid

    def resolve(self, part: str, target: str) -> str:
        if target.startswith("/"):
            return target.lstrip("/")
        base = self.base_dir(part)
        resolved = posixpath.normpath(posixpath.join(base, target))
        return resolved

    def related(self, part: str, rel_type: str) -> List[str]:
        out = []
        for rel in self.rels(part):
            if rel["type"] == rel_type and rel.get("mode") != "External":
                out.append(self.resolve(part, rel["target"]))
        return out

    # -- content types -----------------------------------------------------
    def content_types(self) -> ET.Element:
        return parse_xml(self._parts["[Content_Types].xml"])

    def save_content_types(self, root: ET.Element) -> None:
        self.write_part("[Content_Types].xml", serialize_xml(root))

    def ensure_override(self, part: str, content_type: str) -> None:
        root = self.content_types()
        part_name = "/" + part
        for node in root.findall("{%s}Override" % NS["ct"]):
            if node.get("PartName") == part_name:
                if node.get("ContentType") != content_type:
                    node.set("ContentType", content_type)
                self.save_content_types(root)
                return
        ET.SubElement(root, "{%s}Override" % NS["ct"],
                      {"PartName": part_name, "ContentType": content_type})
        self.save_content_types(root)

    def ensure_default(self, extension: str, content_type: str) -> None:
        root = self.content_types()
        ext = extension.lower()
        for node in root.findall("{%s}Default" % NS["ct"]):
            if node.get("Extension", "").lower() == ext:
                self.save_content_types(root)
                return
        ET.SubElement(root, "{%s}Default" % NS["ct"],
                      {"Extension": extension, "ContentType": content_type})
        self.save_content_types(root)

    def remove_override(self, part: str) -> None:
        root = self.content_types()
        part_name = "/" + part
        for node in list(root.findall("{%s}Override" % NS["ct"])):
            if node.get("PartName") == part_name:
                root.remove(node)
        self.save_content_types(root)

    # -- persistence -------------------------------------------------------
    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".pptx", dir=os.path.dirname(os.path.abspath(path)))
        os.close(fd)
        try:
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                # [Content_Types].xml must be present; order is not normative but keep it first
                names = list(self._order)
                if "[Content_Types].xml" in names:
                    names.remove("[Content_Types].xml")
                    names.insert(0, "[Content_Types].xml")
                for name in names:
                    zf.writestr(name, self._parts[name])
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def part_kind(name: str) -> str:
    if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
        return "slide"
    if name.startswith("ppt/slideLayouts/") and name.endswith(".xml"):
        return "layout"
    if name.startswith("ppt/slideMasters/") and name.endswith(".xml"):
        return "master"
    if name.startswith("ppt/notesSlides/") and name.endswith(".xml"):
        return "notes"
    if name.startswith("ppt/charts/") and name.endswith(".xml"):
        return "chart"
    if name.startswith("ppt/media/"):
        return "media"
    if name.startswith("ppt/theme/") and name.endswith(".xml"):
        return "theme"
    return "other"


def parse_emu(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


_SLIDE_NUM = re.compile(r"slide(\d+)\.xml$")


def slide_number(name: str) -> int:
    match = _SLIDE_NUM.search(name)
    return int(match.group(1)) if match else 0
