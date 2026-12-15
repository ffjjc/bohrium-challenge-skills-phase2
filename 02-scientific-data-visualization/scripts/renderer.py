"""Deterministic rendering with matplotlib.

Every data-bearing artist gets a stable gid that becomes the SVG element id,
so the validator can find the real element for each data record.
"""
from __future__ import annotations

import math
import os
import warnings

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Wedge, Rectangle  # noqa: E402
from matplotlib.ticker import ScalarFormatter, NullFormatter, MaxNLocator, LogLocator  # noqa: E402

import text_coverage  # noqa: E402
from chart_model import element_ids, ChartError  # noqa: E402
from data_model import box_stats  # noqa: E402

CMAP_LOW = (0.129, 0.400, 0.674)
CMAP_HIGH = (0.792, 0.200, 0.235)


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in rgb)


def _ramp(t):
    return _hex(tuple(CMAP_LOW[i] + (CMAP_HIGH[i] - CMAP_LOW[i]) * t for i in range(3)))


def resolve_font(requested):
    """Pick a font family that exists locally; prefer a CJK-capable one."""
    available = {f.name for f in font_manager.fontManager.ttflist}
    if requested and requested not in ("auto", None):
        if requested in available:
            return requested, available
        return "DejaVu Sans", available
    for cand in ("DejaVu Sans",):
        if cand in available:
            return cand, available
    return "sans-serif", available


def cjk_font(available):
    for cand in ("Microsoft YaHei", "SimHei", "SimSun", "Noto Sans CJK SC",
                 "Source Han Sans SC", "WenQuanYi Zen Hei", "Arial Unicode MS"):
        if cand in available:
            return cand
    return None


def _setup_fonts(stack):
    """Install a measured font stack; matplotlib falls back per missing glyph."""
    fams = list(stack) or ["DejaVu Sans"]
    matplotlib.rcParams["font.sans-serif"] = fams
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["axes.unicode_minus"] = False
    return fams


def _numeric_axis(ax, axis="both"):
    for name in ("x", "y"):
        if axis in (name, "both"):
            a = ax.xaxis if name == "x" else ax.yaxis
            fmt = ScalarFormatter(useOffset=False)
            fmt.set_scientific(False)
            a.set_major_formatter(fmt)


def _log_axis(ax, which):
    a = ax.yaxis if which == "y" else ax.xaxis
    # decade ticks: a linear locator on a log scale puts ticks at 25/50/75/100
    # that bunch up at the right end and read as if the axis were linear
    a.set_major_locator(LogLocator(base=10.0, subs=(1.0,), numticks=8))
    a.set_minor_locator(LogLocator(base=10.0, subs=tuple(range(2, 10)), numticks=16))
    a.set_major_formatter(ScalarFormatter(useOffset=False))
    a.set_minor_formatter(NullFormatter())
    a.get_major_formatter().set_scientific(False)


