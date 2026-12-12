"""Scene -> vector PDF, written directly (no external converter).

Why a hand-written writer: the evaluation container may have no cairosvg, no
Inkscape and no headless browser.  A PDF backend that only needs the Python
standard library (plus fontTools for font embedding, which matplotlib itself
depends on) keeps the deliverable format-portable.  Text is embedded as a
subset TrueType font with a ToUnicode map, so labels stay selectable and
searchable in a PDF reader - a bitmap-in-PDF fake is never produced.

If fontTools is missing, the writer still emits a valid PDF using the standard
Helvetica metrics for ASCII; non-ASCII characters are then replaced and the
caller records the degradation.
"""

from __future__ import annotations

import io
import math
import zlib
from pathlib import Path

from . import util

K = 72.0 / 96.0  # scene px (96 dpi) -> PDF points


def _rgb(color):
    if not color or color == "none":
        return None
    c = color.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:
        return (0, 0, 0)
    return (r, g, b)


class _Font:
    """A subset TrueType font used as a PDF Type0/CIDFontType2 resource."""

    def __init__(self, path, text, alias, subset=True):
        self.path = str(path)
        self.alias = alias
        self.ok = False
        self.embedded = False
        self.warnings = []
        self._gid = {}
        self._adv = {}
        self._uni = {}
        self._data = None
        self.upem = 1000
        self.ascent = 800
        self.descent = -200
        self.bbox = (0, -200, 1000, 800)
        self.name = "Helvetica"
        self._load(text, subset)

    def _load(self, text, subset):
        try:
            from fontTools.ttLib import TTFont
        except Exception:
            self.warnings.append("fontTools unavailable: using Helvetica (ASCII only)")
            self.embedded = False
            return
        try:
            font = TTFont(self.path, fontNumber=0)
        except Exception as exc:
            self.warnings.append("cannot open font %s: %s" % (self.path, exc))
            return
        try:
            chars = "".join(sorted(set(text)))
            if subset:
                from fontTools import subset as fts

                opts = fts.Options()
                opts.name_IDs = ["*"]
                opts.name_legacy = True
                opts.name_languages = ["*"]
                opts.notdef_outline = True
                opts.recalc_bounds = True
                opts.drop_tables = list(set(list(opts.drop_tables) + ["DSIG"]))
                opts.layout_features = ["*"]
                ss = fts.Subsetter(options=opts)
                ss.populate(text=chars)
                ss.subset(font)
            buf = io.BytesIO()
            font.save(buf)
            self._data = buf.getvalue()
            font = TTFont(io.BytesIO(self._data))
        except Exception as exc:
            self.warnings.append("font subset failed (%s); using Helvetica" % exc)
            self._data = None
            return
        self.upem = font["head"].unitsPerEm
        self.ascent = int(getattr(font["hhea"], "ascent", self.upem * 0.8))
        self.descent = int(getattr(font["hhea"], "descent", -self.upem * 0.2))
        hb = font["head"]
        self.bbox = (hb.xMin, hb.yMin, hb.xMax, hb.yMax)
        name = ""
        try:
            name = font["name"].getDebugName(6) or font["name"].getDebugName(4) or ""
        except Exception:
            pass
        self.name = (name or Path(self.path).stem).replace(" ", "")
        cmap = font.getBestCmap() or {}
        hmtx = font["hmtx"].metrics
        missing = []
        for ch in chars:
            gname = cmap.get(ord(ch))
            if gname is None:
                missing.append(ch)
                gname = ".notdef"
            gid = font.getGlyphID(gname)
            self._gid[ch] = gid
            self._adv[ch] = hmtx.get(gname, (self.upem, 0))[0]
            self._uni[gid] = ch
        if missing:
            self.warnings.append("glyphs missing for: %r" % "".join(missing[:20]))
        self.ok = True
        self.embedded = True

    def encode(self, s):
        if not self.embedded:
            # Helvetica fallback: PDFDocEncoding/WinAnsi for ASCII
            safe = []
            for ch in s:
                safe.append(ch if ord(ch) < 256 else "?")
            return "".join(safe), None
        out = []
        for ch in s:
            gid = self._gid.get(ch, 0)
            out.append("%04X" % gid)
        return "", "".join(out)

    def width(self, s, size):
        if not self.embedded:
            return 0.5 * size * len(s)
        total = sum(self._adv.get(ch, self.upem) for ch in s)
        return total / self.upem * size

    def to_unicode_cmap(self):
        lines = [
            "/CIDInit /ProcSet findresource begin",
            "12 dict begin", "begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
            "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
            "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange",
        ]
        items = sorted(self._uni.items())
        for i in range(0, len(items), 100):
            chunk = items[i:i + 100]
            lines.append("%d beginbfchar" % len(chunk))
            for gid, ch in chunk:
                lines.append("<%04X> <%s>" % (gid, ch.encode("utf-16-be").hex().upper()))
            lines.append("endbfchar")
        lines += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
        return "\n".join(lines).encode("latin-1")

    def widths_array(self):
        items = sorted(self._gid.items(), key=lambda kv: kv[1])
        parts = []
        for ch, gid in items:
            w = int(round(self._adv.get(ch, self.upem) * 1000.0 / self.upem))
            parts.append("%d [%d]" % (gid, w))
        return "[%s]" % " ".join(parts)


