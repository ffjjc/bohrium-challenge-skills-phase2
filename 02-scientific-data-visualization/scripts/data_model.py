"""DataSpec: scientific data model built from one or more tables, with provenance.

Three rules drive this module:

* a value never appears without the cell it came from;
* a transformation never happens without an explicit, recorded rule;
* a correspondence between two files is never assumed from row order.
"""
from __future__ import annotations

import datetime
import math
import re

from input_reader import parse_number, split_unit

ERROR_KINDS = ("none", "sd", "sem", "ci95", "ci", "range")
SYMMETRIC_KINDS = ("sd", "sem", "ci95", "ci")


class DataError(ValueError):
    pass


def _as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _col_index(table, name):
    raw = {c: i for i, c in enumerate(table.columns)}
    if name in raw:
        return raw[name]
    named = {split_unit(c)[0]: i for i, c in enumerate(table.columns)}
    if name in named:
        return named[name]
    raise DataError("column not found: %r in %r" % (name, table.columns))


def _text(v):
    return "" if v is None else str(v).strip()


def _key_index(table, key_column):
    """key -> first row index, plus duplicate keys."""
    ci = _col_index(table, key_column)
    index, dups = {}, {}
    for r, row in enumerate(table.rows):
        k = _text(row[ci]) if ci < len(row) else ""
        if k in index:
            dups.setdefault(k, [index[k]]).append(r)
        else:
            index[k] = r
    return index, dups, ci


DATETIME_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%d.%m.%Y",
                    "%Y-%m-%dT%H:%M:%S", "%Y-%m")


def _parse_datetime(s):
    s = _text(s)
    if not s:
        return None
    for fmt in DATETIME_FORMATS:
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        return None


def _x_axis(primary, data_cfg, categories):
    """Returns (x_kind, x_values, x_unit, x_column, anomalies)."""
    anomalies = []
    x_column = data_cfg.get("x_column")
    x_type = data_cfg.get("x_type")
    if not x_column:
        return "categorical", list(categories), None, None, anomalies

    ci = _col_index(primary, x_column)
    _, unit = split_unit(primary.columns[ci])
    raw = [_text(row[ci]) if ci < len(row) else "" for row in primary.rows]

    if x_type == "datetime" or (x_type is None and any(_parse_datetime(v) for v in raw)):
        stamps = [_parse_datetime(v) for v in raw]
        if any(s is None for s in stamps):
            anomalies.append({"kind": "x_datetime_unparsed",
                              "detail": [r for r, s in zip(raw, stamps) if s is None][:5],
                              "resolution": "unparseable timestamps kept as missing"})
        epochs = [None if s is None else s.timestamp() for s in stamps]
        base = next((e for e in epochs if e is not None), 0.0)
        rel = [None if e is None else (e - base) / 86400.0 for e in epochs]
        return "datetime", rel, "day", x_column, anomalies

    if x_type == "categorical":
        return "categorical", raw, unit, x_column, anomalies

    nums, status = [], []
    for v in raw:
        val, st = parse_number(v)
        nums.append(val)
        status.append(st)
    numeric = [v for v in nums if v is not None]
    if x_type == "numeric" and len(numeric) != len(nums):
        raise DataError("x_column %r was declared numeric but %d cell(s) are not numbers"
                        % (x_column, len(nums) - len(numeric)))
    if len(numeric) == len(nums) and numeric:
        return "numeric", nums, unit, x_column, anomalies
    if x_type == "numeric":
        raise DataError("x_column %r has no numeric values" % x_column)
    if len(numeric) >= 2:
        anomalies.append({"kind": "x_treated_as_categorical",
                          "detail": "column %r has non-numeric cells" % x_column,
                          "resolution": "kept categorical; declare x_type to force numeric"})
    return "categorical", raw, unit, x_column, anomalies