def draw_panel(ax, panel, dataspec, style, panel_index=0):
    """Draw one panel. Returns list of warnings."""
    warnings = []
    mark = panel["mark"]
    cats = dataspec["categories"]
    series = {s["series_id"]: s for s in dataspec["series"]}
    refs = panel.get("series") or list(series)
    palette = style["palette"]
    p = panel["panel_id"]
    ncat = len(cats)
    xk = dataspec.get("x") or {}
    numeric_x = xk.get("kind") in ("numeric", "datetime")
    xpos = list(xk.get("values") or []) if numeric_x else list(range(ncat))
    if len(xpos) != ncat:
        raise ChartError("%s: x has %d values but there are %d categories"
                         % (p, len(xpos), ncat))
    nb = lambda v: float("nan") if v is None else float(v)
    bw = float(style.get("bar_width", 0.7))

    if mark in ("bar", "grouped_bar", "stacked_bar") and len(refs) > 1:
        widths = bw / max(1, len(refs))
    else:
        widths = bw

    bottoms = [0.0] * ncat

    if mark == "bar" and len(refs) > 1:
        mark = "grouped_bar"

    if numeric_x and widths <= 0:
        widths = 0.8

    for si, sid in enumerate(refs):
        s = series[sid]
        color = s.get("color") or palette[si % len(palette)]
        vals = s["values"]
        if mark in ("bar", "grouped_bar"):
            offset = (si - (len(refs) - 1) / 2.0) * (bw / len(refs)) if mark == "grouped_bar" else 0.0
            for i, v in enumerate(vals):
                if v is None:
                    warnings.append("%s: value missing at %s index %d, not drawn" % (p, sid, i))
                    continue
                b = ax.bar([xpos[i] + offset], [v], width=widths, color=color,
                           edgecolor=style.get("edge_color", "none"), linewidth=0.5,
                           zorder=2)[0]
                b.set_gid(element_ids(p, mark, sid, i))
            _add_errors(ax, panel, s, [xpos[i] + offset for i in range(ncat)], style)
        elif mark == "stacked_bar":
            for i, v in enumerate(vals):
                if v is None:
                    warnings.append("%s: value missing at %s index %d, not drawn" % (p, sid, i))
                    continue
                b = ax.bar([xpos[i]], [v], width=widths, bottom=bottoms[i], color=color,
                           edgecolor="white", linewidth=0.4, zorder=2)[0]
                b.set_gid(element_ids(p, mark, sid, i))
                bottoms[i] += v
        elif mark == "line":
            # a missing value breaks the line instead of being bridged
            xs = [xpos[i] if v is not None else float("nan") for i, v in enumerate(vals)]
            ys = [nb(v) for v in vals]
            if sum(1 for v in vals if v is not None) >= 2:
                ln, = ax.plot(xs, ys, color=color, linewidth=style.get("line_width", 1.2),
                              zorder=2)
                ln.set_gid(element_ids(p, "line", sid, 0, kind="line"))
            for i, v in enumerate(vals):
                if v is None:
                    warnings.append("%s: value missing at %s index %d; the line is broken there"
                                    % (p, sid, i))
                    continue
                mk, = ax.plot([xpos[i]], [v], marker=panel.get("marker", "o"),
                              linestyle="none", color=color,
                              markersize=style.get("marker_size", 4.0), zorder=3)
                mk.set_gid(element_ids(p, "line", sid, i))
            _add_errors(ax, panel, s, xpos, style)
        elif mark == "scatter":
            for i, v in enumerate(vals):
                if v is None:
                    continue
                mk, = ax.plot([xpos[i]], [v], marker=panel.get("marker", "o"),
                              linestyle="none", color=color,
                              markersize=style.get("marker_size", 4.0), zorder=3)
                mk.set_gid(element_ids(p, "scatter", sid, i))
            _add_errors(ax, panel, s, xpos, style)
        elif mark == "errorbar":
            for i, v in enumerate(vals):
                if v is None:
                    continue
                mk, = ax.plot([xpos[i]], [v], marker=panel.get("marker", "o"),
                              linestyle="none", color=color,
                              markersize=style.get("marker_size", 4.0), zorder=3)
                mk.set_gid(element_ids(p, "errorbar", sid, i))
            _add_errors(ax, panel, s, xpos, style)
        elif mark == "pie":
            vals_f = [0.0 if v is None else v for v in vals]
            total = sum(vals_f)
            if total <= 0:
                raise ChartError("%s: pie chart needs a positive total" % p)
            start = 90.0
            for i, v in enumerate(vals_f):
                ang = 360.0 * v / total
                w = Wedge((0, 0), 1.0, start - ang, start, facecolor=palette[i % len(palette)],
                          edgecolor="white", linewidth=0.5)
                ax.add_patch(w)
                w.set_gid(element_ids(p, "pie", sid, i))
                mid = math.radians(start - ang / 2.0)
                ax.text(1.18 * math.cos(mid), 1.18 * math.sin(mid),
                        "%s %.0f%%" % (cats[i], 100.0 * v / total),
                        ha="center", va="center", fontsize=style["font_size"] - 1,
                        color="#222222")
                start -= ang
            ax.set_xlim(-1.55, 1.55)
            ax.set_ylim(-1.35, 1.35)
            ax.set_aspect("equal")
            ax.axis("off")

    if mark == "heatmap":
        _draw_heatmap(ax, p, dataspec, style, panel, warnings)
    elif mark == "boxplot":
        _draw_boxplot(ax, p, dataspec, style, refs, warnings)

    if mark not in ("pie",):
        if panel.get("log_y"):
            ax.set_yscale("log")
        if panel.get("log_x"):
            ax.set_xscale("log")
        if mark not in ("heatmap", "boxplot"):
            if numeric_x:
                if panel.get("log_x"):
                    _log_axis(ax, "x")
                else:
                    ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
                    _numeric_axis(ax, "x")
                lo, hi = min(xpos), max(xpos)
                pad = (hi - lo) * 0.05 or abs(hi) * 0.05 or 0.5
                ax.set_xlim(lo - pad, hi + pad)
            elif ncat:
                ax.set_xticks(xpos)
                ax.set_xticklabels(cats, rotation=panel.get("xtick_rotation", 0),
                                   ha="center" if not panel.get("xtick_rotation") else "right")
                ax.set_xlim(-0.6, max(0.6, ncat - 0.4))
        if mark == "heatmap":
            pass  # the cell grid owns its categorical y ticks; a locator would erase them
        else:
            if panel.get("log_y"):
                _log_axis(ax, "y")
            else:
                ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
                _numeric_axis(ax, "y")
        # a bar figure keeps a zero baseline and still shows every error bar
        if mark in ("bar", "grouped_bar", "stacked_bar"):
            vals_all = []
            for sid in refs:
                s = series[sid]
                err = s.get("errors") or {}
                for i, v in enumerate(s["values"]):
                    if v is None:
                        continue
                    vals_all.append(v)
                    if err.get("kind") in (None, "none"):
                        continue
                    lo_e = (err.get("lower") or [None] * (i + 1))[i]
                    up_e = (err.get("upper") or [None] * (i + 1))[i]
                    if lo_e is None or up_e is None:
                        continue
                    if err.get("symmetric"):
                        vals_all.extend([v - lo_e, v + up_e])
                    else:
                        vals_all.extend([lo_e, up_e])
            if vals_all:
                lo, hi = min(vals_all + [0.0]), max(vals_all + [0.0])
                pad = (hi - lo) * 0.08 or 0.5
                ax.set_ylim(lo - pad, hi + pad)

    note = _error_note(series, refs)
    show_note = bool(note) and panel.get("error_note", True) and mark not in ("pie", "heatmap",
                                                                             "boxplot")
    if panel.get("title"):
        # the note sits on its own line above the axes, so the title is lifted by
        # the note's height instead of sharing the line with it
        pad = 6.0 + (style["font_size"] - 2) * 1.6 if show_note else None
        ax.set_title(panel["title"], fontsize=style["font_size"] + 1, pad=pad)
    if panel.get("xlabel"):
        ax.set_xlabel(panel["xlabel"], fontsize=style["font_size"])
    if panel.get("ylabel"):
        ax.set_ylabel(panel["ylabel"], fontsize=style["font_size"])
    ax.tick_params(labelsize=style["font_size"] - 1, length=style["tick_length"],
                   width=style["spine_width"])
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(bool(style.get("all_spines")))
    for sp in ("left", "bottom"):
        ax.spines[sp].set_linewidth(style["spine_width"])
    if style.get("grid"):
        ax.grid(True, linewidth=0.4, color="#cccccc", zorder=0)
    if panel.get("legend", True) and mark not in ("pie",):
        if len(refs) > 1:
            handles = [plt.Line2D([], [], color=series[r].get("color") or palette[i % len(palette)],
                                  label=series[r]["label"])
                       for i, r in enumerate(refs)]
            leg = ax.legend(handles=handles, fontsize=style["font_size"] - 1,
                            frameon=style.get("legend_frame", False),
                            loc=panel.get("legend_loc", "best"))
            if leg is not None:
                leg.set_gid("%s-legend" % p)
    elif mark == "pie":
        labels = [series[s]["label"] for s in refs]
        if len(labels) > 1 and panel.get("legend", True):
            ax.legend(labels, fontsize=style["font_size"] - 1, frameon=False,
                      loc=panel.get("legend_loc", "center left"),
                      bbox_to_anchor=(1.0, 0.5))
    if panel.get("annotations"):
        for a in panel["annotations"]:
            ax.annotate(a.get("text", ""), xy=(a.get("x", 0), a.get("y", 0)),
                        fontsize=style["font_size"] - 1, ha=a.get("ha", "center"),
                        va=a.get("va", "bottom"), color=a.get("color", "#222222"))
    if show_note:
        ax.text(0.015, 1.01, note, transform=ax.transAxes, ha="left", va="bottom",
                fontsize=style["font_size"] - 2, color="#444444")
    return warnings


