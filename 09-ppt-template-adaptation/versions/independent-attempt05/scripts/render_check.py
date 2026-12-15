"""Real rendering and inspection.

The Skill never claims a preview it did not produce. Renderers are probed in order of
preference, every attempt is recorded with its outcome, and a missing renderer yields
BLOCKED rather than a fabricated image.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from typing import Dict, List, Optional

PROBE_TIMEOUT = 8
RENDER_TIMEOUT = 240


def _run(cmd: List[str], timeout: int, cwd: Optional[str] = None) -> Dict[str, object]:
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=cwd)
        return {"cmd": cmd, "returncode": proc.returncode,
                "stdout": proc.stdout.decode("utf-8", "replace")[:600],
                "stderr": proc.stderr.decode("utf-8", "replace")[:600],
                "seconds": round(time.monotonic() - started, 2)}
    except subprocess.TimeoutExpired:
        return {"cmd": cmd, "returncode": None, "error": "timeout", "seconds": timeout}
    except FileNotFoundError as exc:
        return {"cmd": cmd, "returncode": None, "error": str(exc)}


def probe() -> List[Dict[str, object]]:
    found = []
    for name in ("office-renderer", "soffice", "libreoffice", "pdftoppm", "pdftotext", "pdffonts"):
        path = shutil.which(name) or shutil.which(name + ".exe")
        entry = {"name": name, "path": path, "available": bool(path)}
        if path:
            entry["probe"] = _run([path, "--version"], PROBE_TIMEOUT)
            if entry["probe"].get("returncode") not in (0,):
                entry["probe_help"] = _run([path, "--help"], PROBE_TIMEOUT)
        found.append(entry)
    return found


def render_soffice(pptx: str, pdf: str, timeout: int = RENDER_TIMEOUT) -> Dict[str, object]:
    exe = shutil.which("soffice") or shutil.which("libreoffice") or shutil.which("soffice.exe")
    if not exe:
        return {"renderer": "soffice", "status": "unavailable"}
    outdir = tempfile.mkdtemp(prefix="acadtpl-soffice-")
    profile = tempfile.mkdtemp(prefix="acadtpl-profile-")
    cmd = [exe, "--headless", "--norestore", "--nolockcheck",
           "-env:UserInstallation=file://%s" % profile.replace("\\", "/"),
           "--convert-to", "pdf", "--outdir", outdir, pptx]
    result = _run(cmd, timeout)
    produced = os.path.join(outdir, os.path.splitext(os.path.basename(pptx))[0] + ".pdf")
    if result.get("returncode") == 0 and os.path.exists(produced):
        shutil.copyfile(produced, pdf)
        return {"renderer": "soffice", "status": "ok", "version": _version(exe), "run": result}
    return {"renderer": "soffice", "status": "failed", "run": result}


def _version(exe: str) -> Optional[str]:
    info = _run([exe, "--version"], PROBE_TIMEOUT)
    text = (info.get("stdout") or "") + (info.get("stderr") or "")
    return text.strip().splitlines()[0] if text.strip() else None


COM_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$app = $null
try {
  $app = New-Object -ComObject PowerPoint.Application
  $pres = $app.Presentations.Open('__PPTX__', $true, $false, $false)
  $count = $pres.Slides.Count
  $pres.SaveAs('__PDF__', 32)
  $pres.Close()
  Write-Output "SLIDES=$count"
} finally {
  if ($app) { $app.Quit() }
}
"""


def render_com(pptx: str, pdf: str, attempts: int = 2, timeout: int = RENDER_TIMEOUT) -> Dict[str, object]:
    if os.name != "nt":
        return {"renderer": "powerpoint-com", "status": "unavailable",
                "reason": "not a Windows host"}
    script = (COM_SCRIPT.replace("__PPTX__", pptx.replace("'", "''"))
              .replace("__PDF__", pdf.replace("'", "''")))
    log = []
    for attempt in range(1, attempts + 1):
        handle = tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False,
                                            encoding="utf-8-sig")
        handle.write(script)
        handle.close()
        try:
            result = _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                           "-File", handle.name], timeout)
        finally:
            os.unlink(handle.name)
        log.append(result)
        if result.get("returncode") == 0 and os.path.exists(pdf):
            return {"renderer": "powerpoint-com", "status": "ok",
                    "slides_reported": _slides_reported(result.get("stdout") or ""),
                    "attempts": attempt, "log": log}
        time.sleep(3)
    return {"renderer": "powerpoint-com", "status": "failed", "log": log}


