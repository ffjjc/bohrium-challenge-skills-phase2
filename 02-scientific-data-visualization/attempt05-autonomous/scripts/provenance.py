"""Bidirectional provenance trace for rendered scientific elements.

The trace is an index over data_spec.json and element_mapping.json, not a second
source of truth. It is rebuilt by the independent validator and compared with the
delivered trace, so an edited trace cannot silently disagree with the figure's
data records or its element bindings.

Element ids are not assumed to be unique (a legend entry is emitted once per
series), therefore entries are stored as a list and addressed by entry index.
"""
from __future__ import annotations

import json
import os

__all__ = ["build", "write", "lookup", "TRACE_NAME"]

TRACE_NAME = "provenance_trace.json"
TRACE_VERSION = "1.0"


def write(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _record_view(rec):
    keys = ("record_id", "source_id", "file", "sha256", "sheet", "row",
            "column_index", "column", "raw", "value", "unit", "status",
            "uncertainty", "series_id", "category_index", "join_key")
    return {k: rec.get(k) for k in keys if k in rec}


def build(dataspec, mapping, source_manifest=None):
    """Build the bidirectional trace from already validated data and binding."""
    records = {}
    for rec in dataspec.get("records", []):
        records[rec["record_id"]] = dict(_record_view(rec), element_entries=[])

    entries = []
    by_element = {}
    orphan_elements = []
    for idx, raw in enumerate(mapping.get("entries", [])):
        e = dict(raw)
        e["entry_index"] = idx
        cells = []
        missing = []
        for rid in e.get("record_ids", []):
            rec = records.get(rid)
            if rec is None:
                missing.append(rid)
                continue
            cells.append({
                "record_id": rid,
                "source_id": rec.get("source_id"),
                "file": rec.get("file"),
                "sha256": rec.get("sha256"),
                "sheet": rec.get("sheet"),
                "row": rec.get("row"),
                "column_index": rec.get("column_index"),
                "column": rec.get("column"),
                "raw": rec.get("raw"),
                "value": rec.get("value"),
                "unit": rec.get("unit"),
            })
            records[rid]["element_entries"].append(idx)
        e["source_cells"] = cells
        if missing:
            orphan_elements.append({"entry_index": idx,
                                    "element_id": e.get("element_id"),
                                    "missing_record_ids": missing})
        entries.append(e)
        by_element.setdefault(e.get("element_id"), []).append(idx)

    by_record = {}
    for rid, rec in records.items():
        by_record[rid] = sorted(set(rec["element_entries"]))
        rec["element_entries"] = by_record[rid]

    numeric = [rid for rid, r in records.items()
               if r.get("status") in ("parsed", "scientific")
               and r.get("uncertainty") is None]
    unmapped = [rid for rid in numeric if not by_record.get(rid)]

    sources = []
    for src in (source_manifest or {}).get("sources", []):
        sources.append({k: src.get(k) for k in
                        ("source_id", "path", "sha256", "sheet", "kind",
                         "n_rows", "n_columns") if k in src})

    return {
        "trace_version": TRACE_VERSION,
        "generated_by": "scichart-trace",
        "note": ("Derived index; data_spec.json and the source files remain the "
                 "sources of truth. Entries keep their element_mapping order and "
                 "entry_index because one element_id may repeat (e.g. legends)."),
        "sources": sources,
        "counts": {
            "records": len(records),
            "elements": len(entries),
            "numeric_records": len(numeric),
            "unmapped_numeric_records": len(unmapped),
            "orphan_elements": len(orphan_elements),
        },
        "records": records,
        "elements": entries,
        "by_element": by_element,
        "by_record": by_record,
        "unmapped_numeric_records": unmapped,
        "orphan_elements": orphan_elements,
        "x_kind": mapping.get("x_kind"),
    }


def lookup(trace, element_id=None, record_id=None):
    """Return matching entries/records for a forward or reverse query."""
    if element_id is not None:
        idxs = trace.get("by_element", {}).get(element_id, [])
        return {"query": {"element_id": element_id},
                "entries": [trace["elements"][i] for i in idxs]}
    if record_id is not None:
        idxs = trace.get("by_record", {}).get(record_id, [])
        rec = trace.get("records", {}).get(record_id)
        return {"query": {"record_id": record_id}, "record": rec,
                "entries": [trace["elements"][i] for i in idxs]}
    raise ValueError("give element_id or record_id")