def _build_errors(sid, scfg, tbl, values, unit, add_record, anomalies):
    """Error block from the declared columns; magnitudes stay in source units."""
    n = len(values)
    kind = "none"
    lower = [None] * n
    upper = [None] * n
    magnitude = None
    ecfg = scfg.get("errors") or {}
    if not ecfg:
        return {"kind": "none", "symmetric": True, "lower": lower, "upper": upper}
    kind = ecfg.get("kind", "sd")
    if kind not in ERROR_KINDS:
        anomalies.append({"kind": "unknown_error_kind", "series_id": sid,
                          "detail": kind,
                          "resolution": "errors not rendered; kind kept in DataSpec"})
        return {"kind": "unknown:" + str(kind), "symmetric": True,
                "lower": [None] * n, "upper": [None] * n}

    if ecfg.get("lower_column") or ecfg.get("upper_column"):
        li = _col_index(tbl, ecfg["lower_column"]) if ecfg.get("lower_column") else None
        ui = _col_index(tbl, ecfg["upper_column"]) if ecfg.get("upper_column") else None
        bad = 0
        for ri, row in enumerate(tbl.rows):
            lv, ls = parse_number(row[li]) if li is not None else (None, "missing")
            uv, us = parse_number(row[ui]) if ui is not None else (None, "missing")
            if li is not None:
                add_record(tbl, ri, li, row[li], lv, ls, unit, sid, "lower")
            if ui is not None:
                add_record(tbl, ri, ui, row[ui], uv, us, unit, sid, "upper")
            if lv is None or uv is None:
                bad += 1
            lower[ri] = lv
            upper[ri] = uv
        if bad:
            anomalies.append({"kind": "error_bounds_missing", "series_id": sid,
                              "count": bad,
                              "resolution": "points without both bounds are not drawn with errors"})
        return {"kind": kind, "symmetric": False, "lower": lower, "upper": upper,
                "bounds_are_absolute": True}

    if ecfg.get("column"):
        ci = _col_index(tbl, ecfg["column"])
        mag, bad = [], 0
        for ri, row in enumerate(tbl.rows):
            ev, es = parse_number(row[ci])
            add_record(tbl, ri, ci, row[ci], ev, es, unit, sid, kind)
            if ev is None:
                bad += 1
            mag.append(ev)
        if kind == "range":
            anomalies.append({"kind": "range_needs_bounds", "series_id": sid,
                              "resolution": "range errors require lower_column/upper_column"})
            return {"kind": "range", "symmetric": False,
                    "lower": [None] * n, "upper": [None] * n}
        if bad:
            anomalies.append({"kind": "error_magnitude_missing", "series_id": sid,
                              "count": bad})
        return {"kind": kind, "symmetric": True, "magnitude": mag,
                "lower": list(mag), "upper": list(mag), "bounds_are_absolute": False}

    anomalies.append({"kind": "errors_declared_without_column", "series_id": sid,
                      "resolution": "no error bars"})
    return {"kind": kind, "symmetric": True, "lower": lower, "upper": upper}


def _convert_unit(sid, scfg, values, errors, unit, rec_index, rids, transforms, anomalies):
    """Scale the centre and every error quantity by the same factor.

    A multiplicative factor applies to a magnitude (sd, sem, ci width) and to an
    absolute bound alike; what differs is only whether the bound is a width or an
    endpoint, and both are linear in the centre under a pure scale.
    """
    conv = scfg.get("unit_conversion")
    if not conv:
        return values, errors, unit
    if not conv.get("authorized") or not conv.get("reason"):
        raise DataError(
            "unit conversion requested for series %s without explicit authorisation and "
            "reason; this skill does not convert units on its own" % sid)
    try:
        factor = float(conv.get("factor"))
    except (TypeError, ValueError):
        raise DataError("unit conversion factor for series %s is not a number" % sid)
    if not math.isfinite(factor) or factor <= 0:
        raise DataError("unit conversion factor for series %s must be a positive finite number "
                        "(got %r); a zero or negative factor cannot preserve the data" % (sid, factor))
    src_unit = conv.get("from") or unit
    dst_unit = conv.get("to") or unit
    if unit and src_unit and unit != src_unit:
        raise DataError(
            "series %s is in %r but the conversion starts from %r; refusing to guess which "
            "is correct" % (sid, unit, src_unit))

    new_values = [None if v is None else v * factor for v in values]
    new_errors = dict(errors)
    if errors.get("symmetric"):
        if errors.get("magnitude"):
            new_errors["magnitude"] = [None if v is None else v * factor
                                       for v in errors["magnitude"]]
        new_errors["lower"] = [None if v is None else v * factor for v in errors.get("lower", [])]
        new_errors["upper"] = [None if v is None else v * factor for v in errors.get("upper", [])]
    else:
        new_errors["lower"] = [None if v is None else v * factor for v in errors.get("lower", [])]
        new_errors["upper"] = [None if v is None else v * factor for v in errors.get("upper", [])]

    for rid, v_old, v_new in zip(rids, values, new_values):
        rec = rec_index.get(rid)
        if rec is None:
            continue
        if v_old is not None:
            rec["value_original"] = v_old
            rec["unit_original"] = unit
            rec["value"] = v_new
            rec["unit"] = dst_unit
            rec["conversion"] = {"factor": factor, "from": src_unit, "to": dst_unit}
    transforms.append({
        "series_id": sid, "kind": "unit_scale", "from": src_unit, "to": dst_unit,
        "factor": factor, "reason": conv["reason"], "authorized": True,
        "applies_to": (["centre", "error_magnitude"] if errors.get("symmetric")
                       else ["centre", "error_bounds"]),
        "formula": "value_out = value_in * %r" % factor,
    })
    return new_values, new_errors, dst_unit


