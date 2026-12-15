"""ChartSpec: visual model, validation and element-id conventions.

Element ids are the bridge between the data model and the rendered SVG:
they are written into the figure with matplotlib's gid and read back by the
independent validator from the produced file.
"""
from __future__ import annotations

import json
import os

MARKS = ("bar", "grouped_bar", "stacked_bar", "line", "scatter",
         "errorbar", "heatmap", "boxplot", "pie")

MARK_ALIASES = {
    "bars": "bar", "barchart": "bar", "column": "bar",
    "grouped": "grouped_bar", "groupedbar": "grouped_bar",
    "stacked": "stacked_bar", "stack": "stacked_bar",
    "plot": "line", "curve": "line",
    "points": "scatter",
    "err": "errorbar", "error_bar": "errorbar",
    "heat": "heatmap", "heatmap": "heatmap",
    "box": "boxplot", "box_plot": "boxplot",
    "piechart": "pie",
}


class ChartError(ValueError):
    pass


def normalise_mark(mark):
    m = (mark or "bar").strip().lower().replace(" ", "_").replace("-", "_")
    m = MARK_ALIASES.get(m, m)
    if m not in MARKS:
        raise ChartError("unsupported mark %r; supported=%s" % (mark, list(MARKS)))
    return m


def default_style():
    return {
        "font_size": 9.0,
        "axes_linewidth": 0.8,
        "tick_length": 3.0,
        "spine_width": 0.8,
        "legend_frame": False,
        "grid": False,
        "background": "white",
        "palette": ["#3B6FB6", "#D1495B", "#2E8B57", "#E8A33D", "#7B5EA7", "#666666"],
        "marker_size": 4.0,
        "error_capsize": 2.5,
        "bar_width": 0.7,
        "quantile_method": "linear (numpy default, type 7)",
    }


def load_presets(presets_dir):
    path = os.path.join(presets_dir, "scientific_styles.json")
    if not os.path.exists(path):
        return {"scientific-default": default_style()}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve_style(spec, presets):
    name = (spec.get("figure") or {}).get("preset") or spec.get("preset") or "scientific-default"
    style = dict(default_style())
    base = presets.get(name)
    if base is None:
        raise ChartError("unknown preset %r; available=%s" % (name, sorted(presets)))
    style.update(base.get("style", base))
    style.update(spec.get("style") or {})
    return name, style


def validate_spec(spec, dataspec):
    errs = []
    if not isinstance(spec, dict):
        raise ChartError("chart spec must be an object")
    panels = spec.get("panels")
    if not panels:
        raise ChartError("chart spec has no panels")
    cat_n = len(dataspec["categories"])
    sids = {s["series_id"] for s in dataspec["series"]}
    x = dataspec.get("x") or {"kind": "categorical", "values": dataspec["categories"]}
    x_kind = x.get("kind", "categorical")
    for p in panels:
        pid = p.get("panel_id") or "p1"
        p.setdefault("panel_id", pid)
        try:
            p["mark"] = normalise_mark(p.get("mark"))
        except ChartError as exc:
            errs.append("%s: %s" % (pid, exc))
            continue
        refs = p.get("series") or [s["series_id"] for s in dataspec["series"]]
        p["series"] = refs
        p["x_kind"] = x_kind
        for r in refs:
            if r not in sids:
                errs.append("%s: unknown series %r" % (pid, r))
        if p["mark"] == "heatmap" and not dataspec.get("matrix"):
            errs.append("%s: heatmap requires a data.matrix block" % pid)
        if p["mark"] == "boxplot" and not dataspec.get("matrix"):
            errs.append("%s: boxplot requires a data.matrix block (groups x replicates)" % pid)
        if p["mark"] == "pie":
            for r in refs:
                s = next(x for x in dataspec["series"] if x["series_id"] == r)
                if any(v is not None and v < 0 for v in s["values"]):
                    errs.append("%s: pie chart requires non-negative values (%s)" % (pid, r))
        if p.get("log_y") and p["mark"] in ("bar", "grouped_bar", "stacked_bar"):
            errs.append("%s: %s on a log axis has no zero baseline; use points or lines"
                        % (pid, p["mark"]))
        if p.get("log_y"):
            for r in refs:
                s = next((x2 for x2 in dataspec["series"] if x2["series_id"] == r), None)
                if s is None:
                    continue
                bad = [v for v in s["values"] if v is not None and v <= 0]
                if bad:
                    errs.append("%s: log_y with non-positive values in %s: %r"
                                % (pid, r, bad[:3]))
        if p["mark"] in ("bar", "grouped_bar", "stacked_bar", "errorbar") and cat_n == 0:
            errs.append("%s: no categories in data" % pid)

        # --- x axis rules: a numeric axis must never be drawn as equal-spaced categories
        if x_kind in ("numeric", "datetime"):
            if p["mark"] in ("bar", "grouped_bar", "stacked_bar", "heatmap", "boxplot", "pie"):
                errs.append("%s: %s needs a categorical x axis, but the data declares a %s x "
                            "column (%r); draw points or lines, or drop x_column"
                            % (pid, p["mark"], x_kind, x.get("column")))
            vals = x.get("values") or []
            bad = [i for i, v in enumerate(vals) if v is None]
            if bad:
                errs.append("%s: %s x column has %d missing value(s) at index %r"
                            % (pid, x_kind, len(bad), bad[:5]))
            if p.get("log_x"):
                nonpos = [v for v in vals if v is not None and v <= 0]
                if nonpos:
                    errs.append("%s: log_x with non-positive x values: %r"
                                % (pid, nonpos[:3]))
            dec = (dataspec.get("x") or {}).get("kind")
            if p.get("x_type") and p["x_type"] != dec:
                errs.append("%s: panel declares x_type=%r while the data gives %r"
                            % (pid, p["x_type"], dec))
        else:
            if p.get("log_x"):
                errs.append("%s: log_x needs a numeric x column" % pid)
    if errs:
        raise ChartError("; ".join(errs))
    return spec


