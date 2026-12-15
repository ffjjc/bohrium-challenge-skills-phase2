"""Table extraction from a PDF (or a plain-text layout dump) with provenance.

A case sometimes ships its table inside a PDF instead of a CSV. Reading it means
recovering the column structure from character positions, which can be wrong in
ways a CSV cannot be — so every extracted cell keeps its page, line and column of
origin, and an ambiguous layout stops the extraction instead of guessing.

The extraction uses `pdftotext -layout`; when poppler is absent the module says so
and the caller reports the input as unusable rather than inventing a table.
"""
from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess

__all__ = ["available", "layout_text", "find_tables", "to_csv", "ExtractError"]

NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
GAP_RE = re.compile(r"\s{2,}")


class ExtractError(Exception):
    """The layout cannot be turned into a table without guessing."""


def available() -> bool:
    return bool(shutil.which("pdftotext"))


def layout_text(path: str, pages=None) -> list:
    """[(page_number, [line, ...])] in reading order, layout preserved."""
    if not available():
        raise ExtractError("pdftotext is not installed, so no table can be recovered "
                           "from %s" % os.path.basename(path))
    cmd = ["pdftotext", "-layout", "-enc", "UTF-8", "-nopgbrk", path, "-"]
    if pages:
        cmd[1:1] = ["-f", str(pages[0]), "-l", str(pages[-1])]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise ExtractError("pdftotext failed on %s: %s"
                           % (os.path.basename(path), r.stderr.decode("utf-8", "replace")[:200]))
    text = r.stdout.decode("utf-8", "replace")
    pages_out = []
    for i, chunk in enumerate(text.split("\f")):
        lines = chunk.splitlines()
        if lines:
            pages_out.append((i + 1, lines))
    return pages_out


def _cells(line: str):
    """Split on 2+ spaces, keeping the x offset of each cell."""
    cells, spans, pos = [], [], 0
    for m in GAP_RE.finditer(line):
        seg = line[pos:m.start()]
        if seg.strip():
            cells.append(seg.strip())
            spans.append((pos, m.start()))
        pos = m.end()
    seg = line[pos:]
    if seg.strip():
        cells.append(seg.strip())
        spans.append((pos, len(line)))
    return cells, spans


def _numeric_ratio(rows):
    cells = [c for r in rows for c in r]
    if not cells:
        return 0.0
    return sum(1 for c in cells if NUM_RE.match(c.replace(",", ""))) / float(len(cells))


def find_tables(path: str, min_rows: int = 3, min_cols: int = 2):
    """Blocks of aligned lines that look like one table, with their provenance."""
    tables = []
    for page, lines in layout_text(path):
        items = []
        for ln, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            cells, spans = _cells(line)
            items.append({"line": ln, "cells": cells, "spans": spans, "text": line})
        blocks, cur = [], []
        for it in items:
            # a change in the number of cells ends the current block; blank lines
            # between rows are ordinary spacing and do not
            if cur and len(it["cells"]) != len(cur[-1]["cells"]):
                blocks.append(cur)
                cur = []
            cur.append(it)
        if cur:
            blocks.append(cur)
        for blk in blocks:
            tables.extend(_finish(page, blk, min_rows, min_cols))
    return tables


def _finish(page, block, min_rows, min_cols):
    if len(block) < min_rows:
        return []
    counts = [len(b["cells"]) for b in block]
    # a header line usually has wider cells; the widest stable count wins
    best = max(set(counts), key=counts.count)
    if best < min_cols or counts.count(best) / float(len(counts)) < 0.75:
        raise ExtractError(
            "page %d: the column structure is not stable (cell counts %r); "
            "refusing to guess the columns" % (page, sorted(set(counts))))
    rows = [b for b in block if len(b["cells"]) == best]
    dropped = [b for b in block if len(b["cells"]) != best]
    if _numeric_ratio([b["cells"] for b in (rows[1:] or rows)]) < 0.5:
        return []  # prose, not a table
    return [{
        "page": page,
        "columns": rows[0]["cells"],
        "rows": [b["cells"] for b in rows[1:]],
        "provenance": [{"page": page, "line": b["line"],
                        "spans": b["spans"], "text": b["text"]} for b in rows[1:]],
        "n_rows": len(rows) - 1,
        "n_columns": best,
        "dropped_lines": [{"line": b["line"], "cells": len(b["cells"]),
                           "text": b["text"][:120]} for b in dropped],
    }]


def to_csv(table, out_csv, provenance_path=None):
    """Write one extracted table, plus the record of where each row came from."""
    with open(out_csv, "w", encoding="utf-8", newline="\n") as fh:
        w = csv.writer(fh)
        w.writerow(table["columns"])
        for r in table["rows"]:
            w.writerow(r)
    if provenance_path:
        import json
        with open(provenance_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"page": table["page"], "columns": table["columns"],
                       "provenance": table["provenance"],
                       "dropped_lines": table["dropped_lines"],
                       "method": "pdftotext -layout, cells split on 2+ spaces, "
                                 "column count checked for stability"},
                      fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    return out_csv


def extract(path, out_csv, table_index=0, provenance_path=None):
    if not os.path.exists(path):
        raise ExtractError("no such file: %s" % path)
    tables = find_tables(path)
    if not tables:
        raise ExtractError("no aligned table found in %s; the page may hold the table "
                           "as an image, which this method cannot read"
                           % os.path.basename(path))
    if table_index >= len(tables):
        raise ExtractError("%s holds %d table(s); table %d was requested"
                           % (os.path.basename(path), len(tables), table_index))
    t = tables[table_index]
    to_csv(t, out_csv, provenance_path)
    t["csv"] = out_csv
    return t
