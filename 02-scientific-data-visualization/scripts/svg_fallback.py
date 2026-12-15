"""Degraded renderer used only when matplotlib cannot be imported.

It writes a real SVG (editable text, stable ids, tick marks the validator can
calibrate against), and derives the PNG and the PDF from that same SVG when a
converter is available. Deriving all three from one drawing is what keeps the
formats consistent; a raster PDF pretending to be vector output would be worse
than an honest failure, and so would a PNG drawn by a second, different code path.

Supported marks: bar, grouped_bar, stacked_bar, line, scatter, errorbar.
"""
from __future__ import annotations

import math
import os

import text_coverage
from chart_model import ChartError, element_ids

MM2PT = 72.0 / 25.4
SUPPORTED = ("bar", "grouped_bar", "stacked_bar", "line", "scatter", "errorbar")


class RendererUnsupported(ChartError):
    """The active backend cannot draw a requested mark."""


def _fmt(v):
    if v is None:
        return ""
    if abs(v) >= 1e4 or (v != 0 and abs(v) < 1e-3):
        return "%.2e" % v
    return "%.4g" % v


def _nice_ticks(lo, hi, n=5):
    if hi <= lo:
        hi = lo + 1.0
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw:
            break
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 0.5:
        ticks.append(round(v, 12))
        v += step
    return ticks


def render(spec, dataspec, style_name, style, outdir, export_cfg, font_family="auto"):
    os.makedirs(outdir, exist_ok=True)
    warnings = ["rendered with the built-in SVG backend: matplotlib is unavailable"]
    panels = spec["panels"]
    bad = sorted({p["mark"] for p in panels if p["mark"] not in SUPPORTED})
    if bad:
        raise RendererUnsupported(
            "the degraded backend draws %s but not %s; matplotlib is required for those marks, "
            "and this run will not pretend otherwise" % (list(SUPPORTED), bad))
    # the degraded path needs the same text inventory: a font is chosen from the
    # characters that will be drawn, and the PNG rasteriser is measured too
    texts = text_coverage.collect_texts(spec, dataspec)
    resolved = text_coverage.resolve_stack(
        text_coverage.codepoint_map(texts).keys(), requested=font_family)
    svg_family = ", ".join(resolved["stack"]) if resolved["stack"] else "sans-serif"
    fig = spec.get("figure") or {}
    w_mm, h_mm = float(fig.get("width_mm", 85)), float(fig.get("height_mm", 60))
    W, H = w_mm * MM2PT, h_mm * MM2PT
    base = os.path.join(outdir, export_cfg["basename"])
    rows = max([p.get("grid", [0, 0, 1, 1])[0] + 1 for p in panels] + [1])
    cols = max([p.get("grid", [0, 0, 1, 1])[1] + 1 for p in panels] + [1])
    doc = _SVG(W, H, style, details={"mode": "fallback", "preset": style_name})
    doc.font = svg_family
    for panel in panels:
        _panel(doc, panel, dataspec, style, W, H, rows, cols)
    svg_path = base + ".svg"
    doc.save(svg_path)
    artifacts = {"svg": svg_path.replace(os.sep, "/")}
    dpi = int(export_cfg["dpi"])
    converter = _canvas_converter()
    png_path = base + ".png"
    png_text_report = None
    if converter is not None:
        try:
            converter["png"](svg_path, png_path, dpi)
            artifacts["png"] = png_path.replace(os.sep, "/")
            warnings.append("png rasterised from the same svg with %s" % converter["name"])
        except Exception as exc:
            warnings.append("cairosvg png failed (%s); drawing the png with Pillow instead" % exc)
            converter = None
    if "png" not in artifacts:
        png_text_report = _write_png(png_path, W, H, doc.png_ops, dpi, resolved["stack"])
        artifacts["png"] = png_path.replace(os.sep, "/")
        warnings.append("png drawn by a separate Pillow path; it may differ slightly from the svg")
        if png_text_report.get("missing"):
            warnings.append(
                "the Pillow rasteriser cannot draw %d code point(s) the svg still carries: %s"
                % (len(png_text_report["missing"]),
                   ", ".join("U+%04X" % cp for cp in png_text_report["missing"])))
    if "pdf" in export_cfg["formats"]:
        pdf_path = base + ".pdf"
        if converter is not None:
            try:
                converter["pdf"](svg_path, pdf_path)
                artifacts["pdf"] = pdf_path.replace(os.sep, "/")
                warnings.append("pdf vector-written from the same svg with %s" % converter["name"])
            except Exception as exc:
                warnings.append("pdf export failed (%s)" % exc)
        else:
            warnings.append("pdf export skipped: no svg->pdf converter available")
    text_report = {
        "n_texts": len(texts),
        "n_codepoints": len(text_coverage.codepoint_map(texts)),
        "roles": sorted({t["role"] for t in texts}),
        "coverage_engine": resolved["engine"],
        "coverage_verified": resolved["verified"],
        "stack": resolved["stack"],
        "uncovered_before_render": resolved["uncovered"],
        "uncovered_before_render_chars": resolved["uncovered_chars"],
        "missing_at_render": (png_text_report or {}).get("missing", []),
        "missing_at_render_chars": (png_text_report or {}).get("missing_chars", ""),
        "rasteriser": (png_text_report or {}).get("font") or (
            converter["name"] if converter else "unknown"),
        "note": "the degraded backend keeps real <text> in the svg; only the raster preview "
                "depends on the local font files",
    }
    return {"artifacts": artifacts, "warnings": warnings,
            "font_families": resolved["stack"], "mode": "fallback_svg",
            "text_report": text_report}