ERROR_WORDS = {"sd": "SD", "sem": "SEM", "ci95": "95% CI", "ci": "CI", "range": "range"}


def _error_note(series, refs):
    """Say which uncertainty the bars encode; SD, SEM and a CI are not the same claim."""
    kinds = []
    for sid in refs:
        k = (series[sid].get("errors") or {}).get("kind")
        if k in ERROR_WORDS and ERROR_WORDS[k] not in kinds:
            kinds.append(ERROR_WORDS[k])
    if not kinds:
        return None
    return "error bars: " + " / ".join(kinds)


def _add_errors(ax, panel, s, xs, style):
    err = s.get("errors") or {}
    kind = err.get("kind")
    if kind in (None, "none") or kind.startswith("unknown"):
        return
    p = panel["panel_id"]
    sid = s["series_id"]
    for i, v in enumerate(s["values"]):
        if v is None:
            continue
        lo = err.get("lower", [None] * len(s["values"]))[i]
        up = err.get("upper", [None] * len(s["values"]))[i]
        if lo is None or up is None:
            continue
        if err.get("symmetric"):
            if lo < 0 or up < 0:
                # a negative magnitude is not an uncertainty; refused upstream
                continue
            y0, y1 = v - lo, v + up
        else:
            # absolute bounds: a negative lower bound is a position on the axis,
            # not an error, and is drawn where the table puts it
            y0, y1 = lo, up
        if panel.get("log_y") and (y0 <= 0 or y1 <= 0):
            continue
        seg, = ax.plot([xs[i], xs[i]], [y0, y1], color="#333333",
                       linewidth=1.0, solid_capstyle="butt", zorder=4)
        seg.set_gid(element_ids(p, "errorbar", sid, i, kind="error"))
        cap = float(style.get("error_capsize", 2.5)) / 100.0
        for yy, suffix in ((y0, "L"), (y1, "U")):
            cap_ln, = ax.plot([xs[i] - cap, xs[i] + cap], [yy, yy], color="#333333",
                              linewidth=1.0, zorder=4)
            cap_ln.set_gid("%s-cap%s" % (
                element_ids(p, "errorbar", sid, i, kind="error"), suffix))


