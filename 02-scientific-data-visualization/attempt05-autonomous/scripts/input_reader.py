"""Input reading with per-cell provenance.

Supports CSV/TSV/TXT, JSON, XLSX. No pandas / openpyxl dependency.
Every value returned carries its origin (file, sha256, row, column, raw text).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import zipfile
from xml.etree import ElementTree as ET

__all__ = [
    "sha256_file", "guess_kind", "read_table", "Table", "read_json_table",
]


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def guess_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".csv", ".tsv", ".txt", ".tab"):
        return "text"
    if ext == ".json":
        return "json"
    if ext == ".xlsx":
        return "xlsx"
    if ext == ".pdf":
        return "pdf_table"
    if ext == ".xls":
        return "xls_unsupported"
    return "unknown"


UNIT_RE = re.compile(r"^(?P<name>.*?)\s*[\(\[]\s*(?P<unit>[^\)\]]+?)\s*[\)\]]\s*$")


def split_unit(header: str):
    """'Body mass (mg)' -> ('Body mass', 'mg'); 'x' -> ('x', None)."""
    header = (header or "").strip()
    m = UNIT_RE.match(header)
    if m and m.group("name"):
        return m.group("name").strip(), m.group("unit").strip()
    return header, None


class Table:
    """Columnar table with provenance records."""

    def __init__(self, source_id, path, sha256, columns, rows, sheet=None, kind="text",
                 encoding=None, delimiter=None):
        self.source_id = source_id
        self.path = path
        self.sha256 = sha256
        self.columns = columns          # list[str] original headers
        self.rows = rows                # list[list[str]] raw strings
        self.sheet = sheet
        self.kind = kind
        self.encoding = encoding
        self.delimiter = delimiter
        self.notes = []

    def meta(self):
        return {
            "source_id": self.source_id,
            "path": self.path.replace(os.sep, "/"),
            "sha256": self.sha256,
            "sheet": self.sheet,
            "kind": self.kind,
            "encoding": self.encoding,
            "delimiter": self.delimiter,
            "n_rows": len(self.rows),
            "n_columns": len(self.columns),
            "notes": self.notes,
        }


def _decode(data: bytes):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace"), "latin-1"


def _sniff_delimiter(sample: str):
    counts = {d: sample.count(d) for d in [",", "\t", ";", "|"]}
    best = max(counts, key=counts.get)
    if counts[best] == 0:
        return ","
    return best


def read_table(path: str, source_id: str = "src1", sheet=None) -> Table:
    kind = guess_kind(path)
    digest = sha256_file(path)
    if kind == "text":
        with open(path, "rb") as fh:
            text, enc = _decode(fh.read())
        delim = _sniff_delimiter(text[:4096])
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        rows = [r for r in rows if any((c or "").strip() for c in r)]
        if not rows:
            raise ValueError("empty table: %s" % path)
        header = [c.strip() for c in rows[0]]
        body = rows[1:]
        return Table(source_id, path, digest, header, body, kind="text",
                     encoding=enc, delimiter=delim)
    if kind == "json":
        with open(path, "rb") as fh:
            text, enc = _decode(fh.read())
        obj = json.loads(text)
        cols, body, notes = read_json_table(obj)
        t = Table(source_id, path, digest, cols, body, kind="json", encoding=enc)
        t.notes.extend(notes)
        return t
    if kind == "xlsx":
        return _read_xlsx(path, source_id, digest, sheet)
    if kind == "pdf_table":
        import table_extract
        idx = 0
        if sheet:
            m = re.match(r"^(?:table[: ]?)?(\d+)$", str(sheet).strip(), re.I)
            if m:
                idx = int(m.group(1))
        probe = table_extract.find_tables(path)
        if not probe:
            raise ValueError("no aligned table could be recovered from %s; the table may "
                             "be an image, which this reader cannot read" % path)
        if idx >= len(probe):
            raise ValueError("%s holds %d table(s); table %d was requested"
                             % (path, len(probe), idx))
        t = probe[idx]
        cols = t["columns"]
        body = t["rows"]
        tab = Table(source_id, path, digest, cols, body, kind="pdf",
                    sheet="table:%d" % idx)
        tab.notes.append("table recovered from page %d with pdftotext -layout; "
                         "each cell keeps its line and column span in the provenance"
                         % t["page"])
        if t["dropped_lines"]:
            tab.notes.append("%d line(s) with a different column count were left out: %r"
                             % (len(t["dropped_lines"]),
                                [d["line"] for d in t["dropped_lines"]]))
        return tab
    if kind == "xls_unsupported":
        raise ValueError(".xls (BIFF) not supported by the built-in reader; "
                         "convert to .xlsx or .csv and record the conversion")
    raise ValueError("unsupported input kind for %s" % path)


def read_json_table(obj):
    notes = []
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        cols = []
        for rec in obj:
            for k in rec:
                if k not in cols:
                    cols.append(k)
        body = [[rec.get(c, "") for c in cols] for rec in obj]
        return cols, body, notes
    if isinstance(obj, dict):
        if "columns" in obj and "rows" in obj:
            return list(obj["columns"]), [list(r) for r in obj["rows"]], notes
        if "data" in obj and isinstance(obj["data"], list):
            return read_json_table(obj["data"])
        keys = list(obj.keys())
        if keys and all(isinstance(obj[k], list) for k in keys):
            n = max(len(obj[k]) for k in keys)
            body = [[obj[k][i] if i < len(obj[k]) else "" for k in keys] for i in range(n)]
            return keys, body, notes
    raise ValueError("unrecognised JSON table shape")


_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}


def _col_letter_to_index(ref: str) -> int:
    letters = re.match(r"([A-Z]+)", ref).group(1)
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _read_xlsx(path, source_id, digest, sheet=None) -> Table:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(
                    "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        sheets = []
        for sh in wb.find("m:sheets", _NS):
            rid = sh.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            sheets.append((sh.get("name"), rid))
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rr = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for rel in rr:
                rels[rel.get("Id")] = rel.get("Target")
        target = None
        chosen = None
        for name, rid in sheets:
            if sheet is None or sheet == name:
                chosen = name
                target = rels.get(rid)
                break
        if target is None:
            raise ValueError("worksheet not found: sheet=%r available=%r" % (sheet, [s[0] for s in sheets]))
        if not target.startswith("xl/"):
            target = "xl/" + target.lstrip("/")
        ws = ET.fromstring(z.read(target))
        grid = {}
        max_col = 0
        notes = []
        for row in ws.iter("{%s}row" % _NS["m"]):
            rnum = int(row.get("r"))
            for c in row.findall("m:c", _NS):
                ref = c.get("r")
                cidx = _col_letter_to_index(ref)
                max_col = max(max_col, cidx)
                t = c.get("t")
                v = c.find("m:v", _NS)
                f = c.find("m:f", _NS)
                if t == "s" and v is not None:
                    val = shared[int(v.text)]
                elif t == "inlineStr":
                    is_ = c.find("m:is", _NS)
                    val = "".join(x.text or "" for x in is_.iter()) if is_ is not None else ""
                elif t == "str":
                    val = v.text if v is not None else ""
                elif v is not None:
                    val = v.text
                else:
                    val = ""
                if f is not None and v is None:
                    notes.append("formula without cached value at %s" % ref)
                grid[(rnum, cidx)] = val
        if not grid:
            raise ValueError("worksheet %r is empty" % chosen)
        max_row = max(k[0] for k in grid)
        header = [str(grid.get((1, c), "")) for c in range(max_col + 1)]
        body = [[str(grid.get((r, c), "")) for c in range(max_col + 1)]
                for r in range(2, max_row + 1)]
        t = Table(source_id, path, digest, header, body, sheet=chosen, kind="xlsx")
        t.notes.extend(notes)
        return t


NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def parse_number(raw):
    """Return (value, status). status in parsed|missing|nonnumeric|scientific."""
    if raw is None:
        return None, "missing"
    s = str(raw).strip()
    if s == "" or s.lower() in ("na", "n/a", "nan", "null", "none", "-"):
        return None, "missing"
    s2 = s.replace("\u2212", "-").replace(",", "") if re.match(r"^[+-]?[\d.,]+$", s) else s
    if NUM_RE.match(s2):
        v = float(s2)
        return v, ("scientific" if ("e" in s2.lower()) else "parsed")
    return None, "nonnumeric"