# paths an edit is allowed to touch, and nothing else
STYLE_PATHS = {
    "font_size", "axes_linewidth", "tick_length", "spine_width", "legend_frame",
    "grid", "background", "palette", "marker_size", "error_capsize", "bar_width",
    "line_width", "quantile_method",
}
FIGURE_PATHS = {"width_mm", "height_mm", "dpi", "font_family", "preset"}
PANEL_TEXT_FIELDS = {"title", "xlabel", "ylabel", "legend_title"}


def element_ids(panel_id, mark, series_id, index, kind="item"):
    if kind == "line":
        return "%s-line-%s" % (panel_id, series_id)
    if kind == "error":
        return "%s-err-%s-E%02d" % (panel_id, series_id, index + 1)
    if mark == "heatmap":
        r, c = index
        return "%s-heat-%s-R%02dC%02d" % (panel_id, series_id, r, c)
    if mark == "boxplot":
        return "%s-box-%s-%s" % (panel_id, series_id, index)
    if mark == "pie":
        return "%s-pie-%s-W%02d" % (panel_id, series_id, index + 1)
    letter = {"bar": "C", "grouped_bar": "C", "stacked_bar": "C",
              "errorbar": "C", "line": "P", "scatter": "P"}[mark]
    return "%s-%s-%s-%s%02d" % (panel_id, MARK_IDPART[mark], series_id, letter, index + 1)


MARK_IDPART = {
    "bar": "bar", "grouped_bar": "bar", "stacked_bar": "stack",
    "line": "line", "scatter": "scatter", "errorbar": "err",
    "heatmap": "heat", "boxplot": "box", "pie": "pie",
}


def figure_size_mm(spec):
    fig = spec.get("figure") or {}
    return float(fig.get("width_mm", 85.0)), float(fig.get("height_mm", 60.0))


def export_settings(spec):
    exp = spec.get("export") or {}
    fig = spec.get("figure") or {}
    formats = exp.get("formats") or ["svg", "png", "pdf"]
    formats = [f.lower().lstrip(".") for f in formats]
    for f in formats:
        if f not in ("svg", "png", "pdf"):
            raise ChartError("unsupported export format %r" % f)
    return {
        "formats": formats,
        "dpi": int(exp.get("dpi", fig.get("dpi", 300))),
        "basename": exp.get("basename", "figure"),
        "background": exp.get("background", "white"),
    }