def _draw_heatmap(ax, p, dataspec, style, panel, warnings):
    m = dataspec.get("matrix")
    if not m:
        raise ChartError("%s: heatmap needs a data.matrix block" % p)
    vals = m["values"]
    flat = [v for row in vals for v in row if v is not None]
    if not flat:
        raise ChartError("%s: heatmap matrix has no numeric cells" % p)
    vmin, vmax = min(flat), max(flat)
    if panel.get("vmin") is not None:
        vmin = panel["vmin"]
    if panel.get("vmax") is not None:
        vmax = panel["vmax"]
    span = (vmax - vmin) or 1.0
    nrow, ncol = len(vals), len(vals[0])
    sid = "matrix"
    for r in range(nrow):
        for c in range(ncol):
            v = vals[r][c]
            t = 0.5 if v is None else (v - vmin) / span
            rect = Rectangle((c, nrow - 1 - r), 1, 1,
                                                facecolor=_ramp(t) if v is not None else "#eeeeee",
                                                edgecolor="white", linewidth=0.5)
            ax.add_patch(rect)
            rect.set_gid(element_ids(p, "heatmap", sid, (r, c)))
            if v is None:
                warnings.append("%s: heatmap cell r%d c%d missing, drawn as neutral grey" % (p, r, c))
            if panel.get("annotate_cells"):
                txt = ax.text(c + 0.5, nrow - 1 - r + 0.5, "NA" if v is None else ("%g" % v),
                              ha="center", va="center", fontsize=style["font_size"] - 2)
                txt.set_gid("%s-anno-r%02dc%02d" % (p, r, c))
    show_cb = bool(panel.get("colorbar", True))
    ax.set_xlim(0, ncol + (0.72 if show_cb else 0))
    ax.set_ylim(0, nrow)
    ax.set_xticks([i + 0.5 for i in range(ncol)])
    ax.set_xticklabels(m["columns"], rotation=panel.get("xtick_rotation", 0),
                       ha="center" if not panel.get("xtick_rotation") else "right")
    ax.set_yticks([i + 0.5 for i in range(nrow)])
    ax.set_yticklabels(list(reversed(m["rows"])))
    ax.tick_params(length=style.get("tick_length", 3.0))
    for sp in ("top", "right", "left", "bottom"):
        ax.spines[sp].set_visible(False)
    if show_cb:
        _vector_colorbar(ax, p, style, vmin, vmax, m.get("unit"), ncol, nrow)


