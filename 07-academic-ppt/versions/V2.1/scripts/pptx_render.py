"""Real rendering and renderer-side measurements.

Primary backend is the PowerPoint COM automation server, which both exports PDF
and PNG and reports the layout engine's own text extents (BoundWidth/BoundHeight)
and shape geometry. LibreOffice is the fallback. When no backend is available the
module says so instead of inventing a preview.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

_DEADLINE = None


def set_deadline(ts):
    """Absolute wall-clock deadline shared by every render subprocess."""
    global _DEADLINE
    _DEADLINE = ts


def _tmo(default):
    if _DEADLINE is None:
        return default
    return max(5, min(default, int(_DEADLINE - time.time())))

POINTS_PER_INCH = 72.0
MSO_TRUE = -1
PP_SAVE_AS_PDF = 32


def _pptx_slide_fonts(pptx_path):
    """Fonts the deck expects: explicit run fonts plus the theme major/minor faces."""
    from pptx import Presentation
    names = set()
    prs = Presentation(pptx_path)
    for slide in prs.slides:
        for sh in slide.shapes:
            if not getattr(sh, "has_text_frame", False):
                continue
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    if r.font.name:
                        names.add(r.font.name)
    for master in prs.slide_masters:
        for lay in master.slide_layouts:
            for ph in lay.placeholders:
                if getattr(ph, "has_text_frame", False):
                    for p in ph.text_frame.paragraphs:
                        for r in p.runs:
                            if r.font.name:
                                names.add(r.font.name)
    try:
        from lxml import etree
        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        for master in prs.slide_masters:
            theme_part = master.part.part_related_by(
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme")
            root = etree.fromstring(theme_part.blob)
            for tag in ("majorFont", "minorFont"):
                node = root.find(".//a:themeElements/a:fontScheme/a:%s/a:latin" % tag, ns)
                if node is not None and node.get("typeface"):
                    names.add(node.get("typeface"))
    except Exception:
        pass
    return sorted(names)


def _cleanup_orphan_powerpoint():
    """Terminate windowless PowerPoint automation instances left behind by an earlier run.

    A user-visible PowerPoint window always has a main window handle, so it is never
    touched. Only instances without any window are removed.
    """
    removed = []
    try:
        import psutil
    except Exception:
        return removed
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() != "powerpnt.exe":
                continue
            if proc.num_threads() and _has_window(proc):
                continue
            proc.terminate()
            removed.append(proc.info["pid"])
        except Exception:
            continue
    return removed


def _has_window(proc):
    try:
        import win32gui
        import win32process
        found = {"hit": False}

        def cb(hwnd, _):
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid == proc.pid and win32gui.IsWindowVisible(hwnd):
                    found["hit"] = True
            except Exception:
                pass
            return True

        win32gui.EnumWindows(cb, None)
        return found["hit"]
    except Exception:
        # cannot inspect windows: assume it may be user-visible and leave it alone
        return True


def _pdf_fonts(pdf_path):
    try:
        import pymupdf
    except ImportError:  # pragma: no cover
        import fitz as pymupdf  # type: ignore
    doc = pymupdf.open(pdf_path)
    fonts = set()
    for page in doc:
        for f in page.get_fonts(full=True):
            fonts.add(f[3])
    n = doc.page_count
    doc.close()
    return sorted(fonts), n


def _render_com(pptx, pdf_path, png_dir, dpi, want_png=True):
    """Bind PowerPoint, retrying once after clearing a windowless orphan instance."""
    last = None
    for attempt in (1, 2):
        try:
            return _render_com_once(pptx, pdf_path, png_dir, dpi, want_png)
        except Exception as exc:
            last = exc
            cleaned = _cleanup_orphan_powerpoint()
            if attempt == 2 or not cleaned:
                break
            time.sleep(2.0)
    raise last


def _render_com_once(pptx, pdf_path, png_dir, dpi, want_png=True):
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    app = None
    pres = None
    t0 = time.time()
    try:
        app = win32com.client.DispatchEx("PowerPoint.Application")
        try:
            app.Visible = MSO_TRUE
        except Exception:
            pass
        pres = app.Presentations.Open(os.path.abspath(pptx), MSO_TRUE, False, False)
        version = str(app.Version)
        page_w = float(pres.PageSetup.SlideWidth)
        page_h = float(pres.PageSetup.SlideHeight)
        pres.SaveAs(os.path.abspath(pdf_path), PP_SAVE_AS_PDF)
        slides = []
        os.makedirs(png_dir, exist_ok=True) if want_png else None
        for si in range(1, pres.Slides.Count + 1):
            s = pres.Slides.Item(si)
            shapes = []
            for sj in range(1, s.Shapes.Count + 1):
                sh = s.Shapes.Item(sj)
                rec = {"name": None, "type": None, "z": None, "left": None, "top": None,
                       "width": None, "height": None, "has_text": False, "text": "",
                       "bound_width": None, "bound_height": None, "visible": None,
                       "is_placeholder": False, "fill_visible": None}
                try:
                    rec["name"] = sh.Name
                except Exception:
                    pass
                try:
                    rec["type"] = int(sh.Type)
                except Exception:
                    pass
                try:
                    rec["z"] = int(sh.ZOrderPosition)
                except Exception:
                    pass
                for geo in ("Left", "Top", "Width", "Height"):
                    try:
                        rec[geo.lower()] = round(float(getattr(sh, geo)), 2)
                    except Exception:
                        pass
                try:
                    rec["visible"] = bool(sh.Visible)
                except Exception:
                    pass
                try:
                    rec["is_placeholder"] = bool(sh.IsPlaceholder)
                except Exception:
                    pass
                try:
                    rec["fill_visible"] = bool(sh.Fill.Visible)
                except Exception:
                    pass
                try:
                    if sh.HasTextFrame and sh.TextFrame.HasText:
                        rec["has_text"] = True
                        tr = sh.TextFrame.TextRange
                        rec["text"] = (tr.Text or "")[:400]
                        rec["bound_width"] = round(float(tr.BoundWidth), 2)
                        rec["bound_height"] = round(float(tr.BoundHeight), 2)
                except Exception:
                    pass
                shapes.append(rec)
            png = None
            if want_png:
                png = os.path.join(png_dir, "slide-%02d.png" % si)
                try:
                    s.Export(png, "PNG", int(page_w * dpi), int(page_h * dpi))
                except Exception:
                    png = None
            slides.append({"index": si - 1, "shapes": shapes, "png": os.path.relpath(png, os.path.dirname(png_dir)) if png else None})
        return {
            "backend": "powerpoint_com",
            "backend_version": version,
            "page_width_pt": round(page_w, 2),
            "page_height_pt": round(page_h, 2),
            "slide_count": pres.Slides.Count,
            "slides": slides,
            "seconds": round(time.time() - t0, 2),
        }
    finally:
        try:
            if pres is not None:
                pres.Close()
        except Exception:
            pass
        try:
            if app is not None:
                app.Quit()
        except Exception:
            pass
        pythoncom.CoUninitialize()


def _soffice_binary():
    for cand in ("soffice", "libreoffice"):
        p = shutil.which(cand)
        if p:
            return p
    for cand in ("/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice", "/opt/libreoffice/program/soffice"):
        if os.path.exists(cand):
            return cand
    return None


def _render_soffice(pptx, pdf_path, png_dir, dpi, want_png=True):
    binary = _soffice_binary()
    if not binary:
        raise RuntimeError("no LibreOffice binary found")
    t0 = time.time()
    outdir = os.path.dirname(os.path.abspath(pdf_path))
    os.makedirs(outdir, exist_ok=True)
    proc = subprocess.run([binary, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", outdir, os.path.abspath(pptx)],
                          capture_output=True, text=True, timeout=_tmo(600))
    produced = os.path.join(outdir, os.path.splitext(os.path.basename(pptx))[0] + ".pdf")
    if not os.path.exists(produced):
        raise RuntimeError("libreoffice produced no PDF: %s" % (proc.stderr or proc.stdout)[:400])
    if os.path.abspath(produced) != os.path.abspath(pdf_path):
        shutil.move(produced, pdf_path)
    slides = []
    if want_png:
        os.makedirs(png_dir, exist_ok=True)
        prefix = os.path.join(png_dir, "slide")
        subprocess.run(["pdftoppm", "-r", str(dpi), "-png", pdf_path, prefix], capture_output=True, text=True, timeout=_tmo(600))
        files = sorted(f for f in os.listdir(png_dir) if f.endswith(".png"))
        for i, f in enumerate(files):
            slides.append({"index": i, "shapes": [], "png": f})
    return {"backend": "libreoffice", "backend_version": None, "page_width_pt": None, "page_height_pt": None,
            "slide_count": len(slides), "slides": slides, "seconds": round(time.time() - t0, 2),
            "note": "LibreOffice backend exports files but does not provide per-shape text extent metrics"}


def render(pptx_path, out_dir, dpi=110, prefer=("powerpoint_com", "libreoffice"), want_png=True, isolated=None):
    """Render in a child process on Windows.

    A COM server that dies leaves the client proxy unusable, so each render gets a
    fresh interpreter; that keeps a failed attempt from poisoning later rounds.
    """
    if isolated is None:
        isolated = os.name == "nt"
    if isolated:
        return _render_subprocess(pptx_path, out_dir, dpi, prefer, want_png)
    return _render_inproc(pptx_path, out_dir, dpi, prefer, want_png)


def _wait_no_powerpoint(timeout=20.0):
    """Wait for windowless automation instances to exit, terminating them after the timeout."""
    try:
        import psutil
    except Exception:
        return
    t0 = time.time()
    while time.time() - t0 < timeout:
        alive = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if (proc.info.get("name") or "").lower() == "powerpnt.exe" and not _has_window(proc):
                    alive.append(proc)
            except Exception:
                continue
        if not alive:
            return
        for proc in alive:
            try:
                proc.terminate()
            except Exception:
                pass
        time.sleep(0.8)


def _render_subprocess(pptx_path, out_dir, dpi, prefer, want_png):
    import sys
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "_render-report.json")
    cmd = [sys.executable, os.path.abspath(__file__), os.path.abspath(pptx_path),
           "--out", os.path.abspath(out_dir), "--dpi", str(dpi), "--json-out", report_path,
           "--prefer", ",".join(prefer)]
    if not want_png:
        cmd.append("--no-png")
    last = None
    for attempt in range(3):
        _wait_no_powerpoint(8.0 if attempt else 4.0)
        if os.path.exists(report_path):
            os.remove(report_path)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_tmo(240))
        except Exception as exc:
            last = {"schema": "scislideguard/render-report/v1", "ok": False, "backend": None, "pdf": None,
                    "previews": [], "slide_fonts_declared": [],
                    "errors": [{"backend": "subprocess", "error": "%s: %s" % (type(exc).__name__, exc)}]}
            time.sleep(2.0 + 3.0 * attempt)
            continue
        report = None
        if os.path.exists(report_path):
            try:
                with open(report_path, "r", encoding="utf-8") as fh:
                    report = json.load(fh)
                report["isolated_process"] = True
                report["attempt"] = attempt + 1
            except Exception as exc:
                report = {"schema": "scislideguard/render-report/v1", "ok": False, "backend": None, "pdf": None,
                          "previews": [], "slide_fonts_declared": [],
                          "errors": [{"backend": "subprocess", "error": "report unreadable: %s" % exc}]}
        if report is None:
            report = {"schema": "scislideguard/render-report/v1", "ok": False, "backend": None, "pdf": None,
                      "previews": [], "slide_fonts_declared": [],
                      "errors": [{"backend": "subprocess", "error": (proc.stderr or proc.stdout or "")[-1200:],
                                  "returncode": proc.returncode}]}
        if report.get("ok"):
            return report
        last = report
        time.sleep(2.0 + 3.0 * attempt)
    return last


def _render_inproc(pptx_path, out_dir, dpi=110, prefer=("powerpoint_com", "libreoffice"), want_png=True):
    os.makedirs(out_dir, exist_ok=True)
    pdf_path = os.path.join(out_dir, "presentation.pdf")
    png_dir = os.path.join(out_dir, "previews")
    errors = []
    data = None
    for backend in prefer:
        try:
            if backend == "powerpoint_com":
                data = _render_com(pptx_path, pdf_path, png_dir, dpi, want_png)
            elif backend == "libreoffice":
                data = _render_soffice(pptx_path, pdf_path, png_dir, dpi, want_png)
            else:
                continue
            break
        except Exception as exc:
            errors.append({"backend": backend, "error": "%s: %s" % (type(exc).__name__, exc)})
            data = None
    if data is None:
        return {"schema": "scislideguard/render-report/v1", "ok": False, "errors": errors,
                "backend": None, "pdf": None, "previews": [], "slide_fonts_declared": _pptx_slide_fonts(pptx_path)}

    # PNG fallback: a backend may export PDF but not per-slide images
    previews = sorted(f for f in os.listdir(png_dir) if f.lower().endswith(".png")) if os.path.isdir(png_dir) else []
    if want_png and not previews and os.path.exists(pdf_path) and shutil.which("pdftoppm"):
        try:
            os.makedirs(png_dir, exist_ok=True)
            subprocess.run(["pdftoppm", "-r", str(dpi), "-png", pdf_path, os.path.join(png_dir, "slide")],
                           capture_output=True, text=True, timeout=_tmo(600))
            previews = sorted(f for f in os.listdir(png_dir) if f.lower().endswith(".png"))
            errors.append({"backend": "pdftoppm", "note": "PNG previews generated from the exported PDF after the "
                                                          "native per-slide export returned no file"})
        except Exception as exc:
            errors.append({"backend": "pdftoppm", "error": str(exc)})

    fonts_declared = _pptx_slide_fonts(pptx_path)
    fonts_pdf, pdf_pages = ([], None)
    if os.path.exists(pdf_path):
        try:
            fonts_pdf, pdf_pages = _pdf_fonts(pdf_path)
        except Exception as exc:
            errors.append({"backend": "pdf_font_reader", "error": str(exc)})

    previews = sorted(f for f in os.listdir(png_dir) if f.lower().endswith(".png")) if os.path.isdir(png_dir) else []
    return {
        "schema": "scislideguard/render-report/v1",
        "ok": True,
        "backend": data["backend"],
        "backend_version": data.get("backend_version"),
        "pdf": os.path.abspath(pdf_path) if os.path.exists(pdf_path) else None,
        "pdf_bytes": os.path.getsize(pdf_path) if os.path.exists(pdf_path) else None,
        "pdf_pages": pdf_pages,
        "previews": previews,
        "preview_dir": os.path.abspath(png_dir),
        "page_width_pt": data.get("page_width_pt"),
        "page_height_pt": data.get("page_height_pt"),
        "slide_metrics": data.get("slides"),
        "slide_fonts_declared": fonts_declared,
        "pdf_fonts": fonts_pdf,
        "render_seconds": data.get("seconds"),
        "errors": errors,
    }


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Render a PPTX to PDF and per-slide PNG.")
    ap.add_argument("pptx")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=110)
    ap.add_argument("--no-png", action="store_true")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--prefer", default="powerpoint_com,libreoffice")
    args = ap.parse_args(argv)
    prefer = tuple(p.strip() for p in args.prefer.split(",") if p.strip())
    rep = _render_inproc(args.pptx, args.out, args.dpi, prefer, want_png=not args.no_png)
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(json.dumps({k: v for k, v in rep.items() if k != "slide_metrics"}, ensure_ascii=False, indent=2))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
