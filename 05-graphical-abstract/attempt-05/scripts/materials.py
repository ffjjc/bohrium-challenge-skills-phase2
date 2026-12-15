#!/usr/bin/env python3
"""M2 - original material reading.

Supported: markdown/text, JSON, CSV/TSV, PDF (real text extraction), SVG, and
raster images. Every extracted fact keeps a locator that can be re-checked:
line number for text, page number for PDF, row/column for tables, JSON pointer
for JSON, object id for SVG.

Rules kept deliberately strict:
  * a PDF is only "read" if text extraction actually returned text; an
    image-only PDF is reported as ``ocr_required`` rather than guessed;
  * numbers are kept with the unit and condition found next to them;
  * raster images are recorded as non-semantic evidence, never as data.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

NUM_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:\s*[×x]\s*10\^?[-+]?\d+)?")
UNIT_RE = re.compile(r"(?:mg|g|kg|µg|ug|ng|mL|ml|L|µL|uL|mM|µM|uM|nM|M|%|h|min|s|ms|K|°C|nm|µm|um|mm|cm|m|"
                     r"kPa|MPa|GPa|Pa|eV|V|mV|mA|A|W|mW|J|kJ|mol|mmol|d|days|weeks|rpm|Da|kDa|"
                     r"mg/mL|mg/kg|μg/mL|cells|n)")


def _split_pages(text):
    return [p for p in text.split("\f")]


def read_pdf(path):
    out = {"kind": "pdf", "pages": [], "text": "", "status": "unreadable", "notes": []}
    exe = None
    for cand in ("pdftotext",):
        from shutil import which
        exe = which(cand)
        if exe:
            break
    if not exe:
        out["notes"].append("pdftotext not available; PDF text extraction skipped")
        return out
    try:
        res = subprocess.run([exe, "-layout", "-enc", "UTF-8", path, "-"],
                             capture_output=True, timeout=120)
        text = res.stdout.decode("utf-8", "replace")
    except Exception as exc:  # pragma: no cover - environment dependent
        out["notes"].append("pdftotext failed: %s" % exc)
        return out
    pages = _split_pages(text)
    out["pages"] = [{"page": i + 1, "text": p, "chars": len(p.strip())} for i, p in enumerate(pages)]
    out["text"] = text
    total = sum(p["chars"] for p in out["pages"])
    out["status"] = "text_extracted" if total > 40 else "ocr_required"
    out["total_chars"] = total
    if out["status"] == "ocr_required":
        out["notes"].append("extracted text is too short; the PDF is probably scanned "
                            "and would need OCR, which is not performed here")
    # page-level numeric evidence, so later stages can point at a page
    for p in out["pages"]:
        nums = []
        for m in NUM_RE.finditer(p["text"]):
            tail = p["text"][m.end():m.end() + 12]
            um = UNIT_RE.match(tail.strip()[:8])
            nums.append({"value": m.group(0), "unit": um.group(0) if um else None,
                         "locator": "p%d:L%d" % (p["page"], p["text"][:m.start()].count("\n") + 1)})
        p["numbers"] = nums[:80]
    return out


def read_table(path):
    ext = os.path.splitext(path)[1].lower()
    delim = "\t" if ext == ".tsv" else ","
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        rows = list(csv.reader(fh, delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return {"kind": "table", "status": "empty", "headers": [], "rows": [], "notes": ["no rows"]}
    headers = rows[0]
    body = rows[1:]
    recs = []
    for i, r in enumerate(body, start=1):
        rec = {}
        for j, h in enumerate(headers):
            rec[h or ("col%d" % j)] = r[j] if j < len(r) else ""
        rec["_row"] = i
        recs.append(rec)
    return {"kind": "table", "status": "parsed", "headers": headers, "rows": recs,
            "n_rows": len(recs), "n_cols": len(headers),
            "locator_scheme": "row index counts data rows after the header"}


def read_json_material(path):
    data = core.load_json(path)
    flat = []

    def walk(node, ptr):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, ptr + "/" + str(k))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, ptr + "/" + str(i))
        else:
            flat.append({"pointer": ptr or "/", "value": node, "type": type(node).__name__})

    walk(data, "")
    return {"kind": "json", "status": "parsed", "data": data, "leaves": flat[:400],
            "n_leaves": len(flat),
            "text": json.dumps(data, ensure_ascii=False, indent=1, default=str)[:200000]}


def read_svg_material(path):
    """Inventory an SVG material. Uses lxml when present, stdlib otherwise."""
    try:
        from lxml import etree
        tree = etree.parse(path)
        root = tree.getroot()

        def local(el):
            return etree.QName(el).localname
    except Exception:
        import xml.etree.ElementTree as ET
        root = ET.parse(path).getroot()

        def local(el):
            return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
    objs = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        tag = local(el)
        if tag in ("svg", "defs", "marker", "style", "title", "desc"):
            continue
        objs.append({"id": el.get("id"), "tag": tag,
                     "text": (el.text or "").strip() if tag in ("text", "tspan") else "",
                     "attrs": {k: v for k, v in el.attrib.items() if k in
                               ("x", "y", "width", "height", "cx", "cy", "r", "fill", "stroke", "transform")}})
    return {"kind": "svg", "status": "parsed", "objects": objs,
            "n_objects": len(objs), "canvas": {"width": root.get("width"), "height": root.get("height"),
                                               "viewBox": root.get("viewBox")}}


def read_image(path):
    info = {"kind": "image", "status": "registered", "notes": []}
    try:
        from PIL import Image
        with Image.open(path) as im:
            info.update({"width": im.size[0], "height": im.size[1], "mode": im.mode,
                         "format": im.format})
    except Exception as exc:
        info["status"] = "unreadable"
        info["notes"].append(str(exc))
    info["notes"].append("raster image: treated as non-semantic evidence; no pixel values are quoted as data")
    return info


def read_text_material(path):
    text = core.read_text(path)
    lines = text.splitlines()
    nums = []
    for i, ln in enumerate(lines, start=1):
        for m in NUM_RE.finditer(ln):
            tail = ln[m.end():m.end() + 10].strip()
            um = UNIT_RE.match(tail)
            nums.append({"value": m.group(0), "unit": um.group(0) if um else None, "locator": "L%d" % i})
    return {"kind": "text", "status": "parsed", "text": text, "lines": len(lines),
            "numbers": nums[:200], "locator_scheme": "1-based line numbers"}


def read_material(path, root):
    rel = core.rel_to(path, root)
    base = {"path": rel, "abs_path": os.path.abspath(path), "name": os.path.basename(path),
            "sha256": core.sha256_file(path) if os.path.exists(path) else None,
            "size_bytes": os.path.getsize(path) if os.path.exists(path) else None}
    if not os.path.exists(path):
        base.update({"kind": "missing", "status": "missing", "notes": ["file not found"]})
        return base
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            base.update(read_pdf(path))
        elif ext in (".csv", ".tsv"):
            base.update(read_table(path))
        elif ext == ".json":
            base.update(read_json_material(path))
        elif ext == ".svg":
            base.update(read_svg_material(path))
        elif ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"):
            base.update(read_image(path))
        else:
            base.update(read_text_material(path))
    except Exception as exc:
        base.update({"kind": ext.lstrip(".") or "unknown", "status": "error", "notes": [str(exc)]})
    return base


def run(run_inputs_path, out_dir):
    ri = core.load_json(run_inputs_path)
    if not ri:
        return {"ok": False, "error": "run_inputs.json not found; run preflight first"}
    root = os.path.dirname(os.path.abspath(ri["inputs"]["case_path"]))
    mats = []
    refused = 0
    for m in ri.get("materials", []):
        if m.get("within_root") is False or m.get("path_issue"):
            refused += 1
            mats.append({"name": m.get("name"), "declared_path": m.get("declared_path"),
                         "status": "path_refused", "issue": m.get("path_issue") or "outside_material_root",
                         "kind": None})
            continue
        strict_root = core.safe_path(m.get("declared_path", ""), root)
        if not strict_root.get("ok"):
            # re-checked at read time: a path that escapes the material root is
            # never opened, even if preflight recorded it as inside
            refused += 1
            mats.append({"name": m.get("name"), "declared_path": m.get("declared_path"),
                         "status": "path_refused", "issue": strict_root.get("reason"), "kind": None})
            continue
        mats.append(read_material(strict_root.get("real") or m["resolved_path"], root))
    # the task brief itself is material too, but it is instructions, not evidence
    summary = {
        "schema": "scigraph.materials/1",
        "root": root,
        "materials": mats,
        "counts": {"total": len(mats),
                   "readable": sum(1 for m in mats if m.get("status") in ("parsed", "text_extracted", "registered")),
                   "missing": sum(1 for m in mats if m.get("status") == "missing"),
                   "refused": refused,
                   "ocr_required": sum(1 for m in mats if m.get("status") == "ocr_required")},
        "notes": [],
    }
    if summary["counts"]["missing"]:
        summary["notes"].append("some declared materials are missing; the run continues with what exists "
                                "and the gap is reported in result.json")
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, "materials.json"), summary)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description="M2 read materials")
    ap.add_argument("--run-inputs", default="/app/work/run_inputs.json")
    ap.add_argument("--out", "--work", dest="out", default="/app/work")
    a = ap.parse_args(argv)
    s = run(a.run_inputs, a.out)
    print(json.dumps({"ok": "error" not in s, "counts": s.get("counts", {})}, ensure_ascii=False, indent=2))
    return 0 if "error" not in s else 2


if __name__ == "__main__":
    raise SystemExit(main())