def _slides_reported(stdout: str) -> Optional[int]:
    for line in stdout.splitlines():
        if line.startswith("SLIDES="):
            try:
                return int(line.split("=", 1)[1])
            except ValueError:
                return None
    return None


def remaining_budget(timeout: float, deadline: Optional[float]) -> float:
    """Never let a child process outlive the run's global deadline."""
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    return max(0.5, min(timeout, left))


def rasterize(pdf: str, outdir: str, dpi: int = 110, timeout: float = 300) -> Dict[str, object]:
    exe = shutil.which("pdftoppm") or shutil.which("pdftoppm.exe")
    if not exe:
        return {"status": "unavailable", "reason": "pdftoppm not found"}
    os.makedirs(outdir, exist_ok=True)
    prefix = os.path.join(outdir, "page")
    result = _run([exe, "-r", str(dpi), "-png", pdf, prefix], max(1, int(timeout)))
    pages = sorted(f for f in os.listdir(outdir) if f.startswith("page") and f.endswith(".png"))
    return {"status": "ok" if result.get("returncode") == 0 else "failed",
            "tool": exe, "pages": len(pages), "files": pages, "run": result}


def pdf_page_text(pdf: str, timeout: float = 120) -> Dict[str, object]:
    exe = shutil.which("pdftotext") or shutil.which("pdftotext.exe")
    if not exe:
        return {"status": "unavailable"}
    handle, out = tempfile.mkstemp(suffix=".txt")
    os.close(handle)
    try:
        result = _run([exe, "-layout", pdf, out], max(1, int(timeout)))
        if result.get("returncode") != 0:
            return {"status": "failed", "run": result}
        text = open(out, "r", encoding="utf-8", errors="replace").read()
        pages = [p.strip() for p in text.split("\f")]
        if pages and not pages[-1]:
            pages = pages[:-1]
        return {"status": "ok", "pages": len(pages),
                "chars": [len(p) for p in pages],
                "empty_pages": [i + 1 for i, p in enumerate(pages) if len(p) < 10]}
    finally:
        os.unlink(out)


def pdf_fonts(pdf: str, timeout: float = 60) -> Dict[str, object]:
    exe = shutil.which("pdffonts") or shutil.which("pdffonts.exe")
    if not exe:
        return {"status": "unavailable"}
    result = _run([exe, pdf], max(1, int(timeout)))
    if result.get("returncode") != 0:
        return {"status": "failed", "run": result}
    lines = [l for l in (result.get("stdout") or "").splitlines()[2:] if l.strip()]
    names = []
    for line in lines:
        names.append(line.split()[0])
    return {"status": "ok", "fonts": sorted(set(names)), "count": len(set(names))}


