#!/usr/bin/env python3
"""M7 - editable SVG scene writer.

Turns the internal scene into a real SVG document: stable ids, semantic groups,
text kept as <text>/<tspan>, charts as native vector marks, and an id layer that
stays byte-stable across runs of the same input.

The writer refuses to embed a raster image as the whole figure; an image layer
is allowed only when the case actually supplies a raster and the element is
marked as a photographic layer.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402


def write_svg(scene_dict, out_path, font=None):
    font = font or core.FontBook()
    svg = core.scene_to_svg(scene_dict, font)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(svg)
    return {"path": out_path, "bytes": os.path.getsize(out_path), "sha256": core.sha256_file(out_path),
            "elements": len(scene_dict.get("elements", [])),
            "font_metrics_source": font.metrics_source}


def audit(scene_dict, svg_text):
    """Structural audit of the emitted SVG: ids unique, references resolve.

    lxml is preferred; when it is absent the standard library parser takes over
    so that generating a figure never depends on an optional package.
    """
    issues = []
    parser_name = "lxml"
    try:
        from lxml import etree
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        try:
            root = etree.fromstring(svg_text.encode("utf-8"), parser)
        except Exception as exc:
            return {"parse": "failed", "error": str(exc), "issues": [{"type": "invalid_xml"}]}
        localname = lambda el: etree.QName(el).localname
    except Exception:
        import xml.etree.ElementTree as ET
        parser_name = "stdlib"
        try:
            root = ET.fromstring(svg_text.encode("utf-8"))
        except Exception as exc:
            return {"parse": "failed", "error": str(exc), "issues": [{"type": "invalid_xml"}]}

        def localname(el):
            return el.tag.rsplit("}", 1)[-1]

    ids = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        i = el.get("id")
        if i:
            ids[i] = ids.get(i, 0) + 1
    dup = [k for k, v in ids.items() if v > 1]
    if dup:
        issues.append({"type": "duplicate_id", "ids": dup[:10]})
    refs = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        for attr in ("marker-end", "marker-start"):
            v = el.get(attr)
            if v and v.startswith("url(#"):
                refs.append(v[5:-1])
    missing = [r for r in refs if r not in ids]
    if missing:
        issues.append({"type": "missing_reference", "refs": sorted(set(missing))})
    texts = sum(1 for el in root.iter() if localname(el) == "text")
    images = sum(1 for el in root.iter() if localname(el) == "image")
    scripts = sum(1 for el in root.iter() if localname(el) == "script")
    ext = [el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") for el in root.iter()
           if localname(el) == "image"]
    remote = [h for h in ext if h and h.startswith(("http://", "https://", "//"))]
    if scripts:
        issues.append({"type": "script_element_present", "count": scripts})
    if remote:
        issues.append({"type": "remote_resource_reference", "hrefs": remote})
    return {"parse": "ok", "parser": parser_name, "ids": len(ids), "text_elements": texts,
            "image_elements": images, "issues": issues}


def run(scene_path, out_path):
    scene = core.load_json(scene_path)
    if not scene:
        return {"ok": False, "error": "scene.json not found"}
    info = write_svg(scene, out_path)
    svg_text = core.read_text(out_path)
    info["audit"] = audit(scene, svg_text)
    info["ok"] = info["audit"]["parse"] == "ok" and not info["audit"]["issues"]
    # the audit record is kept next to the scene so a reviewer can see which XML
    # parser was used (lxml, or the stdlib fallback when lxml is absent)
    try:
        wdir = os.path.dirname(os.path.abspath(scene_path))
        core.save_json(os.path.join(wdir, "svg_audit.json"),
                       dict(info["audit"], svg=out_path, bytes=info.get("bytes")))
    except Exception:
        pass
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(description="M7 write editable SVG")
    ap.add_argument("--scene", default="/app/work/scene.json")
    ap.add_argument("--out", "--svg", dest="out", default="/app/output/graphical_abstract.svg")
    a = ap.parse_args(argv)
    info = run(a.scene, a.out)
    print(json.dumps({k: info.get(k) for k in ("ok", "path", "bytes", "elements", "audit")},
                     ensure_ascii=False, indent=2, default=str))
    return 0 if info.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
