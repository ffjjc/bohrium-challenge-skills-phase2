"""Text inventory and glyph coverage.

The figure is only correct if the characters that carry meaning reach the page as
glyphs. A renderer that silently substitutes a box does not fail: matplotlib only
emits a warning, and a PNG of empty rectangles looks like a finished figure. So
this module answers three questions before and after rendering:

1. which strings will actually be drawn (not just the panel titles);
2. which of their code points the fonts on this machine can draw;
3. which code points the renderer says it could not draw.

Coverage is measured on the font files themselves (FT2Font character maps), never
inferred from a family name. When matplotlib is unavailable the coverage question
is left UNVERIFIED instead of guessed.
"""
from __future__ import annotations

import unicodedata

# ---------------------------------------------------------------- text sources

# role -> (critical, description). A critical string carries data or a unit: if a
# glyph is missing there, the figure no longer says what the data say.
ROLES = {
    "title": (False, "panel title"),
    "xlabel": (True, "x axis label"),
    "ylabel": (True, "y axis label"),
    "category": (True, "category tick label"),
    "xtick": (False, "numeric x axis position label"),
    "series": (True, "series / legend entry"),
    "legend_title": (False, "legend title"),
    "annotation": (True, "annotation text"),
    "pie": (True, "pie sector label"),
    "heat_row": (True, "heatmap row label"),
    "heat_col": (True, "heatmap column label"),
    "colorbar": (True, "colour scale label"),
    "unit": (True, "unit string"),
    "panel_id": (False, "panel identifier"),
    "custom_text": (True, "custom drawn text"),
    "error_text": (True, "error bar description"),
    "case_id": (False, "case identifier used as a drawn label"),
}

CANDIDATE_FAMILIES = (
    "DejaVu Sans",
    "Microsoft YaHei",
    "SimHei",
    "SimSun",
    "DengXian",
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "Source Han Sans SC",
    "WenQuanYi Zen Hei",
    "WenQuanYi Micro Hei",
    "Arial Unicode MS",
    "PingFang SC",
    "Heiti SC",
    "STHeiti",
    "Liberation Sans",
    "Arial",
    "Times New Roman",
    "Adobe Heiti Std",
    "Adobe Song Std",
)


def _add(out, role, value):
    if isinstance(value, str) and value.strip():
        out.append({"role": role, "text": value})


LEGEND_MARKS = {"bar", "grouped_bar", "stacked_bar", "line", "scatter", "errorbar"}


def _draws_series_labels(spec):
    """Series names reach the page only when a panel draws a legend.

    A single-series panel has no legend, so its series name is not drawn anywhere
    and must not be demanded by the text check.
    """
    drawn = set()
    for panel in (spec.get("panels") or []):
        if panel.get("mark") not in LEGEND_MARKS:
            continue
        if panel.get("legend", True) is False:
            continue
        ids = panel.get("series") or []
        if len(ids) > 1:
            drawn.update(ids)
    return drawn


def collect_texts(spec, dataspec=None):
    """Every string the renderer is expected to draw, with its role."""
    out = []
    dataspec = dataspec or {}
    label_series = _draws_series_labels(spec)
    for panel in (spec.get("panels") or []):
        for key in ("title", "xlabel", "ylabel", "legend_title", "colorbar_label",
                    "note", "annotation", "error_label"):
            _add(out, "title" if key == "title" else
                 ("xlabel" if key == "xlabel" else
                  ("ylabel" if key == "ylabel" else
                   ("legend_title" if key == "legend_title" else
                    ("colorbar" if key == "colorbar_label" else
                     ("error_text" if key == "error_label" else "annotation"))))), panel.get(key))
        _add(out, "panel_id", panel.get("panel_id"))
        for t in (panel.get("texts") or []):
            if isinstance(t, dict):
                _add(out, "custom_text", t.get("text"))
            else:
                _add(out, "custom_text", t)
        for a in (panel.get("annotations") or []):
            if isinstance(a, dict):
                _add(out, "annotation", a.get("text") or a.get("label"))
        for lab in (panel.get("category_labels") or []):
            _add(out, "category", lab)
        if isinstance(panel.get("legend"), dict):
            for v in (panel["legend"].get("labels") or []):
                _add(out, "series", v)
    # A categorical axis draws every category as a tick label, so each category
    # string must be on the page. A numeric (or datetime) x axis is continuous:
    # the renderer places round tick values of its own and the data positions are
    # not required to appear as text. Their glyphs are still collected for the
    # font stack and still covered when drawn on the page; they are simply not
    # demanded by name.
    x_kind = str((dataspec.get("x") or {}).get("kind") or "").lower()
    cat_role = "xtick" if x_kind in ("numeric", "datetime") else "category"
    for cat in (dataspec.get("categories") or []):
        _add(out, cat_role, cat)
    for series in (dataspec.get("series") or []):
        sid = series.get("series_id")
        if sid in label_series:
            _add(out, "series", series.get("label") or sid)
    matrix = dataspec.get("matrix") or {}
    for v in (matrix.get("row_labels") or []):
        _add(out, "heat_row", v)
    for v in (matrix.get("col_labels") or []):
        _add(out, "heat_col", v)
    for u in (dataspec.get("units") or []):
        # a unit reaches the page inside an axis label or a legend entry, both of
        # which are collected above; it is not drawn as its own string
        _ = u
    seen, uniq = set(), []
    for item in out:
        key = (item["role"], item["text"])
        if key not in seen:
            seen.add(key)
            uniq.append(item)
    return uniq


