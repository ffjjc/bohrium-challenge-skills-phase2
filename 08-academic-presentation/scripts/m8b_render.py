"""M8b - real rendering and visual inspection.

Rendering backends, tried in order:
  1. PowerPoint COM (Windows, real Office engine) - exports PDF and per-slide PNG;
  2. LibreOffice headless (soffice) - PDF, then poppler for PNG.

If neither backend exists the module reports `render_backend: none` and produces no
preview. It never synthesises a preview image from the plan.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


def render_with_powerpoint(pptx: Path, pdf: Path, png_dir: Path, ps1: Path, log: C.RunLog) -> dict:
    rc, out, err = C.run([
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1),
        "-InFile", str(pptx), "-PdfOut", str(pdf), "-PngDir", str(png_dir),
    ], timeout=300)
    log.kv("com_exit", rc)
    if out.strip():
        log.info(f"com stdout: {out.strip()[:300]}")
    if err.strip():
        log.warn(f"com stderr: {err.strip()[:300]}")
    if rc == 0 and pdf.is_file():
        slides = re.search(r"slides=(\d+)", out)
        return {"backend": "powerpoint_com", "ok": True,
                "reported_slides": int(slides.group(1)) if slides else None}
    return {"backend": "powerpoint_com", "ok": False,
            "error": (out or err).strip()[:300], "exit": rc}


def render_with_soffice(pptx: Path, pdf: Path, png_dir: Path, soffice: str, log: C.RunLog) -> dict:
    outdir = pdf.parent
    rc, out, err = C.run([soffice, "--headless", "--convert-to", "pdf", "--outdir",
                          str(outdir), str(pptx)], timeout=300)
    if rc != 0 or not pdf.is_file():
        return {"backend": "libreoffice", "ok": False, "error": (out + err).strip()[:300]}
    made = False
    if C._which("pdftoppm"):
        stem = png_dir / "slide"
        png_dir.mkdir(parents=True, exist_ok=True)
        rc2, o2, e2 = C.run([C._which("pdftoppm"), "-png", "-r", "120", str(pdf), str(stem)], timeout=300)
        made = rc2 == 0
    return {"backend": "libreoffice", "ok": True, "png_via_poppler": made}


def normalise_png_names(png_dir: Path, log: C.RunLog) -> list[Path]:
    """PowerPoint exports localised names (幻灯片N.PNG). Rename to slide-NN.png so the
    evidence package is locale independent."""
    found = [p for p in png_dir.iterdir() if p.suffix.lower() == ".png"]
    numbered = []
    for p in found:
        m = re.search(r"(\d+)", p.stem)
        if m:
            numbered.append((int(m.group(1)), p))
    numbered.sort(key=lambda t: t[0])
    out = []
    for n, p in numbered:
        target = png_dir / f"slide-{n:02d}.png"
        if p != target:
            if target.exists():
                target.unlink()
            p.rename(target)
        out.append(target)
    if out:
        log.info(f"normalised {len(out)} slide images to slide-NN.png")
    return out


def find_pngs(png_dir: Path) -> list[Path]:
    return sorted(png_dir.glob("*.png"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))


def analyse(png_path: Path) -> dict:
    from PIL import Image
    import numpy as np
    im = Image.open(png_path).convert("RGB")
    w, h = im.size
    small = np.asarray(im.resize((max(1, w // 4), max(1, h // 4))), dtype=np.float32)
    ink_mask = ~(small > 245).all(axis=2)
    ink = float(ink_mask.mean())
    gray = 0.299 * small[:, :, 0] + 0.587 * small[:, :, 1] + 0.114 * small[:, :, 2]
    strip_rows = max(1, small.shape[0] // 33)
    strip_ink = float(ink_mask[-strip_rows:, :].mean())
    return {"file": png_path.name, "width": w, "height": h,
            "ink_ratio": round(ink, 4), "gray_std": round(float(gray.std()), 2),
            "bottom_strip_ink": round(strip_ink, 4),
            "blank": ink < 0.005, "crowded": ink > 0.55}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    work = Path(args.work).resolve()
    pptx = Path(args.pptx).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / (pptx.stem + ".pdf")
    png_dir = out_dir / "png"
    png_dir.mkdir(parents=True, exist_ok=True)

    log = C.RunLog(work / "run.log")
    log.section("M8b render")

    caps = C.load_json(work / "capabilities.json", default={}) or {}
    ps1 = Path(__file__).resolve().parent / "render_pptx.ps1"

    result: dict = {"backend": "none", "ok": False, "slides": []}
    if caps.get("powerpoint_com") and ps1.is_file():
        result = render_with_powerpoint(pptx, pdf, png_dir, ps1, log)
        result["pdf"] = str(pdf) if pdf.is_file() else None
    if not result.get("ok") and caps.get("office_cli"):
        alt = render_with_soffice(pptx, pdf, png_dir, caps["office_cli"], log)
        alt["pdf"] = str(pdf) if pdf.is_file() else None
        result = alt
    if not result.get("ok"):
        log.error("no rendering backend available; no preview will be produced")
        C.save_json(work / "render-report.json", {
            "_schema": "scholar-narrative/render-report/v1",
            "status": "unavailable", "backend": None,
            "reason": result.get("error") or "no backend",
            "note": "No preview was fabricated. The deck itself may still be valid.",
        })
        return 3

    pngs = normalise_png_names(png_dir, log)
    slides = [analyse(p) for p in pngs]
    blanks = [s["file"] for s in slides if s["blank"]]
    crowded = [s["file"] for s in slides if s["crowded"]]

    report = {
        "_schema": "scholar-narrative/render-report/v1",
        "status": "rendered",
        "backend": result["backend"],
        "pdf": Path(result["pdf"]).name if result.get("pdf") else None,
        "pdf_sha256": C.sha256_file(pdf) if pdf.is_file() else None,
        "slide_images": len(pngs),
        "slides": slides,
        "findings": {
            "blank_slides": blanks,
            "crowded_slides": crowded,
            "resolution": f"{slides[0]['width']}x{slides[0]['height']}" if slides else None,
        },
        "note": "Ink ratio and bottom-strip density are crowding proxies, not overflow detection. "
                "Overflow is checked structurally in M8a and visually in the review record.",
    }
    C.save_json(work / "render-report.json", report)
    log.kv("backend", result["backend"])
    log.kv("png_slides", len(pngs))
    log.kv("blank", blanks)
    log.kv("crowded", crowded)
    log.info(f"M8b done in {log.elapsed()}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