def build_dataspec(tables, data_cfg):
    """tables: dict source_id -> Table. data_cfg: the 'data' block of a spec."""
    if not isinstance(data_cfg, dict):
        raise DataError("data block missing")
    series_cfg = _as_list(data_cfg.get("series"))
    if not series_cfg:
        raise DataError("data.series is empty")
    primary_id = data_cfg.get("source_id")
    primary = tables.get(primary_id) if primary_id else None
    if primary is None and len(tables) == 1:
        primary = list(tables.values())[0]
    if primary is None:
        raise DataError("cannot resolve the primary data source; available=%s" % list(tables))

    cat_col = data_cfg.get("category_column")
    if cat_col:
        ci = _col_index(primary, cat_col)
        categories = [_text(r[ci]) if ci < len(r) else "" for r in primary.rows]
    else:
        categories = [str(i + 1) for i in range(len(primary.rows))]

    records, rec_index = [], {}

    def add_record(tbl, row_i, col_i, raw, value, status, unit, series_id,
                   uncertainty=None, join_key=None):
        rid = "%s:r%d:c%d" % (tbl.source_id, row_i + 2, col_i + 1)
        if rid in rec_index:
            return rid
        rec = {
            "record_id": rid, "source_id": tbl.source_id,
            "file": tbl.path.replace("\\", "/"), "sha256": tbl.sha256,
            "sheet": tbl.sheet, "row": row_i + 2, "column_index": col_i + 1,
            "column": tbl.columns[col_i] if col_i < len(tbl.columns) else "",
            "raw": raw, "value": value, "unit": unit, "status": status,
            "uncertainty": uncertainty, "series_id": series_id,
        }
        if join_key is not None:
            rec["join_key"] = join_key
        records.append(rec)
        rec_index[rid] = rec
        return rid

    out_series, transforms, anomalies, join_log = [], [], [], []

    counts = {}
    for c in categories:
        counts[c] = counts.get(c, 0) + 1
    dups = sorted([k for k, v in counts.items() if v > 1])
    if dups:
        anomalies.append({"kind": "duplicate_category", "detail": dups,
                          "policy": data_cfg.get("duplicate_policy", "keep_index"),
                          "resolution": "index-based mapping kept; categories are not merged"})

    x_kind, x_values, x_unit, x_column, x_anom = _x_axis(primary, data_cfg, categories)
    anomalies.extend(x_anom)

    join_cfg = data_cfg.get("join") or {}
    default_key = join_cfg.get("key_column") or cat_col

    for k, scfg in enumerate(series_cfg, 1):
        sid = scfg.get("series_id") or ("S%d" % k)
        src_id = scfg.get("source_id") or primary.source_id
        tbl = tables.get(src_id, primary)
        key_column = scfg.get("key_column") or default_key
        # the row behind category i: in the primary table it is row i, because the
        # categories were read from those rows in order. A dictionary keyed by the
        # label would collapse duplicate labels onto the last row and silently drop
        # the others.
        row_of = list(range(len(categories)))
        joined = False
        if tbl is not primary:
            if not key_column:
                raise DataError(
                    "series %s reads from %r while the categories come from %r; no join key "
                    "was given, and this skill refuses to assume that equal row counts mean "
                    "equal rows" % (sid, src_id, primary.source_id))
            idx, dups2, _ = _key_index(tbl, key_column)
            if dups2:
                raise DataError(
                    "series %s: join column %r has duplicate keys %r in %s; one key must "
                    "identify one row" % (sid, key_column, sorted(dups2)[:5], src_id))
            missing = [c for c in categories if c not in idx]
            extra = [c for c in idx if c not in set(categories)]
            if missing:
                raise DataError(
                    "series %s: %d key(s) present in %s are absent from %s (e.g. %r); the two "
                    "files do not describe the same entities"
                    % (sid, len(missing), primary.source_id, src_id, missing[:5]))
            if extra:
                anomalies.append({"kind": "join_extra_keys", "source_id": src_id,
                                  "detail": extra[:10],
                                  "resolution": "extra rows in the joined file are not plotted"})
            row_of = [idx[c] for c in categories]
            joined = True
            join_log.append({"source_id": src_id, "key_column": key_column,
                             "method": "explicit_key", "n_matched": len(categories),
                             "n_extra": len(extra)})
        if not joined and len(tbl.rows) != len(categories):
            raise DataError(
                "series %s comes from %s with %d rows but the categories have %d; refusing to "
                "guess the join" % (sid, src_id, len(tbl.rows), len(categories)))

        ci = _col_index(tbl, scfg.get("column"))
        _, header_unit = split_unit(tbl.columns[ci])
        unit = scfg.get("unit") or header_unit
        values, rids = [], []
        for i, cat in enumerate(categories):
            ri = row_of[i]
            row = tbl.rows[ri]
            raw = row[ci] if ci < len(row) else ""
            val, status = parse_number(raw)
            rids.append(add_record(tbl, ri, ci, raw, val, status, unit, sid,
                                   join_key=(cat if joined else None)))
            values.append(val)
            if status == "nonnumeric":
                anomalies.append({"kind": "nonnumeric_cell", "record_id": rids[-1],
                                  "raw": raw,
                                  "resolution": "kept as missing; not coerced to a number"})
        if all(v is None for v in values):
            anomalies.append({"kind": "series_all_missing", "series_id": sid,
                              "resolution": "series kept but not rendered"})

        errors = _build_errors(sid, scfg, tbl, values, unit, add_record, anomalies)
        values, errors, unit = _convert_unit(sid, scfg, values, errors, unit,
                                             rec_index, rids, transforms, anomalies)

        neg = [i for i, v in enumerate(values)
               if v is not None and errors["lower"][i] is not None
               and (errors["lower"][i] < 0 or errors["upper"][i] < 0)]
        if neg:
            anomalies.append({"kind": "negative_error_bounds", "series_id": sid,
                              "indices": neg,
                              "resolution": "rendered as given; bounds are not clipped"})

        out_series.append({
            "series_id": sid, "label": scfg.get("label") or split_unit(tbl.columns[ci])[0],
            "unit": unit, "values": values, "errors": errors, "record_ids": rids,
            "color": scfg.get("color"), "mark": scfg.get("mark"),
            "statistic": scfg.get("statistic", "raw"), "source_id": src_id,
            "joined_by": key_column if tbl is not primary else None,
            "n": sum(1 for v in values if v is not None),
            "n_records": len(rids),
        })

    if not any(r["status"] in ("parsed", "scientific") for r in records):
        raise DataError("no numeric value could be parsed from the declared columns")

    return {
        "data_spec_version": "1.1",
        "source_id": primary.source_id,
        "source_meta": primary.meta(),
        "categories": categories,
        "x": {"kind": x_kind, "values": x_values, "unit": x_unit, "column": x_column},
        "series": out_series,
        "records": records,
        "transforms": transforms,
        "anomalies": anomalies,
        "join_log": join_log,
        "units": sorted({s["unit"] for s in out_series if s["unit"]}),
        "category_column": cat_col,
        "sources": [t.meta() for t in tables.values()],
    }