def codepoint_map(texts):
    """code point -> {'char': c, 'roles': [...], 'critical': bool}."""
    out = {}
    for item in texts:
        crit = ROLES.get(item["role"], (True, ""))[0]
        for ch in item["text"]:
            if ch in ("\n", "\r", "\t"):
                continue
            cp = ord(ch)
            slot = out.setdefault(cp, {"char": ch, "roles": [], "critical": False})
            if item["role"] not in slot["roles"]:
                slot["roles"].append(item["role"])
            slot["critical"] = slot["critical"] or crit
    return out


# ------------------------------------------------------------------ font data

def _font_families():
    """family name -> file path, from matplotlib's font manager."""
    try:
        from matplotlib import font_manager
    except Exception:
        return _families_from_font_dirs()
    fams = {}
    for entry in font_manager.fontManager.ttflist:
        fams.setdefault(entry.name, entry.fname)
    return fams or _families_from_font_dirs()


def _drive_of(path):
    import os
    try:
        return os.path.splitdrive(os.path.abspath(path))[0]
    except Exception:
        return ""


def _font_dirs():
    """Font directories by platform, discovered at run time (no fixed paths)."""
    import glob
    import os
    import sys
    dirs = []
    if sys.platform.startswith("win"):
        # the drive that actually holds a Windows directory, found without reading
        # any environment variable and without a hard-coded C:
        seen = []
        for drive in (_drive_of(sys.executable), _drive_of(sys.base_prefix)):
            if drive and drive not in seen:
                seen.append(drive)
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
            cand = letter + ":"
            if cand not in seen:
                seen.append(cand)
        for drive in seen:
            path = os.path.join(drive + os.sep, "Windows", "Fonts")
            if os.path.isdir(path):
                dirs.append(path)
                break
    elif sys.platform == "darwin":
        dirs += ["/System/Library/Fonts", "/Library/Fonts",
                 os.path.expanduser("~/Library/Fonts")]
    else:
        dirs += ["/usr/share/fonts", "/usr/local/share/fonts", "/usr/share/X11/fonts",
                 os.path.expanduser("~/.fonts"),
                 os.path.expanduser("~/.local/share/fonts")]
    files = []
    for d in dirs:
        for pat in ("**/*.ttf", "**/*.otf", "**/*.ttc"):
            files.extend(sorted(glob.glob(os.path.join(d, pat), recursive=True)))
    return dirs, files


def _families_from_font_dirs():
    """Fallback index built from the font files themselves via Pillow."""
    try:
        from PIL import ImageFont
    except Exception:
        return {}
    _dirs, files = _font_dirs()
    fams = {}
    for path in files:
        try:
            face = ImageFont.truetype(path, 12)
            family = face.getname()[0]
        except Exception:
            continue
        if family:
            fams.setdefault(family, path)
    return fams


def _charmap(path):
    try:
        from matplotlib import ft2font
        face = ft2font.FT2Font(path)
        return set(face.get_charmap())
    except Exception:
        return None


def _pil_coverage(path, need):
    """Coverage measured with Pillow: an empty mask means the glyph is absent."""
    try:
        from PIL import ImageFont
    except Exception:
        return None
    try:
        font = ImageFont.truetype(path, 18)
    except Exception:
        return None
    covered = set()
    for cp in need:
        ch = chr(cp)
        if ch in (" ", "\n", "\r", "\t"):
            covered.add(cp)
            continue
        try:
            mask = font.getmask(ch)
            box = mask.getbbox() if hasattr(mask, "getbbox") else None
        except Exception:
            continue
        if box:
            covered.add(cp)
    return covered


PLACEHOLDER_FAMILIES = ("last resort high-efficiency", "lastresort", "last resort")

# codepoints from blocks no real typeface covers together; a "family" that has all
# of them is a placeholder font that draws one empty box for every request
_SPREAD = (0x41, 0x3B1, 0x4E2D, 0x5B57, 0xAC00, 0x10300, 0x1D400, 0x20000,
           0x2A6D4, 0xE0100, 0x10FFFD)

_PLACEHOLDER_SEEN = []


def _is_placeholder(name, path):
    """A last-resort font would make an undrawable character look drawable."""
    if name.strip().lower() in PLACEHOLDER_FAMILIES:
        return True
    cmap = _charmap(path)
    if cmap is None:
        return False
    return all(cp in cmap for cp in _SPREAD)


def family_coverage(codepoints):
    """family -> set of code points it can draw, measured on the font files."""
    fams = _font_families()
    if not fams:
        return {}
    need = set(codepoints)
    del _PLACEHOLDER_SEEN[:]
    out = {}
    for name, path in fams.items():
        if _is_placeholder(name, path):
            _PLACEHOLDER_SEEN.append(name)
            continue
        cmap = _charmap(path)
        if cmap is not None:
            out[name] = {cp for cp in need if cp in cmap}
            continue
        cov = _pil_coverage(path, need)
        if cov is not None:
            out[name] = cov
    return out


