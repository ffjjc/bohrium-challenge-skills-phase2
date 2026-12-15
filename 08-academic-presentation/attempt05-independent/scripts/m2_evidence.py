"""M2 - evidence ledger.

Builds a page-anchored, hash-stamped inventory of what the source material actually
says. Every downstream claim must cite a unit from this ledger; the ledger is the only
place where scientific content may originate.

Extraction chain: pdftotext (official pdf-text-tool family) -> pypdf -> raw text file.
The PDF is read as-is: no pre-extracted answer layer is assumed or consumed.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

SECTION_RX = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(Abstract|Introduction|Background|Related Work|Methods?|"
    r"Materials and Methods|Experimental|Results?|Discussion|Conclusions?|Limitations?|"
    r"References|Acknowledg\w*|Supplementary)\s*$", re.I)
NUMBERED_HEADING_RX = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+([A-Z][A-Za-z0-9 ,\-:]{2,70})\s*$")
CAPTION_RX = re.compile(
    r"^\s*((?:Fig(?:ure)?\.?|Table|Tab\.?|Scheme)\s*\d+[A-Za-z]?)\s*[.:|\u2014\-]?\s+(.{8,})$", re.I)
# A caption starts at a line boundary and is followed by descriptive text. The separator
# is optional because typeset captions often run "Fig. 1 Overpotential ..." with no colon.
REF_START_RX = re.compile(r"^\s*(References|Acknowledg\w*)\s*$", re.I)
EQ_RX = re.compile(r"^\s*\(?\d{1,2}[a-z]?\)?\s*[A-Za-z].{0,60}[=<>].{0,60}$")


def extract_pages(path: Path, log: C.RunLog) -> tuple[list[str], str]:
    """Return per-page text and the backend actually used."""
    suffix = path.suffix.lower()
    if suffix in (".md", ".txt"):
        text = path.read_text(encoding="utf-8", errors="replace")
        return [text], "plain_text"

    backend = "none"
    pages: list[str] = []

    if C._which("pdftotext"):
        rc, out, err = C.run([C._which("pdftotext"), "-layout", "-enc", "UTF-8", str(path), "-"], timeout=120)
        if rc == 0 and out.strip():
            pages = out.split("\f")
            if pages and not pages[-1].strip():
                pages.pop()
            backend = "pdftotext"
        else:
            log.warn(f"pdftotext failed rc={rc} {err.strip()[:200]}")

    if not pages:
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            pages = [(pg.extract_text() or "") for pg in reader.pages]
            backend = "pypdf"
        except Exception as exc:
            log.error(f"pypdf extraction failed: {exc}")

    if not pages:
        backend = "none"
    return pages, backend


def split_paragraphs(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", text)
    out: list[str] = []
    for b in blocks:
        b = C.normalise_text(b)
        if len(b) >= 40:
            out.append(b)
    if not out and text.strip():
        out = [C.normalise_text(text)]
    return out


def build_ledger(material: Path, pages: list[str], backend: str, prefix: str = "") -> dict:
    units: list[dict] = []
    sections: list[dict] = []
    current_section = "front matter"
    figs: list[dict] = []
    tables: list[dict] = []
    eqs: list[dict] = []
    empty_pages: list[int] = []
    caption_open: dict | None = None

    for pno, raw in enumerate(pages, start=1):
        text = raw.replace("\r\n", "\n")
        if not text.strip():
            empty_pages.append(pno)
            continue
        lines = text.split("\n")
        para_buf: list[str] = []

        def flush_para() -> None:
            nonlocal para_buf
            joined = C.normalise_text(" ".join(para_buf)) if para_buf else ""
            para_buf = []
            if len(joined) < 40:
                return
            uid = f"{prefix}S{pno}-P{sum(1 for u in units if u['page'] == pno) + 1}"
            units.append({
                "unit_id": uid,
                "kind": "paragraph",
                "page": pno,
                "section": current_section,
                "locator": C.make_locator("section", current_section, pno),
                "text": joined,
                "quantities": [{"value": q.value, "unit": q.unit, "raw": q.raw} for q in C.extract_quantities(joined)],
                "is_limitation": C.is_limitation_sentence(joined) or bool(
                    re.search(r"\blimitation", joined, re.I)),
            })

        for line in lines:
            stripped = line.strip()
            if not stripped:
                flush_para()
                caption_open = None
                continue
            # A caption often wraps onto following lines in the same block. Absorb them
            # until a blank line, a new caption or a heading ends the block.
            if caption_open is not None:
                is_new_caption = bool(CAPTION_RX.match(stripped))
                is_heading = bool(SECTION_RX.match(stripped) or NUMBERED_HEADING_RX.match(stripped))
                if not is_new_caption and not is_heading and len(stripped) < 400:
                    cap = caption_open.get("caption", "")
                    if len(cap) < 900:
                        caption_open["caption"] = (cap + " " + stripped).strip()
                        caption_open["quantities"] = [
                            {"value": q.value, "unit": q.unit, "raw": q.raw}
                            for q in C.extract_quantities(caption_open["caption"])]
                    continue
                caption_open = None

            m_cap = CAPTION_RX.match(stripped)
            if m_cap:
                flush_para()
                label, body = m_cap.group(1), m_cap.group(2).strip()
                kind = "figure" if label.lower().startswith(("fig", "scheme")) else "table"
                uid = f"{prefix}{'F' if kind == 'figure' else 'T'}{pno}-{label.replace(' ', '')}"
                item = {
                    "unit_id": uid,
                    "kind": kind,
                    "page": pno,
                    "section": current_section,
                    "label": label,
                    "locator": f"{kind}:{label}@p{pno}",
                    "caption": body[:600],
                    "quantities": [{"value": q.value, "unit": q.unit, "raw": q.raw}
                                   for q in C.extract_quantities(body)],
                }
                units.append(item)
                (figs if kind == "figure" else tables).append(item)
                caption_open = item
                continue
            m_sec = SECTION_RX.match(stripped) or NUMBERED_HEADING_RX.match(stripped)
            if m_sec and len(stripped) < 90:
                flush_para()
                title = stripped.strip(" .:")
                current_section = title
                sections.append({"title": title, "page": pno})
                continue
            if EQ_RX.match(stripped) and any(ch in stripped for ch in "=<>"):
                flush_para()
                uid = f"{prefix}E{pno}-{len(eqs) + 1}"
                item = {"unit_id": uid, "kind": "equation", "page": pno, "section": current_section,
                        "label": f"E{pno}-{len(eqs) + 1}", "locator": f"equation:{uid}@p{pno}",
                        "text": stripped[:400]}
                units.append(item)
                eqs.append(item)
                continue
            para_buf.append(stripped)
        flush_para()

    limitations = [u for u in units if u.get("is_limitation") and u["kind"] == "paragraph"]

    return {
        "_schema": "scholar-narrative/evidence-ledger/v1",
        "_note": "Internal evidence inventory. Locators are derived, not official field values.",
        "material": {
            "path": material.name,
            "sha256": C.sha256_file(material),
            "bytes": material.stat().st_size,
            "pages": len(pages),
            "extraction_backend": backend,
            "empty_pages": empty_pages,
        },
        "sections": sections,
        "units": units,
        "figures": figs,
        "tables": tables,
        "equations": eqs,
        "limitations": [{"unit_id": u["unit_id"], "page": u["page"], "text": u["text"][:500]}
                        for u in limitations],
        "stats": {
            "units": len(units),
            "paragraphs": sum(1 for u in units if u["kind"] == "paragraph"),
            "figures": len(figs),
            "tables": len(tables),
            "equations": len(eqs),
            "pages_with_text": len(pages) - len(empty_pages),
            "limitation_sentences": len(limitations),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--material", default=None, help="explicit material path; else every material from M1")
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M2 evidence ledger")

    normalized = C.load_json(work / "input-normalized.json")
    if normalized is None:
        log.error("input-normalized.json missing; run M1 first")
        return 2

    if args.material:
        materials = [Path(args.material).resolve()]
    else:
        cands = [Path(m["resolved"]) for m in normalized.get("materials", []) if m.get("exists")]
        docs = [p for p in cands if p.suffix.lower() in (".pdf", ".md", ".txt")]
        materials = docs or cands
    materials = [p for p in materials if p.is_file()]
    if not materials:
        log.error("no readable source material found")
        C.save_json(work / "m2-status.json", {"status": "material_missing", "reason": "no material file readable"})
        return 3

    multiple = len(materials) > 1
    ledger_parts: list[dict] = []
    degraded: list[str] = []
    ocr_needed_pages: list[str] = []

    for idx, material in enumerate(materials, start=1):
        prefix = f"M{idx}-" if multiple else ""
        log.kv(f"material[{idx}]", f"{material.name} ({material.stat().st_size} B)")
        pages, backend = extract_pages(material, log)
        log.kv(f"pages[{idx}]", len(pages))
        log.kv(f"backend[{idx}]", backend)
        empty_pages = [i for i, t in enumerate(pages, 1) if not t.strip()]
        if len(empty_pages) == len(pages):
            log.error(f"material {material.name}: extraction produced no text (scanned or image-only)")
            degraded.append(f"{material.name}:no_text_layer")
            ocr_needed_pages.append(f"{material.name}:all")
            continue
        if empty_pages:
            degraded.append(f"{material.name}:pages_without_text_layer={empty_pages}")
            ocr_needed_pages.append(f"{material.name}:{empty_pages}")
        part = build_ledger(material, pages, backend, prefix=prefix)
        part["material_index"] = idx
        for u in part["units"]:
            u["material_index"] = idx
            u["material"] = material.name
        ledger_parts.append(part)
        for k, v in part["stats"].items():
            log.kv(f"{material.stem}:{k}", v)

    if not ledger_parts:
        log.error("no material yielded a text layer; cannot build a ledger")
        C.save_json(work / "m2-status.json", {
            "status": "material_missing", "reason": "no_text_layer",
            "materials": [m.name for m in materials],
            "ocr_backend": detect_ocr_backend(),
            "note": "Every material is image-only or unreadable with the available extraction tools; "
                    "OCR was probed and is recorded in ocr_backend.",
        })
        return 4

    def merge(key: str) -> list[dict]:
        out: list[dict] = []
        for part in ledger_parts:
            out.extend(part.get(key, []))
        return out

    total_pages = sum(p["material"]["pages"] for p in ledger_parts)
    primary = ledger_parts[0]
    ledger = {
        "_schema": "scholar-narrative/evidence-ledger/v2",
        "_note": "Internal evidence inventory. Locators are derived, not official field values. "
                 "With several materials, unit ids carry an M{i}- prefix.",
        "material": primary["material"],
        "materials": [
            {**p["material"], "material_index": p.get("material_index", i + 1)}
            for i, p in enumerate(ledger_parts)
        ],
        "sections": merge("sections"),
        "units": merge("units"),
        "figures": merge("figures"),
        "tables": merge("tables"),
        "equations": merge("equations"),
        "limitations": merge("limitations"),
        "degradation": {
            "degraded": bool(degraded),
            "reasons": degraded,
            "ocr_backend": detect_ocr_backend(),
            "pages_needing_ocr": ocr_needed_pages,
            "policy": "pages without a text layer are listed and never filled with invented content",
        },
        "stats": {
            "materials": len(ledger_parts),
            "units": sum(p["stats"]["units"] for p in ledger_parts),
            "paragraphs": sum(p["stats"]["paragraphs"] for p in ledger_parts),
            "figures": sum(p["stats"]["figures"] for p in ledger_parts),
            "tables": sum(p["stats"]["tables"] for p in ledger_parts),
            "equations": sum(p["stats"]["equations"] for p in ledger_parts),
            "pages": total_pages,
            "pages_with_text": sum(p["stats"]["pages_with_text"] for p in ledger_parts),
            "limitation_sentences": sum(p["stats"]["limitation_sentences"] for p in ledger_parts),
        },
    }
    C.save_json(work / "evidence-ledger.json", ledger)
    for k, v in ledger["stats"].items():
        log.kv(k, v)
    if degraded:
        for d in degraded:
            log.warn(f"degraded extraction: {d}")
    C.save_json(work / "m2-status.json", {
        "status": "ok" if not degraded else "degraded",
        "materials": [p["material"]["path"] for p in ledger_parts],
        "material_sha256": primary["material"]["sha256"],
        "stats": ledger["stats"],
        "backend": primary["material"]["extraction_backend"],
        "degraded": degraded,
    })
    log.info(f"M2 done in {log.elapsed()}s")
    return 0


def detect_ocr_backend() -> str | None:
    for name in ("tesseract", "ocrmypdf"):
        if C._which(name):
            return name
    return None


if __name__ == "__main__":
    raise SystemExit(main())
