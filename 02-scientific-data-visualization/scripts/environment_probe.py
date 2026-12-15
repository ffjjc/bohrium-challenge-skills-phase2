"""Runtime capability and font probing.

Local capability and the official evaluation container are reported
separately: nothing here may be used as evidence about the official image.
"""
from __future__ import annotations

import importlib
import json
import os
import platform
import shutil
import sys

import text_coverage

TEXT_SAMPLES = {
    "cjk": "中文字体",
    "micro": "µ",
    "minus": "\u2212",
    "greek": "αβγδ",
    "super_sub": "m²CO₂",
    "math": "±≥≤×÷",
}

MODULES = ["numpy", "pandas", "matplotlib", "scipy", "seaborn", "openpyxl",
           "PIL", "cairosvg", "fitz", "lxml"]


def module_versions():
    out = {}
    for name in MODULES:
        try:
            mod = importlib.import_module(name)
            out[name] = getattr(mod, "__version__", "unknown")
        except Exception:
            out[name] = None
    return out


def _font_paths():
    try:
        from matplotlib import font_manager
    except Exception:
        return []
    return list(font_manager.fontManager.ttflist)


def font_coverage():
    """Which font families can render the sample characters."""
    try:
        from matplotlib import font_manager
        from matplotlib import ft2font
    except Exception:
        return {"available": False}
    families = {}
    for entry in font_manager.fontManager.ttflist:
        families.setdefault(entry.name, entry.fname)
    result = {}
    for name, path in sorted(families.items()):
        try:
            face = ft2font.FT2Font(path)
            cmap = face.get_charmap()
        except Exception:
            continue
        cov = {}
        for key, chars in TEXT_SAMPLES.items():
            miss = [c for c in chars if ord(c) not in cmap]
            cov[key] = {"missing": miss, "complete": not miss}
        result[name] = cov
    return {"available": True, "n_families": len(result), "coverage": result}


def best_cjk_font(cov):
    if not cov.get("available"):
        return None
    candidates = []
    for name, c in cov["coverage"].items():
        if c["cjk"]["complete"] and c["micro"]["complete"] and c["minus"]["complete"]:
            candidates.append(name)
    preference = ["Microsoft YaHei", "SimHei", "SimSun", "DengXian",
                  "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei"]
    for p in preference:
        if p in candidates:
            return p
    return candidates[0] if candidates else None


def renderers():
    out = {
        "poppler_pdftoppm": shutil.which("pdftoppm"),
        "poppler_pdftotext": shutil.which("pdftotext"),
        "matplotlib_backends": None,
        "bitmap_check": None,
    }
    try:
        import matplotlib
        out["matplotlib_backends"] = sorted(set(matplotlib.rcsetup.all_backends))
    except Exception:
        pass
    try:
        from PIL import Image  # noqa: F401
        out["bitmap_check"] = "PIL"
    except Exception:
        out["bitmap_check"] = None
    return out


def probe(official=False):
    """official=True is never set locally; kept so the caller can mark NOT_RUN."""
    cov = font_coverage()
    # the same measurement the renderer uses, on a mixed sample: which family the
    # stack would pick and which characters would still be missing
    sample = [{"role": "category", "text": "中文分类 μ − ² Å"},
              {"role": "ylabel", "text": "Mass (mg)"}]
    stack = text_coverage.resolve_stack(
        text_coverage.codepoint_map(sample).keys())
    checked = text_coverage.check_texts(sample, stack.get("stack") or [])
    data = {
        "probe_version": "1.1",
        "environment": "official_container" if official else "local_development_host",
        "official_container_probe": "NOT_RUN" if not official else "executed",
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "modules": module_versions(),
        "renderers": renderers(),
        "fonts": {
            "n_families": cov.get("n_families"),
            "best_cjk_family": best_cjk_font(cov),
            "cjk_available": bool(best_cjk_font(cov)),
            "sample_chars": TEXT_SAMPLES,
            "resolved_stack": stack.get("stack"),
            "coverage_engine": stack.get("engine"),
            "coverage_verified": stack.get("verified"),
            "missing_for_sample": checked.get("missing_chars"),
        },
    }
    data["degraded_mode"] = {
        "without_pandas": data["modules"]["pandas"] is None,
        "without_matplotlib": data["modules"]["matplotlib"] is None,
        "svg_writer_only": data["modules"]["matplotlib"] is None,
    }
    return data


def write_probe(path):
    data = probe()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return data
