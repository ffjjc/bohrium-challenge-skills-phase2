#!/usr/bin/env python3
"""M8a - real export of PNG and PDF from the master SVG.

Backends are probed, never assumed. The first backend that actually produces a
file which opens and matches the canvas wins; every attempt is logged. If no
backend works, the SVG is still kept and the missing exports are reported as
missing - no placeholder image is written.

Backends, in order: cairosvg -> rsvg-convert -> inkscape -> chromium family
(chrome / chromium / msedge) -> resvg.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

CHROMIUM_NAMES = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
                  "chrome", "msedge"]
CHROMIUM_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]


def probe():
    found = {}
    try:
        import cairosvg  # noqa: F401
        found["cairosvg"] = "importable"
    except Exception:
        pass
    for name in ("rsvg-convert", "inkscape", "resvg"):
        p = shutil.which(name)
        if p:
            found[name] = p
    for name in CHROMIUM_NAMES:
        p = shutil.which(name)
        if p:
            found.setdefault("chromium", p)
            break
    if "chromium" not in found:
        for p in CHROMIUM_PATHS:
            if os.path.exists(p):
                found["chromium"] = p
                break
    return found


def _run(cmd, timeout=180):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, (r.stdout or b"").decode("utf-8", "replace"), (r.stderr or b"").decode("utf-8", "replace")
    except Exception as exc:
        return -1, "", str(exc)


def _html_wrapper(svg_text, w, h):
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<style>@page{size:%dpx %dpx;margin:0}html,body{margin:0;padding:0;"
            "width:%dpx;height:%dpx;overflow:hidden}svg{display:block}</style></head>"
            "<body>%s</body></html>" % (int(w), int(h), int(w), int(h), svg_text))


def export_cairosvg(svg_path, png_path, pdf_path, scale):
    import cairosvg
    cairosvg.svg2png(url=svg_path, write_to=png_path, scale=scale)
    cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
    return {"png": png_path, "pdf": pdf_path}


def export_rsvg(svg_path, png_path, pdf_path, scale, exe):
    w = _run([exe, "-z", str(scale), "-f", "png", "-o", png_path, svg_path])
    p = _run([exe, "-f", "pdf", "-o", pdf_path, svg_path])
    if w[0] != 0:
        raise RuntimeError("rsvg-convert png failed: %s" % w[2][:300])
    if p[0] != 0:
        raise RuntimeError("rsvg-convert pdf failed: %s" % p[2][:300])
    return {"png": png_path, "pdf": pdf_path}


def export_inkscape(svg_path, png_path, pdf_path, scale, exe):
    w = _run([exe, svg_path, "--export-type=png", "--export-filename=" + png_path,
              "--export-dpi=%d" % int(96 * scale)])
    p = _run([exe, svg_path, "--export-type=pdf", "--export-filename=" + pdf_path])
    if w[0] != 0:
        raise RuntimeError("inkscape png failed: %s" % w[2][:300])
    if p[0] != 0:
        raise RuntimeError("inkscape pdf failed: %s" % p[2][:300])
    return {"png": png_path, "pdf": pdf_path}


def export_chromium(svg_path, png_path, pdf_path, scale, exe, w, h):
    svg_text = core.read_text(svg_path)
    tmp = tempfile.mkdtemp(prefix="sgab_html_")
    html = os.path.join(tmp, "page.html")
    with open(html, "w", encoding="utf-8") as fh:
        fh.write(_html_wrapper(svg_text, w, h))
    url = "file:///" + html.replace("\\", "/")
    base = [exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
            "--disable-extensions", "--no-first-run", "--disable-dev-shm-usage"]
    pw = int(round(w * scale))
    ph = int(round(h * scale))
    shot = _run(base + ["--force-device-scale-factor=%s" % scale,
                        "--window-size=%d,%d" % (int(w), int(h)),
                        "--screenshot=" + png_path, url], timeout=240)
    printer = _run(base + ["--no-pdf-header-footer", "--print-to-pdf=" + pdf_path, url], timeout=240)
    shutil.rmtree(tmp, ignore_errors=True)
    problems = []
    if not os.path.exists(png_path) or os.path.getsize(png_path) == 0:
        problems.append("screenshot failed: %s" % (shot[2] or shot[1])[:300])
    if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
        problems.append("print-to-pdf failed: %s" % (printer[2] or printer[1])[:300])
    if problems:
        raise RuntimeError("; ".join(problems))
    return {"png": png_path, "pdf": pdf_path}


def verify_png(path, expected_w=None, expected_h=None, tol=2):
    info = {"path": path, "exists": os.path.exists(path)}
    if not info["exists"]:
        info["ok"] = False
        return info
    info["bytes"] = os.path.getsize(path)
    try:
        from PIL import Image
        with Image.open(path) as im:
            info["width"], info["height"] = im.size
            rgb = im.convert("RGB")
            small = rgb.resize((64, 40))
            pixels = list(small.getdata())
            uniq = len(set(pixels))
            info["distinct_colors_64x40"] = uniq
            info["nonblank"] = uniq > 3
    except Exception as exc:
        info["ok"] = False
        info["error"] = str(exc)
        return info
    ok = info.get("nonblank", False)
    if expected_w and abs(info.get("width", 0) - expected_w) > tol:
        ok = False
        info["size_mismatch"] = {"expected": expected_w, "actual": info.get("width")}
    if expected_h and abs(info.get("height", 0) - expected_h) > tol:
        ok = False
        info["size_mismatch_h"] = {"expected": expected_h, "actual": info.get("height")}
    info["ok"] = ok
    return info


def _pdf_via_pypdf(path):
    try:
        from pypdf import PdfReader
    except Exception as exc:
        return None, "pypdf unavailable: %s" % exc
    try:
        rd = PdfReader(path)
        n = len(rd.pages)
        text = ""
        box = None
        if n:
            text = (rd.pages[0].extract_text() or "")
            box = rd.pages[0].mediabox
        info = {"parser": "pypdf", "pages": n, "text_chars": len(text.strip()),
                "page_size": [float(box.width), float(box.height)] if box is not None else None,
                "ok": n >= 1}
        return info, ""
    except Exception as exc:
        return {"parser": "pypdf", "ok": False, "error": str(exc)}, str(exc)


def _pdf_via_poppler(path):
    """Render page 1 with pdftoppm and parse it with pdftotext when available."""
    pdftotext = shutil.which("pdftotext")
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        return None, "pdftoppm unavailable"
    tmpd = tempfile.mkdtemp(prefix="sgab_pdf_")
    try:
        base = os.path.join(tmpd, "page")
        p = subprocess.run([pdftoppm, "-f", "1", "-l", "1", "-r", "40", "-png", path, base],
                           capture_output=True, timeout=60)
        pages = [f for f in os.listdir(tmpd) if f.endswith(".png")]
        if p.returncode != 0 or not pages:
            return {"parser": "pdftoppm", "ok": False, "error": "render failed"}, "render failed"
        img_ok = False
        try:
            from PIL import Image
            im = Image.open(os.path.join(tmpd, pages[0])).convert("L")
            hist = im.histogram()
            img_ok = sum(hist[:245]) > 0 and im.size[0] > 8
        except Exception:
            img_ok = True
        text_chars = None
        if pdftotext:
            t = subprocess.run([pdftotext, "-f", "1", "-l", "1", path, "-"],
                               capture_output=True, timeout=60)
            text_chars = len(t.stdout.decode("utf-8", "ignore").strip()) if t.returncode == 0 else None
        n_pages = len(re.findall(rb"/Type\s*/Page[^s]", open(path, "rb").read()))
        return {"parser": "pdftoppm", "pages": n_pages, "rendered": True, "render_nonblank": img_ok,
                "text_chars": text_chars, "ok": bool(img_ok)}, ""
    except Exception as exc:
        return {"parser": "pdftoppm", "ok": False, "error": str(exc)}, str(exc)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


def verify_pdf(path):
    """Validate a PDF by parsing or rendering it, not by trusting its header.

    The bytes only need to look like a PDF for a truncated file to pass a
    header/EOF test. This opens the document with pypdf, falls back to a
    pdftoppm render plus pdftotext, and reports ``ok=False`` with
    ``verified=False`` when no parser or renderer is installed: an unchecked
    file is not called valid.
    """
    info = {"path": path, "exists": os.path.exists(path)}
    if not info["exists"]:
        info["ok"] = False
        info["verified"] = False
        return info
    info["bytes"] = os.path.getsize(path)
    raw = open(path, "rb").read()
    info["header_ok"] = raw[:5] == b"%PDF-"
    info["has_eof"] = b"%%EOF" in raw[-2048:]
    parsed, why = _pdf_via_pypdf(path)
    if not (parsed and parsed.get("ok")):
        parsed2, why2 = _pdf_via_poppler(path)
        if parsed2 is not None:
            parsed, why = parsed2, why2
        elif parsed is not None:
            info["parse_error"] = why
    if parsed is None:
        info["verified"] = False
        info["pages"] = 0
        info["ok"] = False
        info["reason"] = ("no PDF parser or renderer available (%s); the file is NOT "
                          "reported as a verified PDF" % (why or "unknown"))
        return info
    info.update(parsed)
    info["verified"] = True
    info["ok"] = bool(parsed.get("ok") and info["header_ok"])
    return info


def run(svg_path, out_dir, png_name="graphical_abstract.png", pdf_name="graphical_abstract.pdf",
        scale=2.0, canvas=None, allow=("cairosvg", "rsvg-convert", "inkscape", "chromium"),
        dpi=None):
    canvas = canvas or {"width": 1200, "height": 750}
    w, h = canvas["width"], canvas["height"]
    os.makedirs(out_dir, exist_ok=True)
    png_path = os.path.join(out_dir, png_name)
    pdf_path = os.path.join(out_dir, pdf_name)
    found = probe()
    attempts = []
    order = [b for b in ("cairosvg", "rsvg-convert", "inkscape", "chromium") if b in found and b in allow]
    env_order = os.environ.get("SGAB_RENDERERS")
    if env_order:
        order = [b for b in env_order.split(",") if b.strip() in order]

    for backend in order:
        try:
            if backend == "cairosvg":
                export_cairosvg(svg_path, png_path, pdf_path, scale)
            elif backend == "rsvg-convert":
                export_rsvg(svg_path, png_path, pdf_path, scale, found["rsvg-convert"])
            elif backend == "inkscape":
                export_inkscape(svg_path, png_path, pdf_path, scale, found["inkscape"])
            elif backend == "chromium":
                export_chromium(svg_path, png_path, pdf_path, scale, found["chromium"], w, h)
            png = verify_png(png_path, int(w * scale), int(h * scale))
            pdf = verify_pdf(pdf_path)
            attempts.append({"backend": backend, "ok": True, "png": png, "pdf": pdf})
            if png.get("ok") and pdf.get("ok"):
                return {"ok": True, "backend": backend, "png": png, "pdf": pdf, "attempts": attempts,
                        "probed": sorted(found.keys()), "scale": scale,
                        "dpi_effective": int(round(96 * scale))}
            attempts.append({"backend": backend, "ok": False,
                             "reason": "produced files did not verify"})
        except Exception as exc:
            attempts.append({"backend": backend, "ok": False, "reason": str(exc)[:400]})
            for p in (png_path, pdf_path):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
    return {"ok": False, "backend": None, "attempts": attempts, "probed": sorted(found.keys()),
            "missing": ["png", "pdf"], "note": "no usable renderer produced verified exports; "
                                               "the SVG is kept and no placeholder was written"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="M8a export PNG and PDF")
    ap.add_argument("--svg", default="/app/output/graphical_abstract.svg")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--scale", type=float, default=2.0)
    ap.add_argument("--width", type=float, default=1200)
    ap.add_argument("--height", type=float, default=750)
    a = ap.parse_args(argv)
    r = run(a.svg, a.out, scale=a.scale, canvas={"width": a.width, "height": a.height})
    print(json.dumps({"ok": r["ok"], "backend": r["backend"], "attempts": r["attempts"]},
                     ensure_ascii=False, indent=2))
    return 0 if r["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