def _vector_colorbar(ax, p, style, vmin, vmax, unit, ncol, nrow, steps=48):
    """A colour scale drawn as vector rectangles.

    matplotlib's own colorbar rasterises the gradient, which would put a bitmap
    inside an otherwise editable SVG; this one stays editable.
    """
    x0, w = ncol + 0.10, 0.12
    for k in range(steps):
        t0 = k / float(steps)
        t1 = (k + 1) / float(steps)
        r = Rectangle((x0, nrow * t0), w, nrow * (t1 - t0), facecolor=_ramp((t0 + t1) / 2.0),
                      edgecolor="none", linewidth=0)
        ax.add_patch(r)
        if k == 0:
            r.set_gid("%s-colorbar" % p)
        r.set_clip_on(False)
    ax.add_patch(Rectangle((x0, 0), w, nrow, fill=False, edgecolor="#666666",
                           linewidth=0.4, clip_on=False))
    for frac in (0.0, 0.5, 1.0):
        ax.text(x0 + w + 0.05, nrow * frac, "%.4g" % (vmin + (vmax - vmin) * frac),
                ha="left", va="center", fontsize=style["font_size"] - 2, color="#222222")
    if unit:
        ax.text(x0 + w + 0.46, nrow / 2.0, "[%s]" % unit, rotation=90, ha="center",
                va="center", fontsize=style["font_size"] - 1, color="#222222")


def _draw_boxplot(ax, p, dataspec, style, refs, warnings):
    m = dataspec.get("matrix")
    if not m:
        raise ChartError("%s: boxplot needs a data.matrix block" % p)
    groups = m["rows"]
    sid = "matrix"
    for gi, vals in enumerate(m["values"]):
        st = box_stats(vals)
        if st is None:
            warnings.append("%s: group %r has no values" % (p, groups[gi]))
            continue
        x = gi
        box = Rectangle((x - 0.25, st["q1"]), 0.5, st["q3"] - st["q1"],
                                           facecolor="white", edgecolor="#333333", linewidth=0.9)
        ax.add_patch(box)
        box.set_gid("%s-box-%s-BOX%02d" % (p, sid, gi + 1))
        med, = ax.plot([x - 0.25, x + 0.25], [st["median"], st["median"]], color="#333333", lw=1.4)
        med.set_gid("%s-box-%s-MED%02d" % (p, sid, gi + 1))
        for yy, base, tag in ((st["whis_lo"], st["q1"], "WLO"),
                              (st["whis_hi"], st["q3"], "WHI")):
            wl, = ax.plot([x, x], [base, yy], color="#333333", lw=0.9)
            wl.set_gid("%s-box-%s-%s%02d" % (p, sid, tag, gi + 1))
            cap, = ax.plot([x - 0.12, x + 0.12], [yy, yy], color="#333333", lw=0.9)
            cap.set_gid("%s-box-%s-%sCAP%02d" % (p, sid, tag, gi + 1))
        for k, fv in enumerate(st["fliers"]):
            fl, = ax.plot([x], [fv], marker="o", linestyle="none", color="#333333", markersize=3)
            fl.set_gid("%s-box-%s-FL%02d%02d" % (p, sid, gi + 1, k + 1))
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(groups)
    ax.set_xlim(-0.6, len(groups) - 0.4)


