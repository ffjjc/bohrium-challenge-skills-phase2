"""Scene -> editable SVG.

Structure is deliberately editor-friendly:

* one ``<g>`` per semantic layer (background, groups, relations, entities, ...)
* one ``<g>`` per entity / relation / group / legend row, with a stable ``id``
* real ``<text>`` / ``<tspan>`` nodes (selectable, restylable, retypeable)
* ``data-*`` attributes carrying entity id, category, evidence ids and geometry
* ``<metadata>`` with a compact JSON projection of the IR and layout statistics

Nothing is flattened to an image, and no element relies on colour alone: relation
type is encoded by marker geometry and dash pattern, entity category by shape.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import ir as irmod
from . import util

LAYERS = [
    ("background", "Background"),
    ("panel", "Panels"),
    ("group", "Compartments"),
    ("chart-grid", "Chart grid"),
    ("chart-axis", "Chart axes"),
    ("relations", "Relations"),
    ("entities", "Entities"),
    ("edge-label-bg", "Edge labels"),
    ("edge-label", "Edge labels"),
    ("chart-bar", "Chart bars"),
    ("chart-tick", "Chart ticks"),
    ("chart-value", "Chart values"),
    ("chart-title", "Chart titles"),
    ("chart-axis-title", "Axis titles"),
    ("group-label", "Compartment labels"),
    ("panel-title", "Panel titles"),
    ("title", "Figure title"),
    ("subtitle", "Figure subtitle"),
    ("legend-title", "Legend title"),
    ("legend-symbol", "Legend symbols"),
    ("legend-label", "Legend labels"),
    ("footnote", "Footnotes"),
    ("note", "Notes"),
]
LAYER_INDEX = {r: i for i, (r, _) in enumerate(LAYERS)}

REL_ROLES = {"relation", "arrowhead"}
ENT_ROLES = {"entity", "entity-label", "entity-note", "badge"}


def layer_of(role):
    if role in REL_ROLES:
        return "relations"
    if role in ENT_ROLES:
        return "entities"
    # LAYERS is a list of (role, label) pairs, so membership must be tested
    # against the index; testing the list itself silently sent every layer to
    # "note" and let late primitives (contours, legends) paint over the nodes.
    return role if role in LAYER_INDEX else "note"

FONT_STACK = "'Arial', 'Helvetica', 'Noto Sans CJK SC', 'Source Han Sans SC', 'Microsoft YaHei', sans-serif"
# CJK text must name a CJK-capable family first: SVG/Cairo font fallback does not
# reliably move past an installed Latin-only font (Arial) to a later CJK family,
# which produced tofu boxes in PNG previews even though the SVG text was correct.
CJK_FONT_STACK = ("'Noto Sans CJK SC', 'Microsoft YaHei', 'Source Han Sans SC', "
                  "'PingFang SC', 'WenQuanYi Micro Hei', 'Arial', 'Helvetica', sans-serif")
_CJK_TEXT = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

_OWNER_PATTERNS = [
    re.compile(r"^(ent-.+?)-(?:shape|shape-outer|shape-inner|shape-accent|shape-fold|label|note|badge|badge-text)$"),
    re.compile(r"^(rel-.+?)-(?:path|label|label-bg|arrow|tbar|open|diamond|q)$"),
    re.compile(r"^(grp-.+?)-(?:label|box)$"),
    re.compile(r"^(panel-.+?)-(?:label|caption|box)$"),
]
_SELF_IDS = {"figure-title", "figure-subtitle", "legend-title"}


def _owner(eid):
    if not eid or eid in _SELF_IDS or eid.startswith("legend-") or eid.startswith("chart-"):
        return None
    for pat in _OWNER_PATTERNS:
        m = pat.match(eid)
        if m:
            return m.group(1)
    return eid


def _n(v):
    """Compact numeric formatting for SVG attributes."""
    if isinstance(v, float):
        if abs(v - round(v)) < 1e-6:
            return str(int(round(v)))
        return ("%.2f" % v).rstrip("0").rstrip(".")
    return str(v)


def _attr(name, value):
    if value is None or value == "":
        return ""
    return " %s=%s" % (name, quoteattr(str(value)))


def _font_attrs(p):
    text = "".join(p.get("lines") or [])
    cjk = bool(_CJK_TEXT.search(text))
    s = _attr("font-family", CJK_FONT_STACK if cjk else FONT_STACK)
    if cjk:
        s += ' xml:lang="zh"'
    s += _attr("font-size", _n(p["size"]))
    if p.get("weight") == "bold":
        s += ' font-weight="bold"'
    if p.get("italic"):
        s += ' font-style="italic"'
    s += _attr("text-anchor", p.get("anchor", "middle"))
    s += _attr("fill", p.get("fill", "#1A1A1A"))
    if p.get("opacity") is not None:
        s += _attr("opacity", _n(p["opacity"]))
    return s


def _text_svg(p, extra=""):
    x, y = p["x"], p["y"]
    lh = round(p["size"] * 1.22 + 1.0, 2)
    t = '<text x="%s" y="%s"%s%s>' % (_n(x), _n(y), _font_attrs(p), extra)
    t += "<tspan x=\"%s\" dy=\"0\">%s</tspan>" % (_n(x), escape(p["lines"][0] if p["lines"] else ""))
    for line in p["lines"][1:]:
        t += "<tspan x=\"%s\" dy=\"%s\">%s</tspan>" % (_n(x), _n(lh), escape(line))
    t += "</text>"
    return t


def _dash(p):
    return _attr("stroke-dasharray", p.get("dash")) if p.get("dash") else ""


def _style(p, fill_default="none", stroke_default="none"):
    s = _attr("fill", p.get("fill", fill_default))
    s += _attr("stroke", p.get("stroke", stroke_default))
    if p.get("stroke") not in (None, "none"):
        s += _attr("stroke-width", _n(p.get("sw", 1.0)))
        s += ' stroke-linejoin="%s"' % p.get("linejoin", "miter")
        s += ' stroke-linecap="%s"' % p.get("linecap", "butt")
    s += _dash(p)
    if p.get("opacity") is not None:
        s += _attr("opacity", _n(p["opacity"]))
    return s


_DATA_META = {
    "dataset": "data-dataset-id",
    "category": "data-category",
    "series": "data-series",
    "value": "data-value",
    "error": "data-error",
    "row": "data-row",
    "column": "data-column",
    "evidence": "data-evidence",
    "unit": "data-unit",
}


def _meta_attrs(p):
    """Emit data-* attributes that bind a chart mark to its source table cell.

    Only whitelisted scalar metadata is emitted; ids and values stay stable so an
    independent reader can join SVG geometry back to ir.json and the CSV digest.
    """
    out = ""
    for key, value in (p.get("meta") or {}).items():
        attr = _DATA_META.get(key)
        if not attr or value is None or value == "":
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, float):
            value = _n(value)
        out += _attr(attr, value)
    return out


def _prim_svg(p):
    k = p["kind"]
    eid = p.get("id")
    common = (_attr("id", eid) if eid else "") + _meta_attrs(p)
    if k == "rect":
        rx = _attr("rx", _n(p["rx"])) if p.get("rx") else ""
        return "<rect%s x=\"%s\" y=\"%s\" width=\"%s\" height=\"%s\"%s%s/>" % (
            common, _n(p["x"]), _n(p["y"]), _n(p["w"]), _n(p["h"]), rx, _style(p))
    if k == "ellipse":
        return "<ellipse%s cx=\"%s\" cy=\"%s\" rx=\"%s\" ry=\"%s\"%s/>" % (
            common, _n(p["cx"]), _n(p["cy"]), _n(p["rx"]), _n(p["ry"]), _style(p))
    if k == "polygon":
        pts = " ".join("%s,%s" % (_n(x), _n(y)) for x, y in p["points"])
        return "<polygon%s points=\"%s\"%s/>" % (common, pts, _style(p))
    if k == "path":
        d = _path_d(p["d"])
        return "<path%s d=\"%s\"%s/>" % (common, d, _style(p))
    if k == "text":
        return _text_svg(p, common)
    return ""


def _path_d(cmds):
    out = []
    for c in cmds:
        op = c[0]
        vals = c[1:]
        if op == "Z":
            out.append("Z")
        else:
            out.append(op + " " + " ".join(_n(v) for v in vals))
    return " ".join(out)


def _owner_attrs(owner, scene, ir):
    """data-* attributes for the owning group."""
    attrs = ""
    if not owner:
        return attrs
    attrs += _attr("id", owner)
    if owner.startswith("ent-"):
        e = next((x for x in ir["entities"] if "ent-" + util.safe_id(x["id"]) == owner), None)
        if e:
            attrs += _attr("class", "entity")
            attrs += _attr("data-entity-id", e["id"])
            attrs += _attr("data-category", e["category"])
            attrs += _attr("data-evidence", " ".join(e.get("evidence", [])))
            attrs += _attr("data-confidence", e.get("confidence"))
            g = scene.get("nodes", {}).get(e["id"])
            if g:
                attrs += _attr("data-x", _n(g["x"]))
                attrs += _attr("data-y", _n(g["y"]))
                attrs += _attr("data-w", _n(g["w"]))
                attrs += _attr("data-h", _n(g["h"]))
            attrs += ' aria-label=%s' % quoteattr("%s (%s)" % (e["label"], e["category"]))
    elif owner.startswith("rel-"):
        r = next((x for x in ir["relations"] if "rel-" + util.safe_id(x["id"]) == owner), None)
        if r:
            attrs += _attr("class", "relation")
            attrs += _attr("data-relation-id", r["id"])
            attrs += _attr("data-type", r["type"])
            attrs += _attr("data-source", r["source"])
            attrs += _attr("data-target", r["target"])
            attrs += _attr("data-evidence", " ".join(r.get("evidence", [])))
            attrs += _attr("data-confidence", r.get("confidence"))
    elif owner.startswith("grp-"):
        g = next((x for x in ir["groups"] if "grp-" + util.safe_id(x["id"]) == owner), None)
        if g:
            attrs += _attr("class", "compartment")
            attrs += _attr("data-group-id", g["id"])
            attrs += _attr("data-members", " ".join(g.get("members", [])))
    elif owner.startswith("panel-"):
        attrs += _attr("class", "panel")
        attrs += _attr("data-panel-id", owner[len("panel-"):])
    elif owner.startswith("legend-") or owner == "legend-title":
        attrs += _attr("class", "legend")
    elif owner.startswith("chart-"):
        attrs += _attr("class", "chart")
    elif owner.startswith("figure-") or owner == "figure-title":
        attrs += _attr("class", "figure-title")
    return attrs


def build_svg(scene, ir, meta_extra=None):
    width, height = scene["width"], scene["height"]
    prims = list(scene["primitives"])

    # group primitives per layer, preserving order inside the layer
    per_layer = {role: [] for role, _ in LAYERS}
    owners = []  # ordered list of (layer, owner) to keep reading order stable
    seen_owner = {}
    for p in prims:
        role = layer_of(p.get("role", "note"))
        per_layer[role].append(p)
        owner = _owner(p.get("id"))
        if owner and owner not in seen_owner:
            seen_owner[owner] = role
            owners.append(owner)

    proj = irmod.ir_for_embedding(ir)
    meta = {
        "generator": "scidiagram.svgout/1.0",
        "ir": proj,
        "layout": {
            "mode": scene.get("mode"),
            "width": width, "height": height,
            "scale": scene.get("scale", 1.0),
            "nodes": scene.get("nodes", {}),
            "warnings": scene.get("warnings", []),
        },
        "export_hint": ir.get("export_profile", {}),
    }
    if meta_extra:
        meta.update(meta_extra)

    out = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'version="1.1" width="%s" height="%s" viewBox="0 0 %s %s" '
        'role="img" aria-labelledby="svg-title">' % (_n(width), _n(height), _n(width), _n(height)))
    out.append("<title id=\"svg-title\">%s</title>" % escape(ir.get("title") or "Scientific diagram"))
    desc = (ir.get("summary") or "").strip()
    if not desc:
        desc = "%d entities, %d relations, %d groups; evidence ids embedded as data-evidence." % (
            len(ir["entities"]), len(ir["relations"]), len(ir["groups"]))
    out.append("<desc>%s</desc>" % escape(desc))
    out.append('<metadata id="scidiagram-metadata">%s</metadata>' % escape(json.dumps(meta, ensure_ascii=False)))
    out.append('<defs><style type="text/css"><![CDATA[ text { font-kerning: normal; } .entity text, .relation text { user-select: text; } ]]></style></defs>')

    # background
    bg = scene.get("background", "#FFFFFF")
    out.append('<g id="layer-background" class="layer" data-layer="background">')
    out.append('<rect id="canvas-background" x="0" y="0" width="%s" height="%s" fill="%s"/>' % (
        _n(width), _n(height), bg))
    out.append("</g>")

    seen_group_ids = {}
    for role, label in LAYERS:
        items = per_layer.get(role) or []
        if not items:
            continue
        if role == "background":
            continue
        out.append('<g id="layer-%s" class="layer" data-layer="%s" aria-label=%s>' % (
            role.replace("-", "_"), role, quoteattr(label)))
        # group by owner inside the layer
        groups = {}
        order = []
        for p in items:
            owner = _owner(p.get("id"))
            key = owner or "__loose__"
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(p)
        for key in order:
            if key == "__loose__":
                for p in groups[key]:
                    out.append(_prim_svg(p))
                continue
            oa = _owner_attrs(key, scene, ir)
            if key in seen_group_ids:
                # the same owner can appear in more than one layer (e.g. a
                # connector and its label), so later groups get a unique suffix
                seen_group_ids[key] += 1
                oa = re.sub(r'id="%s"' % re.escape(key),
                            'id="%s-%s-%d"' % (key, role, seen_group_ids[key]), oa, count=1)
            else:
                seen_group_ids[key] = 0
            out.append("<g%s>" % oa)
            # <title> improves inspection in editors
            ent = next((e for e in ir["entities"] if key == "ent-" + util.safe_id(e["id"])), None)
            if ent:
                ev = ", ".join(ent.get("evidence", [])) or "no evidence"
                out.append("<title>%s [%s] evidence: %s</title>" % (escape(ent["label"]), ent["category"], escape(ev)))
            rel = next((r for r in ir["relations"] if key == "rel-" + util.safe_id(r["id"])), None)
            if rel:
                out.append("<title>%s: %s -&gt; %s (%s)</title>" % (
                    escape(rel["id"]), escape(rel["source"]), escape(rel["target"]), escape(rel["type"])))
            for p in groups[key]:
                out.append(_prim_svg(p))
            out.append("</g>")
        out.append("</g>")

    out.append("</svg>")
    return "\n".join(out) + "\n"


def write_svg(scene, ir, path, meta_extra=None):
    svg = build_svg(scene, ir, meta_extra)
    util.write_text(path, svg)
    return {
        "path": str(path),
        "bytes": len(svg.encode("utf-8")),
        "width": scene["width"],
        "height": scene["height"],
        "text_elements": svg.count("<text"),
        "groups": svg.count("<g "),
        "entities": len(ir["entities"]),
        "relations": len(ir["relations"]),
    }
