"""Scientific evidence ledger.

Builds structured, locatable evidence records from the actual material supplied
for the case. Every record keeps a verbatim quote and a locator so that a reader
can go back to the source page. Nothing is inferred from a file label or a topic
name.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re

UNITS = [
    "mol/L", "mmol/L", "umol/L", "nmol/L", "S cm-1", "S/cm", "mS/cm",
    "kPa", "MPa", "GPa", "Pa", "kHz", "MHz", "GHz", "Hz",
    "meV", "eV", "kV", "mV", "mA", "ms", "ns", "min", "mm", "cm", "km",
    "nm", "um", "kg", "mg", "ug", "ng", "mL", "dL", "uL", "nA",
    "mM", "uM", "nM", "\u03bcM", "\u00b5M", "M", "mol", "wt%", "at%", "vol%",
    "%", "\u2030", "\u00b0C", "\u00b0", "K", "s", "h", "g", "L", "m", "A", "V", "dB", "ppm", "times", "\u500d",
]
# longest first so that "MPa" wins over "M" and "min" over "m"
_UNIT_ALT = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))
NUM_RE = re.compile(
    r"(?P<sign>[-+\u2212])?(?<![\w.])(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"(?:\s?[x\u00d7]\s?10\s?\^?\s?(?P<exp>[-+]?\d+))?"
    r"(?:\s?(?P<unit>" + _UNIT_ALT + r"))?(?![\w])"
)
EXPONENT_RE = re.compile(r"(?i)\b(cm|s|min|h|mol|kg|m|L)\s?-\s?1\b")
CAP_RE = re.compile(
    r"(?i)^\s*(?:(fig(?:ure)?\.?|table|scheme)\s*([0-9]+[a-z]?)|(\u56fe|\u8868)\s*([0-9]+[a-z]?))\s*[.:\uff1a]?\s*(.*)$"
)
SECTION_RE = re.compile(
    r"^(?:\d{1,2}(?:\.\d{1,2}){0,2}\.?)?\s*(Abstract|Introduction|Results?|Discussion|Conclusions?|Methods?|"
    r"Materials and Methods|Limitations?|References|\u6458\u8981|\u5f15\u8a00|\u7ed3\u679c|\u8ba8\u8bba|\u7ed3\u8bba|\u65b9\u6cd5|\u53c2\u8003\u6587\u732e)\s*$",
    re.I,
)

UNIT_CANON = {
    "\u03bc": "u", "\u00b5": "u", "\u2212": "-", "\u00d7": "x", "\u2030": "per_mille",
}


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canon_unit(unit):
    if not unit:
        return None
    u = unit.replace(" ", "")
    for k, v in UNIT_CANON.items():
        u = u.replace(k, v)
    return u


def _num_value(m):
    raw = m.group("num").replace(",", "")
    try:
        v = float(raw)
    except ValueError:
        return None
    if m.group("sign") in ("-", "\u2212"):
        v = -v
    if m.group("exp"):
        try:
            v *= 10.0 ** int(m.group("exp"))
        except ValueError:
            pass
    return v


class EvidenceLedger:
    def __init__(self):
        self.records = []
        self.sources = []
        self.warnings = []

    # ---------- ingestion ----------
    def add_pdf(self, path, max_pages=60):
        try:
            import pymupdf as fitz
        except ImportError:  # pragma: no cover
            import fitz  # type: ignore
        doc = fitz.open(path)
        src = {"path": os.path.abspath(path), "sha256": sha_file(path), "kind": "pdf",
               "pages": doc.page_count, "bytes": os.path.getsize(path)}
        self.sources.append(src)
        page_blocks = []
        for pno in range(min(doc.page_count, max_pages)):
            try:
                blocks = doc[pno].get_text("blocks")
            except Exception as exc:
                self.warnings.append("page %d unreadable: %s" % (pno + 1, exc))
                blocks = []
            blocks.sort(key=lambda b: (round(b[1], 1), round(b[0], 1)))
            rect = doc[pno].rect
            height = float(rect.height) or 1.0
            width = float(rect.width) or 1.0
            page_blocks.append((pno, _merge_wrapped_blocks(blocks, width, height), height))
        chrome = _chrome_fragments(page_blocks)
        if chrome:
            self.sources[-1]["chrome_fragments"] = sorted(chrome)[:8]
        section = None
        for pno, blocks, _height in page_blocks:
            for blk in blocks:
                x0, y0, x1, y1, text = blk[0], blk[1], blk[2], blk[3], (blk[4] or "").strip()
                if not text:
                    continue
                para = []

                def flush():
                    if not para:
                        return
                    joined = re.sub(r"\s+", " ", " ".join(para)).strip()
                    para.clear()
                    if len(joined) < 3 or _author_like(joined):
                        return
                    extra = {}
                    if pno == 0 and section is None and float(y0) < _height * 0.25:
                        extra["block_role"] = "title"
                    self._add(kind="text", page=pno + 1,
                              bbox=[round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                              quote=joined, label=None, section=section, source=src, extra=extra)

                in_caption = False
                for line in text.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    if re.fullmatch(r"\d{1,3}", line) or _is_chrome(line, chrome, allow_top=(pno != 0)):
                        continue
                    if SECTION_RE.match(line) and len(line) < 60:
                        flush()
                        in_caption = False
                        section = line
                        continue
                    cap = CAP_RE.match(line)
                    if cap and len(line) < 400:
                        flush()
                        self._add(
                            kind="caption", page=pno + 1,
                            bbox=[round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                            quote=line, label=_caption_label(cap), section=section, source=src,
                            extra={"caption_body": (cap.group(5) or "").strip()},
                        )
                        in_caption = True
                        continue
                    if in_caption and self.records and self.records[-1]["kind"] == "caption":
                        rec = self.records[-1]
                        rec["quote"] = (rec["quote"] + " " + line)[:320]
                        rec["caption_body"] = (rec.get("caption_body", "") + " " + line).strip()
                        continue
                    para.append(line)
                flush()
        doc.close()
        return src

    def add_text(self, path):
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        src = {"path": os.path.abspath(path), "sha256": sha_file(path), "kind": "text",
               "bytes": os.path.getsize(path), "chars": len(text)}
        self.sources.append(src)
        section = None
        for i, line in enumerate(text.splitlines()):
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                section = line.lstrip("# ").strip()
                continue
            cap = CAP_RE.match(line)
            if cap:
                self._add(kind="caption", page=None, bbox=None, quote=line, label=_caption_label(cap),
                          section=section, source=src, extra={"line": i + 1, "caption_body": (cap.group(5) or "").strip()})
            else:
                self._add(kind="text", page=None, bbox=None, quote=line, label=None, section=section, source=src,
                          extra={"line": i + 1})
        return src

    def add_table(self, path):
        rows = []
        if path.lower().endswith(".csv") or path.lower().endswith(".tsv"):
            delim = "\t" if path.lower().endswith(".tsv") else ","
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                rows = [r for r in csv.reader(fh, delimiter=delim) if r]
            header, body = (rows[0], rows[1:]) if rows else ([], [])
        elif path.lower().endswith(".json"):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                data = data.get("rows") or data.get("data") or data.get("series") or []
            if data and isinstance(data[0], dict):
                header = list(data[0].keys())
                body = [[str(d.get(h, "")) for h in header] for d in data]
            elif data and isinstance(data[0], list):
                header, body = data[0], data[1:]
            else:
                header, body = [], []
        else:
            self.warnings.append("unsupported tabular source: %s" % path)
            return None
        src = {"path": os.path.abspath(path), "sha256": sha_file(path), "kind": "table",
               "bytes": os.path.getsize(path), "rows": len(body), "columns": header}
        self.sources.append(src)
        for ri, row in enumerate(body):
            pairs = []
            for ci, cell in enumerate(row):
                col = header[ci] if ci < len(header) else "col%d" % ci
                m = NUM_RE.search(str(cell))
                if m and _num_value(m) is not None:
                    pairs.append({"column": col, "raw": str(cell), "value": _num_value(m), "unit": _canon_unit(m.group("unit"))})
            if not pairs:
                continue
            row_label = str(row[0]) if row else "row%d" % ri
            self._add(kind="table_row", page=None, bbox=None,
                      quote=", ".join("%s=%s" % (header[i] if i < len(header) else "col%d" % i, c) for i, c in enumerate(row)),
                      label="ROW:%s" % row_label, section=None, source=src,
                      extra={"row_index": ri, "values": pairs})
        return src

    def _add(self, kind, page, bbox, quote, label, section, source, extra=None):
        if len(self.records) >= 400:
            return
        rec_id = "EV-%04d" % (len(self.records) + 1)
        rec = {
            "evidence_id": rec_id,
            "kind": kind,
            "source_file": os.path.basename(source["path"]),
            "source_path": source["path"],
            "source_sha256": source["sha256"],
            "page": page,
            "locator": {"kind": kind, "bbox": bbox, "label": label, "section": section},
            "quote": quote[:320],
            "values": [],
        }
        if extra:
            rec.update(extra)
        if kind == "table_row" and "values" in rec:
            rec["values"] = rec["values"]
        else:
            rec["values"] = _extract_values(quote)
        if kind == "caption":
            rec["figure"] = _figure_ref(label)
        if kind == "text":
            rec["numbers_context"] = [v["raw"] for v in rec["values"]][:12]
        self.records.append(rec)

    # ---------- query ----------
    def by_id(self, ev_id):
        for r in self.records:
            if r["evidence_id"] == ev_id:
                return r
        return None

    def captions(self):
        return [r for r in self.records if r.get("kind") == "caption"]

    def figure_labels(self):
        out = {}
        for r in self.captions():
            fig = r.get("figure") or {}
            label = fig.get("label") if isinstance(fig, dict) else None
            if label:
                out.setdefault(label, []).append(r["evidence_id"])
        return out

    def values_index(self):
        """(value, unit) pairs available anywhere in the ledger, for scientific checking."""
        idx = []
        for r in self.records:
            for v in r.get("values", []):
                idx.append({"value": v["value"], "unit": v.get("unit"), "evidence_id": r["evidence_id"],
                            "raw": v["raw"], "page": r.get("page")})
        return idx

    def search(self, terms, limit=12):
        terms = [t.lower() for t in terms if t and len(t) > 2]
        scored = []
        for r in self.records:
            text = (r.get("quote") or "").lower()
            score = sum(1 for t in terms if t in text)
            if score:
                scored.append((score, r))
        scored.sort(key=lambda x: (-x[0], x[1]["evidence_id"]))
        return [r for _, r in scored[:limit]]

    def summary(self):
        kinds = {}
        for r in self.records:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        return {
            "schema": "scislideguard/evidence-ledger/v1",
            "sources": self.sources,
            "record_count": len(self.records),
            "by_kind": kinds,
            "figure_labels": self.figure_labels(),
            "narrative": "internal engineering structure; not an official output_contract",
            "warnings": self.warnings,
            "records": self.records,
        }


def _caption_label(cap):
    if cap.group(2):
        prefix = "Figure" if (cap.group(1) or "").lower().startswith("fig") else ("Table" if (cap.group(1) or "").lower().startswith("table") else "Scheme")
        return "%s %s" % (prefix, cap.group(2))
    if cap.group(4):
        prefix = "Figure" if cap.group(3) == "\u56fe" else "Table"
        return "%s %s" % (prefix, cap.group(4))
    return "Unknown"


def _figure_ref(label):
    if not label:
        return None
    m = re.match(r"(Figure|Table|Scheme)\s*([0-9]+[a-z]?)", label)
    if not m:
        return None
    return {"object_type": m.group(1).lower(), "number": m.group(2), "label": label}


def extract_numbers(text):
    """Numbers with optional units, with superscript-minus notation normalised.

    "S cm-1" becomes "S/cm" before parsing, so the unit survives and the "-1" is not
    mistaken for a negative value. The same function is used when reading sources and
    when checking slide text, so both sides parse identically.
    """
    out = []
    src = text or ""
    src = re.sub(r"(?i)\bS\s?cm\s?-\s?1\b", "S/cm", src)
    src = re.sub(r"(?i)(?<![A-Za-z])cm\s?-\s?1\b", "/cm", src)
    src = re.sub(r"(?i)(?<![A-Za-z])min\s?-\s?1\b", "/min", src)
    src = re.sub(r"(?i)(?<![A-Za-z])s\s?-\s?1\b", "/s", src)
    masked = EXPONENT_RE.sub(lambda m: m.group(1) + "XMINUSONE", src)
    for m in NUM_RE.finditer(masked):
        v = _num_value(m)
        if v is None:
            continue
        out.append({"raw": m.group(0).strip(), "value": v, "unit": _canon_unit(m.group("unit")),
                    "start": m.start()})
    return out


def _extract_values(text):
    out = []
    seen = set()
    for item in extract_numbers(text):
        key = (round(item["value"], 12), item["unit"])
        if key in seen:
            continue
        seen.add(key)
        out.append({"raw": item["raw"], "value": item["value"], "unit": item["unit"]})
    return out


def _norm_line(text):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (text or "").lower())


def _merge_wrapped_blocks(blocks, page_w=None, page_h=None, max_gap=8.0, max_dx=3.0):
    """Join blocks that are one wrapped heading or paragraph split by the PDF layout.

    A narrow block inside the page margins is treated as a running header/footer and is
    never merged into the text that follows it.
    """
    def margin_block(blk):
        if page_w is None or page_h is None:
            return False
        width = abs(float(blk[2]) - float(blk[0]))
        top = float(blk[1])
        bottom = float(blk[3])
        in_margin = top < page_h * 0.07 or bottom > page_h * 0.93
        return in_margin and width < page_w * 0.7

    merged = []
    for blk in blocks:
        if merged:
            prev = merged[-1]
            gap = float(blk[1]) - float(prev[3])
            same_left = abs(float(blk[0]) - float(prev[0])) <= max_dx
            prev_text = (prev[4] or "").rstrip()
            tail = prev_text[-1:] if prev_text else ""
            blocked = margin_block(blk) or margin_block(prev)
            if gap <= max_gap and same_left and not blocked and tail and tail not in ".!?:;\u3002\uff1a\uff1b":
                # keep the newline so line-level header/footer filtering still applies
                merged[-1] = [prev[0], prev[1], max(prev[2], blk[2]), blk[3],
                              prev[4].rstrip("\n") + "\n" + (blk[4] or "")]
                continue
        merged.append(list(blk))
    return merged


def _chrome_fragments(page_blocks, top_ratio=0.07, bottom_ratio=0.93, max_height=60.0, min_pages=2):
    """Running headers/footers as {normalised text: zones}.

    Repetition across pages is required, and the zone is recorded so that page 1 can keep
    its own title block: a document title repeated as a running head on later pages is
    still the title.
    """
    hits = {}
    for pno, blocks, height in page_blocks:
        local = set()
        for blk in blocks:
            top, bottom = float(blk[1]), float(blk[3])
            if (bottom - top) > max_height:
                continue
            zone = "top" if top < height * top_ratio else ("bottom" if bottom > height * bottom_ratio else None)
            if not zone:
                continue
            for line in (blk[4] or "").splitlines():
                norm = _norm_line(line)
                if len(norm) >= 15:
                    local.add((norm, zone))
        for norm, zone in local:
            hits.setdefault(norm, set()).add(zone)
    return {norm: zones for norm, zones in hits.items() if len(zones) >= 1 and _repeat_count(page_blocks, norm) >= min_pages}


def _repeat_count(page_blocks, norm):
    count = 0
    for _pno, blocks, _height in page_blocks:
        seen = False
        for blk in blocks:
            for line in (blk[4] or "").splitlines():
                candidate = _norm_line(line)
                if candidate and (candidate == norm or (len(norm) >= 20 and norm in candidate)):
                    seen = True
                    break
            if seen:
                break
        if seen:
            count += 1
    return count


def _is_chrome(line, chrome, allow_top=True):
    norm = _norm_line(line)
    if not norm:
        return False
    for frag, zones in (chrome or {}).items():
        if frag == norm or (len(frag) >= 20 and frag in norm):
            if not allow_top and zones == {"top"}:
                continue
            return True
    return False


def _author_like(line):
    """Author/affiliation lists: initials plus surnames, no verb, no terminal period."""
    if len(line) > 200:
        return False
    if re.match(r"^(?:[A-Z]\.[-\s]?){1,3}[A-Z][\w'\u00c0-\u024f-]+(?:\s*,\s*(?:[A-Z]\.[-\s]?){1,3}[A-Z][\w'\u00c0-\u024f-]+){1,}", line):
        return True
    return False


def build(paths, max_pages=60):
    ledger = EvidenceLedger()
    for p in paths or []:
        if not p or not os.path.exists(p):
            if p:
                ledger.warnings.append("missing source: %s" % p)
            continue
        low = p.lower()
        try:
            if low.endswith(".pdf"):
                ledger.add_pdf(p, max_pages=max_pages)
            elif low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
                ledger.sources.append({"path": os.path.abspath(p), "sha256": sha_file(p), "kind": "image",
                                       "bytes": os.path.getsize(p)})
            elif low.endswith((".csv", ".tsv")):
                ledger.add_table(p)
            elif low.endswith(".json"):
                if _looks_tabular(p):
                    ledger.add_table(p)
                else:
                    ledger.sources.append({"path": os.path.abspath(p), "sha256": sha_file(p), "kind": "structured",
                                           "bytes": os.path.getsize(p)})
            elif low.endswith((".md", ".txt")):
                ledger.add_text(p)
            else:
                ledger.warnings.append("unhandled source type: %s" % p)
        except Exception as exc:  # keep going, report honestly
            ledger.warnings.append("failed to read %s: %s" % (p, exc))
    return ledger


def _looks_tabular(path):
    """Only row-oriented tabular data counts; chart payloads and free JSON do not."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return False
    if isinstance(data, list):
        return bool(data) and isinstance(data[0], (dict, list))
    if isinstance(data, dict):
        if isinstance(data.get("rows"), list):
            return True
        if isinstance(data.get("table"), list):
            return True
    return False


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Build an evidence ledger from case materials.")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    ledger = build(args.paths)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"summary": ledger.summary(), "records": ledger.records}, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(json.dumps({k: v for k, v in ledger.summary().items() if k != "records"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