def _canvas_converter():
    try:
        import cairosvg
    except Exception:
        return None

    def to_png(src, dst, dpi):
        cairosvg.svg2png(url=src, write_to=dst, dpi=dpi)

    def to_pdf(src, dst):
        cairosvg.svg2pdf(url=src, write_to=dst)

    return {"name": "cairosvg", "png": to_png, "pdf": to_pdf}


class _SVG:
    def __init__(self, W, H, style, details=None):
        self.W, self.H, self.style = W, H, style
        self.parts = []
        self.png_ops = []
        self.details = details or {}
        self.font = style.get("font_family") or "sans-serif"
        self.bg = style.get("background", "white")
        self.fs = style.get("font_size", 9)

    def add(self, s):
        self.parts.append(s)

    def save(self, path):
        head = ('<?xml version="1.0" encoding="utf-8"?>\n'
                '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                'width="%.3fpt" height="%.3fpt" viewBox="0 0 %.3f %.3f" version="1.1">\n'
                '<rect x="0" y="0" width="%.3f" height="%.3f" fill="%s"/>\n'
                % (self.W, self.H, self.W, self.H, self.W, self.H, self.bg))
        body = "\n".join(self.parts)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(head + body + "\n</svg>\n")


def _panel(doc, panel, dataspec, style, W, H, rows, cols):
    pid = panel["panel_id"]
    mark = panel["mark"]
    cats = dataspec["categories"]
    series = {s["series_id"]: s for s in dataspec["series"]}
    refs = panel.get("series") or list(series)
    xk = dataspec.get("x") or {}
    numeric_x = xk.get("kind") in ("numeric", "datetime")
    xvals = list(xk.get("values") or []) if numeric_x else list(range(len(cats)))
    ncat = len(cats)

    g = panel.get("grid", [0, 0, 1, 1])
    cellw, cellh = W / cols, H / rows
    x0 = g[1] * cellw
    y0 = (rows - 1 - g[0]) * cellh

    longest = max([len(str(c)) for c in cats] + [0])
    left = 46.0 if panel.get("ylabel") else 32.0
    right = 8.0
    top = 18.0 if panel.get("title") else 9.0
    bottom = 26.0
    if panel.get("xlabel"):
        bottom += 14.0
    if longest > 6 and ncat > 3:
        bottom += 8.0
    ax_x0 = x0 + left
    ax_y0 = y0 + bottom
    ax_w = max(12.0, cellw - left - right)
    ax_h = max(12.0, cellh - bottom - top)

    vals_all = []
    for sid in refs:
        s = series[sid]
        vals_all += [v for v in s["values"] if v is not None]
        err = s.get("errors") or {}
        if err.get("kind") not in (None, "none"):
            for i, v in enumerate(s["values"]):
                lo = err["lower"][i] if i < len(err["lower"]) else None
                up = err["upper"][i] if i < len(err["upper"]) else None
                if v is None or lo is None or up is None:
                    continue
                vals_all += [v - lo, v + up] if err.get("symmetric") else [lo, up]
    if not vals_all:
        raise ChartError("%s: no plottable values" % pid)
    if mark in ("bar", "grouped_bar", "stacked_bar"):
        vals_all.append(0.0)
    vmin, vmax = min(vals_all), max(vals_all)
    pad = (vmax - vmin) * 0.08 or 0.5
    log_y = bool(panel.get("log_y"))
    if panel.get("log_x"):
        raise ChartError("%s: log_x is drawn only by the default backend; this fallback "
                         "has no logarithmic x axis" % pid)
    if log_y:
        if vmin <= 0:
            raise ChartError("%s: log_y with non-positive values" % pid)
        ticks = [t for t in _nice_ticks(vmin * 0.8, vmax * 1.25, 5) if t > 0]
        if len(ticks) < 2:
            raise ChartError("%s: log_y needs at least two decades to calibrate" % pid)
        lo, hi = min(ticks), max(ticks)
    else:
        ticks = _nice_ticks(vmin - pad, vmax + pad, 5)
        if len(ticks) < 2:
            ticks = [vmin - pad, vmax + pad]
        lo, hi = min(ticks), max(ticks)

    def py(v):
        if log_y:
            a, b = math.log10(lo), math.log10(hi)
            t = (math.log10(v) - a) / (b - a)
        else:
            t = (v - lo) / (hi - lo)
        return ax_y0 + ax_h - t * ax_h

    def pu(i):
        """Categorical: unit position in [0,1]; numeric: data value."""
        if numeric_x:
            a, b = min(xvals), max(xvals)
            return 0.0 if b == a else (xvals[i] - a) / (b - a)
        return (i + 0.5) / max(1, ncat)

    def px(i):
        return ax_x0 + ax_w * pu(i)

    doc.add('<g id="%s-axes">' % pid)
    doc.add('<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" fill="none" stroke="#000000" '
            'stroke-width="%.2f"/>' % (ax_x0, ax_y0, ax_w, ax_h, style.get("spine_width", 0.8)))
    doc.png_ops.append(("rect", (ax_x0, ax_y0, ax_x0 + ax_w, ax_y0 + ax_h), None, "#000000"))
    doc.add('<defs><path id="tickmark" d="M 0 0 L 0 -3.5" stroke="#000000" stroke-width="0.8"/></defs>')
    for ti, tv in enumerate(ticks):
        yy = py(tv)
        doc.add('<g id="ytick_%d"><g id="line2d_%d"><g><use xlink:href="#tickmark" x="%.3f" '
                'y="%.3f"/></g></g><g id="text_%d"><text x="%.3f" y="%.3f" '
                'text-anchor="end" font-size="%.1f">%s</text></g></g>'
                % (ti, ti, ax_x0, yy, 100 + ti, ax_x0 - 3.0, yy + 2.5, doc.fs - 1, _fmt(tv)))
        doc.png_ops.append(("line", (ax_x0 - 3.5, yy, ax_x0, yy), None, "#000000"))
        doc.png_ops.append(("text", (ax_x0 - 5.0, yy), _fmt(tv), "#000000", "right"))
    if numeric_x:
        xt = _nice_ticks(min(xvals), max(xvals), 5)
        if len(xt) < 2:
            xt = [min(xvals), max(xvals)]
        for i, tv in enumerate(xt):
            a, b = min(xvals), max(xvals)
            xx = ax_x0 + ax_w * (0.0 if b == a else (tv - a) / (b - a))
            doc.add('<g id="xtick_%d"><g id="line2d_%d"><g><use xlink:href="#tickmark" x="%.3f" '
                    'y="%.3f"/></g></g><g id="text_%d"><text x="%.3f" y="%.3f" '
                    'text-anchor="middle" font-size="%.1f">%s</text></g></g>'
                    % (i, 200 + i, xx, ax_y0, 300 + i, xx, ax_y0 + 10.0, doc.fs - 1, _fmt(tv)))
            doc.png_ops.append(("line", (xx, ax_y0, xx, ax_y0 + 3.5), None, "#000000"))
            doc.png_ops.append(("text", (xx, ax_y0 + 9.0), _fmt(tv), "#000000", "center"))
    else:
        for i, c in enumerate(cats):
            xx = px(i)
            doc.add('<g id="xtick_%d"><g id="line2d_%d"><g><use xlink:href="#tickmark" x="%.3f" '
                    'y="%.3f"/></g></g><g id="text_%d"><text x="%.3f" y="%.3f" '
                    'text-anchor="middle" font-size="%.1f">%s</text></g></g>'
                    % (i, 200 + i, xx, ax_y0, 300 + i, xx, ax_y0 + 10.0, doc.fs - 1, _esc(c)))
            doc.png_ops.append(("line", (xx, ax_y0, xx, ax_y0 + 3.5), None, "#000000"))
            doc.png_ops.append(("text", (xx, ax_y0 + 9.0), str(c), "#000000", "center"))

    palette = style.get("palette") or ["#3B6FB6"]
    nser = max(1, len(refs))
    bw = float(style.get("bar_width", 0.7))
    span = max(1, ncat)
    bottoms = [0.0] * ncat
    for si, sid in enumerate(refs):
        s = series[sid]
        color = s.get("color") or palette[si % len(palette)]
        off_px = ((si - (len(refs) - 1) / 2.0) * bw / nser) * (ax_w / span) \
            if len(refs) > 1 and mark != "stacked_bar" else 0.0
        for i, v in enumerate(s["values"]):
            if v is None:
                continue
            cx = px(i) + off_px
            if mark in ("bar", "grouped_bar", "stacked_bar"):
                w = bw / (nser if len(refs) > 1 and mark != "stacked_bar" else 1) \
                    * ax_w / span * 0.92
                base = bottoms[i] if mark == "stacked_bar" else 0.0
                y_a, y_b = py(base), py(base + v)
                gid = element_ids(pid, "stacked_bar" if mark == "stacked_bar" else
                                  ("grouped_bar" if len(refs) > 1 else "bar"), sid, i)
                doc.add('<g id="%s"><path d="M %.3f %.3f L %.3f %.3f L %.3f %.3f L %.3f %.3f z" '
                        'fill="%s" stroke="none"/></g>'
                        % (gid, cx - w / 2, y_a, cx + w / 2, y_a, cx + w / 2, y_b,
                           cx - w / 2, y_b, color))
                doc.png_ops.append(("rect", (cx - w / 2, min(y_a, y_b),
                                             cx + w / 2, max(y_a, y_b)), color, None))
                if mark == "stacked_bar":
                    bottoms[i] += v
            else:
                yy = py(v)
                gid = element_ids(pid, "scatter" if mark == "scatter" else
                                  ("errorbar" if mark == "errorbar" else "line"), sid, i)
                r = float(style.get("marker_size", 4.0)) * 0.75
                doc.add('<g id="%s"><circle cx="%.3f" cy="%.3f" r="%.2f" fill="%s"/></g>'
                        % (gid, cx, yy, r, color))
                doc.png_ops.append(("ellipse", (cx - r, yy - r, cx + r, yy + r), color, None))
        if mark == "line":
            pts = [(px(i), py(v)) for i, v in enumerate(s["values"]) if v is not None]
            if len(pts) >= 2:
                d = "M " + " L ".join("%.3f %.3f" % p for p in pts)
                doc.add('<g id="%s"><path d="%s" fill="none" stroke="%s" stroke-width="%.2f"/></g>'
                        % (element_ids(pid, "line", sid, 0, kind="line"), d, color,
                           style.get("line_width", 1.2)))
                doc.png_ops.append(("polyline", pts, color, None))
        err = s.get("errors") or {}
        if err.get("kind") not in (None, "none") and mark in ("bar", "grouped_bar", "line",
                                                              "scatter", "errorbar"):
            for i, v in enumerate(s["values"]):
                lo_e = err["lower"][i] if i < len(err["lower"]) else None
                up_e = err["upper"][i] if i < len(err["upper"]) else None
                if v is None or lo_e is None or up_e is None:
                    continue
                if err.get("symmetric"):
                    if lo_e < 0 or up_e < 0:
                        continue
                    y0v, y1v = v - lo_e, v + up_e
                else:
                    y0v, y1v = lo_e, up_e
                if panel.get("log_y") and (y0v <= 0 or y1v <= 0):
                    continue
                cx = px(i) + off_px
                gid = element_ids(pid, "errorbar", sid, i, kind="error")
                doc.add('<g id="%s"><path d="M %.3f %.3f L %.3f %.3f" fill="none" stroke="#333333" '
                        'stroke-width="1"/></g>'
                        % (gid, cx, py(y0v), cx, py(y1v)))
                doc.png_ops.append(("line", (cx, py(y0v), cx, py(y1v)), None, "#333333"))
    doc.add('</g>')

    if panel.get("title"):
        ty = max(ax_y0 + ax_h + 9.0, y0 + cellh - 4.0)
        doc.add('<text x="%.3f" y="%.3f" text-anchor="middle" font-size="%.1f">%s</text>'
                % (ax_x0 + ax_w / 2, ty, doc.fs + 1, _esc(panel["title"])))
    if panel.get("ylabel"):
        doc.add('<text x="%.3f" y="%.3f" text-anchor="middle" font-size="%.1f" '
                'transform="rotate(-90 %.3f %.3f)">%s</text>'
                % (x0 + 10.0, ax_y0 + ax_h / 2, doc.fs, x0 + 10.0, ax_y0 + ax_h / 2,
                   _esc(panel["ylabel"])))
    if panel.get("xlabel"):
        doc.add('<text x="%.3f" y="%.3f" text-anchor="middle" font-size="%.1f">%s</text>'
                % (ax_x0 + ax_w / 2, ax_y0 + bottom - 6.0, doc.fs, _esc(panel["xlabel"])))


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _write_png(path, W, H, ops, dpi, stack=None):
    """Rasterise the recorded draw ops; report which code points the font cannot draw."""
    from PIL import Image, ImageDraw, ImageFont
    scale = dpi / 72.0
    im = Image.new("RGB", (max(1, int(round(W * scale))), max(1, int(round(H * scale)))), "white")
    dr = ImageDraw.Draw(im)
    font, font_name = _raster_font(ImageFont, int(round(9 * scale)), stack or [])
    drawn = {}
    for op in ops:
        kind = op[0]
        if kind == "rect":
            x0, y0, x1, y1 = op[1]
            dr.rectangle([x0 * scale, y0 * scale, x1 * scale, y1 * scale],
                         fill=op[2], outline=op[3])
        elif kind == "line":
            x0, y0, x1, y1 = op[1]
            dr.line([x0 * scale, y0 * scale, x1 * scale, y1 * scale],
                    fill=op[3] or "#000000", width=max(1, int(scale)))
        elif kind == "polyline":
            pts = [(x * scale, y * scale) for x, y in op[1]]
            dr.line(pts, fill=op[2] or "#000000", width=max(1, int(scale)))
        elif kind == "ellipse":
            x0, y0, x1, y1 = op[1]
            dr.ellipse([x0 * scale, y0 * scale, x1 * scale, y1 * scale], fill=op[2])
        elif kind == "text":
            x, y = op[1]
            text = op[2]
            for ch in str(text):
                drawn[ch] = True
            anchor = op[4] if len(op) > 4 else "center"
            try:
                dr.text((x * scale, y * scale), text, fill=op[3] or "#000000",
                        font=font, anchor=anchor)
            except Exception:
                dr.text((x * scale, y * scale), text, fill=op[3] or "#000000", font=font)
    im.save(path, dpi=(dpi, dpi))
    missing = _missing_in_pil_font(font, drawn)
    return {"font": font_name, "missing": sorted(missing),
            "missing_chars": "".join(chr(cp) for cp in sorted(missing)),
            "characters_drawn": len(drawn)}


def _raster_font(ImageFont, size, stack):
    """A real TTF from the resolved stack, so the preview can show CJK too."""
    for fam in stack:
        path = text_coverage.font_path_for(fam)
        if not path:
            continue
        try:
            return ImageFont.truetype(path, size), fam
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size), "Pillow default bitmap font"
    except TypeError:
        return ImageFont.load_default(), "Pillow default bitmap font"


def _missing_in_pil_font(font, chars):
    """Ask the raster font itself which of these characters it lacks."""
    missing = set()
    getmask = getattr(font, "getmask", None)
    for ch in chars:
        if ch in ("\n", "\r", "\t", " "):
            continue
        try:
            mask = getmask(ch) if getmask else None
        except Exception:
            mask = None
        if mask is None:
            missing.add(ord(ch))
            continue
        try:
            bbox = mask.getbbox()
        except Exception:
            bbox = None
        if bbox is None:
            # an empty mask for a printable character means the glyph is absent
            missing.add(ord(ch))
    return missing