def build_matrix(table, matrix_cfg):
    row_name = matrix_cfg.get("row_column")
    value_cols = _as_list(matrix_cfg.get("value_columns"))
    if not row_name or not value_cols:
        raise DataError("matrix requires row_column and value_columns")
    ri = _col_index(table, row_name)
    cis = [_col_index(table, c) for c in value_cols]
    rows, values, rids, records = [], [], [], []
    for r, row in enumerate(table.rows):
        rows.append(_text(row[ri]) if ri < len(row) else "")
        line, line_ids = [], []
        for ci in cis:
            raw = row[ci] if ci < len(row) else ""
            v, status = parse_number(raw)
            if status == "nonnumeric":
                v = None
            line.append(v)
            rid = "%s:r%d:c%d" % (table.source_id, r + 2, ci + 1)
            line_ids.append(rid)
            records.append({
                "record_id": rid, "source_id": table.source_id,
                "file": table.path.replace("\\", "/"), "sha256": table.sha256,
                "sheet": table.sheet, "row": r + 2, "column_index": ci + 1,
                "column": table.columns[ci], "raw": raw, "value": v,
                "unit": None, "status": status, "uncertainty": None,
                "series_id": "matrix",
            })
        values.append(line)
        rids.append(line_ids)
    unit = matrix_cfg.get("unit")
    if unit is None and cis:
        unit = split_unit(table.columns[cis[0]])[1]
    for rec in records:
        rec["unit"] = unit
    return {
        "rows": rows,
        "columns": [split_unit(table.columns[c])[0] for c in cis],
        "column_headers": [table.columns[c] for c in cis],
        "values": values, "record_ids": rids, "records": records,
        "unit": unit, "row_column": row_name, "source_meta": table.meta(),
    }


