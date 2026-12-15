#!/usr/bin/env python3
"""source_reader.py — read the case materials that actually exist.

Rules enforced here:
  * file type is decided by content sniffing first, extension second;
  * every evidence record carries the real path, a SHA-256 of that file, and a
    locator (line range, PDF page, or SVG element id);
  * a quote stored in an evidence record is the literal text found at that
    locator, so a later check can prove the quote exists;
  * nothing is inferred from a file name or from a domain label.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".log", ".yaml", ".yml"}
JSON_EXT = {".json"}
SVG_EXT = {".svg"}
RASTER_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
PDF_EXT = {".pdf"}
MAX_TEXT_CHARS = 400_000


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sniff(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(1024)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8") or head.startswith(b"GIF8"):
        return "raster"
    stripped = head.lstrip()
    if stripped.startswith(b"<?xml") or stripped.startswith(b"<svg"):
        return "svg"
    ext = os.path.splitext(path)[1].lower()
    if ext in JSON_EXT:
        return "json"
    if ext in TEXT_EXT:
        return "text"
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


def read_text(path: str) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), enc
        except UnicodeDecodeError:
            continue
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", errors="replace"), "utf-8/replace"


def pdf_text(path: str) -> dict:
    """Extract text with the poppler binary if present. No OCR fallback here."""
    exe = shutil.which("pdftotext")
    if not exe:
        return {"ok": False, "reason": "pdftotext not on PATH", "pages": []}
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "o.txt")
        try:
            proc = subprocess.run([exe, "-layout", path, out], capture_output=True, timeout=120)
        except Exception as exc:
            return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", "pages": []}
        if proc.returncode != 0 or not os.path.isfile(out):
            return {"ok": False, "reason": (proc.stderr or b"").decode("utf-8", "replace")[:300], "pages": []}
        text, enc = read_text(out)
    pages = text.split("\f")
    return {"ok": True, "encoding": enc, "pages": pages, "char_count": len(text)}


def svg_texts(path: str) -> dict:
    """Every element that carries an id, with its tag and any text it holds.

    Non-text objects (rect, line, g ...) are legitimate evidence targets: an
    existing figure's connection line or component body is the source for a
    relation or an entity, and its identity is its element id plus tag.
    """
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return {"ok": False, "reason": f"XML parse error: {exc}", "elements": []}
    root = tree.getroot()
    elements = []
    for el in root.iter():
        eid = el.get("id")
        if not eid:
            continue
        tag = el.tag.split("}")[-1]
        txt = "".join(el.itertext()).strip()
        geo = {}
        for k in ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry",
                  "x1", "y1", "x2", "y2", "points", "d",
                  "data-from", "data-to", "data-from-node", "data-to-node",
                  "data-source", "data-target"):
            v = el.get(k)
            if v is not None:
                geo[k] = v
        elements.append({"element_id": eid, "tag": tag, "text": txt,
                         "x": el.get("x"), "y": el.get("y"),
                         "class": el.get("class"), "fill": el.get("fill"), "geom": geo})
    return {"ok": True, "root_id": root.get("id"), "viewbox": root.get("viewBox"),
            "width": root.get("width"), "height": root.get("height"), "elements": elements}


def raster_info(path: str) -> dict:
    info = {"ok": False}
    try:
        from PIL import Image  # optional
        with Image.open(path) as im:
            info = {"ok": True, "size": list(im.size), "mode": im.mode, "format": im.format}
    except Exception as exc:
        info = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    return info


def add_evidence(index: list, **kw) -> str:
    eid = f"EV-{len(index) + 1:03d}"
    rec = {"evidence_id": eid}
    rec.update(kw)
    index.append(rec)
    return eid


def read_materials(case_dir: str, material_paths: list[str], max_chars: int = MAX_TEXT_CHARS) -> dict:
    """Return {'sources': [...], 'evidence': [...], 'notes': [...], 'missing': [...]}."""
    sources, evidence, notes, missing = [], [], [], []
    for idx, rel in enumerate(material_paths, start=1):
        path = rel if os.path.isabs(rel) else os.path.normpath(os.path.join(case_dir, rel))
        if not os.path.isfile(path):
            missing.append({"declared": rel, "reason": "file not found"})
            continue
        kind = sniff(path)
        sid = f"SRC-{idx:02d}"
        base = {"source_id": sid, "declared_path": rel, "path": path, "kind": kind,
                "sha256": sha256_file(path), "bytes": os.path.getsize(path)}
        if kind in ("text", "json"):
            text, enc = read_text(path)
            truncated = len(text) > max_chars
            body = text[:max_chars]
            base.update({"encoding": enc, "lines": body.count("\n") + 1, "truncated": truncated})
            sources.append(base)
            for ln, line in enumerate(body.splitlines(), start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                eid = add_evidence(evidence, source_id=sid, path=path, sha256=base["sha256"],
                                  locator={"kind": "line", "line": ln}, quote=stripped,
                                  supports=[])
                notes.append({"evidence_id": eid, "source_id": sid, "line": ln})
        elif kind == "pdf":
            res = pdf_text(path)
            base.update({"pdf_ok": res["ok"], "pages": len(res.get("pages", []))})
            sources.append(base)
            if not res["ok"]:
                notes.append({"source_id": sid, "warning": "pdf text extraction failed", "reason": res.get("reason")})
                continue
            for pno, page in enumerate(res["pages"], start=1):
                if not page.strip():
                    continue
                for line in page.splitlines():
                    stripped = line.strip()
                    if len(stripped) < 2:
                        continue
                    add_evidence(evidence, source_id=sid, path=path, sha256=base["sha256"],
                                 locator={"kind": "page", "page": pno}, quote=stripped[:400], supports=[])
            if res.get("char_count", 0) < 40:
                notes.append({"source_id": sid, "warning": "little or no extractable text; the PDF may be scanned",
                              "ocr_attempted": False})
        elif kind == "svg":
            res = svg_texts(path)
            base.update({"svg_ok": res["ok"], "viewbox": res.get("viewbox"),
                         "width": res.get("width"), "height": res.get("height")})
            sources.append(base)
            for el in res.get("elements", []):
                loc = {"kind": "svg_element", "element_id": el["element_id"],
                       "tag": el["tag"], "x": el["x"], "y": el["y"]}
                loc.update(el.get("geom") or {})
                add_evidence(evidence, source_id=sid, path=path, sha256=base["sha256"],
                             locator=loc, quote=el["text"], supports=[])
        elif kind == "raster":
            info = raster_info(path)
            base.update({"raster": info})
            sources.append(base)
            notes.append({"source_id": sid, "warning": "raster material: no OCR performed by default",
                          "ocr_available": bool(shutil.which("tesseract"))})
        else:
            sources.append(base)
            notes.append({"source_id": sid, "warning": "unrecognised binary material; recorded only"})
    return {"schema": "sciworkflow/source-index/v1", "sources": sources, "evidence": evidence,
            "notes": notes, "missing": missing}


def lookup_quote(index: dict, evidence_id: str) -> dict | None:
    for rec in index.get("evidence", []):
        if rec.get("evidence_id") == evidence_id:
            return rec
    return None


LOCATOR_REF = re.compile(r"^(?P<file>[^#]+)#(?:(?:L(?P<line>\d+))|(?:p(?P<page>\d+))|(?:s:(?P<el>.+))|(?:q:(?P<q>.+)))$")


def resolve_ref(index: dict, ref: str) -> tuple[str | None, str]:
    """Accept either an EV id or a human-readable locator.

    Forms: `file#L12`, `file#p3`, `file#s:elementId`, `file#q:some quoted text`.
    Returns (canonical evidence id or None, how it was resolved).
    """
    if not ref:
        return None, "empty"
    if lookup_quote(index, ref):
        return ref, "id"
    m = LOCATOR_REF.match(ref.strip())
    if not m:
        return None, "unrecognised reference form"
    fname = os.path.basename(m.group("file"))
    for rec in index.get("evidence", []):
        if os.path.basename(rec.get("path", "")) != fname:
            continue
        loc = rec.get("locator", {})
        if m.group("line") and loc.get("kind") == "line" and loc.get("line") == int(m.group("line")):
            return rec["evidence_id"], "line"
        if m.group("page") and loc.get("kind") == "page" and loc.get("page") == int(m.group("page")):
            return rec["evidence_id"], "page"
        if m.group("el") and loc.get("kind") == "svg_element" and loc.get("element_id") == m.group("el"):
            return rec["evidence_id"], "svg_element"
        if m.group("q") and m.group("q").strip() and m.group("q").strip() in (rec.get("quote") or ""):
            return rec["evidence_id"], "quote"
    return None, "locator not found in the source index"


def normalize_refs(spec: dict, index: dict) -> dict:
    """Rewrite locator-style references to canonical evidence ids in place."""
    resolved, unresolved = [], []
    for kind in ("entities", "ports", "relations", "steps"):
        for item in spec.get(kind, []):
            new_refs = []
            for ref in item.get("evidence", []):
                cid, how = resolve_ref(index, ref)
                if cid:
                    new_refs.append(cid)
                    if how != "id":
                        resolved.append({"owner": f"{kind}:{item.get('id')}", "ref": ref, "evidence_id": cid})
                else:
                    new_refs.append(ref)
                    unresolved.append({"owner": f"{kind}:{item.get('id')}", "ref": ref, "reason": how})
            item["evidence"] = new_refs
    spec.setdefault("extraction", {})["evidence_refs"] = {"resolved": resolved, "unresolved": unresolved}
    return spec


def quote_exists(rec: dict) -> bool:
    """Re-read the real file and confirm the stored quote is still there."""
    path = rec.get("path")
    if not path or not os.path.isfile(path):
        return False
    if sha256_file(path) != rec.get("sha256"):
        return False
    loc = rec.get("locator", {})
    quote = (rec.get("quote") or "").strip()
    if loc.get("kind") == "svg_element":
        res = svg_texts(path)
        if not res["ok"]:
            return False
        match = [e for e in res["elements"] if e.get("element_id") == loc.get("element_id")]
        if not match:
            return False
        if loc.get("tag") and match[0].get("tag") != loc.get("tag"):
            return False
        if quote:
            return quote in match[0].get("text", "")
        return True
    if not quote:
        return False
    if loc.get("kind") == "line":
        text, _ = read_text(path)
        lines = text.splitlines()
        n = loc.get("line", 0)
        return 1 <= n <= len(lines) and quote in lines[n - 1]
    if loc.get("kind") == "page":
        res = pdf_text(path)
        if not res["ok"]:
            return False
        page = loc.get("page", 0)
        pages = res["pages"]
        return 1 <= page <= len(pages) and quote in pages[page - 1]
    return False


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Read case materials and build an evidence index.")
    ap.add_argument("--case-dir", required=True)
    ap.add_argument("--paths", nargs="+", required=True, help="material paths, relative to --case-dir")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    index = read_materials(args.case_dir, args.paths)
    text = json.dumps(index, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
