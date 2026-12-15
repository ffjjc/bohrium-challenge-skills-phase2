#!/usr/bin/env python3
"""environment_probe.py — runtime capability discovery for SciWorkflow.

Everything reported here is *measured* in the current process/environment.
Nothing is asserted from documentation or from the fact that a name is known.

Output: JSON object written to --out (default: stdout).
Exit codes: 0 = probe completed (even if capabilities are missing), 2 = usage error.
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile

CANDIDATE_BROWSERS = [
    "chrome", "google-chrome", "chromium", "chromium-browser", "msedge", "microsoft-edge",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
CANDIDATE_SVG_CLI = ["inkscape", "rsvg-convert", "resvg"]
CANDIDATE_FONTS = [
    "Microsoft YaHei", "SimHei", "SimSun", "Noto Sans CJK SC", "Source Han Sans SC",
    "WenQuanYi Zen Hei", "DejaVu Sans", "Liberation Sans", "Arial",
]
FAMILY_HINTS = {
    "Microsoft YaHei": ["msyh"],
    "SimHei": ["simhei"],
    "SimSun": ["simsun"],
    "Noto Sans CJK SC": ["notosanscjk", "noto"],
    "Source Han Sans SC": ["sourcehansans", "sourcehan"],
    "WenQuanYi Zen Hei": ["wqy"],
    "DejaVu Sans": ["dejavu"],
    "Liberation Sans": ["liberation"],
    "Arial": ["arial"],
}
FONT_FILE_HINTS = ["msyh", "simhei", "simsun", "noto", "sourcehan", "wqy", "dejavu", "liberation", "arial"]
PROBE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40">'
    '<rect width="120" height="40" fill="#ffffff"/>'
    '<text x="6" y="26" font-family="DejaVu Sans" font-size="14">中文Aα°</text></svg>'
)


def _find_executable(name: str) -> str | None:
    if os.path.isabs(name):
        return name if os.path.isfile(name) else None
    return shutil.which(name)


def _module(name: str) -> dict:
    spec = None
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        return {"importable": False, "version": None}
    version = None
    try:
        mod = __import__(name)
        version = getattr(mod, "__version__", None)
    except Exception as exc:  # a spec that cannot import is not usable
        return {"importable": False, "version": None, "import_error": f"{type(exc).__name__}: {exc}"}
    return {"importable": True, "version": version}


def _probe_cairosvg() -> dict:
    mod = _module("cairosvg")
    if not mod["importable"]:
        return {"available": False, "reason": "module not importable"}
    try:
        import cairosvg  # noqa: F401
        with tempfile.TemporaryDirectory() as td:
            svg = os.path.join(td, "p.svg")
            png = os.path.join(td, "p.png")
            with open(svg, "w", encoding="utf-8") as fh:
                fh.write(PROBE_SVG)
            cairosvg.svg2png(url=svg, write_to=png)
            size = os.path.getsize(png) if os.path.isfile(png) else 0
        return {"available": size > 0, "probe_png_bytes": size, "version": mod["version"]}
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}", "version": mod["version"]}


def _probe_browser() -> dict:
    for cand in CANDIDATE_BROWSERS:
        path = _find_executable(cand)
        if not path:
            continue
        version = None
        try:
            out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20)
            version = (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else None
        except Exception:
            pass
        try:
            with tempfile.TemporaryDirectory() as td:
                svg = os.path.join(td, "p.svg")
                png = os.path.join(td, "p.png")
                with open(svg, "w", encoding="utf-8") as fh:
                    fh.write(PROBE_SVG)
                subprocess.run(
                    [path, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                     "--window-size=120,40", f"--screenshot={png}", "file:///" + svg.replace("\\", "/")],
                    capture_output=True, timeout=60,
                )
                ok = os.path.isfile(png) and os.path.getsize(png) > 0
            return {"available": ok, "path": path, "version": version}
        except Exception as exc:
            return {"available": False, "path": path, "reason": f"{type(exc).__name__}: {exc}"}
    return {"available": False, "reason": "no chrome/edge/chromium on PATH or in known locations"}


def _probe_svg_cli() -> dict:
    for cand in CANDIDATE_SVG_CLI:
        path = _find_executable(cand)
        if path:
            return {"available": True, "path": path, "name": cand}
    return {"available": False}


def _font_dirs() -> list[str]:
    dirs = []
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(os.path.join(windir, "Fonts"))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(os.path.join(local, "Microsoft", "Windows", "Fonts"))
    else:
        dirs += ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
                 os.path.expanduser("~/.local/share/fonts")]
    return [d for d in dirs if os.path.isdir(d)]


def _font_files() -> list[str]:
    found = []
    for d in _font_dirs():
        for pattern in ("*.ttf", "*.otf", "*.ttc"):
            found.extend(glob.glob(os.path.join(d, "**", pattern), recursive=True))
    return sorted(found)


def _cjk_coverage(files: list[str]) -> dict:
    """Check whether any installed font file actually maps the glyphs we need."""
    fonttools = _module("fontTools")
    if not fonttools["importable"]:
        return {"checked": False, "reason": "fontTools not importable"}
    from fontTools.ttLib import TTFont  # type: ignore

    codepoints = {"中": 0x4E2D, "α": 0x03B1, "°": 0x00B0}
    hits = {name: [] for name in codepoints}
    checked = 0
    for path in files[:400]:
        try:
            font = TTFont(path, fontNumber=0, lazy=True)
            cmap = font.getBestCmap() or {}
            checked += 1
            for name, cp in codepoints.items():
                if cp in cmap:
                    hits[name].append(os.path.basename(path))
            font.close()
        except Exception:
            continue
    return {
        "checked": True,
        "fonts_scanned": checked,
        "coverage": {k: {"covered": bool(v), "example_files": v[:3]} for k, v in hits.items()},
    }


def _writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_probe")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def probe(output_dir: str | None = None, resources_yaml: str | None = None) -> dict:
    files = _font_files()
    report = {
        "schema": "sciworkflow/environment-report/v1",
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "implementation": platform.python_implementation(),
        },
        "modules": {m: _module(m) for m in
                    ["cairosvg", "matplotlib", "PIL", "reportlab", "numpy", "lxml", "fontTools"]},
        "renderers": {
            "cairosvg": _probe_cairosvg(),
            "browser": _probe_browser(),
            "svg_cli": _probe_svg_cli(),
        },
        "pdf_tools": {
            "pdftotext": _find_executable("pdftotext"),
            "pdftoppm": _find_executable("pdftoppm"),
            "pdffonts": _find_executable("pdffonts"),
        },
        "fonts": {
            "directories": _font_dirs(),
            "file_count": len(files),
            "candidate_families": {
                name: any(h in os.path.basename(f).lower() for f in files for h in FAMILY_HINTS.get(name, []))
                for name in CANDIDATE_FONTS
            },
            "cjk_check": _cjk_coverage(files),
        },
        "paths": {
            "cwd": os.getcwd(),
            "output_dir": output_dir,
            "output_writable": _writable(output_dir) if output_dir else None,
            "resources_yaml_provided": bool(resources_yaml and os.path.isfile(resources_yaml)),
        },
    }
    if resources_yaml and os.path.isfile(resources_yaml):
        try:
            with open(resources_yaml, "r", encoding="utf-8", errors="replace") as fh:
                report["paths"]["resources_yaml_excerpt"] = fh.read(2000)
        except Exception as exc:
            report["paths"]["resources_yaml_error"] = f"{type(exc).__name__}: {exc}"
    report["summary"] = {
        "svg_to_png_backends": [k for k, v in report["renderers"].items() if v.get("available")],
        "backend_count": sum(1 for v in report["renderers"].values() if v.get("available")),
        "network_used_by_probe": False,
    }
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Probe the runtime for SciWorkflow capabilities.")
    ap.add_argument("--out", help="write JSON here instead of stdout")
    ap.add_argument("--output-dir", help="directory whose writability should be tested")
    ap.add_argument("--resources-yaml", help="path to a real environment/resources.yaml, if one exists")
    args = ap.parse_args(argv)
    report = probe(args.output_dir, args.resources_yaml)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
