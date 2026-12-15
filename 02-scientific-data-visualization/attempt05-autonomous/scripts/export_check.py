"""Checks on the exported files themselves (independent of the generator)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile

__all__ = ["png_info", "pdf_info", "svg_info", "poppler_available", "svg_strings",
           "pdf_text", "content_consistency", "SIG_SIZE"]

SIG_SIZE = (300, 225)
INK_THRESHOLD = 0.90
OVERLAP_PASS = 0.70
OVERLAP_FAIL = 0.55
OVERLAP_NOTE = "uniform-scale canonical frame; thresholds from the local calibration"


def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:  # pragma: no cover
        return -1, b"", str(exc).encode()


def poppler_available():
    return {"pdftoppm": shutil.which("pdftoppm") is not None,
            "pdftotext": shutil.which("pdftotext") is not None}


def _png_stats(path):
    from PIL import Image
    import numpy as np
    im = Image.open(path)
    arr = np.asarray(im.convert("RGB"), dtype=float)
    return im, arr


def png_info(path):
    from PIL import Image
    im, arr = _png_stats(path)
    dpi = im.info.get("dpi")
    grey = arr.mean(axis=2)
    uniq = len({tuple(int(v) for v in px) for px in arr.reshape(-1, 3)[::max(1, arr.size // 3000)]})
    return {
        "path": path.replace(os.sep, "/"),
        "format": im.format,
        "width": im.size[0],
        "height": im.size[1],
        "mode": im.mode,
        "dpi_declared": [round(dpi[0], 2), round(dpi[1], 2)] if dpi else None,
        "pixel_std": round(float(grey.std()), 4),
        "non_blank": bool(grey.std() > 1.0),
        "distinct_sampled_colours": uniq,
        "ink_fraction": round(float((grey < 250).mean()), 4),
    }


def svg_info(path):
    from xml.etree import ElementTree as ET
    tree = ET.parse(path)
    root = tree.getroot()
    n_text = n_image = n_gid = n_path = 0
    texts = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "text":
            n_text += 1
            t = "".join(el.itertext()).strip()
            if t:
                texts.append(t)
        elif tag == "image":
            n_image += 1
        elif tag == "path":
            n_path += 1
        if el.get("id", "").startswith("p") and "-" in el.get("id", ""):
            n_gid += 1
    return {
        "path": path.replace(os.sep, "/"),
        "width": root.get("width"),
        "height": root.get("height"),
        "viewBox": root.get("viewBox"),
        "n_text": n_text,
        "n_image": n_image,
        "n_path": n_path,
        "n_element_ids": n_gid,
        "has_editable_text": n_text > 0,
        "embeds_raster": n_image > 0,
        "sample_texts": texts[:12],
        "contains_expected": None,
    }


def pdf_info(path, expect_texts=None):
    with open(path, "rb") as fh:
        raw = fh.read()
    info = {
        "path": path.replace(os.sep, "/"),
        "bytes": len(raw),
        "header": raw[:8].decode("latin-1", "replace"),
        "pages_declared": None,
        "mediabox": None,
        "fonts": [],
        "embedded_font_files": 0,
        "text_ok": None,
        "render_ok": None,
        "non_blank": None,
        "rendered_px": None,
    }
    m = re.search(rb"/MediaBox\s*\[\s*([\d\.\-]+)\s+([\d\.\-]+)\s+([\d\.\-]+)\s+([\d\.\-]+)", raw)
    if m:
        info["mediabox"] = [float(x) for x in m.groups()]
    pages = re.findall(rb"/Type\s*/Page[^s]", raw)
    info["pages_declared"] = len(pages)
    info["fonts"] = sorted({m.group(1).decode("latin-1") for m in
                            re.finditer(rb"/BaseFont\s*/([A-Za-z0-9\+\-\._]+)", raw)})
    info["embedded_font_files"] = len(re.findall(rb"/FontFile[23]?", raw))
    tools = poppler_available()
    if tools["pdftoppm"]:
        tmpd = tempfile.mkdtemp(prefix="scichart_pdf_")
        try:
            out = os.path.join(tmpd, "p")
            rc, _, err = _run(["pdftoppm", "-r", "60", "-png", "-f", "1", "-l", "1", path, out])
            cand = [os.path.join(tmpd, f) for f in os.listdir(tmpd) if f.endswith(".png")]
            if rc == 0 and cand:
                st = png_info(cand[0])
                info["render_ok"] = True
                info["non_blank"] = st["non_blank"]
                info["rendered_px"] = [st["width"], st["height"]]
                info["ink_fraction"] = st["ink_fraction"]
            else:
                info["render_ok"] = False
                info["render_error"] = err.decode("utf-8", "replace")[:300]
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
    else:
        info["render_ok"] = "NOT_RUN"
    if tools["pdftotext"] and expect_texts:
        rc, out, _ = _run(["pdftotext", "-q", path, "-"])
        txt = out.decode("utf-8", "replace")
        missing = [t for t in expect_texts if t and t not in txt]
        info["text_ok"] = (rc == 0 and not missing)
        info["text_missing"] = missing[:6]
        info["extracted_chars"] = len(txt.strip())
    elif not tools["pdftotext"]:
        info["text_ok"] = "NOT_RUN"
    return info


def svg_strings(path):
    """Every visible text run in an SVG, as strings."""
    from xml.etree import ElementTree as ET
    out = []
    for el in ET.parse(path).getroot().iter():
        if el.tag.split("}")[-1] == "text":
            t = "".join(el.itertext()).strip()
            if t:
                out.append(t)
    return out


def pdf_text(path):
    """Plain text of the first page, or None when poppler is missing."""
    if shutil.which("pdftotext") is None:
        return None
    rc, out, _ = _run(["pdftotext", "-q", "-f", "1", "-l", "1", path, "-"])
    if rc != 0:
        return None
    return out.decode("utf-8", "replace")


def np_array(img):
    import numpy as np
    return np.asarray(img, dtype="float32") / 255.0


def _gray_array(img, size=SIG_SIZE):
    from PIL import Image
    return np_array(img.convert("L").resize(size, Image.BILINEAR))


def _ink(a):
    return a < INK_THRESHOLD


def _ink_bbox(a):
    import numpy as np
    mask = _ink(a)
    if not mask.any():
        return None
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    return int(rows[0]), int(rows[-1]), int(cols[0]), int(cols[-1])


def _canonical(a, size=SIG_SIZE):
    """Place the ink in a fixed frame, preserving aspect ratio.

    Two rasterisers of one drawing differ by scale and offset, not by shape. A
    uniform scale plus a translation removes those two freedoms and leaves the
    drawing itself, which is what the comparison is about.
    """
    from PIL import Image
    import numpy as np
    bb = _ink_bbox(a)
    if bb is None:
        return a, None
    r0, r1, c0, c1 = bb
    h, w = r1 - r0 + 1, c1 - c0 + 1
    scale = min(size[0] * 0.92 / w, size[1] * 0.92 / h)
    sub = (np.clip(a[r0:r1 + 1, c0:c1 + 1], 0, 1) * 255).astype("uint8")
    img = Image.fromarray(sub).resize((max(1, int(w * scale)), max(1, int(h * scale))),
                                     Image.BILINEAR)
    canvas = Image.new("L", size, 255)
    canvas.paste(img, ((size[0] - img.size[0]) // 2, (size[1] - img.size[1]) // 2))
    return np_array(canvas), [r0, r1, c0, c1]


def _ink_iou(a, b):
    ma, mb = _ink(a), _ink(b)
    union = float((ma | mb).sum())
    return 1.0 if union == 0 else float((ma & mb).sum()) / union


def _profile(a, axis):
    import numpy as np
    v = _ink(a).sum(axis=axis).astype("float32")
    v = v - v.mean()
    n = float(np.sqrt((v * v).sum())) or 1.0
    return v / n


def _profile_corr(a, b):
    return 0.5 * (float((_profile(a, 0) * _profile(b, 0)).sum())
                  + float((_profile(a, 1) * _profile(b, 1)).sum()))

def content_consistency(png_path, pdf_path, dpi=200):
    """Do two exports of the same figure show the same drawing?

    A file hash cannot answer that: replacing a PNG with a different render of the
    same size and dpi changes no declared property. Both exports are rasterised,
    their ink is placed in a common frame by a uniform scale and a translation,
    and the overlap is measured. The frame removes the two things the rasterisers
    disagree about (page margin, rounding) and keeps the shape.

    Calibration is recorded in the evidence package: across 30 same-figure pairs
    the overlap stays above 0.77, while structurally different figures cluster
    near 0.33. A figure that draws the same shapes as another is not
    distinguishable this way, and that limit is stated rather than papered over.
    """
    try:
        from PIL import Image
    except Exception as exc:  # pragma: no cover
        return {"status": "unavailable", "error": "Pillow missing: %s" % exc}
    if shutil.which("pdftoppm") is None:
        return {"status": "unavailable", "error": "pdftoppm not found"}
    tmpd = tempfile.mkdtemp(prefix="scichart_cons_")
    try:
        base = os.path.join(tmpd, "p")
        rc, _, err = _run(["pdftoppm", "-r", str(dpi), "-png", "-f", "1", "-l", "1",
                           "-singlefile", pdf_path, base])
        rendered = base + ".png"
        if rc != 0 or not os.path.exists(rendered):
            return {"status": "error", "error": err.decode("utf-8", "replace")[:300]}
        a_raw = _gray_array(Image.open(png_path))
        b_raw = _gray_array(Image.open(rendered))
        a, bb_a = _canonical(a_raw)
        b, bb_b = _canonical(b_raw)
        return {
            "status": "ok",
            "size": list(SIG_SIZE),
            "ink_threshold": INK_THRESHOLD,
            "ink_overlap": _ink_iou(a, b),
            "ink_overlap_uncanonical": _ink_iou(a_raw, b_raw),
            "profile_corr": _profile_corr(a, b),
            "ink_png": float(_ink(a_raw).mean()),
            "ink_pdf": float(_ink(b_raw).mean()),
            "ink_bbox_png": bb_a,
            "ink_bbox_pdf": bb_b,
            "thresholds": {"ink_overlap": OVERLAP_PASS, "fail_below": OVERLAP_FAIL},
        }
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


def svg_rerender(svg_path, png_path, dpi=200):
    """Rasterise the SVG again and compare the ink with the delivered PNG.

    This is a structural check, not a semantic one: it catches an export that was
    replaced or drawn by a different path, and says nothing about whether the
    numbers are right. Ink overlap is not a correctness rate.
    """
    try:
        from PIL import Image
    except Exception as exc:  # pragma: no cover
        return {"status": "unavailable", "error": "Pillow missing: %s" % exc}
    try:
        import cairosvg
    except Exception:
        return {"status": "unavailable", "error": "no svg rasteriser (cairosvg) available"}
    tmpd = tempfile.mkdtemp(prefix="scichart_svg_")
    try:
        again = os.path.join(tmpd, "again.png")
        cairosvg.svg2png(url=svg_path, write_to=again, dpi=dpi)
        a_raw = _gray_array(Image.open(png_path))
        b_raw = _gray_array(Image.open(again))
        a, bb_a = _canonical(a_raw)
        b, bb_b = _canonical(b_raw)
        return {"status": "ok", "rasteriser": "cairosvg", "size": list(SIG_SIZE),
                "ink_overlap": _ink_iou(a, b),
                "ink_overlap_uncanonical": _ink_iou(a_raw, b_raw),
                "profile_corr": _profile_corr(a, b),
                "ink_png": float(_ink(a_raw).mean()),
                "ink_svg_rerender": float(_ink(b_raw).mean()),
                "thresholds": {"ink_overlap": OVERLAP_PASS, "fail_below": OVERLAP_FAIL}}
    except Exception as exc:
        return {"status": "error", "error": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
