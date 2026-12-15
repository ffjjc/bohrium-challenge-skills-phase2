"""PNG / PDF rendering with backend probing and honest fallbacks.

Backend order
-------------
PNG : cairosvg -> headless Chrome/Edge (renders the actual SVG) -> Pillow
PDF : SciDiagram's own vector writer -> headless Chrome print-to-pdf -> cairosvg

Each backend result is re-opened and measured.  A backend that returns the wrong
pixel size, an empty raster or an unreadable PDF is discarded and the next one is
tried; the chosen backend and every rejection are recorded in the export report.
No file is ever produced by renaming or padding.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import util

# --------------------------------------------------------------------------- #
# Environment probing
# --------------------------------------------------------------------------- #


def _browser_candidates():
    cands = []
    env = os.environ.get("SCIDIAGRAM_BROWSER")
    if env:
        cands.append(env)
    for name in ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome"):
        exe = shutil.which(name)
        if exe:
            cands.append(exe)
    if os.name == "nt":
        cands += [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
    else:
        cands += ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
                  "/usr/bin/microsoft-edge", "/snap/bin/chromium"]
    seen = []
    for c in cands:
        if c and c not in seen and Path(c).is_file():
            seen.append(c)
    return seen


def probe_backends():
    info = {"python": None, "cairosvg": None, "browser": None, "inkscape": None,
            "rsvg_convert": None, "pillow": None, "fonttools": None,
            "pdftotext": None, "pdftoppm": None}
    import sys

    info["python"] = sys.version.split()[0]
    try:
        import cairosvg
        info["cairosvg"] = getattr(cairosvg, "__version__", "present")
    except Exception:
        info["cairosvg"] = None
    try:
        import PIL
        info["pillow"] = PIL.__version__
    except Exception:
        info["pillow"] = None
    try:
        import fontTools
        info["fonttools"] = fontTools.version
    except Exception:
        info["fonttools"] = None
    b = _browser_candidates()
    info["browser"] = b[0] if b else None
    info["inkscape"] = shutil.which("inkscape")
    info["rsvg_convert"] = shutil.which("rsvg-convert")
    info["pdftotext"] = shutil.which("pdftotext")
    info["pdftoppm"] = shutil.which("pdftoppm")
    return info


def backend_chain(prefer=None, allow_browser=True):
    info = probe_backends()
    png, pdf = [], []
    if info["cairosvg"]:
        png.append("cairosvg")
        pdf.append("cairosvg")
    if info["browser"] and allow_browser:
        png.append("browser")
        pdf.append("browser")
    if not allow_browser:
        info = dict(info, browser=False, browser_blocked=True)
    if info["pillow"]:
        png.append("pillow")
    pdf.append("internal-pdf")
    if prefer and prefer in png:
        png.remove(prefer)
        png.insert(0, prefer)
    if prefer and prefer in pdf:
        pdf.remove(prefer)
        pdf.insert(0, prefer)
    return png, pdf, info


# --------------------------------------------------------------------------- #
# Pillow scene rasteriser
# --------------------------------------------------------------------------- #


def _rgb(color, alpha=255):
    if color is None or color == "none":
        return None
    c = color.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (alpha,)
    except Exception:
        return (0, 0, 0, alpha)


def _dash_polyline(points, dash):
    """Split a polyline into dash segments (list of point lists)."""
    try:
        vals = [float(x) for x in str(dash).replace(",", " ").split()]
    except Exception:
        return [points]
    if len(vals) < 2:
        return [points]
    pattern = vals
    segs = []
    cur = []
    pi = 0
    on = True
    remaining = pattern[0]
    x0, y0 = points[0]
    cur = [(x0, y0)]
    for (xa, ya), (xb, yb) in zip(points, points[1:]):
        seg_len = math.hypot(xb - xa, yb - ya)
        if seg_len == 0:
            continue
        t = 0.0
        while t < seg_len - 1e-9:
            step = min(remaining, seg_len - t)
            t2 = t + step
            px = xa + (xb - xa) * (t2 / seg_len)
            py = ya + (yb - ya) * (t2 / seg_len)
            if on:
                cur.append((px, py))
            remaining -= step
            if remaining <= 1e-9:
                pi = (pi + 1) % len(pattern)
                remaining = pattern[pi] if pattern[pi] > 0 else 0.5
                on = not on
                if on:
                    cur = [(px, py)]
                else:
                    if len(cur) >= 2:
                        segs.append(cur)
                    cur = []
            t = t2
    if len(cur) >= 2:
        segs.append(cur)
    return segs


def _flatten_path(cmds, steps=18):
    pts = []
    cur = None
    start = None
    for c in cmds:
        op = c[0]
        if op == "M":
            cur = (c[1], c[2])
            start = cur
            pts.append(cur)
        elif op == "L":
            cur = (c[1], c[2])
            pts.append(cur)
        elif op == "C":
            x0, y0 = cur
            for i in range(1, steps + 1):
                t = i / steps
                mt = 1 - t
                x = mt ** 3 * x0 + 3 * mt * mt * t * c[1] + 3 * mt * t * t * c[3] + t ** 3 * c[5]
                y = mt ** 3 * y0 + 3 * mt * mt * t * c[2] + 3 * mt * t * t * c[4] + t ** 3 * c[6]
                pts.append((x, y))
            cur = (c[5], c[6])
        elif op == "Q":
            x0, y0 = cur
            for i in range(1, steps + 1):
                t = i / steps
                mt = 1 - t
                x = mt * mt * x0 + 2 * mt * t * c[1] + t * t * c[3]
                y = mt * mt * y0 + 2 * mt * t * c[2] + t * t * c[4]
                pts.append((x, y))
            cur = (c[3], c[4])
        elif op == "Z":
            if start:
                pts.append(start)
                cur = start
    return pts


def rasterize(scene, out_path, dpi=300, fonts=None, supersample=None):
    from PIL import Image, ImageDraw, ImageFont

    base_scale = dpi / 96.0
    w = max(1, int(round(scene["width"] * base_scale)))
    h = max(1, int(round(scene["height"] * base_scale)))
    if supersample is None:
        supersample = 2 if w * h <= 12_000_000 else 1
    ss = supersample
    W, H = w * ss, h * ss
    img = Image.new("RGBA", (W, H), _rgb(scene.get("background", "#FFFFFF")) or (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    scale = base_scale * ss

    for p in scene["primitives"]:
        opacity = p.get("opacity")
        target = img
        d = draw
        if opacity is not None and opacity < 1.0:
            target = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(target)
        k = p["kind"]
        fill = _rgb(p.get("fill"))
        stroke = _rgb(p.get("stroke"))
        sw = max(1, int(round(p.get("sw", 1.0) * scale))) if stroke else 0
        if k == "rect":
            x, y = p["x"] * scale, p["y"] * scale
            ww, hh = p["w"] * scale, p["h"] * scale
            rx = p.get("rx", 0) * scale
            box = [x, y, x + ww, y + hh]
            if rx > 0:
                d.rounded_rectangle(box, radius=rx, fill=fill, outline=stroke, width=sw if sw else 0)
            else:
                d.rectangle(box, fill=fill, outline=stroke, width=sw if sw else 0)
        elif k == "ellipse":
            cx, cy = p["cx"] * scale, p["cy"] * scale
            rx, ry = p["rx"] * scale, p["ry"] * scale
            d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=fill, outline=stroke, width=sw if sw else 0)
        elif k == "polygon":
            pts = [(x * scale, y * scale) for x, y in p["points"]]
            if fill:
                d.polygon(pts, fill=fill)
            if stroke:
                d.line(pts + [pts[0]], fill=stroke, width=sw, joint="curve")
        elif k == "path":
            pts = [(x * scale, y * scale) for x, y in _flatten_path(p["d"])]
            if len(pts) >= 2:
                if p.get("dash"):
                    for seg in _dash_polyline(pts, [float(v) * scale for v in str(p["dash"]).replace(",", " ").split()]):
                        if len(seg) >= 2:
                            d.line(seg, fill=stroke or (0, 0, 0, 255), width=max(1, sw), joint="curve")
                else:
                    d.line(pts, fill=stroke or (0, 0, 0, 255), width=max(1, sw), joint="curve")
        elif k == "text":
            size = p["size"] * scale
            weight = p.get("weight", "normal")
            textstr = "\n".join(p.get("lines", []))
            font = None
            if fonts is not None:
                path = fonts.resolve(p.get("family", "sans"), "bold" if weight == "bold" else "normal", textstr)
                if path:
                    try:
                        idx = 0
                        font = ImageFont.truetype(str(path), max(1, int(round(size))), index=idx)
                    except Exception:
                        font = None
            if font is None:
                font = ImageFont.load_default()
            anchor = {"middle": "m", "end": "r", "start": "l"}.get(p.get("anchor", "middle"), "m")
            lh = (p["size"] * 1.22 + 1.0) * scale
            for i, line in enumerate(p.get("lines", [])):
                if not line:
                    continue
                d.text((p["x"] * scale, p["y"] * scale + i * lh), line, font=font,
                       fill=fill or (0, 0, 0, 255), anchor=anchor + "s")
        if target is not img:
            if opacity is not None:
                alpha = target.split()[3].point(lambda a, o=opacity: int(a * o))
                target.putalpha(alpha)
            img = Image.alpha_composite(img, target)
            draw = ImageDraw.Draw(img)

    if ss > 1:
        img = img.resize((w, h), Image.LANCZOS)
    img = img.convert("RGB")
    info = None
    try:
        from PIL import PngImagePlugin

        info = PngImagePlugin.PngInfo()
        info.add_text("Software", "SciDiagram / Pillow rasterizer")
        info.add_text("Comment", "Rendered from the same scene geometry as the SVG source.")
    except Exception:
        pass
    img.save(str(out_path), "PNG", dpi=(dpi, dpi), pnginfo=info)
    return {"backend": "pillow", "width": w, "height": h, "scale": base_scale, "supersample": ss}


# --------------------------------------------------------------------------- #
# External backends
# --------------------------------------------------------------------------- #


def _run(cmd, timeout=120):
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return {
            "cmd": " ".join(str(c) for c in cmd),
            "returncode": proc.returncode,
            "stderr": proc.stderr.decode("utf-8", "replace")[-800:],
            "seconds": round(time.perf_counter() - t0, 2),
        }
    except Exception as exc:
        return {"cmd": " ".join(str(c) for c in cmd), "returncode": -1, "stderr": str(exc),
                "seconds": round(time.perf_counter() - t0, 2)}


def png_cairosvg(svg_path, out_path, width_px, height_px):
    import cairosvg

    cairosvg.svg2png(url=str(svg_path), write_to=str(out_path),
                     output_width=int(width_px), output_height=int(height_px))
    return {"backend": "cairosvg"}


def _chrome_base(exe):
    from . import safety

    return [exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
            "--hide-scrollbars", "--mute-audio", "--no-first-run", "--disable-extensions",
            "--disable-background-networking", "--disable-sync"] + safety.browser_flags()


def png_browser(svg_path, out_path, width_px, height_px, dpi, exe):
    scale = dpi / 96.0
    profile = Path(tempfile.mkdtemp(prefix="scidiagram-chrome-"))
    # Chrome on Windows does not reliably open paths containing non-ASCII
    # characters, so stage the SVG and the screenshot in an ASCII temp folder.
    staged_svg = profile / "input.svg"
    staged_png = profile / "shot.png"
    shutil.copyfile(str(svg_path), str(staged_svg))
    cmd = _chrome_base(exe) + [
        "--user-data-dir=%s" % profile,
        "--force-device-scale-factor=%s" % round(scale, 4),
        "--window-size=%d,%d" % (int(round(width_px)), int(round(height_px))),
        "--screenshot=%s" % staged_png,
        staged_svg.resolve().as_uri(),
    ]
    res = _run(cmd, timeout=180)
    res["backend"] = "browser"
    if staged_png.exists():
        shutil.move(str(staged_png), str(out_path))
        res["staged"] = True
    return res


def pdf_browser(svg_path, out_path, width_mm, height_mm, exe):
    profile = Path(tempfile.mkdtemp(prefix="scidiagram-chrome-"))
    staged_svg = profile / "input.svg"
    shutil.copyfile(str(svg_path), str(staged_svg))
    html = Path(profile) / "page.html"
    svg_uri = staged_svg.resolve().as_uri()
    html.write_text(
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<style>@page{size:%.3fmm %.3fmm;margin:0}html,body{margin:0;padding:0;background:#fff}"
        "svg,img{display:block;width:%.3fmm;height:%.3fmm}</style></head>"
        "<body><img src='%s'></body></html>" % (width_mm, height_mm, width_mm, height_mm, svg_uri),
        encoding="utf-8")
    staged_pdf = profile / "out.pdf"
    cmd = _chrome_base(exe) + [
        "--user-data-dir=%s" % profile,
        "--no-pdf-header-footer",
        "--print-to-pdf=%s" % staged_pdf,
        html.resolve().as_uri(),
    ]
    res = _run(cmd, timeout=180)
    res["backend"] = "browser"
    if staged_pdf.exists():
        shutil.move(str(staged_pdf), str(out_path))
        res["staged"] = True
    return res


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #


def inspect_png(path, expected_w=None, expected_h=None):
    out = {"path": str(path), "exists": Path(path).exists(), "bytes": Path(path).stat().st_size if Path(path).exists() else 0}
    if not out["exists"]:
        out["ok"] = False
        out["error"] = "file missing"
        return out
    try:
        from PIL import Image

        im = Image.open(path)
        im.load()
        out.update({"width": im.size[0], "height": im.size[1], "mode": im.mode,
                    "dpi": im.info.get("dpi"), "format": im.format})
        rgb = im.convert("RGB")
        small = rgb.resize((min(400, rgb.width), max(1, int(rgb.height * min(400, rgb.width) / rgb.width))))
        px = list(small.getdata())
        nonwhite = sum(1 for p in px if not (p[0] > 245 and p[1] > 245 and p[2] > 245))
        out["ink_coverage"] = round(nonwhite / max(1, len(px)), 4)
        colors = len(set(px[::7]))
        out["distinct_colors_sampled"] = colors
        out["ok"] = out["ink_coverage"] > 0.002 and colors > 3
        if expected_w and abs(out["width"] - expected_w) > max(2, expected_w * 0.01):
            out["ok"] = False
            out["error"] = "pixel width %d != expected %d" % (out["width"], expected_w)
        if expected_h and abs(out["height"] - expected_h) > max(2, expected_h * 0.01):
            out["ok"] = False
            out["error"] = "pixel height %d != expected %d" % (out["height"], expected_h)
    except Exception as exc:
        out["ok"] = False
        out["error"] = "cannot open PNG: %s" % exc
    return out


_MEDIABOX = re.compile(rb"/MediaBox\s*\[\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s*\]")


def inspect_pdf(path, expected_mm=None):
    p = Path(path)
    out = {"path": str(path), "exists": p.exists(), "bytes": p.stat().st_size if p.exists() else 0}
    if not out["exists"]:
        out["ok"] = False
        out["error"] = "file missing"
        return out
    data = p.read_bytes()
    out["magic"] = data[:8].decode("latin-1", "replace")
    m = _MEDIABOX.search(data)
    if m:
        x0, y0, x1, y1 = (float(m.group(i)) for i in range(1, 5))
        out["page_pt"] = [round(x1 - x0, 2), round(y1 - y0, 2)]
        out["page_mm"] = [round((x1 - x0) / 72 * 25.4, 2), round((y1 - y0) / 72 * 25.4, 2)]
        if expected_mm:
            out["expected_mm"] = expected_mm
            out["size_ok"] = abs(out["page_mm"][0] - expected_mm[0]) < 1.0 and abs(out["page_mm"][1] - expected_mm[1]) < 1.0
    else:
        out["page_pt"] = None
    out["font_files"] = data.count(b"/FontFile2") + data.count(b"/FontFile3")
    out["fonts"] = len(re.findall(rb"/BaseFont\s*/([A-Za-z0-9+\-]+)", data))
    out["has_text"] = b"BT" in data or b"/ToUnicode" in data
    out["encrypted"] = b"/Encrypt" in data
    # text extraction, if poppler is available
    exe = shutil.which("pdftotext")
    if exe:
        staged, cleanup = util.ascii_staged(p)
        try:
            proc = subprocess.run([exe, "-q", str(staged), "-"], capture_output=True, timeout=60)
            txt = proc.stdout.decode("utf-8", "replace")
            out["text_chars_extracted"] = len(txt.strip())
            out["text_sample"] = txt.strip()[:240]
            out["text_ok"] = proc.returncode == 0 and len(txt.strip()) > 0
        except Exception as exc:
            out["text_error"] = str(exc)
        finally:
            if cleanup:
                shutil.rmtree(cleanup, ignore_errors=True)
    out["ok"] = (out["magic"].startswith("%PDF") and out.get("page_pt") is not None
                 and not out["encrypted"] and out["fonts"] > 0)
    return out


def _stamp_png_dpi(path, dpi):
    """Record the intended print resolution in the PNG pHYs chunk."""
    try:
        from PIL import Image

        im = Image.open(path)
        im.load()
        im.save(str(path), "PNG", dpi=(dpi, dpi), optimize=False)
        return True
    except Exception:
        return False


def fidelity_report(png_res, pdf_res, features=None, allow_browser=True, reasons=None):
    """Describe what actually produced each output format.

    A run can succeed for one format and degrade for another, so the honest unit
    is the format: each entry carries the backend that produced it and whether
    that backend draws the real SVG.
    """
    faith = {"browser": True, "cairosvg": True, "internal-pdf": False, "pillow": False}

    def one(res, fmt):
        backend = (res or {}).get("backend")
        ok = bool((res or {}).get("ok"))
        if not ok:
            status = "failed"
        elif faith.get(backend):
            status = "faithful"
        elif backend:
            status = "degraded"
        else:
            status = "failed"
        return {"format": fmt, "engine": backend, "status": status,
                "outputs_real_svg": bool(faith.get(backend)),
                "error": None if ok else (res or {}).get("error")}

    formats = {"png": one(png_res, "png"), "pdf": one(pdf_res, "pdf")}
    statuses = {v["status"] for v in formats.values()}
    if not allow_browser:
        mode = "refused-active-content"
    elif statuses == {"faithful"}:
        mode = "faithful-svg-engine"
    elif statuses == {"failed"}:
        mode = "failed"
    elif "faithful" in statuses:
        mode = "mixed"
    else:
        mode = "scene-rebuild"
    notes = []
    if not allow_browser:
        notes.append("The SVG was not opened in a browser because it carries active content or "
                     "external references; the previews were rebuilt from a sanitised scene and may differ.")
    else:
        for fmt, entry in formats.items():
            if entry["status"] == "faithful":
                notes.append("%s: drawn by %s from the real SVG." % (fmt.upper(), entry["engine"]))
            elif entry["status"] == "degraded":
                if entry["engine"] == "internal-pdf":
                    notes.append("%s: written by SciDiagram's own vector writer from the same scene, "
                                 "not a rendering of the SVG file." % fmt.upper())
                else:
                    notes.append("%s: no SVG engine was available, so the file was rebuilt from a "
                                 "simplified scene (%s)." % (fmt.upper(), entry["engine"]))
            else:
                notes.append("%s: no backend produced a valid file." % fmt.upper())
    if features and mode != "faithful-svg-engine":
        notes.append("The SVG uses %s, which the rebuild cannot reproduce." % ", ".join(features))
    return {"features_detected": features or [],
            "png_backend": formats["png"]["engine"], "pdf_backend": formats["pdf"]["engine"],
            "formats": formats, "mode": mode,
            "all_formats_faithful": statuses == {"faithful"},
            "safe_to_open_in_browser": bool(allow_browser),
            "reasons": reasons or [],
            "note": " ".join(notes)}


def _scene_cjk_text(scene):
    return "".join("".join(p.get("lines") or []) for p in scene.get("primitives", [])
                   if p.get("kind") == "text")


def render_png(scene, svg_path, out_path, dpi, fonts=None, log=None, prefer=None,
               allow_browser=True):
    # CairoSVG does not reliably resolve a CJK font from a CSS family stack on
    # every platform (it drew tofu boxes on Windows even when the stack named
    # Microsoft YaHei).  For CJK text, prefer an engine that resolves glyphs
    # itself: headless Chrome/Edge, then Pillow with FontBook's resolved CJK
    # file, and only then CairoSVG.
    if prefer is None and re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", _scene_cjk_text(scene)):
        probe = probe_backends()
        if probe.get("browser") and allow_browser:
            prefer = "browser"
        elif probe.get("pillow") and fonts is not None and getattr(fonts, "cjk_font", None):
            prefer = "pillow"
    chain, _, info = backend_chain(prefer, allow_browser)
    attempts = []
    if os.environ.get("SCIDIAGRAM_FORCE_PNG_FAIL"):
        # documented test hook: proves the pipeline reports a missing raster
        # instead of claiming success
        return {"ok": False, "backend": None, "attempts": [{"backend": "forced", "error": "SCIDIAGRAM_FORCE_PNG_FAIL"}],
                "error": "PNG rendering disabled by SCIDIAGRAM_FORCE_PNG_FAIL (test hook)"}
    expected_w = int(round(scene["width"] * dpi / 96.0))
    expected_h = int(round(scene["height"] * dpi / 96.0))
    for backend in chain:
        try:
            t0 = time.perf_counter()
            if backend == "cairosvg":
                res = png_cairosvg(svg_path, out_path, expected_w, expected_h)
            elif backend == "browser":
                res = png_browser(svg_path, out_path, scene["width"], scene["height"], dpi, info["browser"])
                if res.get("returncode") not in (0, None):
                    raise RuntimeError("browser exit %s: %s" % (res.get("returncode"), res.get("stderr", "")[:200]))
            elif backend == "pillow":
                res = rasterize(scene, out_path, dpi, fonts=fonts)
            else:
                continue
            _stamp_png_dpi(out_path, dpi)
            chk = inspect_png(out_path, expected_w, expected_h)
            res.update({"verify": chk, "seconds": round(time.perf_counter() - t0, 2)})
            attempts.append(res)
            if chk.get("ok"):
                return {"ok": True, "backend": backend, "inspection": chk, "attempts": attempts,
                        "expected_px": [expected_w, expected_h]}
            if log:
                log.event("render", "PNG backend %s rejected: %s" % (backend, chk.get("error")), severity="warn")
        except Exception as exc:
            attempts.append({"backend": backend, "error": str(exc)})
            if log:
                log.event("render", "PNG backend %s failed: %s" % (backend, exc), severity="warn")
    return {"ok": False, "backend": None, "attempts": attempts, "expected_px": [expected_w, expected_h],
            "error": "all PNG backends failed or produced invalid output"}


def render_pdf(scene, ir, svg_path, out_path, fonts=None, log=None, prefer=None,
               allow_browser=True):
    from . import pdfout

    attempts = []
    if prefer is None and re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", _scene_cjk_text(scene)):
        probe = probe_backends()
        if probe.get("browser") and allow_browser:
            # The built-in PDF subsetter can select the wrong glyph in a TTC
            # collection even when ToUnicode extracts the right characters.
            # Printing the real SVG preserves the visible CJK glyphs.
            prefer = "browser"
    chain, _, info = backend_chain(prefer, allow_browser)
    width_mm = scene["width"] / 96.0 * 25.4
    height_mm = scene["height"] / 96.0 * 25.4
    order = ["internal-pdf"] + [b for b in chain if b != "internal-pdf"]
    if prefer == "browser":
        order = ["browser", "internal-pdf"]
    for backend in order:
        try:
            t0 = time.perf_counter()
            if backend == "internal-pdf":
                res = pdfout.write_pdf(scene, ir, out_path, fonts=fonts)
            elif backend == "browser":
                if not info["browser"]:
                    continue
                res = pdf_browser(svg_path, out_path, width_mm, height_mm, info["browser"])
                if res.get("returncode") not in (0, None):
                    raise RuntimeError("browser exit %s" % res.get("returncode"))
            elif backend == "cairosvg":
                import cairosvg

                cairosvg.svg2pdf(url=str(svg_path), write_to=str(out_path))
                res = {"backend": "cairosvg"}
            else:
                continue
            chk = inspect_pdf(out_path, expected_mm=(width_mm, height_mm))
            res.update({"verify": chk, "seconds": round(time.perf_counter() - t0, 2)})
            attempts.append(res)
            if chk.get("ok") and (chk.get("text_ok") in (True, None)):
                if chk.get("text_ok") is None:
                    chk["text_check"] = "pdftotext unavailable; text presence inferred from content stream"
                return {"ok": True, "backend": backend, "inspection": chk, "attempts": attempts,
                        "expected_mm": [round(width_mm, 2), round(height_mm, 2)]}
            if log:
                log.event("render", "PDF backend %s rejected" % backend, severity="warn",
                          detail=chk.get("error") or chk.get("text_sample", "")[:80])
        except Exception as exc:
            attempts.append({"backend": backend, "error": str(exc)})
            if log:
                log.event("render", "PDF backend %s failed: %s" % (backend, exc), severity="warn")
    return {"ok": False, "backend": None, "attempts": attempts,
            "error": "all PDF backends failed or produced invalid output"}
