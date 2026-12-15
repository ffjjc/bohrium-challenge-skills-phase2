"""Source-preserving SVG editing, diffing and re-rendering.

Edits are applied at XML object level: only the addressed element (and the
attributes that must change with it) is touched.  Endpoint glyphs are derived
from the actual shaft geometry (line / polyline / common path segments), so a
vertical relation gets a horizontal bar and an oblique one gets a perpendicular
bar instead of a fixed ornament.

Everything else - ids, groups, transforms, defs, markers, clip paths and
unrelated text - is written back unchanged, and the diff plus fidelity report
proves it object by object.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

SHAPE_TAGS = ("line", "polyline", "polygon", "path", "rect", "circle", "ellipse")


def _tag(el: ET.Element) -> str:
    return el.tag.split("}")[-1]


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load(path: str) -> ET.ElementTree:
    return ET.parse(path)


def _index(tree: ET.ElementTree) -> Dict[str, ET.Element]:
    out: Dict[str, ET.Element] = {}
    for el in tree.getroot().iter():
        eid = el.get("id")
        if eid:
            out[eid] = el
    return out


def list_objects(path: str) -> List[Dict[str, Any]]:
    tree = load(path)
    out = []
    for el in tree.getroot().iter():
        eid = el.get("id")
        if not eid:
            continue
        tag = _tag(el)
        if tag == "text":
            text = "".join(el.itertext()).strip()
            vis = text
        elif tag == "g" and any(_tag(s) == "text" for s in el.iter()):
            text = ""
            vis = " ".join("".join(s.itertext()).strip() for s in el.iter()
                           if _tag(s) == "text").strip()
        else:
            text = ""
            vis = ""
        out.append({"id": eid, "tag": tag, "text": text, "visible_text": vis,
                    "rel": el.get("data-rel"), "src": el.get("data-src"),
                    "tgt": el.get("data-tgt"),
                    "class": el.get("class") or ""})
    return out


def find_id_by_text(path: str, text: str) -> Optional[str]:
    """Resolve a visible label to the id of the unique element that holds it.

    A label may be a <text id="..."> itself or a wrapper <g id="label:X"> that
    contains a <text> (the layout emitted by BioPath render).  If more than one
    element carries the same text, the target is ambiguous and None is returned
    (the caller reports it instead of editing the wrong object).
    """
    target = re.sub(r"\s+", " ", text or "").strip().lower()
    tree = load(path)
    exact = []
    partial = []
    for el in tree.getroot().iter():
        eid = el.get("id")
        if not eid:
            continue
        tag = _tag(el)
        if tag == "text":
            content = re.sub(r"\s+", " ", "".join(el.itertext())).strip().lower()
        elif tag == "g" and any(_tag(s) == "text" for s in el.iter()):
            content = re.sub(r"\s+", " ", "".join(el.itertext())).strip().lower()
        else:
            continue
        rec = (eid, tag)
        if content == target:
            exact.append(rec)
        elif target and target in content:
            partial.append(rec)
    for pool in (exact, partial):
        if pool:
            # prefer a directly addressable <text> when a group and its child
            # both match; otherwise require a single distinct id
            text_nodes = [eid for eid, tag in pool if tag == "text"]
            ids = sorted({eid for eid, _ in pool})
            if len(ids) == 1:
                return ids[0]
            if len(text_nodes) == 1 and len(ids) == 2:
                # typical nested case: one <text id=A> inside <g id=B>
                return text_nodes[0]
            return None
    return None


def legend_texts(path: str) -> str:
    tree = load(path)
    parts = []
    for el in tree.getroot().iter():
        eid = el.get("id") or ""
        if eid.startswith("legend:"):
            parts.append("".join(el.itertext()).strip())
        if (el.get("class") or "") == "legend" or eid == "legend":
            parts.append("".join(el.itertext()).strip())
    return " ".join(p for p in parts if p)


def _find_text_holder(el: ET.Element) -> Optional[ET.Element]:
    """Locate the element that actually carries visible text.

    Handles <text> directly, its first <tspan>, and a wrapper <g id="label:X">
    containing a <text> (the layout emitted by the BioPath renderer).  Returns
    None when the target has no visible text so callers fail loudly instead of
    writing text into a <g> where it would never render.
    """
    tag = _tag(el)
    if tag == "text":
        for child in el:
            if _tag(child) == "tspan":
                return child
        return el
    if tag == "g":
        for sub in el.iter():
            if _tag(sub) == "text":
                for child in sub:
                    if _tag(child) == "tspan":
                        return child
                return sub
    return None


def set_text(src: str, out: str, target_id: str, new_text: str) -> Dict[str, Any]:
    tree = load(src)
    idx = _index(tree)
    if target_id not in idx:
        raise KeyError(f"object id '{target_id}' not found")
    el = idx[target_id]
    holder = _find_text_holder(el)
    if holder is None:
        raise ValueError(f"object id '{target_id}' has no visible <text> element")
    old = "".join(holder.itertext()) if holder.tag.endswith("tspan") else (holder.text or "")
    holder.text = new_text
    tree.write(out, encoding="utf-8", xml_declaration=True)
    return {"operation": "set_text", "target": target_id, "old": old, "new": new_text,
            "file": out}


# ---------------------------------------------------------------- geometry
def _path_points(d: str) -> List[Tuple[float, float]]:
    """Points of the straight segments of an SVG path (common commands only)."""
    tokens = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|-?\d*\.?\d+(?:e[-+]?\d+)?", d or "")
    pts: List[Tuple[float, float]] = []
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    i = 0
    cmd = "M"
    while i < len(tokens):
        tok = tokens[i]
        if re.match(r"[A-Za-z]", tok):
            cmd = tok
            i += 1
            if cmd in "Zz":
                cur = start
                pts.append(cur)
            continue
        rel = cmd.islower()
        c = cmd.upper()
        try:
            if c in ("M", "L", "T"):
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                nxt = (cur[0] + x, cur[1] + y) if rel else (x, y)
                if c == "M":
                    start = nxt
                pts.append(nxt)
                cur = nxt
            elif c in ("H", "V"):
                v = float(tokens[i])
                i += 1
                nxt = (cur[0] + v, cur[1]) if (c == "H" and rel) else \
                      (cur[0], cur[1] + v) if rel else (v, cur[1]) if c == "H" else (cur[0], v)
                pts.append(nxt)
                cur = nxt
            elif c in ("C", "S", "Q"):
                step = 6 if c == "C" else 4
                vals = [float(x) for x in tokens[i:i + step]]
                i += step
                x, y = vals[-2], vals[-1]
                nxt = (cur[0] + x, cur[1] + y) if rel else (x, y)
                pts.append(nxt)
                cur = nxt
            elif c == "A":
                vals = [float(x) for x in tokens[i:i + 7]]
                i += 7
                x, y = vals[-2], vals[-1]
                nxt = (cur[0] + x, cur[1] + y) if rel else (x, y)
                pts.append(nxt)
                cur = nxt
            else:
                i += 1
        except (IndexError, ValueError):
            break
    return pts


def _shaft_points(el: ET.Element) -> List[Tuple[float, float]]:
    tag = _tag(el)
    try:
        if tag == "line":
            return [(float(el.get("x1", 0)), float(el.get("y1", 0))),
                    (float(el.get("x2", 0)), float(el.get("y2", 0)))]
        if tag in ("polyline", "polygon"):
            nums = [float(x) for x in re.findall(r"-?\d*\.?\d+(?:e[-+]?\d+)?",
                                                 el.get("points", ""))]
            return list(zip(nums[0::2], nums[1::2]))
        if tag == "path":
            return _path_points(el.get("d", ""))
    except (TypeError, ValueError):
        return []
    return []


def shaft_geometry(el: ET.Element) -> Optional[Dict[str, Any]]:
    """End point, tangent and start point of a shaft, or None if unsupported."""
    pts = _shaft_points(el)
    if len(pts) < 2:
        return None
    end, prev = pts[-1], pts[-2]
    dx, dy = end[0] - prev[0], end[1] - prev[1]
    norm = math.hypot(dx, dy)
    if norm < 1e-9:
        return None
    return {"start": pts[0], "end": end, "tangent": (dx / norm, dy / norm),
            "length": norm}


def _perpendicular(t: Tuple[float, float]) -> Tuple[float, float]:
    return (-t[1], t[0])


def _find_shaft(group: ET.Element) -> Optional[ET.Element]:
    for child in group:
        if (child.get("class") or "") == "shaft" and _tag(child) in SHAPE_TAGS:
            return child
    for child in group:
        if _tag(child) in ("line", "polyline", "path"):
            return child
    return None


def _apply_endpoint(group: ET.Element, kind: str) -> Dict[str, Any]:
    """Replace arrow / bar / dot using the actual shaft tangent."""
    for child in list(group):
        if (child.get("class") or "") in ("head", "bar", "dot"):
            group.remove(child)
    shaft = _find_shaft(group)
    info: Dict[str, Any] = {"degraded": False}
    if shaft is None:
        info.update(degraded=True, reason="no line/polyline/path shaft found")
        return info
    geom = shaft_geometry(shaft)
    if not geom:
        info.update(degraded=True,
                    reason=f"shaft geometry not resolvable for <{_tag(shaft)}>")
        return info
    ex, ey = geom["end"]
    tx, ty = geom["tangent"]
    nx, ny = _perpendicular((tx, ty))
    stroke = shaft.get("stroke") or "#111827"
    bar = 7.0
    if kind == "inhibition":
        if shaft.get("marker-end"):
            del shaft.attrib["marker-end"]
        el = ET.SubElement(group, f"{{{SVG_NS}}}line")
        el.set("class", "bar")
        el.set("x1", f"{ex + nx * bar:.2f}"); el.set("y1", f"{ey + ny * bar:.2f}")
        el.set("x2", f"{ex - nx * bar:.2f}"); el.set("y2", f"{ey - ny * bar:.2f}")
        el.set("stroke", stroke); el.set("stroke-width", "2.6")
        el.set("data-tangent", f"{tx:.3f},{ty:.3f}")
    elif kind == "binding":
        if shaft.get("marker-end"):
            del shaft.attrib["marker-end"]
        for px, py in (geom["start"], geom["end"]):
            dot = ET.SubElement(group, f"{{{SVG_NS}}}circle")
            dot.set("class", "dot"); dot.set("cx", f"{px:.2f}"); dot.set("cy", f"{py:.2f}")
            dot.set("r", "4"); dot.set("fill", stroke)
    else:
        # keep a real marker reference when the file already has one
        if shaft.get("marker-end"):
            info["marker"] = shaft.get("marker-end")
            return info
        length, width = 10.0, 5.5
        bx, by = ex - tx * length, ey - ty * length
        head = ET.SubElement(group, f"{{{SVG_NS}}}polygon")
        head.set("class", "head")
        head.set("points",
                 f"{ex:.2f},{ey:.2f} {bx + nx * width:.2f},{by + ny * width:.2f} "
                 f"{bx - nx * width:.2f},{by - ny * width:.2f}")
        head.set("fill", stroke)
        head.set("data-tangent", f"{tx:.3f},{ty:.3f}")
    return info


def set_relation(src: str, out: str, rel_id: str, new_kind: str) -> Dict[str, Any]:
    tree = load(src)
    idx = _index(tree)
    if rel_id not in idx:
        raise KeyError(f"relation id '{rel_id}' not found")
    group = idx[rel_id]
    old_kind = group.get("data-rel", "")
    group.set("data-rel", new_kind)
    info = _apply_endpoint(group, new_kind)
    tree.write(out, encoding="utf-8", xml_declaration=True)
    rec = {"operation": "set_relation", "target": rel_id, "old": old_kind,
           "new": new_kind, "file": out}
    rec.update({k: v for k, v in info.items() if k in ("degraded", "reason", "marker")})
    return rec


def set_style(src: str, out: str, target_id: str, props: Dict[str, str]) -> Dict[str, Any]:
    if isinstance(props, str):
        props = json.loads(props)
    tree = load(src)
    idx = _index(tree)
    if target_id not in idx:
        raise KeyError(f"object id '{target_id}' not found")
    el = idx[target_id]
    before = {k: el.get(k) for k in props}
    for key, value in props.items():
        el.set(key, str(value))
    tree.write(out, encoding="utf-8", xml_declaration=True)
    return {"operation": "set_style", "target": target_id, "before": before,
            "after": {k: str(v) for k, v in props.items()}, "file": out}


# ---------------------------------------------------------------- diff
def _collect(tree: ET.ElementTree) -> Dict[str, Any]:
    root = tree.getroot()
    ids, no_id = [], 0
    texts = tspans = 0
    styles, transforms, defs, markers, groups, images = set(), set(), 0, 0, 0, 0
    for el in root.iter():
        tag = _tag(el)
        eid = el.get("id")
        if eid:
            ids.append(eid)
        else:
            no_id += 1
        if tag == "text":
            texts += 1
        if tag == "tspan":
            tspans += 1
        if tag == "defs":
            defs += 1
        if tag == "marker":
            markers += 1
        if tag == "g":
            groups += 1
        if tag == "image":
            images += 1
        for attr in ("style", "fill", "stroke", "stroke-width", "font-family", "font-size"):
            if el.get(attr):
                styles.add((tag, attr, el.get(attr)))
        if el.get("transform"):
            transforms.add((eid or f"_{tag}", el.get("transform")))
    return {"ids": sorted(ids), "id_count": len(ids), "elements_without_id": no_id,
            "text_elements": texts, "tspan_elements": tspans, "defs": defs,
            "markers": markers, "groups": groups, "images": images,
            "styles": sorted(styles), "transforms": sorted(transforms)}


def _anon_map(tree: ET.ElementTree) -> Dict[str, Any]:
    """Stable structural signature of every element that has no id-bearing ancestor."""
    out: Dict[str, Any] = {}
    root = tree.getroot()

    def walk(el: ET.Element, path: str, under_id: bool) -> None:
        eid = el.get("id")
        has_id = under_id or bool(eid)
        tag = _tag(el)
        if not has_id:
            out[path] = {
                "tag": tag,
                "attrs": {k: v for k, v in sorted(el.attrib.items())},
                "text": re.sub(r"\s+", " ", (el.text or "")).strip(),
            }
        counts: Dict[str, int] = {}
        for child in list(el):
            ctag = _tag(child)
            idx = counts.get(ctag, 0)
            counts[ctag] = idx + 1
            walk(child, f"{path}/{ctag}[{idx}]", has_id)

    walk(root, f"{_tag(root)}[0]", False)
    return out


def _own_text(el: ET.Element) -> str:
    """Visible text owned by this element, excluding text inside id-bearing children.

    A renderer wraps labels as <g id="label:Hog1"><text>Hog1</text></g>.  The
    <text> child has no id, so a text edit must be attributed to the id-bearing
    wrapper; at the same time an outer group such as <g id="figure_1"> must not
    inherit every label's text or every edit would look like a change there.
    """
    if _tag(el) == "text":
        return re.sub(r"\s+", " ", "".join(el.itertext())).strip()
    parts: List[str] = []

    def walk(node: ET.Element) -> None:
        for child in node:
            if _tag(child) == "tspan" and node is el:
                continue
            if child.get("id"):
                continue
            if _tag(child) == "text":
                parts.append("".join(child.itertext()).strip())
            walk(child)

    walk(el)
    return " ".join(p for p in parts if p)


def diff_svg(before: str, after: str, allowed_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    tb, ta = load(before), load(after)
    ib, ia = _index(tb), _index(ta)
    allowed = set(allowed_ids or [])
    changes: List[Dict[str, Any]] = []
    non_target: List[str] = []
    anonymous_changes: List[Dict[str, Any]] = []
    ab, aa = _anon_map(tb), _anon_map(ta)
    for path in sorted(set(ab) | set(aa)):
        b_el, a_el = ab.get(path), aa.get(path)
        if b_el == a_el:
            continue
        item: Dict[str, Any] = {"path": path, "tag": (a_el or b_el).get("tag", "")}
        if b_el is None:
            item.update(kind="added", after=a_el)
        elif a_el is None:
            item.update(kind="removed", before=b_el)
        else:
            diff = {}
            for key in sorted(set(b_el["attrs"]) | set(a_el["attrs"])):
                if b_el["attrs"].get(key) != a_el["attrs"].get(key):
                    diff[key] = [b_el["attrs"].get(key), a_el["attrs"].get(key)]
            if b_el.get("text") != a_el.get("text"):
                diff["#text"] = [b_el.get("text"), a_el.get("text")]
            item.update(kind="changed", changes=diff)
        anonymous_changes.append(item)
        non_target.append("anonymous:" + path)
    for oid in sorted(set(ib) & set(ia)):
        eb, ea = ib[oid], ia[oid]
        attrs_b = dict(eb.attrib)
        attrs_a = dict(ea.attrib)
        diff = {}
        for key in set(attrs_b) | set(attrs_a):
            if attrs_b.get(key) != attrs_a.get(key):
                diff[key] = [attrs_b.get(key), attrs_a.get(key)]
        text_b = _own_text(eb)
        text_a = _own_text(ea)
        if text_b != text_a:
            diff["#text"] = [text_b, text_a]
        if diff:
            item = {"id": oid, "changes": diff}
            changes.append(item)
            allowed_here = any(oid == a or oid.startswith(a + ":") for a in allowed)
            if allowed and not allowed_here:
                non_target.append(oid)
    added = sorted(set(ia) - set(ib))
    removed = sorted(set(ib) - set(ia))
    for oid in added + removed:
        if allowed and not any(oid == a or oid.startswith(a + ":") for a in allowed):
            non_target.append(oid)
    cb, ca = _collect(tb), _collect(ta)
    preserved = {
        "ids_before": cb["id_count"], "ids_after": ca["id_count"],
        "ids_added": added, "ids_removed": removed,
        "elements_without_id_before": cb["elements_without_id"],
        "elements_without_id_after": ca["elements_without_id"],
        "text_before": cb["text_elements"], "text_after": ca["text_elements"],
        "tspan_before": cb["tspan_elements"], "tspan_after": ca["tspan_elements"],
        "defs_before": cb["defs"], "defs_after": ca["defs"],
        "markers_before": cb["markers"], "markers_after": ca["markers"],
        "groups_before": cb["groups"], "groups_after": ca["groups"],
        "images_before": cb["images"], "images_after": ca["images"],
    }
    preserved["styles_removed_from_existing"] = sorted(set(cb["styles"]) - set(ca["styles"]))
    preserved["styles_added"] = sorted(set(ca["styles"]) - set(cb["styles"]))
    preserved["transforms_changed"] = sorted(set(ca["transforms"]) - set(cb["transforms"]))
    preserved["untouched"] = all([
        preserved["text_before"] == preserved["text_after"],
        preserved["tspan_before"] == preserved["tspan_after"],
        preserved["defs_before"] == preserved["defs_after"],
        preserved["markers_before"] == preserved["markers_after"],
        preserved["groups_before"] == preserved["groups_after"],
        preserved["images_before"] == preserved["images_after"],
        not preserved["transforms_changed"],
        not preserved["styles_removed_from_existing"],
        not non_target,
    ])
    return {"changed": changes, "added": added, "removed": removed,
            "non_target_changes": non_target,
            "anonymous_changes": anonymous_changes,
            "anonymous_elements_before": len(ab), "anonymous_elements_after": len(aa),
            "sha256_before": _sha(before), "sha256_after": _sha(after),
            "preserved_ids": len(set(ib) & set(ia)), "preserved": preserved}


def fidelity_report(before: str, after: str, diff: Dict[str, Any]) -> Dict[str, Any]:
    allowed = {c["id"] for c in diff["changed"]} | set(diff["added"]) | set(diff["removed"])
    return {
        "changed_objects": sorted(allowed),
        "non_target_changes": diff["non_target_changes"],
        "untouched_structure": diff["preserved"]["untouched"],
        "ids_preserved": diff["preserved_ids"],
        "details": diff["preserved"],
        "note": ("object-level edit; attributes outside the changed objects are byte-identical "
                 "after re-serialisation" if diff["preserved"]["untouched"]
                 else "structure changed beyond the edited objects; see details"),
    }


# ---------------------------------------------------------------- rendering
def _register_fonts() -> List[str]:
    registered = []
    try:
        from svglib.fonts import register_font
    except Exception:
        return registered
    candidates = [("SimHei", "C:/Windows/Fonts/simhei.ttf"),
                  ("Microsoft YaHei", "C:/Windows/Fonts/msyh.ttc"),
                  ("SimSun", "C:/Windows/Fonts/simsun.ttc"),
                  ("Noto Sans CJK", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                  ("WenQuanYi", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")]
    for family, path in candidates:
        if os.path.exists(path):
            try:
                register_font(family, path)
                registered.append(family)
            except Exception:
                pass
    return registered


def render_svg(svg_path: str, out_dir: str, stem: str = "render", dpi: int = 150) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    info: Dict[str, Any] = {"svg": svg_path, "fonts": _register_fonts(), "pdf": None, "png": None}
    try:
        from svglib.svglib import svg2rlg
        from reportlab.graphics import renderPDF
    except Exception as exc:
        info["error"] = f"svglib/reportlab unavailable: {exc}"
        return info
    pdf_path = os.path.join(out_dir, stem + ".pdf")
    try:
        drawing = svg2rlg(svg_path)
        if drawing is None:
            info["error"] = "svg2rlg returned no drawing"
            return info
        renderPDF.drawToFile(drawing, pdf_path)
        info["pdf"] = {"path": pdf_path, "bytes": os.path.getsize(pdf_path)}
    except Exception as exc:
        info["error"] = f"svg->pdf failed: {type(exc).__name__}: {exc}"
        return info
    exe = shutil.which("pdftoppm")
    if exe:
        prefix = os.path.join(out_dir, stem)
        try:
            subprocess.run([exe, "-png", "-r", str(dpi), pdf_path, prefix],
                           capture_output=True, timeout=120, check=False)
            png = prefix + "-1.png"
            if os.path.exists(png):
                info["png"] = {"path": png, "bytes": os.path.getsize(png), "dpi": dpi}
        except Exception as exc:
            info["png_error"] = str(exc)
    else:
        info["png_error"] = "pdftoppm not available"
    return info


def pixel_diff(png_a: str, png_b: str, allowed_box: Optional[Tuple[int, int, int, int]] = None,
               threshold: int = 12) -> Dict[str, Any]:
    from PIL import Image, ImageChops
    a = Image.open(png_a).convert("RGB")
    b = Image.open(png_b).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size)
    diff = ImageChops.difference(a, b).convert("L")
    mask = diff.point(lambda v: 255 if v > threshold else 0)
    bbox = mask.getbbox()
    total = a.size[0] * a.size[1]
    changed = sum(1 for px in mask.getdata() if px)
    out: Dict[str, Any] = {"changed_pixels": changed, "total_pixels": total,
                           "changed_fraction": round(changed / total, 6),
                           "bbox": list(bbox) if bbox else None,
                           "size": list(a.size)}
    if allowed_box and bbox:
        x0, y0, x1, y1 = allowed_box
        outside = 0
        data = mask.load()
        for y in range(mask.size[1]):
            for x in range(mask.size[0]):
                if data[x, y] and not (x0 <= x <= x1 and y0 <= y <= y1):
                    outside += 1
        out["outside_allowed_box"] = outside
    return out


def _element_bbox(el: ET.Element) -> Optional[Tuple[float, float, float, float]]:
    tag = _tag(el)
    if tag in ("g", "svg", "a", "switch"):
        boxes = [b for b in (_element_bbox(child) for child in el) if b]
        if not boxes:
            return None
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))
    pts = _shaft_points(el) if tag in ("line", "polyline", "polygon", "path") else []
    try:
        if tag == "rect":
            x, y = float(el.get("x", 0)), float(el.get("y", 0))
            return (x, y, x + float(el.get("width", 0)), y + float(el.get("height", 0)))
        if tag in ("circle", "ellipse"):
            cx, cy = float(el.get("cx", 0)), float(el.get("cy", 0))
            rx = float(el.get("r", el.get("rx", 0)))
            ry = float(el.get("r", el.get("ry", 0)))
            return (cx - rx, cy - ry, cx + rx, cy + ry)
        if tag == "text":
            x, y = float(el.get("x", 0)), float(el.get("y", 0))
            size = float(re.sub(r"[^0-9.]", "", el.get("font-size", "12") or "12") or 12)
            return (x, y - size, x + size * 0.62 * len("".join(el.itertext())), y + size * 0.3)
    except (TypeError, ValueError):
        return None
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))
    return None


def changed_boxes(before: str, after: str, ids: List[str],
                  svg_size: Optional[Tuple[float, float]] = None,
                  png_size: Optional[Tuple[int, int]] = None) -> List[Tuple[float, float, float, float]]:
    """Bounding boxes (in pixels) of the edited objects, in SVG user units scaled to PNG."""
    ta, tb = load(before), load(after)
    ia, ib = _index(ta), _index(tb)
    boxes = []
    for oid in ids:
        for idx in (ia, ib):
            el = idx.get(oid)
            if el is None:
                continue
            box = _element_bbox(el)
            if box:
                boxes.append(box)
    if not boxes:
        return []
    root = ta.getroot()
    vw = vh = 0.0
    vb = root.get("viewBox")
    if vb:
        try:
            vw, vh = [float(x) for x in vb.replace(",", " ").split()[2:4]]
        except (ValueError, IndexError):
            vw = vh = 0.0
    if not vw or not vh:
        try:
            vw = float(re.sub(r"[^0-9.]", "", root.get("width", "0") or "0") or 0)
            vh = float(re.sub(r"[^0-9.]", "", root.get("height", "0") or "0") or 0)
        except ValueError:
            vw = vh = 0.0
    if png_size:
        sx = png_size[0] / vw if vw else 1.0
        sy = png_size[1] / vh if vh else 1.0
        boxes = [(x0 * sx, y0 * sy, x1 * sx, y1 * sy) for x0, y0, x1, y1 in boxes]
    pad = 6.0
    return [(x0 - pad, y0 - pad, x1 + pad, y1 + pad) for x0, y0, x1, y1 in boxes]


def pixel_diff_outside(png_a: str, png_b: str, diff: Dict[str, Any],
                       threshold: int = 12) -> Dict[str, Any]:
    """Changed pixels that fall outside every edited object's bounding box."""
    from PIL import Image, ImageChops
    a = Image.open(png_a).convert("RGB")
    b = Image.open(png_b).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size)
    mask = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > threshold else 0)
    boxes = [tuple(bx) for bx in (diff.get("boxes") or [])]
    data = mask.load()
    outside = 0
    total = 0
    for y in range(mask.size[1]):
        for x in range(mask.size[0]):
            if not data[x, y]:
                continue
            total += 1
            if not any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in boxes):
                outside += 1
    return {"size": list(a.size), "boxes_used": len(boxes),
            "changed_pixels": total, "outside_pixels": outside,
            "outside_fraction": round(outside / total, 6) if total else 0.0}
