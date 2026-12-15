#!/usr/bin/env python3
"""export_manager.py — real PNG/PDF export with verification.

A file only counts as exported when a renderer actually produced it and the
result can be opened and measured. Renaming an SVG, writing a blank canvas or
asserting success from file existence is treated as a failure here.

V1.1 additions:
  * every render call is bounded by a per-call timeout and by the remaining run
    budget (`deadline`) (D12);
  * a single available backend is a normal state, not an error: cross-backend
    verification is recorded as unavailable instead of failing the export (D13);
  * verification is multi-signal: PNG ink/size/colour checks, SVG text labels,
    PDF page/font/text extraction, and expected strings in the PDF text layer;
    file existence plus ink ratio alone never yield `status = ok` (D14).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

CHROME_CANDIDATES = [
    "chrome", "google-chrome", "chromium", "chromium-browser",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

DEFAULT_RENDER_TIMEOUT = 90.0
MIN_PNG_BYTES = 1000
MIN_PNG_EDGE = 64
MAX_INK_RATIO = 0.55


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _disabled() -> set[str]:
    """Optional fault-injection switch used by the degradation tests.

    SCIWORKFLOW_DISABLE_BACKENDS=cairosvg,browser makes the module behave as if
    those renderers were absent, so the fallback path can be exercised without
    uninstalling anything. SCIWORKFLOW_RENDER_TIMEOUT overrides the per-call
    timeout (seconds) so the timeout path can be exercised deterministically.
    """
    raw = os.environ.get("SCIWORKFLOW_DISABLE_BACKENDS", "")
    return {x.strip().lower() for x in raw.split(",") if x.strip()}


def _call_timeout(timeout: float | None, deadline: float | None) -> float:
    env_t = os.environ.get("SCIWORKFLOW_RENDER_TIMEOUT")
    base = float(env_t) if env_t else (timeout if timeout is not None else DEFAULT_RENDER_TIMEOUT)
    if deadline is not None:
        remaining = deadline - time.time()
        if remaining <= 0:
            return 0.0
        base = min(base, remaining)
    return max(0.0, base)


def find_browser() -> str | None:
    if "browser" in _disabled() or "chrome" in _disabled():
        return None
    for c in CHROME_CANDIDATES:
        if os.path.isabs(c):
            if os.path.isfile(c):
                return c
        else:
            p = shutil.which(c)
            if p:
                return p
    return None


def have_cairosvg() -> bool:
    if "cairosvg" in _disabled():
        return False
    try:
        import cairosvg  # noqa: F401
        return True
    except Exception:
        return False


def svg_size(svg_path: str) -> tuple[int, int]:
    with open(svg_path, "r", encoding="utf-8") as fh:
        head = fh.read(2000)
    m = re.search(r'width="([\d.]+)"[^>]*height="([\d.]+)"', head)
    if m:
        return int(float(m.group(1))), int(float(m.group(2)))
    m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', head)
    if m:
        return int(float(m.group(1))), int(float(m.group(2)))
    return 1200, 800


CJK_FAMILIES = ("Microsoft YaHei", "SimHei", "SimSun", "Noto Sans CJK", "Source Han",
                "WenQuanYi", "PingFang", "Heiti", "Songti", "sans-serif CJK")
FALLBACK_FAMILY = "Microsoft YaHei, SimHei, SimSun, Noto Sans CJK SC, Source Han Sans SC, sans-serif"


def needs_cjk_fallback(svg_path: str) -> bool:
    """True when the figure carries CJK text but declares no CJK-capable family.

    An inherited figure may use `font: 12px sans-serif`, which resolves to a
    Latin-only font under cairo and renders every Chinese glyph as a box. The
    delivered SVG is left untouched; only the rasterisation copy gets the
    fallback family, and the fact is recorded in the render report.
    """
    with open(svg_path, "r", encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    has_cjk = any(ord(ch) > 0x2E7F for ch in raw)
    declares_cjk = any(fam.lower() in raw.lower() for fam in CJK_FAMILIES)
    return has_cjk and not declares_cjk


def _fallback_copy(svg_path: str, workdir: str) -> str:
    with open(svg_path, "r", encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    style = (f'<style type="text/css">text, tspan, textPath '
             f'{{ font-family: {FALLBACK_FAMILY} !important; }}</style>')
    if "</defs>" in raw:
        raw = raw.replace("</defs>", style + "</defs>", 1)
    elif "<svg" in raw:
        cut = raw.index(">", raw.index("<svg")) + 1
        raw = raw[:cut] + style + raw[cut:]
    dst = os.path.join(workdir, "render_with_fallback.svg")
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(raw)
    return dst


def _render_source(svg_path: str) -> tuple[str, bool]:
    if not needs_cjk_fallback(svg_path):
        return svg_path, False
    workdir = tempfile.mkdtemp(prefix="sciworkflow-render-")
    return _fallback_copy(svg_path, workdir), True


def _svg_unsafe(path: str):
    """Render gate: refuse to rasterise/print SVG carrying active or external content."""
    try:
        import source_editor as _se
        res = _se.safety_scan(path)
        return (not res.get("safe", True)), res.get("markers", [])
    except Exception:
        try:
            raw = open(path, "rb").read().lower()
            bad = [m.decode("latin-1") for m in (b"<script", b"javascript:", b"vbscript:", b"<foreignobject",
                                                 b"<!doctype", b"<!entity", b"onload=") if m in raw]
            return bool(bad), bad
        except Exception:
            return True, ["unreadable svg"]


def render_png(svg_path: str, png_path: str, backend: str, scale: float = 2.0,
               timeout: float | None = None, deadline: float | None = None) -> dict:
    os.makedirs(os.path.dirname(os.path.abspath(png_path)) or ".", exist_ok=True)
    tmo = _call_timeout(timeout, deadline)
    if tmo <= 0:
        return {"backend": backend, "ok": False, "reason": "render budget exhausted (deadline reached)"}
    unsafe, markers = _svg_unsafe(svg_path)
    if unsafe:
        return {"backend": backend, "ok": False,
                "reason": "unsafe SVG refused for rendering: " + ", ".join(markers)}
    source, fallback = _render_source(svg_path)
    if backend == "cairosvg":
        code = ("import sys, cairosvg; "
                "cairosvg.svg2png(url=sys.argv[1], write_to=sys.argv[2], scale=float(sys.argv[3]), "
                "background_color='white')")
        try:
            proc = subprocess.run([sys.executable, "-c", code, source, png_path, str(scale)],
                                  capture_output=True, timeout=tmo)
        except subprocess.TimeoutExpired:
            return {"backend": "cairosvg", "ok": False, "reason": f"render timed out after {round(tmo, 2)}s"}
        ok = proc.returncode == 0 and os.path.isfile(png_path) and os.path.getsize(png_path) > 0
        res = {"backend": "cairosvg", "ok": ok, "font_fallback": fallback, "timeout_seconds": round(tmo, 2)}
        if not ok:
            res["reason"] = (proc.stderr or b"").decode("utf-8", "replace")[-300:] or "cairosvg failed"
        return res
    if backend == "browser":
        exe = find_browser()
        if not exe:
            return {"backend": "browser", "ok": False, "reason": "no browser found"}
        w, h = svg_size(source)
        cmd = [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-sandbox",
               f"--force-device-scale-factor={scale}", f"--window-size={w},{h}",
               f"--screenshot={png_path}", "file:///" + source.replace("\\", "/")]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=tmo)
        except subprocess.TimeoutExpired:
            return {"backend": "browser", "ok": False, "reason": f"render timed out after {round(tmo, 2)}s"}
        return {"backend": "browser", "ok": os.path.isfile(png_path) and os.path.getsize(png_path) > 0,
                "returncode": proc.returncode, "font_fallback": fallback, "timeout_seconds": round(tmo, 2)}
    return {"backend": backend, "ok": False, "reason": "unknown backend"}


def render_pdf(svg_path: str, pdf_path: str, backend: str,
               timeout: float | None = None, deadline: float | None = None) -> dict:
    os.makedirs(os.path.dirname(os.path.abspath(pdf_path)) or ".", exist_ok=True)
    tmo = _call_timeout(timeout, deadline)
    if tmo <= 0:
        return {"backend": backend, "ok": False, "reason": "render budget exhausted (deadline reached)"}
    unsafe, markers = _svg_unsafe(svg_path)
    if unsafe:
        return {"backend": backend, "ok": False,
                "reason": "unsafe SVG refused for rendering: " + ", ".join(markers)}
    source, fallback = _render_source(svg_path)
    if backend == "cairosvg":
        code = "import sys, cairosvg; cairosvg.svg2pdf(url=sys.argv[1], write_to=sys.argv[2])"
        try:
            proc = subprocess.run([sys.executable, "-c", code, source, pdf_path],
                                  capture_output=True, timeout=tmo)
        except subprocess.TimeoutExpired:
            return {"backend": "cairosvg", "ok": False, "reason": f"render timed out after {round(tmo, 2)}s"}
        ok = proc.returncode == 0 and os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 0
        res = {"backend": "cairosvg", "ok": ok, "font_fallback": fallback, "timeout_seconds": round(tmo, 2)}
        if not ok:
            res["reason"] = (proc.stderr or b"").decode("utf-8", "replace")[-300:] or "cairosvg failed"
        return res
    if backend == "browser":
        exe = find_browser()
        if not exe:
            return {"backend": "browser", "ok": False, "reason": "no browser found"}
        w, h = svg_size(source)
        cmd = [exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
               f"--window-size={w},{h}", f"--print-to-pdf={pdf_path}",
               "file:///" + source.replace("\\", "/")]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=tmo)
        except subprocess.TimeoutExpired:
            return {"backend": "browser", "ok": False, "reason": f"render timed out after {round(tmo, 2)}s"}
        return {"backend": "browser", "ok": os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 0,
                "returncode": proc.returncode, "font_fallback": fallback, "timeout_seconds": round(tmo, 2)}
    return {"backend": backend, "ok": False, "reason": "unknown backend"}


def measure_png(path: str) -> dict:
    try:
        from PIL import Image
    except Exception as exc:
        return {"ok": False, "reason": f"PIL unavailable: {exc}"}
    try:
        with Image.open(path) as im:
            gray = im.convert("L")
            pixels = list(gray.getdata()) if hasattr(gray, "getdata") else []
            ink = sum(1 for p in pixels if p < 245)
            total = len(pixels) or 1
            colors = len(im.convert("RGB").getcolors(maxcolors=200000) or [])
            return {"ok": True, "size": list(im.size), "mode": im.mode,
                    "ink_ratio": round(ink / total, 5), "distinct_colors": colors,
                    "bytes": os.path.getsize(path)}
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


def measure_pdf(path: str, expect_strings: list[str] | None = None) -> dict:
    info = {"ok": False}
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return {"ok": False, "reason": "missing or empty"}
    with open(path, "rb") as fh:
        blob = fh.read()
    info["bytes"] = len(blob)
    info["pages"] = len(re.findall(rb"/Type\s*/Page[^s]", blob)) or len(re.findall(rb"/Type\s*/Page\b", blob))
    info["has_font_objects"] = b"/FontFile2" in blob or b"/FontFile3" in blob or b"/FontFile" in blob
    info["has_image_xobject"] = b"/Subtype /Image" in blob or b"/Subtype/Image" in blob
    text = ""
    exe = shutil.which("pdftotext")
    if exe:
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "o.txt")
            try:
                proc = subprocess.run([exe, path, out], capture_output=True, timeout=60)
                if proc.returncode == 0 and os.path.isfile(out):
                    with open(out, "r", encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
            except Exception as exc:
                info["pdftotext_error"] = f"{type(exc).__name__}: {exc}"
    info["text_check_available"] = bool(exe)
    info["extracted_chars"] = len(text.strip())
    info["text_extractable"] = len(text.strip()) > 0 if exe else None
    if info["pages"] == 0 and text:
        info["pages"] = max(1, text.count("\f") + (0 if text.endswith("\f") else 1))
    if expect_strings:
        norm = re.sub(r"\s+", "", text)
        info["expected_strings"] = expect_strings
        info["strings_found"] = [s for s in expect_strings if re.sub(r"\s+", "", s) in norm]
        info["strings_missing"] = [s for s in expect_strings if s not in info["strings_found"]]
    info["ok"] = info["bytes"] > 1000
    return info


def svg_text(svg_path: str) -> dict:
    try:
        root = ET.parse(svg_path).getroot()
        text = "".join(root.itertext())
        return {"ok": True, "text": text, "chars": len(text.strip())}
    except Exception as exc:
        return {"ok": False, "text": "", "chars": 0, "reason": f"{type(exc).__name__}: {exc}"}


def verify_render(svg_path: str, png_rec: dict | None, pdf_rec: dict | None,
                  expect_labels: list[str] | None) -> dict:
    """Multi-signal verification; never claims "correct render" from one signal."""
    checks = {}
    svg_txt = svg_text(svg_path)
    labels = [s for s in (expect_labels or []) if s]
    checks["svg_text_readable"] = bool(svg_txt.get("ok")) and svg_txt.get("chars", 0) > 0
    if labels:
        # wrapped labels are split over several <text> nodes; compare without whitespace
        joined = re.sub(r"\s+", "", svg_txt.get("text", ""))
        present = lambda s: re.sub(r"\s+", "", s) in joined  # noqa: E731
        checks["svg_labels_present"] = all(present(s) for s in labels)
        checks["svg_labels_missing"] = [s for s in labels if not present(s)]
    else:
        checks["svg_labels_present"] = None
    png_checks = {}
    if png_rec:
        size = png_rec.get("size") or [0, 0]
        png_checks = {
            "png_ok": bool(png_rec.get("ok")),
            "png_min_size": min(size) >= MIN_PNG_EDGE if size else False,
            "png_ink_in_range": 0.0005 < (png_rec.get("ink_ratio") or 0) < MAX_INK_RATIO,
            "png_not_flat": (png_rec.get("distinct_colors") or 0) >= 2,
            "png_bytes": (png_rec.get("bytes") or 0) >= MIN_PNG_BYTES,
        }
    else:
        png_checks = {"png_ok": False}
    checks["png"] = png_checks
    pdf_checks = {}
    if pdf_rec:
        pdf_checks = {
            "pdf_ok": bool(pdf_rec.get("ok")),
            "pdf_has_page": (pdf_rec.get("pages") or 0) >= 1,
            "pdf_text_extractable": (bool(pdf_rec.get("text_extractable"))
                                     if pdf_rec.get("text_check_available", True) else None),
        }
        if labels and pdf_rec.get("strings_missing") is not None:
            pdf_checks["pdf_labels_present"] = not pdf_rec.get("strings_missing")
        else:
            pdf_checks["pdf_labels_present"] = None
    else:
        pdf_checks = {"pdf_ok": False}
    checks["pdf"] = pdf_checks

    png_ok = all(png_checks.get(k, True) for k in ("png_ok", "png_min_size", "png_ink_in_range",
                                                   "png_not_flat", "png_bytes"))
    pdf_ok = all(pdf_checks.get(k, True) in (True, None)
                 for k in ("pdf_ok", "pdf_has_page", "pdf_text_extractable"))
    labels_ok = True
    if labels:
        if checks.get("svg_labels_present") is False:
            labels_ok = False
        if pdf_checks.get("pdf_labels_present") is False and pdf_rec is not None:
            labels_ok = False
    verified = png_ok and labels_ok
    missing = []
    if not png_ok:
        missing.append("png checks failed")
    if labels and checks.get("svg_labels_present") is False:
        missing.append("svg labels missing")
    if pdf_rec is not None and labels and pdf_checks.get("pdf_labels_present") is False:
        missing.append("pdf labels missing")
    if pdf_rec is not None and not pdf_ok:
        missing.append("pdf checks failed")
    return {"checks": checks, "verified": verified, "pdf_ok": pdf_ok, "png_ok": png_ok,
            "labels_expected": labels, "problems": missing}


def export_bundle(svg_path: str, out_dir: str, stem: str, expect_labels: list[str] | None = None,
                  prefer: list[str] | None = None, deadline: float | None = None,
                  timeout: float | None = None) -> dict:
    """Render PNG and PDF with every available backend; keep the first that verifies."""
    prefer = prefer or ["cairosvg", "browser"]
    backends = [b for b in prefer if (b == "cairosvg" and have_cairosvg()) or (b == "browser" and find_browser())]
    unsafe, markers = _svg_unsafe(svg_path)
    if unsafe:
        return {"schema": "sciworkflow/render-report/v1", "svg": svg_path, "status": "partial",
                "reason": "unsafe SVG refused for rendering: " + ", ".join(markers),
                "available_backends": backends, "attempts": [], "png": None, "pdf": None,
                "cross_backend": {"available": False, "reason": "unsafe svg not rendered"},
                "verification": {"verified": False, "problems": ["unsafe svg not rendered"],
                                 "checks": {"safety": False, "markers": markers}},
                "deadline_bounded": deadline is not None}
    report = {"schema": "sciworkflow/render-report/v1", "svg": svg_path,
              "available_backends": backends, "attempts": [], "png": None, "pdf": None,
              "deadline_bounded": deadline is not None}
    if not backends:
        report["status"] = "partial"
        report["reason"] = "no rendering backend available"
        report["verification"] = {"verified": False, "problems": ["no rendering backend available"]}
        report["cross_backend"] = {"available": False, "reason": "no backend"}
        return report
    if deadline is not None and deadline - time.time() <= 0:
        report["status"] = "partial"
        report["reason"] = "budget exhausted before export"
        report["verification"] = {"verified": False, "problems": ["budget exhausted before export"]}
        report["cross_backend"] = {"available": False, "reason": "not attempted"}
        return report
    png_path = os.path.join(out_dir, stem + ".png")
    pdf_path = os.path.join(out_dir, stem + ".pdf")
    for b in backends:
        if deadline is not None and deadline - time.time() <= 0:
            report["attempts"].append({"backend": b, "skipped": "budget exhausted"})
            break
        attempt = {"backend": b, "png": None, "pdf": None}
        try:
            r = render_png(svg_path, png_path, b, scale=2.0, timeout=timeout, deadline=deadline)
            m = measure_png(png_path) if r.get("ok") else {"ok": False, "reason": r.get("reason")}
            png_ok = (m.get("ok") and m.get("ink_ratio", 0) > 0.0005 and
                      min(m.get("size") or [0, 0]) >= MIN_PNG_EDGE and
                      (m.get("bytes") or 0) >= MIN_PNG_BYTES and
                      (m.get("distinct_colors") or 0) >= 2)
            attempt["png"] = {**r, "measure": m, "accepted": bool(png_ok)}
            if png_ok and report["png"] is None:
                report["png"] = {"path": png_path, "backend": b, "sha256": sha256_file(png_path), **m}
        except Exception as exc:
            attempt["png"] = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        try:
            r = render_pdf(svg_path, pdf_path, b, timeout=timeout, deadline=deadline)
            m = measure_pdf(pdf_path, expect_labels) if r.get("ok") else {"ok": False, "reason": r.get("reason")}
            text_ok = (m.get("text_extractable") if m.get("text_check_available", True) else True)
            pdf_ok = bool(m.get("ok") and (m.get("pages") or 0) >= 1 and text_ok)
            attempt["pdf"] = {**r, "measure": m, "accepted": pdf_ok}
            if pdf_ok and report["pdf"] is None:
                report["pdf"] = {"path": pdf_path, "backend": b, "sha256": sha256_file(pdf_path), **m}
        except Exception as exc:
            attempt["pdf"] = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        report["attempts"].append(attempt)
        if report["png"] and report["pdf"]:
            break
    # cross-backend check when a genuinely different second backend exists
    other = [b for b in backends if report["png"] and b != report["png"]["backend"]]
    if report["png"] and other and (deadline is None or deadline - time.time() > 1.0):
        second = other[0]
        with tempfile.TemporaryDirectory() as td:
            alt = os.path.join(td, "alt.png")
            try:
                r = render_png(svg_path, alt, second, scale=2.0, timeout=timeout, deadline=deadline)
                m = measure_png(alt) if r.get("ok") else {"ok": False}
                if m.get("ok"):
                    base = report["png"]["ink_ratio"]
                    alt_ratio = m["ink_ratio"]
                    report["cross_backend"] = {
                        "available": True,
                        "backends": [report["png"]["backend"], second],
                        "ink_ratio": [base, alt_ratio],
                        "relative_difference": round(abs(base - alt_ratio) / max(base, 1e-9), 4),
                        "consistent": abs(base - alt_ratio) / max(base, 1e-9) < 0.35,
                    }
                else:
                    report["cross_backend"] = {"available": True, "backends": [report["png"]["backend"], second],
                                               "error": r.get("reason") or "second render failed"}
            except Exception as exc:
                report["cross_backend"] = {"available": True, "error": f"{type(exc).__name__}: {exc}"}
    else:
        report["cross_backend"] = {"available": False,
                                   "reason": "only one render backend available" if len(backends) < 2
                                   else "no accepted PNG to compare"}
    ver = verify_render(svg_path, report["png"], report["pdf"], expect_labels)
    report["verification"] = ver
    report["status"] = "ok" if (report["png"] and report["pdf"] and ver["verified"] and ver["pdf_ok"]) else "partial"
    if report["status"] != "ok":
        report["reason"] = "; ".join(ver.get("problems") or []) or "export incomplete"
    report["font_fallback"] = bool(any((a.get("png") or {}).get("font_fallback") for a in report["attempts"]))
    if report["font_fallback"]:
        report["font_note"] = ("the source declares no CJK-capable font; a fallback family was applied "
                              "to the rasterisation copy only, the delivered SVG is unchanged")
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Export an SVG to verified PNG and PDF.")
    ap.add_argument("--svg", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--stem", default="figure")
    ap.add_argument("--expect", nargs="*", default=[])
    ap.add_argument("--report")
    args = ap.parse_args(argv)
    rep = export_bundle(args.svg, args.out_dir, args.stem, args.expect)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if rep["status"] == "ok" else 4


if __name__ == "__main__":
    raise SystemExit(main())
