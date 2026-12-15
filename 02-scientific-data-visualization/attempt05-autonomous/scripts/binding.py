"""Binding between data records and rendered elements.

The mapping is written to element_mapping.json. The validator uses it only to
know which element to look at: the expected values are recomputed from the raw
files, and BIND-01 additionally checks that what the mapping claims matches what
the records say.
"""
from __future__ import annotations

import json
import os

from chart_model import element_ids
from data_model import box_stats

__all__ = ["build_mapping", "coverage", "write_json"]


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _colours(refs, series, style):
    palette = (style or {}).get("palette") or ["#3B6FB6"]
    return [series[r].get("color") or palette[i % len(palette)] for i, r in enumerate(refs)]


def build_mapping(spec, dataspec, style=None):
    entries = []
    series = {s["series_id"]: s for s in dataspec["series"]}
    cats = dataspec["categories"]
    xk = dataspec.get("x") or {"kind": "categorical", "values": cats}
    x_kind = xk.get("kind", "categorical")
    xvals = xk.get("values") or cats

    for panel in spec["panels"]:
        p = panel["panel_id"]
        mark = panel["mark"]
        refs = panel.get("series") or list(series)
        colours = _colours(refs, series, style)

        if mark in ("heatmap", "boxplot"):
            m = dataspec.get("matrix") or {}
            sid = "matrix"
            if mark == "heatmap":
                for r, row in enumerate(m.get("values", [])):
                    for c, v in enumerate(row):
                        entries.append({
                            "element_id": element_ids(p, "heatmap", sid, (r, c)),
                            "panel": p, "mark": mark, "series_id": sid, "role": "cell",
                            "row_index": r, "column_index": c,
                            "row_label": m["rows"][r], "column_label": m["columns"][c],
                            "record_ids": [m["record_ids"][r][c]],
                            "expected": {"value": v},
                            "transform": "colour ramp linear between matrix min and max",
                        })
                entries.append({
                    "element_id": "%s-colorbar" % p, "panel": p, "mark": mark,
                    "series_id": sid, "role": "colorbar",
                    "record_ids": [], "expected": {"unit": m.get("unit")},
                    "transform": "auxiliary scale, not a data element",
                })
            else:
                for gi, vals in enumerate(m.get("values", [])):
                    st = box_stats(vals)
                    if st is None:
                        continue
                    base = {"panel": p, "mark": mark, "series_id": sid,
                            "group_index": gi, "group_label": m["rows"][gi],
                            "record_ids": list(m["record_ids"][gi]),
                            "transform": "quartile type 7; whiskers 1.5*IQR"}
                    entries.append(dict(base, element_id="%s-box-%s-BOX%02d" % (p, sid, gi + 1),
                                        role="box",
                                        expected={"q1": st["q1"], "q3": st["q3"]}))
                    entries.append(dict(base, element_id="%s-box-%s-MED%02d" % (p, sid, gi + 1),
                                        role="median", expected={"value": st["median"]}))
                    entries.append(dict(base, element_id="%s-box-%s-WLO%02d" % (p, sid, gi + 1),
                                        role="whisker_low", expected={"value": st["whis_lo"]}))
                    entries.append(dict(base, element_id="%s-box-%s-WHI%02d" % (p, sid, gi + 1),
                                        role="whisker_high", expected={"value": st["whis_hi"]}))
                    for k, fv in enumerate(st["fliers"]):
                        # a flier is one cell, not the whole group
                        ci = next((i for i, v in enumerate(m["values"][gi]) if v == fv), None)
                        entries.append(dict(base, element_id="%s-box-%s-FL%02d%02d" % (
                            p, sid, gi + 1, k + 1), role="flier",
                            record_ids=[m["record_ids"][gi][ci]] if ci is not None else [],
                            expected={"value": fv},
                            transform="value outside 1.5*IQR; bound to the cell that holds it"))
            continue

        n = len(cats)
        bottoms = [0.0] * n
        for si, sid in enumerate(refs):
            s = series[sid]
            if mark == "pie":
                vals = [0.0 if v is None else v for v in s["values"]]
                total = sum(vals) or 1.0
                for i, v in enumerate(vals):
                    entries.append({
                        "element_id": element_ids(p, "pie", sid, i),
                        "panel": p, "mark": mark, "series_id": sid, "role": "wedge",
                        "category_index": i, "category": cats[i],
                        "record_ids": [s["record_ids"][i]],
                        "expected": {"value": v, "fraction": v / total,
                                     "angle_deg": 360.0 * v / total},
                        "transform": "angle = 360 * value / sum(values)",
                    })
                continue
            offset = 0.0
            if mark == "grouped_bar":
                bw = float((style or {}).get("bar_width", 0.7))
                offset = (si - (len(refs) - 1) / 2.0) * (bw / len(refs))
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                x_at = xvals[i] if i < len(xvals) else i
                if mark in ("bar", "grouped_bar", "stacked_bar"):
                    exp = {"value": v, "bottom": bottoms[i] if mark == "stacked_bar" else 0.0,
                           "x": (i + offset) if x_kind == "categorical" else x_at,
                           "x_kind": x_kind, "category": cats[i] if i < n else str(i)}
                    role = "bar"
                else:
                    exp = {"value": v, "x": x_at, "x_kind": x_kind,
                           "category": cats[i] if i < n else str(i)}
                    role = "point"
                entries.append({
                    "element_id": element_ids(p, mark, sid, i),
                    "panel": p, "mark": mark, "series_id": sid, "role": role,
                    "category_index": i, "category": cats[i] if i < n else str(i),
                    "record_ids": [s["record_ids"][i]],
                    "expected": exp,
                    "transform": ("stacked bottom = %r" % exp["bottom"])
                    if mark == "stacked_bar" else "identity",
                })
                err = s.get("errors") or {}
                if mark in ("bar", "grouped_bar", "line", "scatter", "errorbar") \
                        and err.get("kind") not in (None, "none") \
                        and not str(err.get("kind")).startswith("unknown"):
                    lo = err["lower"][i]
                    up = err["upper"][i]
                    if lo is not None and up is not None and lo >= 0 and up >= 0:
                        y0, y1 = (v - lo, v + up) if err.get("symmetric") else (lo, up)
                        entries.append({
                            "element_id": element_ids(p, "errorbar", sid, i, kind="error"),
                            "panel": p, "mark": mark, "series_id": sid, "role": "error",
                            "category_index": i, "category": cats[i],
                            "record_ids": [s["record_ids"][i]],
                            "expected": {"kind": err["kind"], "center": v, "low": y0, "high": y1,
                                         "x": (i + offset) if x_kind == "categorical" else x_at},
                            "transform": "symmetric: [v-lo, v+up]" if err.get("symmetric")
                            else "asymmetric: [lower, upper]",
                        })
            if mark == "stacked_bar":
                for i, v in enumerate(s["values"]):
                    if v is not None:
                        bottoms[i] += v
            if mark == "line":
                pts = [(xvals[i] if i < len(xvals) else i, v)
                       for i, v in enumerate(s["values"]) if v is not None]
                entries.append({
                    "element_id": element_ids(p, "line", sid, 0, kind="line"),
                    "panel": p, "mark": mark, "series_id": sid, "role": "series_path",
                    "record_ids": [s["record_ids"][i] for i, v in enumerate(s["values"])
                                   if v is not None],
                    "expected": {"vertices": pts, "x_kind": x_kind,
                                 "segments": max(0, len(pts) - 1)},
                    "transform": "identity; a missing value starts a new segment",
                })

        if mark not in ("heatmap", "boxplot", "pie") and len(refs) > 1 and panel.get("legend", True):
            for si, sid in enumerate(refs):
                entries.append({
                    "element_id": "%s-legend" % p, "panel": p, "mark": mark,
                    "series_id": sid, "role": "legend",
                    "record_ids": [],
                    "expected": {"label": series[sid]["label"], "color": colours[si]},
                    "transform": "legend handle for this series",
                })
    return {"mapping_version": "1.1", "x_kind": x_kind, "n_entries": len(entries),
            "entries": entries}


def coverage(mapping, dataspec):
    """Share of plottable data records that own at least one element."""
    plotted = set()
    for e in mapping["entries"]:
        for r in e.get("record_ids", []):
            plotted.add(r)
    plottable = set()
    n_records = 0
    for rec in dataspec["records"]:
        if rec["status"] in ("parsed", "scientific") and rec.get("uncertainty") is None:
            n_records += 1
            plottable.add(rec["record_id"])
    hit = plottable & plotted
    return {
        "records_read": len(dataspec["records"]),
        "records_numeric": n_records,
        "records_with_element": len(hit),
        "ratio": (len(hit) / n_records) if n_records else None,
        "unmapped": sorted(plottable - plotted)[:20],
    }