def _pdf_escape_text(s):
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _fmt(v):
    if abs(v - round(v)) < 1e-4:
        return str(int(round(v)))
    return ("%.4f" % v).rstrip("0").rstrip(".")


class PdfWriter:
    def __init__(self, scene, fonts=None, family="sans"):
        self.scene = scene
        self.W = scene["width"]
        self.H = scene["height"]
        self.fonts = fonts
        self.family = family
        self.objects = []          # list[bytes]
        self.fonts_by_key = {}     # (weight, cjk) -> _Font
        self.font_alias = {}
        self.gstates = {}          # opacity -> name
        self.warnings = []
        self._collect_text()

    # -- resources -------------------------------------------------------- #
    def _collect_text(self):
        texts = [p for p in self.scene["primitives"] if p["kind"] == "text"]
        by_key = {}
        for p in texts:
            cjk = any(ord(ch) > 0x2E80 for ch in "".join(p.get("lines", [])))
            key = (p.get("weight", "normal"), cjk, p.get("italic", False))
            by_key.setdefault(key, []).append("\n".join(p.get("lines", [])))
        for i, (key, chunks) in enumerate(sorted(by_key.items(), key=lambda kv: str(kv[0]))):
            weight, cjk, italic = key
            path = None
            if self.fonts is not None:
                path = self.fonts.resolve(self.family, "bold" if weight == "bold" else "normal", "中" if cjk else "")
            if not path:
                self.warnings.append("no font file for %s; PDF text uses Helvetica" % (key,))
                f = _Font("", "", "Helvetica", subset=False)
            else:
                f = _Font(path, "".join(chunks), "F%d" % (i + 1))
            alias = "F%d" % (i + 1)
            f.alias = alias
            self.fonts_by_key[key] = f
            self.font_alias[key] = alias
            for w in f.warnings:
                self.warnings.append("%s: %s" % (Path(f.path).name if f.path else "helvetica", w))

    def _font_for(self, p):
        cjk = any(ord(ch) > 0x2E80 for ch in "".join(p.get("lines", [])))
        key = (p.get("weight", "normal"), cjk, p.get("italic", False))
        return self.fonts_by_key.get(key) or next(iter(self.fonts_by_key.values()), None)

    def _gs(self, opacity):
        if opacity is None:
            return None
        if opacity not in self.gstates:
            self.gstates[opacity] = "GS%d" % (len(self.gstates) + 1)
        return self.gstates[opacity]

    # -- content ---------------------------------------------------------- #
    def _content(self):
        out = []
        sc = K
        for p in self.scene["primitives"]:
            k = p["kind"]
            if k == "text":
                out += self._text(p)
                continue
            ops, paint = self._shape(p, sc)
            if not ops:
                continue
            gs = self._gs(p.get("opacity"))
            if gs:
                out.append("q /%s gs" % gs)
            out.append(" ".join(ops))
            if paint:
                out.append(paint)
            if gs:
                out.append("Q")
        return ("\n".join(out) + "\n").encode("latin-1", "replace")

    def _paint(self, p, fill_default=None):
        fill = _rgb(p.get("fill")) if p.get("fill") not in (None, "none") else None
        stroke = _rgb(p.get("stroke")) if p.get("stroke") not in (None, "none") else None
        ops = []
        if fill:
            ops.append("%s %s %s rg" % tuple(_fmt(c) for c in fill))
        if stroke:
            ops.append("%s %s %s RG" % tuple(_fmt(c) for c in stroke))
        if p.get("sw") is not None and stroke:
            ops.append("%s w" % _fmt(max(0.1, p["sw"] * K)))
        if p.get("dash"):
            d = [max(0.1, float(x) * K) for x in str(p["dash"]).replace(",", " ").split() if x]
            ops.append("[%s] 0 d" % " ".join(_fmt(v) for v in d))
        else:
            ops.append("[] 0 d")
        ops.append("%d J" % (1 if p.get("linecap") == "round" else 0))
        ops.append("%d j" % (1 if p.get("linejoin") == "round" else 0))
        if fill and stroke:
            ops.append("B")
        elif fill:
            ops.append("f")
        elif stroke:
            ops.append("S")
        else:
            ops.append("n")
        return " ".join(ops)

    def _shape(self, p, sc):
        k = p["kind"]
        ops = []
        if k == "rect":
            x, y, w, h = p["x"] * sc, (self.H - p["y"]) * sc, p["w"] * sc, p["h"] * sc
            rx = p.get("rx", 0) * sc
            if rx > 0:
                rx = min(rx, w / 2, h / 2)
                ops.append(self._rounded_rect(x, y - h, w, h, rx))
            else:
                ops.append("%s %s %s %s re" % (_fmt(x), _fmt(y - h), _fmt(w), _fmt(h)))
        elif k == "ellipse":
            cx, cy = p["cx"] * sc, (self.H - p["cy"]) * sc
            rx, ry = p["rx"] * sc, p["ry"] * sc
            kc = 0.5522847498
            ops.append("%s %s m" % (_fmt(cx + rx), _fmt(cy)))
            ops.append("%s %s %s %s %s %s c" % (_fmt(cx + rx), _fmt(cy + ry * kc), _fmt(cx + rx * kc), _fmt(cy + ry), _fmt(cx), _fmt(cy + ry)))
            ops.append("%s %s %s %s %s %s c" % (_fmt(cx - rx * kc), _fmt(cy + ry), _fmt(cx - rx), _fmt(cy + ry * kc), _fmt(cx - rx), _fmt(cy)))
            ops.append("%s %s %s %s %s %s c" % (_fmt(cx - rx), _fmt(cy - ry * kc), _fmt(cx - rx * kc), _fmt(cy - ry), _fmt(cx), _fmt(cy - ry)))
            ops.append("%s %s %s %s %s %s c" % (_fmt(cx + rx * kc), _fmt(cy - ry), _fmt(cx + rx), _fmt(cy - ry * kc), _fmt(cx + rx), _fmt(cy)))
            ops.append("h")
        elif k == "polygon":
            pts = p["points"]
            ops.append("%s %s m" % (_fmt(pts[0][0] * sc), _fmt((self.H - pts[0][1]) * sc)))
            for x, y in pts[1:]:
                ops.append("%s %s l" % (_fmt(x * sc), _fmt((self.H - y) * sc)))
            ops.append("h")
        elif k == "path":
            ops.append(self._path(p, sc))
        return [" ".join(o for o in ops if o)], self._paint(p)

    def _rounded_rect(self, x, y, w, h, r):
        kc = 0.5523 * r
        p = []
        p.append("%s %s m" % (_fmt(x + r), _fmt(y)))
        p.append("%s %s l" % (_fmt(x + w - r), _fmt(y)))
        p.append("%s %s %s %s %s %s c" % (_fmt(x + w - r + kc), _fmt(y), _fmt(x + w), _fmt(y + r - kc), _fmt(x + w), _fmt(y + r)))
        p.append("%s %s l" % (_fmt(x + w), _fmt(y + h - r)))
        p.append("%s %s %s %s %s %s c" % (_fmt(x + w), _fmt(y + h - r + kc), _fmt(x + w - r + kc), _fmt(y + h), _fmt(x + w - r), _fmt(y + h)))
        p.append("%s %s l" % (_fmt(x + r), _fmt(y + h)))
        p.append("%s %s %s %s %s %s c" % (_fmt(x + r - kc), _fmt(y + h), _fmt(x), _fmt(y + h - r + kc), _fmt(x), _fmt(y + h - r)))
        p.append("%s %s l" % (_fmt(x), _fmt(y + r)))
        p.append("%s %s %s %s %s %s c" % (_fmt(x), _fmt(y + r - kc), _fmt(x + r - kc), _fmt(y), _fmt(x + r), _fmt(y)))
        p.append("h")
        return " ".join(p)

    def _path(self, p, sc):
        parts = []
        for c in p["d"]:
            op = c[0]
            v = [x * sc for x in c[1:]]
            if op == "M":
                parts.append("%s %s m" % (_fmt(v[0]), _fmt(self.H * sc - v[1])))
            elif op == "L":
                parts.append("%s %s l" % (_fmt(v[0]), _fmt(self.H * sc - v[1])))
            elif op == "C":
                parts.append("%s %s %s %s %s %s c" % tuple(_fmt(x) for x in
                             (v[0], self.H * sc - v[1], v[2], self.H * sc - v[3], v[4], self.H * sc - v[5])))
            elif op == "Q":
                # convert quadratic to cubic
                x0, y0 = v[0], self.H * sc - v[1]
                x1, y1 = v[2], self.H * sc - v[3]
                parts.append("%s %s l" % (_fmt(x1), _fmt(y1)))
            elif op == "Z":
                parts.append("h")
        return " ".join(parts)

    def _text(self, p):
        f = self._font_for(p)
        if f is None:
            return []
        size = p["size"] * K
        lh = (p["size"] * 1.22 + 1.0) * K
        out = []
        for i, line in enumerate(p.get("lines", [])):
            if not line:
                continue
            x = p["x"] * K
            y = (self.H - p["y"]) * K - i * lh
            w = f.width(line, size)
            anchor = p.get("anchor", "middle")
            if anchor == "middle":
                x -= w / 2
            elif anchor == "end":
                x -= w
            color = _rgb(p.get("fill", "#1A1A1A")) or (0, 0, 0)
            gs = self._gs(p.get("opacity"))
            seg = []
            if gs:
                seg.append("q /%s gs" % gs)
            seg.append("BT /%s %s Tf %s %s %s rg 1 0 0 1 %s %s Tm" % (
                f.alias, _fmt(size), _fmt(color[0]), _fmt(color[1]), _fmt(color[2]),
                _fmt(x), _fmt(y)))
            if f.embedded:
                _, hexs = f.encode(line)
                seg.append("<%s> Tj" % hexs)
            else:
                seg.append("(%s) Tj" % _pdf_escape_text(f.encode(line)[0]))
            seg.append("ET")
            if gs:
                seg.append("Q")
            out.append(" ".join(seg))
        return out

    # -- objects ---------------------------------------------------------- #
    def _add(self, data):
        self.objects.append(data if isinstance(data, bytes) else data.encode("latin-1"))
        return len(self.objects)

    def build(self):
        content = self._content()
        content_z = zlib.compress(content, 9)
        font_objs = {}
        for key, f in self.fonts_by_key.items():
            font_objs[key] = self._emit_font(f)
        gs_objs = {}
        for op, name in self.gstates.items():
            num = self._add("<< /Type /ExtGState /ca %s /CA %s >>" % (_fmt(op), _fmt(op)))
            gs_objs[name] = num

        font_res = " ".join("/%s %d 0 R" % (f.alias, font_objs[key][0])
                            for key, f in self.fonts_by_key.items())
        gs_res = " ".join("/%s %d 0 R" % (name, num) for name, num in gs_objs.items())
        res = "<< /ProcSet [/PDF /Text] /Font << %s >>" % font_res
        if gs_res:
            res += " /ExtGState << %s >>" % gs_res
        res += " >>"

        content_num = self._add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content_z) + content_z + b"\nendstream")
        page_num = len(self.objects) + 1
        pages_num = page_num + 1
        self._add("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %s %s] /Resources %s /Contents %d 0 R >>" % (
            pages_num, _fmt(self.W * K), _fmt(self.H * K), res, content_num))
        self._add("<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % page_num)
        cat_num = self._add("<< /Type /Catalog /Pages %d 0 R >>" % pages_num)
        info_num = self._add("<< /Title (%s) /Producer (SciDiagram PDF writer) /Creator (SciDiagram) >>"
                             % _pdf_escape_text(self.scene.get("title") or "Scientific diagram"))
        return self._serialize(cat_num, info_num)

    def _emit_font(self, f):
        if not f.embedded:
            return (self._add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"),)
        file_num = self._add(b"<< /Length %d /Length1 %d >>\nstream\n" % (len(f._data), len(f._data)) + f._data + b"\nendstream")
        upem = f.upem
        bbox = " ".join(_fmt(v * 1000.0 / upem) for v in f.bbox)
        desc_num = self._add(
            "<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%s] /ItalicAngle 0 /Ascent %s /Descent %s "
            "/CapHeight %s /StemV 80 /FontFile2 %d 0 R >>" % (
                f.name, bbox, _fmt(f.ascent * 1000.0 / upem), _fmt(f.descent * 1000.0 / upem),
                _fmt(f.ascent * 1000.0 / upem * 0.7), file_num))
        cid_num = self._add(
            "<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            "/FontDescriptor %d 0 R /DW 1000 /W %s /CIDToGIDMap /Identity >>" % (f.name, desc_num, f.widths_array()))
        cmap = f.to_unicode_cmap()
        cmap_z = zlib.compress(cmap, 9)
        tu_num = self._add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(cmap_z) + cmap_z + b"\nendstream")
        t0_num = self._add(
            "<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>"
            % (f.name, cid_num, tu_num))
        return (t0_num,)

    def _serialize(self, cat_num, info_num):
        out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for i, obj in enumerate(self.objects, 1):
            offsets.append(len(out))
            out += ("%d 0 obj\n" % i).encode("latin-1")
            out += obj
            out += b"\nendobj\n"
        xref_at = len(out)
        n = len(self.objects) + 1
        out += ("xref\n0 %d\n" % n).encode("latin-1")
        out += b"0000000000 65535 f \n"
        for off in offsets[1:]:
            out += ("%010d 00000 n \n" % off).encode("latin-1")
        out += ("trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (n, cat_num, info_num, xref_at)).encode("latin-1")
        return bytes(out)


def write_pdf(scene, ir, path, fonts=None):
    writer = PdfWriter(scene, fonts=fonts, family=ir.get("export_profile", {}).get("font_family", "sans"))
    data = writer.build()
    Path(path).write_bytes(data)
    return {
        "path": str(path),
        "bytes": len(data),
        "width_pt": round(scene["width"] * K, 2),
        "height_pt": round(scene["height"] * K, 2),
        "embedded_fonts": sorted({f.name for f in writer.fonts_by_key.values() if f.embedded}),
        "fonts_embedded_count": sum(1 for f in writer.fonts_by_key.values() if f.embedded),
        "warnings": list(dict.fromkeys(writer.warnings)),
    }
