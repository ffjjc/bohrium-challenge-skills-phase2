"""Runtime capability probe.

Everything reported here is measured at run time. Nothing is inferred from the
operating system, from a previous run, or from the topic label of a case.
"""
from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time

RENDERER_CANDIDATES = ("powerpoint_com", "libreoffice", "soffice")


def _module_state(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _binary(name):
    path = shutil.which(name)
    if not path:
        return {"present": False, "path": None}
    return {"present": True, "path": path}


def probe_python():
    return {
        "executable": sys.executable,
        "version": platform.python_version(),
        "modules": {
            "pptx": _module_state("pptx"),
            "pymupdf": _module_state("pymupdf") or _module_state("fitz"),
            "lxml": _module_state("lxml"),
            "PIL": _module_state("PIL"),
            "numpy": _module_state("numpy"),
        },
    }


def probe_binaries():
    return {name: _binary(name) for name in ("soffice", "libreoffice", "pdftotext", "pdftoppm", "libreoffice7")}


def _powerpoint_com():
    """Try a real COM binding; return version string or None."""
    if os.name != "nt":
        return None
    try:
        import win32com.client  # type: ignore
        app = win32com.client.Dispatch("PowerPoint.Application")
        version = str(app.Version)
        app.Quit()
        return version
    except Exception:
        pass
    # pywin32 absent: fall back to a PowerShell one-liner that binds the same COM server.
    if shutil.which("powershell") is None:
        return None
    script = (
        "try{$p=New-Object -ComObject PowerPoint.Application;"
        "Write-Output $p.Version;$p.Quit()}catch{exit 1}"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=90,
        )
        text = (out.stdout or "").strip()
        if out.returncode == 0 and text:
            return text.splitlines()[-1].strip()
    except Exception:
        return None
    return None


def probe_renderer():
    com_version = _powerpoint_com()
    backends = []
    if com_version:
        backends.append({"backend": "powerpoint_com", "available": True, "version": com_version})
    else:
        backends.append({"backend": "powerpoint_com", "available": False, "version": None})
    for name in ("soffice", "libreoffice"):
        found = _binary(name)
        backends.append({"backend": name, "available": found["present"], "version": None, "path": found["path"]})
    usable = [b for b in backends if b["available"]]
    return {"backends": backends, "usable": [b["backend"] for b in usable], "preferred": usable[0]["backend"] if usable else None}


def probe_pdf_tools():
    return {
        "pdftotext": _binary("pdftotext"),
        "pdftoppm": _binary("pdftoppm"),
        "pymupdf": _module_state("pymupdf") or _module_state("fitz"),
    }


def probe_fonts():
    """Count fonts visible to the renderer process, without claiming a font list."""
    try:
        import matplotlib.font_manager as fm  # optional
        names = sorted({f.name for f in fm.fontManager.ttflist})
        return {"count": len(names), "sample": names[:40], "source": "matplotlib font manager"}
    except Exception:
        if os.name == "nt":
            d = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
            try:
                n = len([f for f in os.listdir(d) if f.lower().endswith((".ttf", ".ttc", ".otf"))])
                return {"count": n, "sample": [], "source": "font directory listing"}
            except OSError:
                pass
        return {"count": None, "sample": [], "source": "unavailable"}


def probe(paths):
    t0 = time.time()
    info = {
        "schema": "scislideguard/runtime-probe/v1",
        "platform": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
        "python": probe_python(),
        "binaries": probe_binaries(),
        "renderer": probe_renderer(),
        "pdf_tools": probe_pdf_tools(),
        "fonts": probe_fonts(),
        "paths": {},
        "capabilities": {},
    }
    for label, p in (paths or {}).items():
        if not p:
            continue
        p = os.path.abspath(p)
        info["paths"][label] = {
            "path": p,
            "exists": os.path.exists(p),
            "readable": os.access(p, os.R_OK) if os.path.exists(p) else False,
            "writable": os.access(os.path.dirname(p) or ".", os.W_OK),
            "bytes": os.path.getsize(p) if os.path.exists(p) and os.path.isfile(p) else None,
        }
    caps = info["capabilities"]
    caps["can_generate_pptx"] = info["python"]["modules"]["pptx"]
    caps["can_read_pdf"] = bool(info["pdf_tools"]["pymupdf"] or info["pdf_tools"]["pdftotext"]["present"])
    caps["can_render_slides"] = info["renderer"]["preferred"] is not None
    caps["render_backend"] = info["renderer"]["preferred"]
    caps["degraded"] = [k for k, v in caps.items() if k.startswith("can_") and v is False]
    info["probe_seconds"] = round(time.time() - t0, 3)
    return info


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="Probe runtime capabilities.")
    ap.add_argument("--out", default=None)
    ap.add_argument("--paths", nargs="*", default=[])
    args = ap.parse_args(argv)
    paths = {"path_%d" % i: p for i, p in enumerate(args.paths)}
    info = probe(paths)
    text = json.dumps(info, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