def render(spec, dataspec, style_name, style, outdir, export_cfg, font_family="auto"):
    os.makedirs(outdir, exist_ok=True)
    # every string that will reach the page, measured before a figure exists
    texts = text_coverage.collect_texts(spec, dataspec)
    resolved = text_coverage.resolve_stack(
        text_coverage.codepoint_map(texts).keys(), requested=font_family)
    fams = _setup_fonts(resolved["stack"])
    w_mm, h_mm = spec.get("figure", {}).get("width_mm", 85.0), spec.get("figure", {}).get("height_mm", 60.0)
    panels = spec["panels"]
    rows = max([p.get("grid", [0, 0, 1, 1])[0] + p.get("grid", [0, 0, 1, 1])[2] for p in panels] + [1])
    cols = max([p.get("grid", [0, 0, 1, 1])[1] + p.get("grid", [0, 0, 1, 1])[3] for p in panels] + [1])
    notes = []
    rc = matplotlib.rcParams
    rc["svg.fonttype"] = "none"
    rc["svg.hashsalt"] = "scichart-trace"
    rc["pdf.fonttype"] = 42
    artifacts = {}
    captured = []
    # a missing glyph is only ever reported as a warning by matplotlib, and it
    # can be raised by tight_layout, by an explicit draw, or by savefig: watch all
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fig = plt.figure(figsize=(w_mm / 25.4, h_mm / 25.4), dpi=export_cfg["dpi"])
        try:
            for panel in panels:
                g = panel.get("grid", [0, 0, 1, 1])
                ax = fig.add_subplot(rows, cols, _grid_index(rows, cols, g))
                ax.set_gid("%s-axes" % panel["panel_id"])
                notes.extend(draw_panel(ax, panel, dataspec, style))
            fig.tight_layout(pad=0.6)
            fig.canvas.draw()
            # a title wider than the canvas is cut at the edge; say so instead of
            # delivering a figure whose title silently loses its tail
            fw = fig.bbox.width
            for ax in fig.axes:
                ttl = ax.title
                if ttl.get_text():
                    tb = ttl.get_window_extent(fig.canvas.get_renderer())
                    if tb.x0 < -0.5 or tb.x1 > fw + 0.5:
                        notes.append("%s: title is wider than the figure (%.0f of %.0f px) and "
                                     "is cut at the canvas edge; shorten it or widen the figure"
                                     % (ax.get_gid().replace("-axes", ""), tb.width, fw))
            base = os.path.join(outdir, export_cfg["basename"])
            for fmt in export_cfg["formats"]:
                path = "%s.%s" % (base, fmt)
                fig.savefig(path, format=fmt, dpi=export_cfg["dpi"],
                            facecolor=style.get("background", "white"),
                            metadata={"Creator": "SciChart-Trace"} if fmt == "svg" else None)
                artifacts[fmt] = path.replace(os.sep, "/")
        finally:
            plt.close(fig)
        captured = [str(w.message) for w in caught]
    missing = text_coverage.glyphs_from_warnings(captured)
    glyph_warnings = [m for m in captured if "missing from font" in m]
    if missing:
        notes.append("%d code point(s) could not be drawn by any font in the stack: %s"
                     % (len(missing), ", ".join("U+%04X" % cp for cp in sorted(missing))))
    other = [m for m in captured if "missing from font" not in m]
    text_report = {
        "n_texts": len(texts),
        "n_codepoints": len(text_coverage.codepoint_map(texts)),
        "roles": sorted({t["role"] for t in texts}),
        "coverage_engine": resolved["engine"],
        "coverage_verified": resolved["verified"],
        "stack": fams,
        "uncovered_before_render": resolved["uncovered"],
        "uncovered_before_render_chars": resolved["uncovered_chars"],
        "missing_at_render": sorted(missing),
        "missing_at_render_chars": "".join(chr(cp) for cp in sorted(missing)),
        "missing_at_render_detail": text_coverage.describe_missing(missing),
        "renderer_warnings": glyph_warnings[:20],
        "other_warnings": other[:20],
    }
    return {"artifacts": artifacts, "warnings": notes + glyph_warnings,
            "font_families": fams, "mode": "matplotlib", "text_report": text_report}


def _grid_index(rows, cols, g):
    r, c, rs, cs = g[0], g[1], g[2] if len(g) > 2 else 1, g[3] if len(g) > 3 else 1
    return r * cols + c + 1


def _has_cjk(s):
    return any(0x2E80 <= ord(ch) <= 0x9FFF or 0x3040 <= ord(ch) <= 0x30FF for ch in s)
