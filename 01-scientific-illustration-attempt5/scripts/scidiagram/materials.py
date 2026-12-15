"""Material discovery and evidence digest.

The digest is the contract between *reading* and *drawing*: every sentence,
table cell and JSON leaf gets a stable evidence id (``EVD-0001`` ...) with a
locator and a verbatim quote.  The authoring spec must cite these ids, and the
validator re-checks each citation against the original file.  That is what makes
"source-grounded" machine-checkable instead of self-reported.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import util

TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".tex", ".log"}
DATA_EXT = {".csv", ".tsv"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
DRAW_EXT = {".svg"}
PDF_EXT = {".pdf"}
SKIP_NAMES = {"case.json", "task.md", "result.json", "spec.json"}
MAX_EVIDENCE = 4000


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #


def _iter_input_files(root, max_files=200):
    root = Path(root)
    out = []
    try:
        root_real = root.resolve()
    except OSError:
        return out
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in {"__pycache__", "node_modules"})
        # never descend through directory symlinks / junctions
        dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()
                       and not _is_link_like(Path(dirpath) / d)]
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            try:
                p.resolve().relative_to(root_real)
            except Exception:
                continue
            try:
                if p.stat().st_size > 60 * 1024 * 1024:
                    continue
            except OSError:
                continue
            out.append(p)
            if len(out) >= max_files:
                return out
    return out


def _is_link_like(p):
    """Detect Windows junctions/reparse points without following them."""
    try:
        if hasattr(os.path, "islink") and os.path.islink(p):
            return True
        attrs = getattr(os.lstat(p), "st_file_attributes", 0)
        return bool(attrs & getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0))
    except OSError:
        return False


def path_within(root, candidate):
    """Resolve candidate against root and return (path, allowed).

    Symlinks and junctions are resolved, so a link that points outside root is
    rejected; the returned path is absolute and guaranteed to be inside root.
    """
    try:
        base = Path(root).resolve()
        cand = Path(candidate)
        if not cand.is_absolute():
            cand = base / cand
        real = cand.resolve()
        real.relative_to(base)
        return real, True
    except Exception:
        return None, False


def _strings_that_look_like_paths(obj, acc, depth=0):
    if depth > 8:
        return
    path_keys = {
        "path", "file", "filename", "source", "pdf", "material", "materials",
        "input", "inputs", "attachment", "attachments", "data", "files",
    }
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in path_keys:
                if isinstance(v, str):
                    acc.append(v)
                elif isinstance(v, list):
                    for item in v[:50]:
                        if isinstance(item, str):
                            acc.append(item)
                        else:
                            _strings_that_look_like_paths(item, acc, depth + 1)
                else:
                    _strings_that_look_like_paths(v, acc, depth + 1)
            else:
                _strings_that_look_like_paths(v, acc, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:50]:
            if isinstance(v, str):
                acc.append(v)
            else:
                _strings_that_look_like_paths(v, acc, depth + 1)


REJECTED_PATHS = []  # populated by discover(); consumed by build_digest warnings


def discover(input_dir, case=None):
    """Return an ordered list of material records (metadata only).

    Only files inside input_dir are accepted, whether they come from the directory
    walk or from path strings inside case.json.  Traversal, absolute paths outside
    the input root, symlinks and junctions are rejected and recorded.
    """
    input_dir = Path(input_dir)
    found = []
    seen = set()
    explicit = []
    REJECTED_PATHS.clear()
    if isinstance(case, dict):
        _strings_that_look_like_paths(case, explicit)
    for s in explicit:
        if not isinstance(s, str) or not s.strip():
            continue
        real, ok = path_within(input_dir, s)
        if not ok:
            REJECTED_PATHS.append(s[:200])
            continue
        try:
            if real.is_file():
                key = str(real).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(real)
        except OSError:
            continue
    for p in _iter_input_files(input_dir):
        if p.name.lower() in SKIP_NAMES:
            continue
        key = str(p.resolve()).lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(p)
    # documents before data, images last; preserve a deterministic order
    def rank(p):
        ext = p.suffix.lower()
        if ext in PDF_EXT:
            return 0
        if ext in TEXT_EXT:
            return 1
        if ext in DATA_EXT:
            return 2
        if ext in DRAW_EXT:
            return 3
        if ext in IMAGE_EXT:
            return 4
        return 5

    found.sort(key=lambda p: (rank(p), p.as_posix().lower()))
    return found


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #


def _find_pdftotext():
    exe = shutil.which("pdftotext")
    if exe:
        return exe
    for cand in (
        "/usr/bin/pdftotext", "/usr/local/bin/pdftotext",
        r"C:\Program Files\poppler\Library\bin\pdftotext.exe",
    ):
        if Path(cand).is_file():
            return cand
    return None


def pdf_pages_pdftotext(path):
    exe = _find_pdftotext()
    if not exe:
        return None, "pdftotext not found"
    staged, cleanup = util.ascii_staged(path)
    try:
        proc = subprocess.run(
            [exe, "-layout", "-enc", "UTF-8", "-q", str(staged), "-"],
            capture_output=True, timeout=120,
        )
        if proc.returncode != 0:
            return None, "pdftotext exit %d: %s" % (proc.returncode, proc.stderr[:300].decode("utf-8", "replace"))
        text = proc.stdout.decode("utf-8", "replace")
        pages = [p for p in text.split("\f")]
        if pages and not pages[-1].strip():
            pages.pop()
        return pages, None
    except Exception as exc:  # pragma: no cover - environment dependent
        return None, "pdftotext failed: %s" % exc
    finally:
        if cleanup:
            shutil.rmtree(cleanup, ignore_errors=True)


def pdf_pages_python(path):
    """Fallbacks that need only pure-python parsers, if present."""
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(str(path))
        return [page.get_text("text") for page in doc], None
    except Exception:
        pass
    for modname in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(modname)
            reader = mod.PdfReader(str(path))
            return [(pg.extract_text() or "") for pg in reader.pages], None
        except Exception:
            continue
    return None, "no PDF text backend available"


def read_pdf(path):
    pages, err = pdf_pages_pdftotext(path)
    backend = "pdftotext"
    if pages is None:
        pages, err2 = pdf_pages_python(path)
        backend = "python"
        if pages is None:
            return {"pages": [], "text": "", "error": err or err2, "backend": None}
    return {"pages": pages, "text": "\n".join(pages), "error": None, "backend": backend}


def read_svg_structure(path):
    """Summarise an SVG so the agent can decide whether in-place editing is possible."""
    text, enc = util.read_text(path)
    info = {"encoding": enc, "ids": [], "texts": [], "has_image": False, "bytes": len(text.encode("utf-8"))}
    try:
        from lxml import etree

        root = etree.fromstring(text.encode("utf-8"))
        ns = {"s": "http://www.w3.org/2000/svg"}
        info["width"] = root.get("width")
        info["height"] = root.get("height")
        info["viewBox"] = root.get("viewBox")
        for el in root.iter():
            tag = etree.QName(el).localname if isinstance(el.tag, str) else ""
            if tag == "image":
                info["has_image"] = True
            eid = el.get("id")
            if eid:
                info["ids"].append(eid)
        info["texts"] = ["".join(t.itertext()).strip() for t in root.iter("{http://www.w3.org/2000/svg}text")]
        info["text_elements"] = len(info["texts"])
        info["groups"] = len(info["ids"])
    except Exception as exc:
        info["error"] = "XML parse failed: %s" % exc
    return info


def read_csv_table(path):
    text, enc = util.read_text(path)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else None
    if delimiter is None:
        sample = text[:4096]
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
        except Exception:
            delimiter = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return {"header": [], "rows": [], "error": "empty table", "encoding": enc, "delimiter": delimiter}
    header = [c.strip() for c in rows[0]]
    body = [[c.strip() for c in r] for r in rows[1:]]
    return {"header": header, "rows": body, "error": None, "encoding": enc, "delimiter": delimiter}


_UNIT_RE = re.compile(r"^(.*?)\s*[\(\[]\s*([^\)\]]+)\s*[\)\]]\s*$")


def split_header_unit(header):
    """'Concentration (µM)' -> ('Concentration', 'µM')."""
    m = _UNIT_RE.match(header.strip())
    if m and m.group(1).strip():
        return m.group(1).strip(), m.group(2).strip()
    return header.strip(), ""


# --------------------------------------------------------------------------- #
# Digest construction
# --------------------------------------------------------------------------- #


class DigestBuilder:
    def __init__(self, work_dir, log=None):
        self.work_dir = Path(work_dir)
        self.materials_dir = self.work_dir / "materials"
        self.materials_dir.mkdir(parents=True, exist_ok=True)
        self.log = log
        self.materials = []
        self.evidence = []
        self.warnings = []
        self._n = 0

    def _ev(self, material, kind, locator, quote):
        if len(self.evidence) >= MAX_EVIDENCE:
            return None
        self._n += 1
        rec = {
            "id": "EVD-%04d" % self._n,
            "material_id": material["id"],
            "kind": kind,
            "locator": locator,
            "quote": quote,
        }
        self.evidence.append(rec)
        return rec["id"]

    def add_material(self, path, input_dir, index):
        path = Path(path)
        mid = "M%d" % index
        rec = {
            "id": mid,
            "name": path.name,
            "rel_path": util.rel_posix(path, input_dir),
            "path": str(path),
            "ext": path.suffix.lower(),
            "bytes": path.stat().st_size if path.exists() else None,
            "sha256": util.sha256_file(path) if path.exists() else None,
            "kind": "other",
            "read_ok": False,
            "warnings": [],
        }
        ext = path.suffix.lower()
        if ext in PDF_EXT:
            rec["kind"] = "pdf"
            data = read_pdf(path)
            rec["pages"] = len(data["pages"])
            rec["backend"] = data["backend"]
            if data["error"]:
                rec["warnings"].append(data["error"])
                self.warnings.append("%s: %s" % (path.name, data["error"]))
            text = data["text"]
            cache = self.materials_dir / (mid + ".txt")
            util.write_text(cache, text)
            rec["text_cache"] = util.rel_posix(cache, self.work_dir)
            rec["read_ok"] = bool(text.strip())
            self._digest_pages(rec, data["pages"])
        elif ext in TEXT_EXT:
            rec["kind"] = "text"
            text, enc = util.read_text(path)
            rec["encoding"] = enc
            rec["read_ok"] = bool(text.strip())
            cache = self.materials_dir / (mid + ".txt")
            util.write_text(cache, text)
            rec["text_cache"] = util.rel_posix(cache, self.work_dir)
            self._digest_text(rec, text, {"page": None})
        elif ext in DATA_EXT:
            rec["kind"] = "table"
            table = read_csv_table(path)
            rec["read_ok"] = table["error"] is None
            if table["error"]:
                rec["warnings"].append(table["error"])
            rec["columns"] = table["header"]
            rec["n_rows"] = len(table["rows"])
            rec["encoding"] = table.get("encoding")
            rec["delimiter"] = table.get("delimiter")
            self._digest_table(rec, table)
        elif ext in DRAW_EXT:
            rec["kind"] = "svg"
            info = read_svg_structure(path)
            rec["svg"] = info
            rec["read_ok"] = "error" not in info
            if not rec["read_ok"]:
                rec["warnings"].append(info.get("error", "svg unreadable"))
            for i, txt in enumerate(info.get("texts", [])[:200]):
                if txt:
                    self._ev(rec, "svg_text", {"element": "text", "index": i}, txt)
        elif ext in IMAGE_EXT:
            rec["kind"] = "image"
            rec["read_ok"] = True
            rec["note"] = "Raster image: usable as visual reference only; not evidence for numeric claims."
        else:
            rec["kind"] = "other"
            rec["read_ok"] = False
            rec["warnings"].append("unsupported extension: %s" % ext)

        self.materials.append(rec)
        if self.log:
            self.log.event("materials", "read %s" % path.name, kind=rec["kind"], read_ok=rec["read_ok"])
        return rec

    # -- per-type digesting ---------------------------------------------- #
    def _digest_text(self, rec, text, extra_locator):
        lines = text.split("\n")
        blocks = []
        cur = []
        start = 0
        for i, line in enumerate(lines):
            if line.strip():
                if not cur:
                    start = i
                cur.append(line)
            elif cur:
                blocks.append((start, cur))
                cur = []
        if cur:
            blocks.append((start, cur))
        for bi, (start, blk) in enumerate(blocks, 1):
            para = util.norm_ws(" ".join(l.strip() for l in blk))
            if not para:
                continue
            for si, sent in enumerate(util.sentence_split(para), 1):
                loc = dict(extra_locator)
                loc.update({
                    "block": bi,
                    "line_start": start + 1,
                    "line_end": start + len(blk),
                    "sentence": si,
                })
                self._ev(rec, "sentence", loc, sent)

    def _digest_pages(self, rec, pages):
        offset = 0
        for pi, page in enumerate(pages, 1):
            for si, sent in enumerate(util.sentence_split(page), 1):
                # locate the sentence inside the page for a line range
                probe = sent[:40]
                pos = page.find(probe)
                line_start = page[:pos].count("\n") + 1 if pos >= 0 else 0
                self._ev(rec, "sentence", {
                    "page": pi,
                    "sentence": si,
                    "line_start": line_start,
                    "line_end": line_start + sent.count("\n") if pos >= 0 else 0,
                    "block": None,
                }, sent)
            offset += len(page)

    def _digest_table(self, rec, table):
        header = table["header"]
        for ri, row in enumerate(table["rows"], 1):
            cells = []
            for ci, cell in enumerate(row):
                col = header[ci] if ci < len(header) else "col%d" % (ci + 1)
                if cell.strip():
                    self._ev(rec, "cell", {"row": ri, "column": col, "row_label": row[0] if row else ""}, cell)
                    cells.append("%s=%s" % (col, cell))
            if cells:
                self._ev(rec, "row", {"row": ri, "columns": header}, " | ".join(cells))

    def finish(self):
        digest = {
            "digest_version": "1.0",
            "generated_at": util.now_iso(),
            "materials": self.materials,
            "evidence": self.evidence,
            "evidence_count": len(self.evidence),
            "warnings": self.warnings,
        }
        return digest


# --------------------------------------------------------------------------- #
# Digest access for validation
# --------------------------------------------------------------------------- #


class EvidenceIndex:
    def __init__(self, digest, work_dir=None):
        self.digest = digest or {}
        self.by_id = {e["id"]: e for e in self.digest.get("evidence", [])}
        self.work_dir = Path(work_dir) if work_dir else None
        self._material_text = {}

    def material_text(self, material_id):
        if material_id in self._material_text:
            return self._material_text[material_id]
        text = ""
        for m in self.digest.get("materials", []):
            if m["id"] == material_id:
                cache = m.get("text_cache")
                if cache and self.work_dir:
                    p = Path(cache)
                    if not p.is_absolute():
                        p = self.work_dir / p
                    if p.exists():
                        text = p.read_text(encoding="utf-8", errors="replace")
                break
        self._material_text[material_id] = text
        return text

    def resolve(self, evid):
        return self.by_id.get(evid)

    def closest(self, evid, n=3):
        import difflib

        return difflib.get_close_matches(evid, list(self.by_id), n=n, cutoff=0.5)

    def verify(self, evid):
        """Return (status, detail).  status in ok|missing|quote_mismatch|empty."""
        rec = self.by_id.get(evid)
        if not rec:
            return "missing", "evidence id not in digest"
        quote = (rec.get("quote") or "").strip()
        if not quote:
            return "empty", "evidence record has empty quote"
        material = None
        for m in self.digest.get("materials", []):
            if m["id"] == rec.get("material_id"):
                material = m
                break
        if material is None:
            return "missing", "material record absent"
        text = self.material_text(material["id"])
        if not text:
            # Non-text materials (images) cannot be quote-verified.
            return "unverifiable", "material has no extractable text"
        if util.norm_for_match(quote) in util.norm_for_match(text):
            return "ok", "verbatim quote found in %s" % material["name"]
        return "quote_mismatch", "quote not found verbatim in %s" % material["name"]


def build_digest(input_dir, work_dir, case=None, log=None):
    builder = DigestBuilder(work_dir, log=log)
    input_dir = Path(input_dir)
    files = discover(input_dir, case)
    rejected = list(REJECTED_PATHS)
    for i, p in enumerate(files, 1):
        builder.add_material(p, input_dir, i)
    digest = builder.finish()
    if rejected:
        digest.setdefault("warnings", []).append(
            "%d path reference(s) in case.json were rejected because they point outside the input directory: %s"
            % (len(rejected), ", ".join(rejected[:5])))
        digest["rejected_paths"] = rejected
        if log is not None:
            log.event("intake", "path(s) outside input directory rejected", count=len(rejected), severity="warn")
    return digest


# --------------------------------------------------------------------------- #
# PDF page rendering (optional, for visually inspecting figures)
# --------------------------------------------------------------------------- #


def render_pdf_pages(pdf_path, out_dir, pages=(1,), dpi=110, max_pages=6):
    exe = shutil.which("pdftoppm")
    if not exe:
        return {"ok": False, "error": "pdftoppm not installed", "files": []}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for page in list(pages)[:max_pages]:
        stem = out_dir / ("page-%02d" % page)
        try:
            subprocess.run(
                [exe, "-f", str(page), "-l", str(page), "-r", str(dpi), "-png", "-singlefile", str(pdf_path), str(stem)],
                capture_output=True, timeout=120,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc), "files": files}
        p = stem.with_suffix(".png")
        if p.exists():
            files.append(str(p))
    return {"ok": bool(files), "error": None, "files": files}


def pdf_captions(text):
    caps = []
    for line in text.split("\n"):
        if re.match(r"^\s*(Fig(?:ure)?\.?|Table|Scheme)\s*\d", line, re.I):
            caps.append(line.strip())
    return caps
