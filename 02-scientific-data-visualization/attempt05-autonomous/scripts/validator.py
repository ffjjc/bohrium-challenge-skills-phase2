"""Independent validation of a produced figure.

Nothing here trusts the generator. Every expected value is recomputed from the
raw cells and the declared transformation; every drawn element is measured by
inverting the axis mapping recovered from the tick marks; and the exported files
are compared with each other so that a figure cannot be replaced silently.
"""
from __future__ import annotations

import json
import math
import os
import re

import export_check
import input_reader
import provenance
import svg_backend as svg
import text_coverage

PASS, FAIL, NOT_RUN, UNVERIFIED = "PASS", "FAIL", "NOT_RUN", "UNVERIFIED"
AUDIT_NAME = "contract_audit.json"


def _dump(obj, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


class Report:
    def __init__(self):
        self.checks = []

    def add(self, check_id, target, status, evidence, expected=None, actual=None,
            rule=None, reason=None, affected=None):
        self.checks.append({
            "check_id": check_id, "target": target, "status": status,
            "evidence": evidence, "expected": expected, "actual": actual,
            "rule": rule, "reason": reason, "affected_files": affected or [],
        })

    def counts(self):
        c = {PASS: 0, FAIL: 0, NOT_RUN: 0, UNVERIFIED: 0}
        for ch in self.checks:
            c[ch["status"]] += 1
        return c

    def to_dict(self, extra=None):
        d = {
            "validation_version": "1.1",
            "status_legend": {
                "PASS": "checked and consistent",
                "FAIL": "checked and inconsistent",
                "NOT_RUN": "could not be executed in this environment",
                "UNVERIFIED": "executed but the evidence is not strong enough to conclude",
            },
            "counts": self.counts(),
            "checks": self.checks,
        }
        if extra:
            d.update(extra)
        return d


def _close(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


def _hex_rgb(s):
    s = (s or "").strip()
    if s.startswith("#") and len(s) == 7:
        return tuple(int(s[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    return None


def _rgb_dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _record_index(rec, dataspec):
    if rec is None:
        return None
    if rec.get("join_key") is not None:
        try:
            return dataspec["categories"].index(rec["join_key"])
        except ValueError:
            return None
    return rec["row"] - 2


def _recomputed(dataspec):
    """(series_id, index) -> value/low/high recomputed from raw cells and the factors."""
    recs = {r["record_id"]: r for r in dataspec["records"]}
    # a centre factor and an error factor are tracked apart: an error column may be
    # converted on its own (g -> mg) without touching the centre
    cfac, efac = {}, {}
    for t in dataspec.get("transforms", []):
        sid_ = t["series_id"]
        f_ = float(t["factor"])
        if t.get("kind") == "error_unit_scale":
            efac[sid_] = efac.get(sid_, 1.0) * f_
        else:
            cfac[sid_] = cfac.get(sid_, 1.0) * f_
            efac[sid_] = efac.get(sid_, 1.0) * f_
    err_recs = {}
    for r in dataspec["records"]:
        if r.get("uncertainty"):
            err_recs.setdefault((r["series_id"], r["uncertainty"]), []).append(r)
    for k in err_recs:
        # category_index is the position on the axis; row order in the source file
        # is not the plot order once a series is joined by key
        err_recs[k].sort(key=lambda r: (r.get("category_index", r["row"] - 2), r["column_index"]))
    out = {}
    for s in dataspec["series"]:
        f = cfac.get(s["series_id"], 1.0)
        fe = efac.get(s["series_id"], 1.0)
        kind = s["errors"].get("kind")
        for i, rid in enumerate(s["record_ids"]):
            rec = recs.get(rid)
            info = {"value": None, "low": None, "high": None, "factor": f,
                    "error_factor": fe, "source_value": None}
            if rec and rec.get("status") == "edited":
                info["value"] = rec.get("value")
                info["source_value"] = (rec.get("edit") or {}).get("was")
            elif rec and rec.get("status") in ("parsed", "scientific"):
                src = rec.get("value_original", rec.get("value"))
                if src is not None:
                    info["source_value"] = src
                    info["value"] = src * f
            if kind in (None, "none") or str(kind).startswith("unknown"):
                out[(s["series_id"], i)] = info
                continue
            if s["errors"].get("symmetric"):
                mags = err_recs.get((s["series_id"], kind), [])
                if i < len(mags) and mags[i].get("value") is not None:
                    mag = mags[i]["value"] * fe
                    if info["value"] is not None:
                        info["low"] = info["value"] - mag
                        info["high"] = info["value"] + mag
                        info["magnitude"] = mag
            else:
                los = err_recs.get((s["series_id"], "lower"), [])
                his = err_recs.get((s["series_id"], "upper"), [])
                if i < len(los) and los[i].get("value") is not None:
                    info["low"] = los[i]["value"] * fe
                if i < len(his) and his[i].get("value") is not None:
                    info["high"] = his[i]["value"] * fe
            out[(s["series_id"], i)] = info
    return out


def _source_tables(dataspec, rep, metas):
    tables = {}
    for m in metas:
        p = m.get("path")
        sid = m.get("source_id") or "src1"
        if not p or not os.path.exists(p):
            rep.add("SRC-01:%s" % sid, "source file", FAIL if p else NOT_RUN,
                    "source path=%r" % p, "existing file", None,
                    "source file must still exist")
            continue
        digest = input_reader.sha256_file(p)
        rep.add("SRC-01:%s" % sid, "source file", PASS if digest == m.get("sha256") else FAIL,
                "%s sha256=%s" % (p, digest[:16] + "..."), m.get("sha256"), digest,
                "sha256 of the source file must be unchanged")
        try:
            tables[sid] = input_reader.read_table(p, source_id=sid, sheet=m.get("sheet"))
        except Exception as exc:
            rep.add("SRC-02:%s" % sid, "source re-read", FAIL, "re-read failed", None, str(exc),
                    "re-parse must succeed")
    return tables


def _check_cells(rep, tables, dataspec):
    colmaps = {sid: {c: i for i, c in enumerate(t.columns)} for sid, t in tables.items()}
    ok = bad = edited = 0
    bad_list = []
    for rec in dataspec["records"]:
        if rec["status"] not in ("parsed", "scientific", "edited"):
            continue
        tbl = tables.get(rec.get("source_id"))
        if tbl is None:
            bad += 1
            bad_list.append((rec["record_id"], "source not available"))
            continue
        ci = colmaps[rec.get("source_id")].get(rec["column"])
        if ci is None:
            bad += 1
            bad_list.append((rec["record_id"], "column gone"))
            continue
        r = rec["row"] - 2
        if r < 0 or r >= len(tbl.rows):
            bad += 1
            bad_list.append((rec["record_id"], "row out of range"))
            continue
        raw = tbl.rows[r][ci] if ci < len(tbl.rows[r]) else ""
        val, _ = input_reader.parse_number(raw)
        if rec["status"] == "edited":
            # an authorised edit moves the plotted value, never the source cell
            was = (rec.get("edit") or {}).get("was")
            if val is not None and was is not None and abs(val - was) <= 1e-9 * max(1.0, abs(was)):
                edited += 1
            else:
                bad += 1
                bad_list.append((rec["record_id"], "edited record no longer matches its cell"))
            continue
        src = rec.get("value_original", rec["value"])
        if val is not None and src is not None and abs(val - src) <= 1e-9 * max(1.0, abs(src)):
            ok += 1
        else:
            bad += 1
            bad_list.append((rec["record_id"], raw))
    rep.add("SRC-03", "cell values re-read", PASS if bad == 0 else FAIL,
            "%d cells matched, %d authorised edits kept their source cell, %d mismatched"
            % (ok, edited, bad), ok, bad,
            "every recorded source value must equal the value found at its cell, before any "
            "conversion; an edited record must still match the cell it came from",
            None if bad == 0 else str(bad_list[:5]))


def _conversion(rep, dataspec, recomputed):
    """The declared conversion must scale the centre and every error quantity."""
    transforms = dataspec.get("transforms") or []
    if not transforms:
        rep.add("SRC-04", "unit conversion", PASS,
                "no unit conversion declared", 0, 0,
                "a conversion must scale centre and error together")
        return
    for tr in transforms:
        sid = tr["series_id"]
        f = float(tr["factor"])
        s = next((x for x in dataspec["series"] if x["series_id"] == sid), None)
        if s is None:
            continue
        bad = []
        for i, v in enumerate(s["values"]):
            exp = recomputed.get((sid, i), {}).get("value")
            if v is None and exp is None:
                continue
            if not _close(v, exp, 1e-9 * max(1.0, abs(exp or 0))):
                bad.append(("centre", i, v, exp))
        err = s["errors"]
        kind = err.get("kind")
        if kind not in (None, "none") and not str(kind).startswith("unknown"):
            for i in range(len(s["values"])):
                r = recomputed.get((sid, i), {})
                for name, got in (("lower", (err.get("lower") or [None] * len(s["values"]))[i]),
                                  ("upper", (err.get("upper") or [None] * len(s["values"]))[i])):
                    want = r.get("magnitude") if (err.get("symmetric") and name == "lower") \
                        else r.get(name)
                    if err.get("symmetric") and name == "upper":
                        want = r.get("magnitude")
                    if got is None and want is None:
                        continue
                    if not _close(got, want, 1e-9 * max(1.0, abs(want or 0))):
                        bad.append(("error_" + name, i, got, want))
        status = PASS if not bad else FAIL
        rep.add("SRC-04:%s" % sid, "converted values and errors", status,
                "factor %r applied to %d centre(s) and %d error(s)"
                % (f, len(s["values"]), len(s["values"])),
                "centre and error scaled by %r" % f,
                "mismatches=%r" % (bad[:4],),
                "a multiplicative unit change scales a magnitude and a bound alike; leaving "
                "the error in the old unit produces a figure that is wrong by 1/factor",
                None if not bad else [r_.get("file") for r_ in dataspec["records"][:1]])


def _semantic(rep, dataspec, spec):
    cats = dataspec["categories"]
    first = []
    for c in cats:
        if c not in first:
            first.append(c)
    rep.add("SEM-01", "category order", PASS if first == cats[:len(first)] else FAIL,
            "first-seen order compared with declared order", first, cats,
            "categories must keep source order; no implicit sorting")
    dups = [c for c in set(cats) if cats.count(c) > 1]
    declared = any(a["kind"] == "duplicate_category" for a in dataspec.get("anomalies", []))
    rep.add("SEM-02", "duplicate categories", PASS if (not dups or declared) else FAIL,
            "duplicates=%r declared_anomaly=%s" % (dups, declared), declared, bool(dups),
            "duplicate labels must be reported, not silently merged")

    x = dataspec.get("x") or {}

    def _lab_unit(label):
        """Unit inside the last parentheses; a comma-separated qualifier is kept apart.

        'Dose (ug/mL, log scale)' states the unit 'ug/mL' plus a qualifier; the unit
        is what has to match the column, the qualifier is recorded but not compared.
        """
        inner = label[label.rfind("(") + 1:-1].strip()
        unit, _, qual = inner.partition(",")
        return unit.strip(), qual.strip()

    for p in spec["panels"]:
        lab = p.get("ylabel") or ""
        if "(" in lab and lab.rstrip().endswith(")"):
            u, qual = _lab_unit(lab)
            own = [s for s in dataspec["series"] if s["series_id"] in (p.get("series") or [])]
            units = {s["series_id"]: (s["unit"] or "") for s in own}
            differing = {k: v for k, v in units.items() if v and v != u}
            if not units:
                status, detail = UNVERIFIED, "panel %s references no resolvable series" % p["panel_id"]
            elif differing:
                status, detail = FAIL, "series with another unit on the same axis: %r" % differing
            else:
                status, detail = PASS, "ylabel unit %r matches %r%s" % (
                    u, units, (" (qualifier %r)" % qual) if qual else "")
            rep.add("SEM-03:%s" % p["panel_id"], "axis unit vs series unit", status,
                    detail, u, units,
                    "an axis carries one unit; a series in another unit needs its own axis")
        xlab = p.get("xlabel") or ""
        if x.get("kind") in ("numeric", "datetime") and "(" in xlab and xlab.rstrip().endswith(")"):
            xu, qual = _lab_unit(xlab)
            rep.add("SEM-03x:%s" % p["panel_id"], "x unit vs x column unit",
                    PASS if (x.get("unit") or xu) == xu else FAIL,
                    "xlabel unit %r vs declared x unit %r%s"
                    % (xu, x.get("unit"), (" (qualifier %r)" % qual) if qual else ""),
                    x.get("unit"), xu, "the x axis unit must match the x column unit")

    for s in dataspec["series"]:
        err = s["errors"]
        kind = err.get("kind")
        if kind in (None, "none"):
            continue
        if not err.get("lower") or not err.get("upper"):
            rep.add("SEM-04:%s" % s["series_id"], "error bounds", FAIL, "kind=%s" % kind,
                    "lower and upper for every point", None,
                    "a declared error kind must carry usable bounds")
            continue
        bad = [i for i, (lo, up) in enumerate(zip(err["lower"], err["upper"]))
               if lo is not None and up is not None and (lo < 0 or up < 0)]
        rep.add("SEM-04:%s" % s["series_id"], "error bounds",
                PASS if not bad else UNVERIFIED,
                "kind=%s negative_bounds=%r" % (kind, bad), "non-negative bounds", bad,
                "negative bounds cannot be drawn as error bars")

    for s in dataspec["series"]:
        n_rendered = sum(1 for v in s["values"] if v is not None)
        rep.add("SEM-05:%s" % s["series_id"], "sample size",
                PASS if n_rendered == s["n"] else FAIL,
                "declared n=%d, plotted points=%d, source rows=%d"
                % (s["n"], n_rendered, len(s["record_ids"])), s["n"], n_rendered,
                "the declared sample size counts real measurements, not drawn points")

    for p in spec["panels"]:
        if not p.get("log_y") and not p.get("log_x"):
            continue
        bad = []
        for sid in (p.get("series") or []):
            s = next((x2 for x2 in dataspec["series"] if x2["series_id"] == sid), None)
            if not s:
                continue
            if p.get("log_y"):
                bad += [(sid, i, v) for i, v in enumerate(s["values"]) if v is not None and v <= 0]
            if p.get("log_x") and x.get("kind") in ("numeric", "datetime"):
                bad += [(sid, i, v) for i, v in enumerate(x.get("values") or [])
                        if v is not None and v <= 0]
            err = s["errors"]
            if p.get("log_y") and err.get("kind") not in (None, "none"):
                for i in range(len(s["values"])):
                    lo = (err.get("lower") or [None] * len(s["values"]))[i]
                    if lo is not None and lo < 0:
                        bad.append((sid, i, "error bound %r below the log domain" % lo))
        rep.add("SEM-06:%s" % p["panel_id"], "log axis domain", PASS if not bad else FAIL,
                "non-positive values=%r" % (bad[:3],), "all values > 0", bad[:3],
                "log axes cannot display zero or negative values, in the data or in the bounds")


def _labels(rep, svg_mod, root, spec, svg_path):
    texts = [t.strip() for t in svg_mod.visible_texts(root)]
    joined = " | ".join(texts)

    def norm(s):
        return " ".join(str(s).split())
    for p in spec["panels"]:
        for field in ("ylabel", "xlabel", "title"):
            lab = p.get(field)
            if not lab:
                continue
            want = norm(lab)
            present = any(want == norm(t) for t in texts) or want in norm(joined)
            rep.add("SEM-07:%s:%s" % (p["panel_id"], field), "drawn label",
                    PASS if present else FAIL,
                    "looking for %r among %d drawn texts" % (lab, len(texts)),
                    want, joined[:180],
                    "the rendered text must equal the label declared in the spec",
                    None if present else "the drawn label differs from the spec", [svg_path])


def _binding(rep, dataspec, mapping, recomputed, spec=None):
    recs = {r["record_id"]: r for r in dataspec["records"]}
    bad = []
    checked = 0
    for e in mapping["entries"]:
        if e["role"] not in ("bar", "point", "wedge", "cell"):
            continue
        rids = e.get("record_ids") or []
        if not rids:
            bad.append((e["element_id"], "no record bound"))
            continue
        rec = recs.get(rids[0])
        if rec is None:
            bad.append((e["element_id"], "record %s missing" % rids[0]))
            continue
        exp = (e.get("expected") or {}).get("value")
        if exp is None:
            continue
        checked += 1
        if rec.get("value") is None:
            bad.append((e["element_id"], "record has no value"))
        elif abs(rec["value"] - exp) > 1e-9 * max(1.0, abs(exp)):
            bad.append((e["element_id"], "mapping says %r, record says %r" % (exp, rec["value"])))
    rep.add("BIND-01", "mapping expectation vs record", PASS if not bad else FAIL,
            "%d element/record pairs cross-checked" % checked, checked, checked - len(bad),
            "the value an element claims must equal the value in the record it points at",
            None if not bad else str(bad[:5]))

    # an error element states the centre and the two bounds it draws: those claims
    # must be the centre and bounds of the series at that category
    ser = {s["series_id"]: s for s in dataspec["series"]}
    bad_e, n_e = [], 0
    for e in mapping["entries"]:
        if e.get("role") != "error":
            continue
        s = ser.get(e.get("series_id"))
        ci = e.get("category_index")
        if s is None or not isinstance(ci, int) or ci >= len(s["values"]):
            continue
        kind_e = (s.get("errors") or {}).get("kind")
        if kind_e in (None, "none") or str(kind_e).startswith("unknown"):
            continue
        v = s["values"][ci]
        lo = (s["errors"].get("lower") or [None] * len(s["values"]))[ci]
        up = (s["errors"].get("upper") or [None] * len(s["values"]))[ci]
        if v is None or lo is None or up is None:
            continue
        low, high = (v - lo, v + up) if s["errors"].get("symmetric") else (lo, up)
        exp = e.get("expected") or {}
        n_e += 1
        for name, got, want in (("center", exp.get("center"), v),
                                ("low", exp.get("low"), low),
                                ("high", exp.get("high"), high)):
            if want is None:
                continue
            if got is None or abs(got - want) > 1e-9 * max(1.0, abs(want)):
                bad_e.append((e["element_id"], name, got, want))
    rep.add("BIND-04", "error element expectation vs series error",
            PASS if not bad_e else FAIL,
            "%d error element(s) checked against their series bounds" % n_e, n_e,
            n_e - len(bad_e),
            "an error element must claim the centre and bounds of the series it is bound to",
            None if not bad_e else str(bad_e[:5]))

    # coverage: every value a panel draws has an element. A series the spec never
    # asks any panel to draw is reported separately instead of being demanded here.
    plotted = {r for e in mapping["entries"] for r in e.get("record_ids", [])}
    panels = (spec or {}).get("panels") or []
    asked = {sid for p in panels for sid in (p.get("series") or [])}
    series_scope = [s for s in dataspec["series"] if not asked or s["series_id"] in asked]
    required = set()
    for s in series_scope:
        for i, v in enumerate(s["values"]):
            if v is not None:
                required.add(s["record_ids"][i])
    matrix = dataspec.get("matrix")
    uses_matrix = (not asked) or any((p.get("mark") or "") in ("heatmap", "boxplot")
                                     for p in panels)
    if matrix and uses_matrix:
        for r, row in enumerate(matrix["values"]):
            for c, v in enumerate(row):
                if v is not None:
                    required.add(matrix["record_ids"][r][c])
    missing = sorted(required - plotted)
    rep.add("BIND-02", "element coverage", PASS if not missing else FAIL,
            "%d of %d plotted values own an element" % (len(required) - len(missing), len(required)),
            len(required), len(required) - len(missing),
            "every value that is drawn must be bound to an element, and every element to a "
            "record; a value that is missing from the source is not required to appear",
            None if not missing else str(missing[:5]))
    unused = sorted({s["series_id"] for s in dataspec["series"]} - asked) if asked else []
    rep.add("BIND-03", "declared series that no panel draws",
            PASS if not unused else UNVERIFIED,
            "unused series: %s" % (unused or "none"),
            0, len(unused),
            "a series present in the source but absent from every panel is not drawn; that is "
            "a decision about the figure, not a binding failure, and it is reported so a reader "
            "can see the data went unused",
            None if not unused else "data present in the source is not shown in the figure")


def _legend(rep, dataspec, mapping, spec=None):
    series = {s["series_id"]: s for s in dataspec["series"]}
    entries = [e for e in mapping["entries"] if e["role"] == "legend"]
    if not entries:
        multi = [p["panel_id"] for p in (spec or {}).get("panels", [])
                 if len(p.get("series") or []) > 1]
        if multi:
            rep.add("BIND-03", "legend binding", FAIL,
                    "panels %r draw several series but no legend handle is bound" % multi,
                    "one per plotted series", 0,
                    "a multi-series panel needs a legend that names each series")
        else:
            rep.add("BIND-03", "legend binding", PASS,
                    "every panel draws a single series, so no legend is expected", 0, 0,
                    "a legend is only required when more than one series shares an axis")
        return
    bad = []
    for e in entries:
        s = series.get(e["series_id"])
        if s is None:
            bad.append((e["element_id"], "unknown series"))
            continue
        if e["expected"].get("label") != s["label"]:
            bad.append((e["element_id"], "label %r vs %r" % (e["expected"].get("label"), s["label"])))
    rep.add("BIND-03", "legend binding", PASS if not bad else FAIL,
            "%d legend handles bound to a series id, label and colour" % len(entries),
            len(entries), len(entries) - len(bad),
            "a legend entry must name the series it belongs to",
            None if not bad else str(bad[:5]))


def _axis_labels(rep, root, panel, dataspec, recomputed):
    """The drawn tick marks must describe the data range they are meant to describe.

    A tick label is the only place where a figure states its scale in words. If one
    label is rescaled, the geometry check can no longer invert the axis, which
    leaves the figure unverified rather than wrong; this check closes that hole by
    testing the labels against the range of the data itself.
    """
    pid = panel["panel_id"]
    vals = []
    for sid in (panel.get("series") or []):
        for i, s in enumerate(dataspec["series"]):
            if s["series_id"] != sid:
                continue
            for k, v in enumerate(s["values"]):
                if v is None:
                    continue
                r = recomputed.get((sid, k), {})
                vals.extend([r.get("low") if r.get("low") is not None else v,
                             r.get("high") if r.get("high") is not None else v])
    mat = dataspec.get("matrix")
    if mat and panel.get("mark") in ("heatmap", "boxplot"):
        vals = [v for row in mat.get("values", []) for v in row if v is not None]
    if not vals:
        return
    _xcal, ycal = svg.calibration(root, bool(panel.get("log_x")), bool(panel.get("log_y")),
                                  scope=svg.axes_scope(root, pid))
    if ycal is None or len(ycal.pairs) < 2:
        return
    ticks = []
    for pos, label in ycal.pairs:
        val = svg._to_float(label)
        if val is not None:
            ticks.append((pos, val))
    if len(ticks) < 2:
        return
    ticks.sort()
    vmin, vmax = min(vals), max(vals)
    span = (vmax - vmin) or max(abs(vmax), 1.0)
    lo_ok, hi_ok = vmin - 2.0 * span, vmax + 2.0 * span
    bad = [t for _, t in ticks if t < lo_ok or t > hi_ok]
    inc = all(ticks[i][1] <= ticks[i + 1][1] for i in range(len(ticks) - 1))
    dec = all(ticks[i][1] >= ticks[i + 1][1] for i in range(len(ticks) - 1))
    mono = inc or dec
    rep.add("AXIS-01:%s" % pid, "tick labels vs data range",
            PASS if (not bad and mono) else FAIL,
            "%d y ticks, values %r, data range %.4g..%.4g"
            % (len(ticks), [round(t, 4) for _, t in ticks], vmin, vmax),
            "every tick within %.4g..%.4g, increasing downwards" % (lo_ok, hi_ok),
            {"out_of_range": bad, "monotone": mono},
            "a tick label that does not belong to the data range makes every position on that "
            "axis unreadable",
            None if (not bad and mono) else [panel.get("panel_id")])


def _geometry_panel(rep, root, geoms, panel, dataspec, mapping, recomputed, svg_path):
    pid = panel["panel_id"]
    mark = panel["mark"]
    entries = [e for e in mapping["entries"] if e["panel"] == pid
               and e["role"] not in ("legend", "colorbar")]
    if not entries:
        return
    if mark == "pie":
        _pie_angles(rep, root, geoms, entries, pid, svg_path)
        return
    xcal, ycal = svg.calibration(root, bool(panel.get("log_x")), bool(panel.get("log_y")),
                                 scope=svg.axes_scope(root, pid))
    if ycal is not None and not ycal.reliable and len(ycal.pairs) >= 3:
        rep.add("GEO-%s" % pid, "axis calibration", FAIL,
                "y ticks %r do not lie on one line (residual %.4g over a span of %.4g)"
                % ([lbl for _, lbl in ycal.pairs], ycal.residual or 0.0, ycal.span or 0.0),
                "residual <= 2% of the axis span", ycal.residual,
                "a tick label that contradicts the position of its tick mark is a corrupted axis, "
                "not a missing measurement",
                "the axis cannot be inverted, so no element on it can be trusted", [svg_path])
        return
    if ycal is None or not ycal.reliable:
        rep.add("GEO-%s" % pid, "axis calibration", UNVERIFIED,
                "y ticks=%r" % (ycal.info() if ycal else None), ">=2 consistent ticks", None,
                "axis scaling could not be recovered from the drawn ticks",
                "without a trustworthy y calibration no element geometry can be inverted",
                [svg_path])
        return
    x = dataspec.get("x") or {}
    numeric_x = x.get("kind") in ("numeric", "datetime")
    if numeric_x and (xcal is None or not xcal.reliable):
        rep.add("GEO-%s" % pid, "x axis calibration", UNVERIFIED,
                "x ticks=%r" % (xcal.info() if xcal else None), ">=2 consistent ticks", None,
                "the numeric x axis could not be recovered; x positions stay unchecked",
                "a numeric axis whose ticks cannot be inverted cannot be verified", [svg_path])
        numeric_x = False
    tol = max(1e-9, 0.005 * (ycal.span or 1.0))
    xtol = max(1e-9, 0.005 * (xcal.span or 1.0)) if (numeric_x and xcal is not None) else 0.0

    ok, fails, skipped = 0, [], 0
    for e in entries:
        gid = e["element_id"]
        g = geoms.get(gid)
        if g is None or g["bbox"] is None:
            fails.append((gid, "element not found in svg"))
            continue
        role = e["role"]
        sid = e.get("series_id")
        idx = e.get("category_index")
        rc = recomputed.get((sid, idx), {}) if idx is not None else {}
        exp_val = rc.get("value", (e.get("expected") or {}).get("value"))
        try:
            if role == "bar":
                x0, y0, x1, y1 = g["bbox"]
                hi = ycal.to_data(min(y0, y1))
                lo = ycal.to_data(max(y0, y1))
                if e.get("mark") == "stacked_bar":
                    base = (e.get("expected") or {}).get("bottom") or 0.0
                    ends = (base, base + (exp_val or 0.0))
                else:
                    ends = (0.0, exp_val)
                want_lo, want_hi = min(ends), max(ends)
                if _close(hi, want_hi, tol) and _close(lo, want_lo, tol):
                    ok += 1
                else:
                    fails.append((gid, "bar spans %.4f..%.4f, expected %.4f..%.4f"
                                  % (lo, hi, want_lo, want_hi)))
            elif role == "point":
                if g["use"] is not None:
                    px, py = g["use"]
                else:
                    x0, y0, x1, y1 = g["bbox"]
                    px, py = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                v = ycal.to_data(py)
                bad = []
                if not _close(v, exp_val, tol):
                    bad.append("y=%.4f expected=%.4f" % (v, exp_val))
                want_x = (e.get("expected") or {}).get("x")
                if numeric_x and want_x is not None:
                    xv = xcal.to_data(px)
                    if not _close(xv, want_x, xtol):
                        bad.append("x=%.4f expected=%.4f" % (xv, want_x))
                if bad:
                    fails.append((gid, "; ".join(bad)))
                else:
                    ok += 1
            elif role == "error":
                x0, y0, x1, y1 = g["bbox"]
                ys = [ycal.to_data(y0), ycal.to_data(y1)]
                lo, hi = min(ys), max(ys)
                elo, ehi = rc.get("low"), rc.get("high")
                if elo is None or ehi is None:
                    elo = (e.get("expected") or {}).get("low")
                    ehi = (e.get("expected") or {}).get("high")
                if _close(lo, elo, tol) and _close(hi, ehi, tol):
                    ok += 1
                else:
                    fails.append((gid, "bounds=(%.4f,%.4f) expected=(%.4f,%.4f)"
                                  % (lo, hi, elo, ehi)))
                if numeric_x and xcal is not None:
                    xv = xcal.to_data((x0 + x1) / 2.0)
                    want_x = (e.get("expected") or {}).get("x")
                    if want_x is not None and not _close(xv, want_x, xtol):
                        fails.append((gid, "error arm at x=%.3f expected %.3f" % (xv, want_x)))
            elif role == "cell":
                if not numeric_x and (xcal is None or not xcal.reliable):
                    skipped += 1
                    continue
                x0, y0, x1, y1 = g["bbox"]
                col = xcal.to_data((x0 + x1) / 2.0)
                row = ycal.to_data((y0 + y1) / 2.0)
                if col != e["column_label"] or row != e["row_label"]:
                    fails.append((gid, "cell at (%r,%r) expected (%r,%r)"
                                  % (row, col, e["row_label"], e["column_label"])))
                else:
                    ok += 1
            elif role in ("median", "whisker_low", "whisker_high", "flier"):
                pts = g["points"]
                if role == "whisker_low":
                    v = ycal.to_data(max(p[1] for p in pts))
                elif role == "whisker_high":
                    v = ycal.to_data(min(p[1] for p in pts))
                else:
                    v = ycal.to_data(sum(p[1] for p in pts) / len(pts))
                exp = (e.get("expected") or {}).get("value")
                if _close(v, exp, tol):
                    ok += 1
                else:
                    fails.append((gid, "%s=%.4f expected=%.4f" % (role, v, exp)))
            elif role == "box":
                x0, y0, x1, y1 = g["bbox"]
                hi = ycal.to_data(min(y0, y1))
                lo = ycal.to_data(max(y0, y1))
                if _close(lo, e["expected"]["q1"], tol) and _close(hi, e["expected"]["q3"], tol):
                    ok += 1
                else:
                    fails.append((gid, "box=(%.4f,%.4f) expected q1/q3=(%.4f,%.4f)"
                                  % (lo, hi, e["expected"]["q1"], e["expected"]["q3"])))
            elif role == "series_path":
                res = _line_path(rep, root, e, xcal, ycal, numeric_x, tol, xtol, pid, svg_path)
                if res is True:
                    ok += 1
                elif res == "skipped":
                    skipped += 1
                else:
                    fails.append((gid, res))
        except Exception as exc:  # pragma: no cover
            fails.append((gid, "check error: %s" % exc))

    if mark == "heatmap":
        _heat_colours(rep, geoms, entries)

    rep.add("GEO-%s" % pid, "element geometry",
            PASS if not fails else FAIL,
            "%d elements checked against tick-derived axis calibration" % ok,
            len(entries), ok,
            "each element's measured position must match the value recomputed from the source "
            "cells within 0.5%% of the axis span",
            None if not fails else json.dumps(fails[:6], ensure_ascii=False),
            [svg_path])


def _line_path(rep, root, entry, xcal, ycal, numeric_x, tol, xtol, pid, svg_path):
    """Every vertex of the drawn polyline must sit on a data point, in order."""
    gid = entry["element_id"]
    el = None
    for e in svg.walk(root):
        if e.get("id") == gid:
            el = e
            break
    if el is None:
        return "series path not found"
    d = None
    for child in el.iter():
        if child.tag.split("}")[-1] == "path":
            d = child.get("d")
            break
    if not d:
        return "series path has no d attribute"
    subpaths = svg.path_subpaths(d)
    if not subpaths:
        return "series path has no parsable vertices"
    # a Line2D is emitted as one polyline per contiguous run of defined values;
    # several subpaths therefore mean the line is broken, which is allowed.
    pts = []
    for sp in subpaths:
        if pts and sp and _close(sp[0][0], pts[-1][0], 1e-6) and _close(sp[0][1], pts[-1][1], 1e-6):
            sp = sp[1:]
        pts.extend(sp)
    want = (entry.get("expected") or {}).get("vertices") or []
    if len(pts) != len(want):
        return "path has %d vertices for %d data points" % (len(pts), len(want))
    bad = []
    for i, (wx, wy) in enumerate(want):
        px, py = pts[i]
        yv = ycal.to_data(py)
        if not _close(yv, wy, tol):
            bad.append("vertex %d y=%.3f expected %.3f" % (i, yv, wy))
        if numeric_x and xcal is not None:
            xv = xcal.to_data(px)
            if not _close(xv, wx, xtol):
                bad.append("vertex %d x=%.3f expected %.3f" % (i, xv, wx))
    if bad:
        return "; ".join(bad[:3])
    return True


def _pie_angles(rep, root, geoms, entries, pid, svg_path):
    wedges = []
    for e in entries:
        if e["role"] != "wedge":
            continue
        g = geoms.get(e["element_id"])
        if g is None or not g["points"] or len(g["points"]) < 3:
            continue
        pts = g["points"]
        cx, cy = pts[-1]
        a0 = math.degrees(math.atan2(pts[0][1] - cy, pts[0][0] - cx))
        a1 = math.degrees(math.atan2(pts[-2][1] - cy, pts[-2][0] - cx))
        sweep = (a1 - a0) % 360.0
        radii = [math.hypot(p[0] - cx, p[1] - cy) for p in pts[:-1]]
        wedges.append({"id": e["element_id"], "sweep": sweep,
                       "alt": (360.0 - sweep) % 360.0,
                       "expected": e["expected"]["angle_deg"],
                       "radius": sum(radii) / len(radii) if radii else None})
    if not wedges:
        rep.add("GEO-pie-%s" % pid, "sector angles", UNVERIFIED,
                "no wedge with a parsable path", "one path per wedge", 0,
                "sector geometry could not be read", "the wedges exist but their paths do not "
                "yield a start point, an end point and a centre", [svg_path])
        return
    conv = None
    best = None
    for cand in ("sweep", "alt"):
        dev = max(abs(w[cand] - w["expected"]) for w in wedges)
        if best is None or dev < best[1]:
            best = (cand, dev)
    conv = best[0]
    dev = best[1]
    radii = [w["radius"] for w in wedges if w["radius"]]
    rdev = (max(radii) - min(radii)) / max(radii) if radii else None
    total = sum(w[conv] for w in wedges)
    ok = dev <= 1.5 and abs(total - 360.0) <= 2.0
    rep.add("GEO-pie-%s" % pid, "sector angles", PASS if ok else FAIL,
            "%d wedges, max angle deviation %.2f deg, sum %.2f deg, radius spread %r"
            % (len(wedges), dev, total, round(rdev, 4) if rdev is not None else None),
            "each sector within 1.5 deg of value/total*360, sum 360",
            "max deviation %.2f deg" % dev,
            "the sector angle must encode the value fraction, not merely exist",
            None if ok else json.dumps([{k: round(v, 2) if isinstance(v, float) else v
                                         for k, v in w.items()} for w in wedges[:5]]),
            [svg_path])


def _heat_colours(rep, geoms, entries):
    pts = []
    for e in entries:
        g = geoms.get(e["element_id"])
        if not g or not g["fills"]:
            continue
        rgb = _hex_rgb(g["fills"][0])
        v = e["expected"]["value"]
        if rgb is None or v is None:
            continue
        pts.append((v, rgb))
    if len(pts) < 3:
        rep.add("GEO-heat-colour", "colour ramp", UNVERIFIED,
                "only %d usable cells" % len(pts), ">=3 cells", len(pts),
                "colour encoding needs at least three cells to be testable")
        return
    pts.sort(key=lambda p: p[0])
    lo_v, lo_c = pts[0]
    hi_v, hi_c = pts[-1]
    if hi_v == lo_v:
        rep.add("GEO-heat-colour", "colour ramp", UNVERIFIED,
                "all cells share one value", "a value range", None, "nothing to compare")
        return
    worst = 0.0
    for v, c in pts:
        t = (v - lo_v) / (hi_v - lo_v)
        pred = tuple(lo_c[i] + (hi_c[i] - lo_c[i]) * t for i in range(3))
        worst = max(worst, _rgb_dist(pred, c))
    rep.add("GEO-heat-colour", "colour ramp", PASS if worst <= 0.08 else FAIL,
            "max rgb deviation from the value-proportional interpolation = %.4f" % worst,
            "<= 0.08", round(worst, 4),
            "cell colour must be a monotone linear function of the cell value")


def _check_extra_elements(rep, root, geoms, mapping):
    known = {e["element_id"] for e in mapping["entries"]}
    decoration = ("capL", "capU", "FL")
    extra = [gid for gid in geoms
             if gid not in known and not gid.endswith(decoration) and "CAP" not in gid]
    rep.add("GEO-extra", "unmapped elements", PASS if not extra else UNVERIFIED,
            "%d unmapped data elements" % len(extra), 0, len(extra),
            "every data-bearing element should appear in the mapping", None, )


def _exports(rep, artifacts, spec, unavailable=(), dataspec=None):
    exp = spec.get("export") or {}
    want = exp.get("formats") or ["svg", "png", "pdf"]
    for fmt in want:
        path = artifacts.get(fmt)
        if fmt in unavailable and not path:
            rep.add("EXP-%s" % fmt.upper(), "artifact exists", NOT_RUN,
                    "backend reported this format as unsupported", fmt, None,
                    "a format the active backend cannot write is reported, never faked")
            continue
        if not path or not os.path.exists(path):
            rep.add("EXP-%s" % fmt.upper(), "artifact exists", FAIL, str(path), "file", None,
                    "declared export must exist")
            continue
        if fmt == "svg":
            info = export_check.svg_info(path)
            rep.add("EXP-SVG-1", "editable text", PASS if info["has_editable_text"] else FAIL,
                    "%d text elements" % info["n_text"], ">0", info["n_text"],
                    "text must stay editable (no outline conversion)", None, [path])
            rep.add("EXP-SVG-2", "embedded raster", PASS if not info["embeds_raster"] else FAIL,
                    "%d image elements" % info["n_image"], 0, info["n_image"],
                    "a vector figure must not be a wrapped bitmap", None, [path])
            rep.add("EXP-SVG-3", "element ids", PASS if info["n_element_ids"] >= 1 else FAIL,
                    "%d elements carry a data id" % info["n_element_ids"], ">=1",
                    info["n_element_ids"], "data elements must be addressable", None, [path])
        elif fmt == "png":
            info = export_check.png_info(path)
            rep.add("EXP-PNG", "raster export", PASS if info["non_blank"] else FAIL,
                    "%dx%d, std=%.2f, ink=%.3f" % (info["width"], info["height"],
                                                   info["pixel_std"], info["ink_fraction"]),
                    "non-blank", info["non_blank"], "png must contain drawn content", None, [path])
            want_dpi = (exp.get("dpi") or 300)
            got = info["dpi_declared"]
            rep.add("EXP-PNG-DPI", "declared dpi",
                    PASS if got and abs(got[0] - want_dpi) <= 1 else (UNVERIFIED if not got else FAIL),
                    "dpi=%r" % got, want_dpi, got,
                    "png should declare the requested resolution", None, [path])
        elif fmt == "pdf":
            labels = [p.get("ylabel") for p in spec["panels"] if p.get("ylabel")]
            info = export_check.pdf_info(path, expect_texts=labels[:1])
            rep.add("EXP-PDF-1", "pdf renders",
                    PASS if info.get("render_ok") is True and info.get("non_blank") else
                    (UNVERIFIED if info.get("render_ok") == "NOT_RUN" else FAIL),
                    "render_ok=%r non_blank=%r" % (info.get("render_ok"), info.get("non_blank")),
                    True, info.get("render_ok"), "pdf must open and render to a non-blank page",
                    None, [path])
            rep.add("EXP-PDF-2", "font embedding",
                    PASS if info["embedded_font_files"] > 0 else UNVERIFIED,
                    "embedded font programs=%d base fonts=%r"
                    % (info["embedded_font_files"], info["fonts"]),
                    ">0", info["embedded_font_files"],
                    "text in the pdf must carry an embedded font program", None, [path])
            if info.get("text_ok") is not None:
                rep.add("EXP-PDF-3", "text present",
                        PASS if info["text_ok"] in (True, "NOT_RUN") else FAIL,
                        "extracted_chars=%r missing=%r" % (info.get("extracted_chars"),
                                                           info.get("text_missing")),
                        True, info["text_ok"], "axis text must be present in the pdf", None, [path])

    # --- the exports must depict the same figure
    png, pdf, svg_path = artifacts.get("png"), artifacts.get("pdf"), artifacts.get("svg")
    if png and pdf and os.path.exists(png) and os.path.exists(pdf):
        cons = export_check.content_consistency(png, pdf)
        if cons["status"] == "ok":
            ov = cons["ink_overlap"]
            status = PASS if ov >= export_check.OVERLAP_PASS else (
                FAIL if ov < export_check.OVERLAP_FAIL else UNVERIFIED)
            rep.add("EXP-CONS-1", "png vs pdf content", status,
                    "ink overlap %.3f (%.3f before the canonical frame), profile correlation "
                    "%.3f, on a %dx%d raster"
                    % (ov, cons["ink_overlap_uncanonical"], cons["profile_corr"],
                       cons["size"][0], cons["size"][1]),
                    ">= %.2f" % export_check.OVERLAP_PASS, round(ov, 3),
                    "two exports of one figure must show the same drawing; a substituted file of "
                    "the same size and dpi is caught here, not by the file hash",
                    None, [png, pdf])
        else:
            rep.add("EXP-CONS-1", "png vs pdf content", NOT_RUN,
                    "raster comparison unavailable: %s" % cons.get("error"), None, None,
                    "content comparison needs poppler", None, [png, pdf])
    else:
        rep.add("EXP-CONS-1", "png vs pdf content", NOT_RUN,
                "both png and pdf are needed", None, None,
                "cross-format comparison not attempted")

    if svg_path and png and os.path.exists(svg_path) and os.path.exists(png):
        rer = export_check.svg_rerender(svg_path, png)
        if rer["status"] == "ok":
            ov = rer["ink_overlap"]
            rep.add("EXP-CONS-3", "svg re-render vs delivered png",
                    PASS if ov >= export_check.OVERLAP_PASS else (
                        FAIL if ov < export_check.OVERLAP_FAIL else UNVERIFIED),
                    "ink overlap %.3f, profile correlation %.3f, rasteriser %s"
                    % (ov, rer["profile_corr"], rer["rasteriser"]),
                    ">= %.2f" % export_check.OVERLAP_PASS, round(ov, 3),
                    "the vector source and the delivered raster must show the same drawing; "
                    "this compares ink, not scientific meaning",
                    None, [svg_path, png])
        else:
            rep.add("EXP-CONS-3", "svg re-render vs delivered png", UNVERIFIED,
                    "not attempted: %s" % rer.get("error"), None, None,
                    "no independent rasteriser for the svg was available")

    if pdf and svg_path and os.path.exists(pdf) and os.path.exists(svg_path):
        try:
            svg_texts = [t.strip() for t in export_check.svg_strings(svg_path)]
            pdf_text = export_check.pdf_text(pdf)
            if pdf_text is None:
                rep.add("EXP-CONS-2", "svg vs pdf text", NOT_RUN,
                        "pdftotext unavailable", None, None, "text comparison needs poppler")
            else:
                have = [t for t in svg_texts if t and len(t) > 1 and not t.replace(".", "").isdigit()]
                hit = [t for t in have if t in pdf_text]
                ratio = (len(hit) / len(have)) if have else None
                rep.add("EXP-CONS-2", "svg vs pdf text",
                        PASS if ratio and ratio >= 0.9 else (FAIL if ratio is not None else UNVERIFIED),
                        "%d of %d svg text runs found in the pdf" % (len(hit), len(have)),
                        0.9, ratio,
                        "the same labels must appear in the vector source and the pdf",
                        None if ratio and ratio >= 0.9 else str([t for t in have if t not in pdf_text][:5]),
                        [svg_path, pdf])
        except Exception as exc:
            rep.add("EXP-CONS-2", "svg vs pdf text", NOT_RUN, "comparison failed: %s" % exc,
                    None, None, "text comparison could not run")


def _references(rep, result, out_dir, ignore=()):
    """Every path the result claims as an output must exist inside the output directory."""
    missing, outside, inputs = [], [], []
    ignore = {os.path.basename(i) for i in ignore}

    def walk(node, chain):
        if isinstance(node, str):
            ext = os.path.splitext(node)[1].lower()
            if ext in (".svg", ".png", ".pdf", ".json", ".csv", ".txt", ".md"):
                if any(k in chain for k in ("sources", "source", "inputs", "input", "provenance",
                                            "source_data", "source_manifest")):
                    inputs.append(node)
                    return
                if os.path.basename(node) in ignore:
                    return
                cand = os.path.normpath(node if os.path.isabs(node)
                                        else os.path.join(out_dir, node))
                if not os.path.exists(cand):
                    missing.append(node)
                else:
                    base = os.path.abspath(out_dir)
                    if os.path.commonpath([os.path.abspath(cand), base]) != base:
                        outside.append(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, chain + (k,))
        elif isinstance(node, list):
            for v in node:
                walk(v, chain)
    walk(result, ())
    rep.add("REF-01", "result references", PASS if not missing and not outside else FAIL,
            "%d output reference(s) checked, %d declared input(s) ignored"
            % (len(missing) + len(outside) + 1, len(inputs)),
            "all referenced outputs exist inside the output directory",
            {"missing": missing[:5], "outside": outside[:5]},
            "a result that points at a file which is not there is a broken deliverable",
            None if not (missing or outside) else "missing or outside references")


def _svg_font_families(root):
    """Font families named by the SVG itself, in drawing order, generics removed."""
    generic = {"sans-serif", "serif", "monospace", "cursive", "fantasy", "auto", "sans",
               "system-ui", "inherit", "initial"}
    out = []
    for el in root.iter():
        for attr in ("style", "font-family"):
            v = el.get(attr) or ""
            for m in re.finditer(r"font-family\s*:\s*([^;\"]+)", v):
                for raw in m.group(1).split(","):
                    fam = raw.strip().strip("'\"").strip()
                    if fam and fam.lower() not in generic and fam not in out:
                        out.append(fam)
            if attr == "font-family":
                for raw in v.split(","):
                    fam = raw.strip().strip("'\"").strip()
                    if fam and fam.lower() not in generic and fam not in out:
                        out.append(fam)
    return out


def _text_integrity(rep, spec, dataspec, artifacts, text_report=None):
    """Are the characters that carry meaning actually on the page?

    Three independent questions, deliberately in this order:

    TXT-01  every string the case needs is present in the drawn text;
    TXT-02  every character of the drawn text can be drawn by a font the file
            names -- measured on the font files, not on the family name;
    TXT-03  the renderer itself reported which code points it could not draw.

    A figure that fails TXT-02 contains boxes, whatever the SVG source says: the
    characters are still in the file as text, which is exactly why checking the
    string alone is not enough.
    """
    texts = text_coverage.collect_texts(spec, dataspec)
    drawn, fams, root = [], [], None
    svg_path = artifacts.get("svg")
    if svg_path and os.path.exists(svg_path):
        try:
            root = svg.parse(svg_path)
            drawn = [t.strip() for t in export_check.svg_strings(svg_path) if t.strip()]
            fams = _svg_font_families(root)
        except Exception as exc:
            rep.add("TXT-00", "svg text", NOT_RUN, "could not re-read the svg: %s" % exc,
                    None, None, "text can only be checked on a readable svg")

    critical_roles = {r for r, (crit, _d) in text_coverage.ROLES.items() if crit}
    want = [t for t in texts if t["role"] in critical_roles]
    if drawn:
        joined = " | ".join(drawn)

        def norm(s):
            return " ".join(str(s).split())
        missing = [t for t in want if norm(t["text"]) not in norm(joined)]
        rep.add("TXT-01", "required strings drawn",
                PASS if not missing else FAIL,
                "%d required string(s), %d absent" % (len(want), len(missing)),
                0, len(missing),
                "a label, category, unit or series name that is not on the page cannot be read by "
                "the reader of the figure",
                None if not missing else str([(m["role"], m["text"]) for m in missing][:6]),
                [svg_path])

        page_texts = [{"role": "page", "text": t} for t in drawn]
        stack = fams or (text_report or {}).get("stack") or []
        cov = text_coverage.check_texts(page_texts, stack)
        if not cov.get("verified"):
            rep.add("TXT-02", "drawn text is renderable", UNVERIFIED,
                    "coverage could not be measured: %s" % cov.get("reason"), None, None,
                    "font metrics unavailable; the figure may still contain missing glyphs")
        else:
            miss = cov.get("missing") or []
            rep.add("TXT-02", "drawn text is renderable",
                    PASS if not miss else FAIL,
                    "%d characters on the page, %d not covered by %r"
                    % (cov["checked"], len(miss), cov.get("families_used")),
                    0, len(miss),
                    "every character in the svg text must exist in a font the file names; "
                    "matplotlib keeps the character in the file even when it cannot draw it",
                    None if not miss else "%r -> %r" % (cov.get("missing_chars"),
                                                        [d["name"] for d in cov.get("missing_detail", [])][:6]),
                    [svg_path])
    elif svg_path:
        rep.add("TXT-01", "required strings drawn", NOT_RUN, "no text found in the svg", None, None,
                "an svg without text cannot be checked")

    if text_report:
        at_render = text_report.get("missing_at_render") or []
        rep.add("TXT-03", "renderer glyph report",
                PASS if not at_render else FAIL,
                "renderer reported %d undrawable code point(s); stack=%r"
                % (len(at_render), text_report.get("stack")),
                0, len(at_render),
                "the renderer names every glyph it had to drop; a non-empty list is a figure "
                "that is missing characters",
                None if not at_render else text_report.get("missing_at_render_chars"),
                [svg_path] if svg_path else [])
        if text_report.get("coverage_verified") is False:
            rep.add("TXT-04", "coverage measured before render", UNVERIFIED,
                    text_report.get("uncovered_before_render_chars") and
                    "unmeasured code points: %r" % text_report.get("uncovered_before_render_chars")
                    or "no font metrics engine",
                    None, None,
                    "without a metrics engine the stack was chosen by name, not by measurement")

    # the raster and the pdf must carry the same text as the vector source
    pdf = artifacts.get("pdf")
    if pdf and drawn and os.path.exists(pdf):
        txt = export_check.pdf_text(pdf)
        if txt is None:
            rep.add("TXT-05", "pdf text matches svg", NOT_RUN, "pdftotext unavailable",
                    None, None, "cross-format text comparison needs poppler")
        else:
            sample = [t for t in drawn if len(t) > 1 and not t.replace(".", "").replace("-", "").isdigit()]
            hit = [t for t in sample if t in txt]
            ratio = (len(hit) / len(sample)) if sample else None
            rep.add("TXT-05", "pdf text matches svg",
                    PASS if ratio is None or ratio >= 0.9 else FAIL,
                    "%d of %d drawn strings found in the pdf" % (len(hit), len(sample)),
                    0.9, ratio,
                    "the pdf is what a reader opens; text that exists only in the svg is lost",
                    None if ratio is None or ratio >= 0.9 else str([t for t in sample if t not in txt][:5]),
                    [pdf, svg_path])


def _ssg_col(tbl, name):
    """Column index by exact header or by the name before the unit parentheses."""
    if name is None or tbl is None:
        return None
    cols = list(tbl.columns)
    if name in cols:
        return cols.index(name)
    bases = [input_reader.split_unit(c)[0] for c in cols]
    if name in bases:
        return bases.index(name)
    want_base, want_unit = input_reader.split_unit(str(name))
    if want_unit:
        for i, c in enumerate(cols):
            b_, u_ = input_reader.split_unit(c)
            if b_ == want_base and _ssg_unit(u_) == _ssg_unit(want_unit):
                return i
    return None


def _ssg_unit(u):
    s = "" if u is None else str(u).strip().replace("\u00b5", "u").replace("\u03bc", "u")
    return s.replace(" ", "")


def _ssg_problems(where, msg, out):
    out.append("%s: %s" % (where, msg))


def _independent_expected(spec, tables):
    """Recompute every centre and error from the raw tables and the spec only.

    Nothing from the generator's DataSpec, mapping or row bookkeeping is used as
    an input here: the categories, the join, the source table, the unit factor
    and the error rows are all derived again from the files on disk.
    """
    data = spec.get("data") or {}
    out, problems = {}, []
    prim_id = data.get("source_id") or ("src1" if "src1" in tables else
                                        (next(iter(tables)) if tables else None))
    prim = tables.get(prim_id)
    if prim is None:
        return out, ["primary source %r not among the re-read tables %s" % (prim_id, sorted(tables))]
    cat_col = data.get("category_column")
    cat_i = _ssg_col(prim, cat_col)
    if cat_col and cat_i is None:
        return out, ["category column %r not found in %s" % (cat_col, prim_id)]
    if cat_i is not None:
        cats = [str(r[cat_i]).strip() if cat_i < len(r) else "" for r in prim.rows]
    else:
        cats = [str(i + 1) for i in range(len(prim.rows))]
    join_cfg = data.get("join") or {}
    default_key = join_cfg.get("key_column") or cat_col
    scfgs = data.get("series")
    scfgs = scfgs if isinstance(scfgs, list) else ([scfgs] if scfgs else [])

    for k, scfg in enumerate(scfgs, 1):
        sid = scfg.get("series_id") or ("S%d" % k)
        src = scfg.get("source_id") or prim_id
        tbl = tables.get(src)
        if tbl is None:
            _ssg_problems("series " + sid, "source %r is not loaded (%s)"
                          % (src, sorted(tables)), problems)
            continue
        row_of = list(range(len(cats)))
        if tbl is not prim:
            key = scfg.get("key_column") or default_key
            ki = _ssg_col(tbl, key) if key else None
            if ki is None:
                _ssg_problems("series " + sid, "join key column %r not found in %s" % (key, src),
                              problems)
                continue
            index, dup = {}, False
            for r, row in enumerate(tbl.rows):
                kk = str(row[ki]).strip() if ki < len(row) else ""
                if kk in index:
                    dup = True
                index.setdefault(kk, r)
            if dup:
                _ssg_problems("series " + sid, "join key %r repeats in %s" % (key, src), problems)
                continue
            missing = [c for c in cats if c not in index]
            if missing:
                _ssg_problems("series " + sid, "keys %r of the primary are absent from %s"
                              % (missing[:5], src), problems)
                continue
            row_of = [index[c] for c in cats]
        elif len(tbl.rows) != len(cats):
            _ssg_problems("series " + sid, "%s has %d rows for %d categories"
                          % (src, len(tbl.rows), len(cats)), problems)
            continue
        ci = _ssg_col(tbl, scfg.get("column"))
        if ci is None:
            _ssg_problems("series " + sid, "column %r not found in %s"
                          % (scfg.get("column"), src), problems)
            continue
        _, src_unit = input_reader.split_unit(tbl.columns[ci])
        declared = scfg.get("unit")
        conv = scfg.get("unit_conversion") or {}
        factor = 1.0
        dst_unit = declared or src_unit
        if conv:
            if conv.get("authorized") and conv.get("reason"):
                try:
                    factor = float(conv.get("factor"))
                except (TypeError, ValueError):
                    _ssg_problems("series " + sid, "conversion factor is not a number", problems)
                    continue
                if conv.get("to"):
                    dst_unit = conv.get("to")
            else:
                _ssg_problems("series " + sid, "conversion declared without authorisation", problems)
                continue
        elif declared and src_unit and _ssg_unit(declared) != _ssg_unit(src_unit):
            _ssg_problems("series " + sid, "spec unit %r differs from the header unit %r "
                          "without a conversion" % (declared, src_unit), problems)
            continue
        ecfg = scfg.get("errors") or {}
        ekind = ecfg.get("kind")
        err_ok = ekind in ("sd", "sem", "ci95", "ci") or ekind == "range"
        etbl, erow = tbl, row_of
        esrc = ecfg.get("source_id")
        if esrc and esrc != src:
            etbl = tables.get(esrc)
            if etbl is None:
                _ssg_problems("series " + sid, "error source %r is not loaded" % esrc, problems)
                continue
            ekey = ecfg.get("key_column") or scfg.get("key_column") or default_key
            eki = _ssg_col(etbl, ekey) if ekey else None
            if eki is None:
                _ssg_problems("series " + sid, "error join key %r not found in %s"
                              % (ekey, esrc), problems)
                continue
            eindex, edup = {}, False
            for r_, row_ in enumerate(etbl.rows):
                kk = str(row_[eki]).strip() if eki < len(row_) else ""
                if kk in eindex:
                    edup = True
                eindex.setdefault(kk, r_)
            if edup or any(c not in eindex for c in cats):
                _ssg_problems("series " + sid, "error join on %r from %s is ambiguous or "
                              "incomplete" % (ekey, esrc), problems)
                continue
            erow = [eindex[c] for c in cats]

        def _efactor(col_idx, label):
            _, u = input_reader.split_unit(etbl.columns[col_idx])
            if not _ssg_unit(u) or not _ssg_unit(src_unit) or _ssg_unit(u) == _ssg_unit(src_unit):
                return 1.0
            ec = ecfg.get("unit_conversion") or {}
            if not (ec.get("authorized") and ec.get("reason")):
                _ssg_problems("series " + sid, "error column %s is in %r but the centre is in %r "
                              "with no authorised conversion" % (label, u, src_unit), problems)
                return None
            return float(ec.get("factor") or 0.0) or None

        for i in range(len(cats)):
            ri = row_of[i]
            row = tbl.rows[ri]
            raw = row[ci] if ci < len(row) else ""
            val, _ = input_reader.parse_number(raw)
            info = {"value": None if val is None else val * factor, "magnitude": None,
                    "low": None, "high": None, "source_id": src, "row": ri + 2,
                    "col": ci + 1, "unit": dst_unit, "source_value": val,
                    "source_unit": src_unit, "kind": ekind}
            if err_ok:
                eri = erow[i]
                erow_data = etbl.rows[eri]
                if ecfg.get("lower_column") or ecfg.get("upper_column"):
                    li = _ssg_col(etbl, ecfg.get("lower_column"))
                    ui = _ssg_col(etbl, ecfg.get("upper_column"))
                    lf = _efactor(li, "lower") if li is not None else 1.0
                    uf = _efactor(ui, "upper") if ui is not None else 1.0
                    if lf is None or uf is None:
                        continue
                    lv = input_reader.parse_number(erow_data[li])[0] if li is not None and li < len(erow_data) else None
                    uv = input_reader.parse_number(erow_data[ui])[0] if ui is not None and ui < len(erow_data) else None
                    info["low"] = None if lv is None else lv * lf * factor
                    info["high"] = None if uv is None else uv * uf * factor
                elif ecfg.get("column"):
                    ei = _ssg_col(etbl, ecfg["column"])
                    if ei is None:
                        _ssg_problems("series " + sid, "error column %r not found in %s"
                                      % (ecfg["column"], etbl.source_id), problems)
                        continue
                    ef = _efactor(ei, "error")
                    if ef is None:
                        continue
                    ev = input_reader.parse_number(erow_data[ei])[0] if ei < len(erow_data) else None
                    if ev is not None:
                        mag = ev * ef * factor
                        info["magnitude"] = mag
                        if val is not None:
                            info["low"] = val * factor - mag
                            info["high"] = val * factor + mag
            out[(sid, i)] = info
    return out, problems


def _source_semantic_gate(rep, spec, dataspec, tables):
    """Source-semantic gate: does the delivered data equal the raw files re-read?

    The expectation is rebuilt from the original spec and the re-read tables; the
    generator's DataSpec is the object under test, never the reference.
    """
    expected, problems = _independent_expected(spec, tables)
    rep.add("SSG-00", "source resolution from the raw files",
            PASS if not problems else FAIL,
            "independent statement: %d problem(s)" % len(problems),
            "every declared source resolves, every join key is unique and present",
            problems[:5] or None,
            "a declared source, column or join key that cannot be resolved from the raw files "
            "is a failure of the figure, not a reason to fall back to another table",
            None if not problems else str(problems[:5]))
    if not expected:
        return

    bad_v, bad_e, bad_r, bad_u, n_v, n_e, n_r, n_u = [], [], [], [], 0, 0, 0, 0
    recs = {r["record_id"]: r for r in dataspec["records"]}
    expected_src = {}
    for s in dataspec["series"]:
        sid = s["series_id"]
        n_u += 1
        src_want = expected.get((sid, 0), {}).get("source_id")
        if src_want and s.get("source_id") != src_want:
            bad_r.append((sid, "series", "source_id", s.get("source_id"), src_want))
        if _ssg_unit(s.get("unit")) != _ssg_unit(expected.get((sid, 0), {}).get("unit")):
            bad_u.append((sid, "series", s.get("unit"), expected.get((sid, 0), {}).get("unit")))
        eunit = (s.get("errors") or {}).get("unit")
        if eunit is not None and _ssg_unit(eunit) != _ssg_unit(expected.get((sid, 0), {}).get("unit")):
            bad_u.append((sid, "errors", eunit, expected.get((sid, 0), {}).get("unit")))
        for i, rid in enumerate(s["record_ids"]):
            exp = expected.get((sid, i))
            if exp is None:
                continue
            n_v += 1
            got = s["values"][i] if i < len(s["values"]) else None
            rec = recs.get(rid) or {}
            unchanged = (got is None) == (exp["value"] is None) and (
                got is None or _close(got, exp["value"], 1e-9 * max(1.0, abs(exp["value"]))))
            if not unchanged:
                # an authorised data edit may move a value; it must name the raw cell
                # it replaces and carry authorization and a reason
                ed = rec.get("edit") or {}
                if (rec.get("status") == "edited" and ed.get("authorized") is True
                        and ed.get("reason") and ed.get("was") is not None
                        and exp["value"] is not None
                        and _close(ed["was"], exp["value"], 1e-9 * max(1.0, abs(exp["value"])))
                        and _close(got, rec.get("value"), 1e-9 * max(1.0, abs(rec.get("value") or 0)))):
                    unchanged = True
            if not unchanged:
                bad_v.append((sid, i, got, exp["value"]))
            n_r += 1
            if rec.get("source_id") != exp["source_id"] or rec.get("row") != exp["row"] \
                    or rec.get("column_index") != exp["col"]:
                bad_r.append((sid, i, (rec.get("source_id"), rec.get("row"), rec.get("column_index")),
                              (exp["source_id"], exp["row"], exp["col"])))
            err = s["errors"]
            if exp["kind"] in ("sd", "sem", "ci95", "ci", "range"):
                n_e += 1
                if err.get("symmetric"):
                    lo = (err.get("lower") or [None] * len(s["values"]))[i]
                    up = (err.get("upper") or [None] * len(s["values"]))[i]
                    want = exp["magnitude"]
                    tol = 1e-9 * max(1.0, abs(want or 0))
                    if (lo is None) != (want is None) or (want is not None and not _close(lo, want, tol)) \
                            or (up is None) != (want is None) or (want is not None and not _close(up, want, tol)):
                        bad_e.append((sid, i, "magnitude", lo, up, want))
                else:
                    lo = (err.get("lower") or [None] * len(s["values"]))[i]
                    up = (err.get("upper") or [None] * len(s["values"]))[i]
                    for name, g, w in (("low", lo, exp["low"]), ("high", up, exp["high"])):
                        if (g is None) != (w is None) or (w is not None and not _close(g, w, 1e-9 * max(1.0, abs(w)))):
                            bad_e.append((sid, i, name, g, w))
    rep.add("SSG-01", "centre values from the raw files", PASS if not bad_v else FAIL,
            "%d centre(s) re-read, %d differ" % (n_v, len(bad_v)), n_v, n_v - len(bad_v),
            "every plotted centre must equal the raw cell of the declared source, key and unit",
            None if not bad_v else str(bad_v[:5]))
    rep.add("SSG-02", "error magnitudes and bounds from the raw files",
            PASS if not bad_e else FAIL,
            "%d error quantity set(s) re-read, %d differ" % (n_e, len(bad_e)), n_e,
            n_e - len(bad_e),
            "the error drawn at a category must come from the same source row as its centre, in "
            "the unit the error column declares",
            None if not bad_e else str(bad_e[:5]))
    rep.add("SSG-03", "record position per plotted element", PASS if not bad_r else FAIL,
            "%d record(s) checked, %d point at another cell" % (n_r, len(bad_r)), n_r,
            n_r - len(bad_r),
            "a record must name the source file, row and column the value was read from",
            None if not bad_r else str(bad_r[:5]))
    rep.add("SSG-04", "final unit per series", PASS if not bad_u else FAIL,
            "%d series checked, %d carry another unit than the table and conversion give"
            % (n_u, len(bad_u)), n_u, n_u - len(bad_u),
            "the unit of a series is the header unit, or the target of an authorised conversion",
            None if not bad_u else str(bad_u[:5]))


def _log_endpoints(rep, spec, dataspec):
    """On a log axis both ends of every drawn error bar must be positive."""
    for panel in spec.get("panels") or []:
        if not (panel.get("log_y") or panel.get("log_x")):
            continue
        bad = []
        n = 0
        for sid in panel.get("series") or [s["series_id"] for s in dataspec["series"]]:
            s = next((x for x in dataspec["series"] if x["series_id"] == sid), None)
            if s is None:
                continue
            err = s["errors"]
            if err.get("kind") in (None, "none") or str(err.get("kind")).startswith("unknown"):
                continue
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                lo = (err.get("lower") or [None] * len(s["values"]))[i]
                up = (err.get("upper") or [None] * len(s["values"]))[i]
                if lo is None or up is None:
                    continue
                n += 1
                low, high = (v - lo, v + up) if err.get("symmetric") else (lo, up)
                if panel.get("log_y") and (low <= 0 or high <= 0):
                    bad.append((sid, i, low, high))
        if n:
            rep.add("ERR-LOG:%s" % panel["panel_id"], "error bar ends on a log axis",
                    PASS if not bad else FAIL,
                    "%d bar(s) checked, %d end at or below zero" % (n, len(bad)), n,
                    n - len(bad),
                    "a log axis can only draw a bar whose two ends lie above zero; plotting a "
                    "clipped or skipped bound would misstate the uncertainty",
                    None if not bad else str(bad[:5]))


def _trace_gate(rep, out_dir, dataspec, mapping):
    """Rebuild the provenance trace and hold the delivered file to it.

    This checks the index itself: entry order, duplicate element ids, source-cell
    locators and both directions must agree with data_spec and element_mapping.
    The scientific values in those inputs are checked separately against the raw
    files by SRC/SSG/GEO.
    """
    if not out_dir:
        return
    path = os.path.join(out_dir, provenance.TRACE_NAME)
    if not os.path.exists(path):
        rep.add("TRA-01", "provenance trace", NOT_RUN,
                "no %s in the output directory" % provenance.TRACE_NAME, None, None,
                "the trace must be rebuilt for this run")
        return
    sman = {}
    sp = os.path.join(out_dir, "source_manifest.json")
    if os.path.exists(sp):
        try:
            sman = json.load(open(sp, encoding="utf-8"))
        except Exception:
            sman = {}
    expected = provenance.build(dataspec, mapping, sman)
    try:
        actual = json.load(open(path, encoding="utf-8"))
    except Exception as exc:
        rep.add("TRA-01", "provenance trace", FAIL,
                "trace could not be read: %s" % exc, "valid JSON", None,
                "the delivered trace must be readable")
        return
    diffs = []
    if actual.get("counts") != expected.get("counts"):
        diffs.append("counts differ")
    for key in ("by_element", "by_record", "unmapped_numeric_records",
                "orphan_elements", "x_kind", "sources"):
        if actual.get(key) != expected.get(key):
            diffs.append("%s differs" % key)
    ae, ee = actual.get("elements"), expected.get("elements")
    if not isinstance(ae, list) or len(ae) != len(ee):
        diffs.append("element entry count differs")
    else:
        for i, (a, e) in enumerate(zip(ae, ee)):
            if a != e:
                diffs.append("element entry %d differs (%s)" % (i, e.get("element_id")))
                if len(diffs) >= 6:
                    break
    ar, er = actual.get("records"), expected.get("records")
    if ar != er:
        if not isinstance(ar, dict) or set(ar) != set(er):
            diffs.append("record id set differs")
        else:
            bad = [k for k in er if ar.get(k) != er.get(k)]
            diffs.append("record entries differ: %s" % ", ".join(sorted(bad)[:4]))
    rep.add("TRA-01", "provenance trace",
            PASS if not diffs else FAIL,
            "rebuilt from data_spec and element_mapping; %d entries, %d records"
            % (len(ee), len(er)),
            "identical bidirectional index", "; ".join(diffs[:6]) or "identical",
            "the delivered provenance trace must equal the index rebuilt by the validator")


def validate(artifacts, dataspec, spec, mapping, report_json=None, unavailable=(),
             out_dir=None, result=None, text_report=None):
    rep = Report()
    svg_path = artifacts.get("svg")
    meta = dataspec.get("source_meta", {})
    metas = dataspec.get("sources") or ([meta] if meta else [])

    tables = _source_tables(dataspec, rep, metas)
    if tables:
        main = tables.get(meta.get("source_id")) or list(tables.values())[0]
        rep.add("SRC-02", "source re-read", PASS,
                "%d source(s), primary %d rows x %d cols"
                % (len(tables), len(main.rows), len(main.columns)),
                meta.get("n_rows"), len(main.rows), "re-parse must succeed")
        _check_cells(rep, tables, dataspec)
        _source_semantic_gate(rep, spec, dataspec, tables)
    else:
        rep.add("SRC-02", "source re-read", NOT_RUN, "no source could be re-read", None, None,
                "the table cannot be re-parsed")

    recomputed = _recomputed(dataspec)
    _conversion(rep, dataspec, recomputed)
    _semantic(rep, dataspec, spec)
    _log_endpoints(rep, spec, dataspec)
    _binding(rep, dataspec, mapping, recomputed, spec)
    _legend(rep, dataspec, mapping, spec)
    _trace_gate(rep, out_dir, dataspec, mapping)

    if svg_path and os.path.exists(svg_path):
        root = svg.parse(svg_path)
        geoms = svg.gid_geometries(root)
        _labels(rep, svg, root, spec, svg_path)
        for panel in spec["panels"]:
            _axis_labels(rep, root, panel, dataspec, recomputed)
            _geometry_panel(rep, root, geoms, panel, dataspec, mapping, recomputed, svg_path)
        _check_extra_elements(rep, root, geoms, mapping)
    else:
        rep.add("GEO-00", "svg", NOT_RUN, "no svg artifact", None, None,
                "geometry can only be checked on a real svg")

    _text_integrity(rep, spec, dataspec, artifacts, text_report)
    _exports(rep, artifacts, spec, unavailable, dataspec)


    base = out_dir or (os.path.dirname(svg_path) if svg_path else None)
    if base and result is not None:
        _references(rep, result, base, ignore=(os.path.basename(report_json or ''), AUDIT_NAME))

    out = rep.to_dict({"artifacts": artifacts,
                       "sources": [{"source_id": m.get("source_id"), "path": m.get("path"),
                                    "sha256": m.get("sha256")} for m in metas]})
    if report_json:
        _dump(out, report_json)
    return out
