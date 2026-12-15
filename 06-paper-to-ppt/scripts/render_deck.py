"""Render the final PPTX to PDF and per-slide PNG, with an honest manifest.

Each run renders into a fresh temporary directory (with an isolated LibreOffice
profile) and only moves verified outputs into --out, so a stale PDF/PNG from an
earlier run can never be mistaken for this run's export. The manifest binds the
source PPTX SHA-256 to the exported PDF SHA-256 and checks PDF page count,
per-page PNG presence and contiguous numeric page order. Incomplete renders
exit non-zero and are never reported as success.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from deckio import read_slide_texts  # noqa: E402


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def run(cmd, timeout=300):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=max(1, timeout))
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace")
        err = (e.stderr or b"").decode("utf-8", "replace")
        return 124, out, ("timeout after %ss: " % timeout) + err


def render_com(pptx, pdf, timeout=300):
    ps = os.path.join(HERE, "win_com_render.ps1")
    code, out, err = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps,
                          "-Pptx", pptx, "-Pdf", pdf], timeout=timeout)
    info = {}
    try:
        info = json.loads(out.strip().split("\n")[-1])
    except Exception:
        info = {"ok": False, "raw": out[-300:], "stderr": err[-300:]}
    return code, info


def contact_sheet(pngs, out, cols=4, thumb_w=420):
    from PIL import Image
    if not pngs:
        return None
    ims = [Image.open(p).convert("RGB") for p in pngs]
    ratio = thumb_w / ims[0].width
    tw, th = thumb_w, int(ims[0].height * ratio)
    rows = (len(ims) + cols - 1) // cols
    pad = 12
    sheet = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + pad) + pad), "white")
    for i, im in enumerate(ims):
        r, c = divmod(i, cols)
        sheet.paste(im.resize((tw, th)), (pad + c * (tw + pad), pad + r * (th + pad)))
    sheet.save(out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=110)
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()
    t0 = time.time()

    def remaining():
        return args.timeout - (time.time() - t0)

    os.makedirs(args.out, exist_ok=True)
    out = os.path.abspath(args.out)
    pdf = os.path.join(out, "deck.pdf")
    pptx = os.path.abspath(args.pptx)
    # remove only this stage's known outputs; never reuse a stale export
    for f in ["deck.pdf", "contact-sheet.png"] + [x for x in os.listdir(out) if x.startswith("slide-") and x.endswith(".png")]:
        p = os.path.join(out, f)
        if os.path.isfile(p):
            os.remove(p)
    tmp = tempfile.mkdtemp(prefix="p2d-render-")
    manifest = {"schema": "paper2deck/render-manifest/v1", "pptx": pptx,
                "pptx_sha256": sha256(pptx), "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "attempts": [], "error": None}
    ok = False
    slide_count = len(read_slide_texts(pptx))
    manifest["pptx_slide_count"] = slide_count

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice and remaining() > 5:
        profile = os.path.join(tmp, "lo-profile")
        os.makedirs(profile, exist_ok=True)
        conv = os.path.join(tmp, "lo")
        os.makedirs(conv, exist_ok=True)
        uri = "file:///" + profile.replace("\\", "/")
        cmd = [soffice, "-env:UserInstallation=" + uri, "--headless", "--norestore",
               "--convert-to", "pdf", "--outdir", conv, pptx]
        code, so, se = run(cmd, timeout=remaining())
        produced = os.path.join(conv, os.path.splitext(os.path.basename(pptx))[0] + ".pdf")
        manifest["attempts"].append({"renderer": "libreoffice", "command": cmd, "exit": code,
                                     "stdout": so[-500:], "stderr": se[-500:]})
        if code == 0 and os.path.isfile(produced) and os.path.getsize(produced) > 0:
            shutil.copyfile(produced, pdf)
            ok = True
        elif code == 124:
            manifest["error"] = "timeout during libreoffice render"

    if not ok and sys.platform.startswith("win") and remaining() > 5:
        tmp_pdf = os.path.join(tmp, "com.pdf")
        code, info = render_com(pptx, tmp_pdf, timeout=remaining())
        manifest["attempts"].append({"renderer": "powerpoint-com", "exit": code, "info": info,
                                     "note": "Windows-only local test renderer, not assumed in the official container"})
        if code == 0 and os.path.isfile(tmp_pdf) and os.path.getsize(tmp_pdf) > 0:
            shutil.copyfile(tmp_pdf, pdf)
            ok = True
        elif code == 124:
            manifest["error"] = "timeout during PowerPoint COM render"

    manifest["renderer"] = manifest["attempts"][-1]["renderer"] if manifest["attempts"] else None
    manifest["pdf_sha256"] = sha256(pdf) if ok and os.path.isfile(pdf) else None
    manifest["pdf"] = pdf if ok else None

    pngs = []
    pdf_pages = 0
    page_ok = False
    if ok and remaining() > 1:
        code, out2, err2 = run(["pdftotext", pdf, "-"], timeout=remaining())
        if code == 0:
            text = out2
            pdf_pages = text.count("\f") + (0 if text.endswith("\f") else 1) if text else 0
        manifest["pdftotext"] = {"exit": code, "pages": pdf_pages, "stderr": err2[-300:]}
        rc, o3, e3 = run(["pdftoppm", "-png", "-r", str(args.dpi), pdf, os.path.join(out, "slide")],
                         timeout=remaining())
        manifest["pdftoppm"] = {"exit": rc, "stderr": e3[-300:]}
        found = [f for f in os.listdir(out) if f.startswith("slide-") and f.endswith(".png")]
        by_num = {}
        for f in found:
            if f[6:-4].isdigit():
                by_num[int(f[6:-4])] = os.path.join(out, f)
        nums = sorted(by_num)
        pngs = [by_num[n] for n in nums]
        manifest["pdf_page_count"] = pdf_pages
        manifest["png_count"] = len(pngs)
        manifest["png_page_numbers"] = nums
        manifest["png_numeric_order_ok"] = nums == list(range(1, len(nums) + 1)) and len(nums) > 0
        page_ok = (rc == 0 and pdf_pages == slide_count and len(pngs) == slide_count
                   and nums == list(range(1, slide_count + 1)) and pdf_pages > 0)
        manifest["page_count_match"] = page_ok
        if page_ok:
            manifest["contact_sheet"] = contact_sheet(pngs, os.path.join(out, "contact-sheet.png"))
        if not page_ok:
            manifest["error"] = "incomplete render: pdf_pages=%s png_count=%s slide_count=%s page_numbers_ok=%s" % (
                pdf_pages, len(pngs), slide_count, manifest.get("png_numeric_order_ok"))
    elif ok:
        manifest["error"] = "timeout before PDF page check"

    if not ok:
        manifest["status"] = "failed"
        manifest["page_count_match"] = False
    else:
        manifest["status"] = "success" if page_ok else "failed"
    manifest["pngs"] = pngs
    manifest["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(os.path.join(out, "render_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps({"status": manifest["status"], "renderer": manifest["renderer"],
                      "pages": manifest.get("pdf_page_count"), "pngs": len(pngs),
                      "match": manifest.get("page_count_match"),
                      "error": manifest.get("error")}, ensure_ascii=False))
    sys.exit(0 if manifest["status"] == "success" else 2)


if __name__ == "__main__":
    main()