def render(deck: str, outdir: str, dpi: int = 110, prefer: Optional[str] = None,
           deadline: Optional[float] = None, expected_pages: Optional[int] = None,
           min_budget: float = 5.0) -> Dict[str, object]:
    os.makedirs(outdir, exist_ok=True)
    if not deck or not os.path.exists(deck):
        return {"deck": deck, "deck_sha256": None, "backends": [],
                "renderer": None, "status": "failed",
                "reason": "deck file not found; nothing was rendered"}
    pdf = os.path.join(outdir, "rendered.pdf")
    preview_dir = os.path.join(outdir, "previews")
    # a previous run's PDF or PNGs must never be reused as this round's evidence
    if os.path.exists(pdf):
        os.remove(pdf)
    if os.path.isdir(preview_dir):
        shutil.rmtree(preview_dir, ignore_errors=True)
    attempts = []
    result = None
    reasons = []
    order = [prefer] if prefer else ["office-renderer", "soffice", "com"]
    if deadline is not None and deadline - time.monotonic() < min_budget:
        return {"deck": deck, "deck_sha256": hashlib.sha256(open(deck, "rb").read()).hexdigest().upper(),
                "backends": attempts, "renderer": None, "status": "blocked",
                "reasons": ["budget_exhausted_before_render"],
                "reason": "remaining budget below %.1fs" % min_budget}
    for backend in order:
        if backend == "office-renderer":
            exe = shutil.which("office-renderer")
            attempts.append({"backend": "office-renderer",
                             "status": "present_but_interface_unknown" if exe else "unavailable"})
            if exe:
                attempts[-1]["note"] = ("binary exists; invocation contract unknown, "
                                        "no guessed command is executed")
        elif backend == "soffice":
            attempt = render_soffice(deck, pdf, timeout=remaining_budget(RENDER_TIMEOUT, deadline))
            attempts.append(attempt)
            if attempt.get("status") == "ok":
                result = attempt
                break
        elif backend == "com":
            attempt = render_com(deck, pdf, timeout=remaining_budget(RENDER_TIMEOUT, deadline))
            attempts.append(attempt)
            if attempt.get("status") == "ok":
                result = attempt
                break
    report = {
        "deck": deck,
        "deck_sha256": hashlib.sha256(open(deck, "rb").read()).hexdigest().upper(),
        "backends": attempts,
        "renderer": result.get("renderer") if result else None,
        "status": "ok" if result else "blocked",
        "reasons": reasons,
    }
    if result:
        report["pdf"] = pdf
        report["pdf_bytes"] = os.path.getsize(pdf)
        report["pdf_sha256"] = hashlib.sha256(open(pdf, "rb").read()).hexdigest().upper()
        raster = rasterize(pdf, preview_dir, dpi=dpi,
                           timeout=remaining_budget(300, deadline))
        report["previews"] = raster
        report["text"] = pdf_page_text(pdf, timeout=remaining_budget(120, deadline))
        report["fonts"] = pdf_fonts(pdf, timeout=remaining_budget(60, deadline))
        if raster.get("status") != "ok":
            report["status"] = "degraded"
            reasons.append("previews_%s" % raster.get("status"))
        else:
            pages = raster.get("pages") or 0
            if pages == 0:
                report["status"] = "degraded"
                reasons.append("no_preview_pages")
            if report["text"].get("pages") and pages != report["text"]["pages"]:
                report["page_count_mismatch"] = {"pdf_text_pages": report["text"]["pages"],
                                                 "png_pages": pages}
                report["status"] = "degraded"
                reasons.append("preview_page_count_mismatch")
            if expected_pages is not None and pages != expected_pages:
                report["expected_pages"] = expected_pages
                report["status"] = "degraded"
                reasons.append("expected_page_count_mismatch")
        if report["text"].get("status") not in ("ok", "unavailable"):
            report["status"] = "degraded"
            reasons.append("pdf_text_%s" % report["text"].get("status"))
    return report


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Render a deck and inspect the result")
    parser.add_argument("--deck", required=True)
    parser.add_argument("--outdir", required=True)
    parser.add_argument("--dpi", type=int, default=110)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--expected-pages", type=int)
    args = parser.parse_args(argv)
    if args.probe:
        print(json.dumps(probe(), ensure_ascii=False, indent=2))
        return 0
    report = render(args.deck, args.outdir, args.dpi,
                    expected_pages=getattr(args, "expected_pages", None))
    with open(os.path.join(args.outdir, "render_report.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(json.dumps({"status": report["status"], "renderer": report.get("renderer"),
                      "pdf_pages": (report.get("text") or {}).get("pages"),
                      "reasons": report.get("reasons")}, ensure_ascii=False))
    return 0 if report["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
