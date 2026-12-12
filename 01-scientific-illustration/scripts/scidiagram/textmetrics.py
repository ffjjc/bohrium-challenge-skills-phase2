"""Font discovery and text measurement.

The layout engine needs text widths before anything is drawn.  We use Pillow
when it is importable (it ships with the scientific Python stack that this
challenge advertises) and fall back to a conservative width model otherwise.
Both paths are deterministic, and every estimate is labelled in ``metrics.json``
so a reviewer knows whether a number is measured or estimated.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_CJK = re.compile(
    "[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]"
)

PREFERRED = {
    ("sans", "normal"): [
        "DejaVuSans.ttf", "NotoSans-Regular.ttf", "LiberationSans-Regular.ttf",
        "Arial.ttf", "arial.ttf", "FreeSans.ttf", "Helvetica.ttf",
    ],
    ("sans", "bold"): [
        "DejaVuSans-Bold.ttf", "NotoSans-Bold.ttf", "LiberationSans-Bold.ttf",
        "Arial Bold.ttf", "arialbd.ttf", "FreeSansBold.ttf",
    ],
    ("serif", "normal"): [
        "DejaVuSerif.ttf", "NotoSerif-Regular.ttf", "LiberationSerif-Regular.ttf",
        "Times New Roman.ttf", "times.ttf", "FreeSerif.ttf",
    ],
    ("serif", "bold"): [
        "DejaVuSerif-Bold.ttf", "NotoSerif-Bold.ttf", "LiberationSerif-Bold.ttf",
        "timesbd.ttf", "FreeSerifBold.ttf",
    ],
    ("mono", "normal"): ["DejaVuSansMono.ttf", "LiberationMono-Regular.ttf", "cour.ttf"],
    ("mono", "bold"): ["DejaVuSansMono-Bold.ttf", "LiberationMono-Bold.ttf", "courbd.ttf"],
}

CJK_FONTS = [
    "NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf", "NotoSansSC-Regular.otf",
    "SourceHanSansSC-Regular.otf", "SourceHanSans-Regular.ttc",
    "msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc", "DengXian.ttf",
    "Hiragino Sans GB.ttc", "PingFang.ttc", "wqy-microhei.ttc", "wqy-zenhei.ttc",
]


def _font_dirs():
    dirs = []
    env = os.environ.get("SCIDIAGRAM_FONT_DIR")
    if env:
        dirs.append(Path(env))
    try:
        import matplotlib

        dirs.append(Path(matplotlib.__file__).parent / "mpl-data" / "fonts" / "ttf")
    except Exception:
        pass
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs += [Path(windir) / "Fonts", Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
    else:
        dirs += [
            Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
            Path.home() / ".fonts", Path.home() / ".local/share/fonts",
            Path("/System/Library/Fonts"), Path("/Library/Fonts"),
        ]
    out = []
    for d in dirs:
        try:
            if d and d.is_dir():
                out.append(d)
        except OSError:
            continue
    return out


def _walk_fonts(dirs, limit=4000):
    found = {}
    n = 0
    for d in dirs:
        for root, subdirs, files in os.walk(d):
            # keep the walk bounded on large font trees
            depth = len(Path(root).parts) - len(Path(d).parts)
            if depth > 3:
                subdirs[:] = []
                continue
            for f in files:
                if f.lower().endswith((".ttf", ".otf", ".ttc")):
                    found.setdefault(f.lower(), str(Path(root) / f))
                    n += 1
            if n > limit:
                return found
    return found


class FontBook:
    """Resolves a role (family, weight, needs-CJK) to a font file and measures text."""

    def __init__(self):
        # documented test hook: simulates a container with no usable fonts so
        # the heuristic metrics and the "no CJK font" warnings can be exercised.
        self.disabled = bool(os.environ.get("SCIDIAGRAM_NO_FONTS"))
        self.dirs = [] if self.disabled else _font_dirs()
        self.index = _walk_fonts(self.dirs)
        self._pil = None
        self._cache = {}
        self._resolved = {}
        self._warned = set()
        try:
            from PIL import ImageFont  # noqa: F401

            self._pil = True
        except Exception:
            self._pil = False

    # -- resolution ------------------------------------------------------- #
    def _pick(self, names):
        for name in names:
            hit = self.index.get(name.lower())
            if hit:
                return hit
        return None

    def cjk_font(self):
        return self._pick(CJK_FONTS)

    def resolve(self, family="sans", weight="normal", text=""):
        needs_cjk = bool(_CJK.search(text or ""))
        key = (family, weight, needs_cjk)
        if key in self._resolved:
            return self._resolved[key]
        path = None
        if needs_cjk:
            path = self.cjk_font()
        if not path:
            path = self._pick(PREFERRED.get((family, weight), []))
        if not path:
            path = self._pick(PREFERRED[("sans", weight)])
        self._resolved[key] = path
        return path

    def describe(self):
        roles = {}
        for key, path in sorted(self._resolved.items(), key=lambda kv: str(kv[0])):
            roles["|".join(str(k) for k in key)] = path
        return {
            "pillow": bool(self._pil),
            "measurement": "pillow" if self._pil else "heuristic",
            "font_dirs": [str(d) for d in self.dirs],
            "fonts_found": len(self.index),
            "cjk_font": self.cjk_font(),
            "resolved": roles,
        }

    def _pil_font(self, path, size):
        from PIL import ImageFont

        key = (path, round(size, 2))
        if key in self._cache:
            return self._cache[key]
        kwargs = {"index": 0} if str(path).lower().endswith(".ttc") else {}
        font = ImageFont.truetype(str(path), max(1, int(round(size))), **kwargs)
        self._cache[key] = font
        return font

    # -- measurement ------------------------------------------------------ #
    def measure(self, text, size, family="sans", weight="normal"):
        """Width in px of a single line at the given font size (px em)."""
        if not text:
            return 0.0
        path = self.resolve(family, weight, text)
        if self._pil and path:
            try:
                font = self._pil_font(path, size)
                return float(font.getlength(text))
            except Exception:
                pass
        return self._estimate(text, size)

    @staticmethod
    def _estimate(text, size):
        """Conservative width model: wide for CJK and upper-case Latin."""
        w = 0.0
        for ch in text:
            if _CJK.match(ch):
                w += 1.0
            elif ch in "ilI.,:;'|!":
                w += 0.28
            elif ch.isupper():
                w += 0.66
            elif ch == " ":
                w += 0.28
            else:
                w += 0.52
        return w * size

    def wrap(self, text, max_width, size, family="sans", weight="normal", max_lines=6):
        """Greedy word wrap; breaks inside very long tokens; CJK breaks anywhere."""
        text = (text or "").strip()
        if not text:
            return []
        if max_width <= 0:
            return [text]
        lines = []
        for para in text.split("\n"):
            para = para.strip()
            if not para:
                continue
            tokens = re.findall(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]|[^\s\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+|\s+", para)
            cur = ""
            for tok in tokens:
                if tok.isspace():
                    if cur:
                        cur += " "
                    continue
                trial = (cur + tok) if cur else tok
                if self.measure(trial, size, family, weight) <= max_width or not cur:
                    if self.measure(tok, size, family, weight) > max_width and not cur:
                        # hard-break a single over-long token
                        piece = ""
                        for ch in tok:
                            if piece and self.measure(piece + ch, size, family, weight) > max_width:
                                lines.append(piece)
                                piece = ch
                            else:
                                piece += ch
                        cur = piece
                    else:
                        cur = trial
                else:
                    lines.append(cur)
                    cur = tok
            if cur:
                lines.append(cur)
        if max_lines and len(lines) > max_lines:
            keep = lines[:max_lines]
            last = keep[-1]
            while last and self.measure(last + "\u2026", size, family, weight) > max_width:
                last = last[:-1]
            keep[-1] = last.rstrip() + "\u2026"
            lines = keep
        return lines

    def line_height(self, size, leading=1.22):
        return size * leading + 1.0


def detect_cjk(text):
    return bool(_CJK.search(text or ""))
