"""Extract a page-anchored evidence index from a PDF.

Uses poppler's `pdftotext -bbox-layout` for word boxes (no PyMuPDF needed) and
`pdftoppm` for page rendering when figures must be cropped.

Every record carries its physical page and the source excerpt. Values are only
recorded when they literally appear in the text; nothing is inferred.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

FIGURE_RE = re.compile(r"^(Figure|Fig\.)\s*(\d+)\.\s+(.*)$")
TABLE_RE = re.compile(r"^Table\s*(\d+)\.\s+(.*)$")
HEAD_RE = re.compile(r"^(\d+)\.\s+([A-Z][A-Za-z\- ]{2,60})$")
VALUE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(W/mK|W m-1 K-1|W/m·K|mV|vol%|mA/cm2|mAh/cm2|g/cm3|°C|C\b|%|h\b|s\b|x\b)")
LIMIT_WORDS = ("limit", "not measured", "untested", "only", "not characterized", "not tuned",
               "not performed", "did not", "confounded", "should not")
OTHER_WORDS = ("et al", "reported by", "previously reported", "earlier work", "文献", "前人")
OWN_WORDS = ("our ", "we ", "this work", "here we", "本文", "我们")


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def parse_bbox_html(html):
    """Return pages -> list of lines with words and boxes."""
    root = ET.fromstring(html)
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    pages = []
    for page in root.iter("{http://www.w3.org/1999/xhtml}page"):
        w = float(page.get("width"))
        h = float(page.get("height"))
        lines = []
        for line in page.iter("{http://www.w3.org/1999/xhtml}line"):
            words = []
            for word in line.iter("{http://www.w3.org/1999/xhtml}word"):
                words.append({"t": word.text or "", "x0": float(word.get("xMin")),
                              "x1": float(word.get("xMax")), "y0": float(word.get("yMin")),
                              "y1": float(word.get("yMax"))})
            if not words:
                continue
            text = " ".join(wd["t"] for wd in words)
            lines.append({
                "text": text,
                "x0": min(wd["x0"] for wd in words),
                "x1": max(wd["x1"] for wd in words),
                "y0": min(wd["y0"] for wd in words),
                "y1": max(wd["y1"] for wd in words),
            })
        pages.append({"page": len(pages) + 1, "w": w, "h": h, "lines": lines})
    return pages


def assign_reading_order(page):
    mid = page["w"] / 2.0
    left = [l for l in page["lines"] if (l["x0"] + l["x1"]) / 2 < mid]
    right = [l for l in page["lines"] if (l["x0"] + l["x1"]) / 2 >= mid]
    # full-width lines (title, abstract, captions spanning) go first by y
    full = [l for l in page["lines"] if l["x1"] - l["x0"] > 0.75 * page["w"]]
    rest_left = [l for l in left if l not in full]
    rest_right = [l for l in right if l not in full]
    two_col = len(rest_left) > 3 and len(rest_right) > 3
    if not two_col:
        ordered = sorted(page["lines"], key=lambda l: (round(l["y0"], 1), l["x0"]))
        for i, l in enumerate(ordered):
            l["col"] = 0
            l["order"] = i
        return ordered, False
    ordered = []
    for l in sorted(full, key=lambda l: l["y0"]):
        l["col"] = -1
        ordered.append(l)
    for l in sorted(rest_left, key=lambda l: l["y0"]):
        l["col"] = 0
        ordered.append(l)
    for l in sorted(rest_right, key=lambda l: l["y0"]):
        l["col"] = 1
        ordered.append(l)
    for i, l in enumerate(ordered):
        l["order"] = i
    return ordered, True


def merge_lines(lines):
    """Join wrapped lines into sentence-level units without crossing headings or captions."""
    out = []
    buf = None
    for line in lines:
        text = line["text"].strip()
        if not text:
            continue
        starts_new = bool(HEAD_RE.match(text) or FIGURE_RE.match(text) or TABLE_RE.match(text)
                          or text in ("Abstract", "References", "Acknowledgements"))
        if buf and (starts_new or buf["text"].rstrip().endswith((".", ":", "!", "?"))
                    or abs(line["y0"] - buf["y1"]) > 4):
            out.append(buf)
            buf = None
        if buf is None:
            buf = dict(line)
            buf["text"] = text
        else:
            buf["text"] = buf["text"] + " " + text
            buf["x0"] = min(buf["x0"], line["x0"])
            buf["x1"] = max(buf["x1"], line["x1"])
            buf["y1"] = line["y1"]
    if buf:
        out.append(buf)
    for i, l in enumerate(out):
        l["order"] = i
    return out


def printed_page_number(page):
    """Footer number: a numeric line near the bottom margin."""
    cands = [l for l in page["lines"] if l["y0"] > page["h"] - 60 and re.fullmatch(r"\d{1,4}", l["text"].strip())]
    if cands:
        try:
            return int(cands[0]["text"].strip())
        except ValueError:
            return None
    return None


def crop_figure(pdf, page_no, caption, out_png, page_w, lines=None, dpi=150):
    """Crop a figure above its caption.

    Text-layer PDFs give a reliable lower bound from the previous text line in
    the same column. Embedded raster figures have no text, so when that bound is
    missing or implausibly thin, the crop top is found by scanning ink rows in
    the column strip: skip the gap under the caption, enter the figure, stop at
    the blank band above it.
    """
    import tempfile
    from PIL import Image
    import numpy as np
    tmp = tempfile.mkdtemp(prefix="p2d_fig_")
    rc, out, err = run(["pdftoppm", "-png", "-r", str(dpi), "-f", str(page_no), "-l", str(page_no), pdf, os.path.join(tmp, "p")])
    if rc != 0:
        return None, err
    files = sorted(os.listdir(tmp))
    if not files:
        return None, "no render output"
    im = Image.open(os.path.join(tmp, files[0])).convert("RGB")
    scale = dpi / 72.0
    mid = page_w / 2.0
    left_col = (caption["x0"] + caption["x1"]) / 2 < mid
    if left_col:
        x0pt, x1pt = 30, mid - 4
    else:
        x0pt, x1pt = mid + 4, page_w - 30

    bottom_pt = caption["y0"] - 2
    top_pt = None
    if lines:
        cand = [l for l in lines if l["y1"] <= caption["y0"] - 6
                and (((l["x0"] + l["x1"]) / 2 < mid) == left_col)]
        if cand:
            nearest = max(cand, key=lambda l: l["y1"])
            if caption["y0"] - nearest["y1"] > 8:
                top_pt = nearest["y1"] + 4

    strip = np.asarray(im.crop((int(x0pt * scale), 0, int(x1pt * scale), int(bottom_pt * scale))).convert("L"))
    ink = (strip < 235).sum(axis=1) / max(1, strip.shape[1])
    if top_pt is None or (bottom_pt - top_pt) < 60:
        top_row = None
        row = len(ink) - 1
        # skip blank gap directly above the caption
        while row > 0 and ink[row] < 0.004:
            row -= 1
        seen = False
        blank = 0
        while row > 0:
            if ink[row] < 0.004:
                blank += 1
                if seen and blank / scale > 6:
                    top_row = row + blank
                    break
            else:
                blank = 0
                seen = True
            row -= 1
        if top_row is not None:
            top_pt = top_row / scale - 2
        elif seen:
            top_pt = 30.0
    if top_pt is None:
        top_pt = 40.0

    box = (int(x0pt * scale), int(top_pt * scale), int(x1pt * scale), int(bottom_pt * scale))
    crop = im.crop(box)
    arr = np.asarray(crop.convert("L"))
    mask = arr < 245
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    if len(rows) and len(cols):
        pad = 4
        crop = crop.crop((max(0, cols[0] - pad), max(0, rows[0] - pad),
                          min(crop.width, cols[-1] + pad), min(crop.height, rows[-1] + pad)))
    crop.save(out_png)
    return {"path": out_png, "width": crop.width, "height": crop.height,
            "source_box": [round(x0pt, 1), round(top_pt, 1), round(x1pt, 1), round(caption["y0"], 1)]}, None


def extract(pdf, outdir, want_figures=True, prefix=""):
    os.makedirs(outdir, exist_ok=True)
    try:
        import pypdf
        if pypdf.PdfReader(pdf).is_encrypted:
            raise RuntimeError("pdf_encrypted")
    except RuntimeError:
        raise
    except Exception:
        pass
    rc, html, err = run(["pdftotext", "-bbox-layout", "-enc", "UTF-8", pdf, "-"])
    if rc != 0:
        if "password" in (err or "").lower() or "encrypted" in (err or "").lower():
            raise RuntimeError("pdf_encrypted: %s" % err.strip()[:200])
        raise RuntimeError("pdftotext failed: %s" % err)
    pages = parse_bbox_html(html)
    evidence = []
    sections = {}
    figures = []
    warnings = []

    for page in pages:
        ordered, two_col = assign_reading_order(page)
        ordered = merge_lines(ordered)
        sections[page["page"]] = {"two_column": two_col, "printed_page": printed_page_number(page)}
        section = "Front matter"
        for line in ordered:
            text = line["text"].strip()
            if not text:
                continue
            m = HEAD_RE.match(text)
            if m and len(text) < 70:
                section = text
            fm = FIGURE_RE.match(text)
            tm = TABLE_RE.match(text)
            etype = "text"
            label = None
            if fm:
                etype = "figure_caption"
                label = "Figure %s" % fm.group(2)
                section = section
            elif tm:
                etype = "table_caption"
                label = "Table %s" % tm.group(1)
            eid = "%sE-p%d-%04d" % (prefix, page["page"], len(evidence) + 1)
            vals = [{"value": v[0], "unit": v[1]} for v in VALUE_RE.findall(text)]
            low = text.lower()
            rec = {
                "evidence_id": eid,
                "source_file": os.path.basename(pdf),
                "pdf_page": page["page"],
                "printed_page": sections[page["page"]]["printed_page"],
                "column": line.get("col"),
                "section": section,
                "evidence_type": etype,
                "figure_or_table_label": label,
                "panel": re.findall(r"\(([a-d])\)", text)[:3] or None,
                "source_excerpt": text,
                "bounding_box": [round(line["x0"], 1), round(line["y0"], 1), round(line["x1"], 1), round(line["y1"], 1)],
                "values": vals,
                "attribution": ("mixed" if (any(w in low for w in OTHER_WORDS) and any(w in low for w in OWN_WORDS))
                                else ("other_work" if any(w in low for w in OTHER_WORDS) else "this_work_or_unclear")),
                "is_limitation": any(w in low for w in LIMIT_WORDS) and not HEAD_RE.match(text),
                "verification_status": "verbatim_extracted",
                "uncertainty": None,
            }
            evidence.append(rec)
            if label and etype == "figure_caption":
                figures.append({"label": label, "page": page["page"], "caption": text,
                                "bbox": rec["bounding_box"]})

    fig_out = []
    if want_figures and figures:
        fdir = os.path.join(outdir, "figures")
        os.makedirs(fdir, exist_ok=True)
        for i, fig in enumerate(figures):
            png = os.path.join(fdir, "fig_p%d_%s.png" % (fig["page"], re.sub(r"\W+", "", fig["label"])))
            page = [p for p in pages if p["page"] == fig["page"]][0]
            cap_line = None
            for line in page["lines"]:
                if line["text"].strip().startswith(fig["label"]):
                    cap_line = line
                    break
            if cap_line is None:
                continue
            info, err = crop_figure(pdf, fig["page"], cap_line, png, page["w"], lines=page["lines"])
            if info:
                fig_out.append({"label": fig["label"], "page": fig["page"], "image": png,
                                "caption": fig["caption"], **info})
            else:
                warnings.append("figure crop failed for %s: %s" % (fig["label"], err))

    index = {
        "schema": "paper2deck/evidence-index/v1",
        "source": {"file": os.path.basename(pdf), "sha256": sha256(pdf), "id_prefix": prefix},
        "status": "ok" if evidence else "no_text_layer",
        "pages": [{"page": p["page"], "two_column": sections[p["page"]]["two_column"],
                   "printed_page": sections[p["page"]]["printed_page"]} for p in pages],
        "evidence": evidence,
        "figures": fig_out,
        "warnings": warnings,
    }
    if not evidence:
        index["warnings"].append("no text layer found; OCR is required and was not applied")
    with open(os.path.join(outdir, "evidence_index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    return index


def sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-figures", action="store_true")
    ap.add_argument("--prefix", default="")
    args = ap.parse_args()
    try:
        idx = extract(args.pdf, args.out, want_figures=not args.no_figures, prefix=args.prefix)
    except Exception as e:
        os.makedirs(args.out, exist_ok=True)
        failure = {"schema": "paper2deck/evidence-index/v1",
                   "source": {"file": os.path.basename(args.pdf), "id_prefix": args.prefix},
                   "status": "extraction_failed", "error": "%s: %s" % (type(e).__name__, e),
                   "pages": [], "evidence": [], "figures": [], "warnings": [str(e)[:300]]}
        with open(os.path.join(args.out, "evidence_index.json"), "w", encoding="utf-8") as f:
            json.dump(failure, f, ensure_ascii=False, indent=2)
        print(json.dumps({"status": "extraction_failed", "error": failure["error"]}, ensure_ascii=False))
        sys.exit(2)
    print(json.dumps({"pages": len(idx["pages"]), "evidence": len(idx["evidence"]),
                      "figures": len(idx["figures"]), "status": idx.get("status"),
                      "warnings": idx["warnings"]},
                     ensure_ascii=False))
    sys.exit(0 if idx.get("status") == "ok" else 3)


if __name__ == "__main__":
    main()