def semantic_snapshot(spec):
    """Normalised scientific content used to prove an edit did not change meaning."""
    x = spec.get("x") or {}
    out = {"categories": list(spec["categories"]),
           "x_kind": x.get("kind"), "x_unit": x.get("unit"),
           "x_values": [None if v is None else (round(v, 9) if isinstance(v, (int, float)) else str(v))
                        for v in (x.get("values") or [])],
           "series": []}
    for s in spec["series"]:
        out["series"].append({
            "series_id": s["series_id"], "label": s["label"], "unit": s["unit"],
            "values": [None if v is None else round(float(v), 9) for v in s["values"]],
            "error_kind": s["errors"].get("kind"),
            "lower": [None if v is None else round(float(v), 9) for v in s["errors"].get("lower", [])],
            "upper": [None if v is None else round(float(v), 9) for v in s["errors"].get("upper", [])],
            "statistic": s.get("statistic", "raw"),
        })
    if spec.get("matrix"):
        m = spec["matrix"]
        out["matrix"] = {
            "rows": list(m["rows"]), "columns": list(m["columns"]), "unit": m.get("unit"),
            "values": [[None if v is None else round(float(v), 9) for v in row]
                       for row in m["values"]],
        }
    return out


def snapshot_diff(a, b):
    diffs = []
    if a["categories"] != b["categories"]:
        diffs.append("categories changed: %r -> %r" % (a["categories"], b["categories"]))
    for key in ("x_kind", "x_unit", "x_values"):
        if a.get(key) != b.get(key):
            diffs.append("%s changed" % key)
    sa = {s["series_id"]: s for s in a["series"]}
    sb = {s["series_id"]: s for s in b["series"]}
    for sid in sorted(set(sa) | set(sb)):
        if sid not in sa or sid not in sb:
            diffs.append("series %s added/removed" % sid)
            continue
        for key in ("label", "unit", "values", "error_kind", "lower", "upper", "statistic"):
            if sa[sid][key] != sb[sid][key]:
                diffs.append("series %s field %s changed" % (sid, key))
    ma, mb = a.get("matrix"), b.get("matrix")
    if (ma is None) != (mb is None):
        diffs.append("matrix presence changed")
    elif ma:
        for key in ("rows", "columns", "unit", "values"):
            if ma.get(key) != mb.get(key):
                diffs.append("matrix field %s changed" % key)
    return diffs


def check_log_domain(dataspec, panel=None):
    bad = []
    for s in dataspec["series"]:
        if panel and s["series_id"] not in (panel.get("series") or []):
            continue
        for i, v in enumerate(s["values"]):
            if v is not None and v <= 0:
                bad.append({"series_id": s["series_id"], "index": i, "value": v})
    return bad


def finite(x):
    return isinstance(x, (int, float)) and math.isfinite(x)


def _quantile(sorted_vals, q):
    """Linear interpolation between order statistics (type 7)."""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    h = (n - 1) * q
    lo = int(math.floor(h))
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (h - lo) * (sorted_vals[hi] - sorted_vals[lo])


def box_stats(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    q1 = _quantile(vals, 0.25)
    med = _quantile(vals, 0.5)
    q3 = _quantile(vals, 0.75)
    iqr = q3 - q1
    lo_f, hi_f = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    inner = [v for v in vals if lo_f <= v <= hi_f]
    whis_lo = min(inner) if inner else q1
    whis_hi = max(inner) if inner else q3
    out = [v for v in vals if v < whis_lo or v > whis_hi]
    return {"q1": q1, "median": med, "q3": q3, "whis_lo": whis_lo, "whis_hi": whis_hi,
            "fliers": out, "n": len(vals),
            "method": "type 7 linear interpolation; whiskers 1.5*IQR; fliers outside whiskers"}