def placeholder_families():
    """Families excluded from coverage measurement in the last call."""
    return sorted(set(_PLACEHOLDER_SEEN))


def font_path_for(family):
    """File path for a family name, or None. No path is ever hard-coded."""
    if not family:
        return None
    return _font_families().get(family)


def resolve_stack(required, requested=None):
    """Build a font stack that covers `required`, measured family by family.

    Returns the stack, the code points still uncovered, and the families that were
    measured -- so a caller can tell "covered" from "not checked".
    """
    required = set(required)
    cov = family_coverage(required)
    if not cov:
        return {
            "engine": "none",
            "stack": [requested] if requested and requested != "auto" else ["sans-serif"],
            "uncovered": sorted(required),
            "uncovered_chars": "".join(chr(cp) for cp in sorted(required)),
            "measured_families": 0,
            "per_family": {},
            "verified": False,
            "reason": "no font metrics engine is available; coverage cannot be measured",
        }
    per_family = {k: len(v) for k, v in cov.items()}
    order = []
    if requested and requested != "auto" and requested in cov:
        order.append(requested)
    for fam in CANDIDATE_FAMILIES:
        if fam in cov and fam not in order:
            order.append(fam)
    # greedy cover: each step takes the family that adds the most code points
    stack, remain = [], set(required)
    while remain:
        best, gain = None, 0
        for fam in order + [f for f in cov if f not in order]:
            if fam in stack:
                continue
            g = len(cov[fam] & remain)
            if g > gain:
                best, gain = fam, g
        if not best or gain == 0:
            break
        stack.append(best)
        remain -= cov[best]
    if not stack:
        stack = ["DejaVu Sans"] if "DejaVu Sans" in cov else sorted(cov)[:1]
    # matplotlib falls back per glyph across the whole list, so add a late Latin
    # family for characters the CJK faces usually lack (minus sign, micro, U+00B2)
    for tail in ("DejaVu Sans", "Liberation Sans", "Arial"):
        if tail in cov and tail not in stack:
            stack.append(tail)
            remain -= cov[tail]
    return {
        "engine": _engine_name(),
        "stack": stack,
        "uncovered": sorted(remain),
        "uncovered_chars": "".join(chr(cp) for cp in sorted(remain)),
        "measured_families": len(cov),
        "excluded_placeholder": placeholder_families(),
        "per_family": dict(sorted(per_family.items(), key=lambda kv: -kv[1])[:12]),
        "verified": True,
        "reason": "",
    }


def _engine_name():
    try:
        from matplotlib import font_manager  # noqa: F401
        return "matplotlib-font-manager"
    except Exception:
        return "pil-font-directories"


def describe_missing(codepoints):
    """Human-readable name per missing code point, for the report."""
    out = []
    for cp in sorted(codepoints):
        try:
            name = unicodedata.name(chr(cp))
        except ValueError:
            name = "U+%04X" % cp
        out.append({"codepoint": "U+%04X" % cp, "char": chr(cp), "name": name})
    return out


def check_texts(texts, stack):
    """Independent re-check: can `stack` draw every character of `texts`?"""
    cps = codepoint_map(texts)
    if not cps:
        return {"checked": 0, "missing": [], "missing_chars": "", "verified": True}
    cov = family_coverage(cps)
    if not cov:
        return {"checked": len(cps), "missing": [], "missing_chars": "",
                "verified": False, "reason": "font metrics unavailable"}
    covered = set()
    used = [f for f in stack if f in cov]
    for fam in used:
        covered |= cov[fam]
    if not used:
        return {"checked": len(cps), "missing": [], "missing_chars": "",
                "verified": False,
                "reason": "none of the resolved families is installed under that name"}
    missing = {cp for cp in cps if cp not in covered}
    critical = {cp for cp in missing if cps[cp]["critical"]}
    return {
        "checked": len(cps),
        "missing": sorted(missing),
        "missing_chars": "".join(chr(cp) for cp in sorted(missing)),
        "missing_detail": describe_missing(missing),
        "critical_missing": sorted(critical),
        "critical_missing_chars": "".join(chr(cp) for cp in sorted(critical)),
        "families_used": used,
        "verified": True,
    }


# ------------------------------------------------------------- warning parsing

def glyphs_from_warnings(messages):
    """Code points named by matplotlib's 'Glyph NNN (...) missing from font(s) X'."""
    import re
    out = {}
    pat = re.compile(r"Glyph (\d+)(?: \([^)]*\))? missing from font\(s\) ([^.]+)")
    for msg in messages:
        for m in pat.finditer(msg):
            cp = int(m.group(1))
            out.setdefault(cp, {"char": chr(cp), "families": set()})
            for fam in m.group(2).split(","):
                out[cp]["families"].add(fam.strip())
    for v in out.values():
        v["families"] = sorted(v["families"])
    return out
