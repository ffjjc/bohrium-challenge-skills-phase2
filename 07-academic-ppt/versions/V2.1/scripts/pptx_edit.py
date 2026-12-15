"""Object-level transactional editing.

Edits are applied to a working copy. Each operation records what it touched, and
the transaction is committed only when the structural diff shows the authorised
object changed and nothing else did. Failure restores the pre-edit snapshot.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import zipfile

from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.parts.image import Image, ImagePart
from pptx.util import Pt

import omml


def _rich_text(text_frame):
    """Text of a frame including any inline OMML equations, in reading order."""
    try:
        return "\n".join(omml.paragraph_text_with_math(p._p) for p in text_frame.paragraphs)
    except Exception:
        return text_frame.text


def _iter_shapes(slide):
    for sh in slide.shapes:
        yield sh


def find_shape(slide, shape_id=None, name=None):
    hits = []
    for sh in _iter_shapes(slide):
        if shape_id is not None and str(sh.shape_id) == str(shape_id):
            hits.append(sh)
        elif name is not None and sh.name == name:
            hits.append(sh)
    if len(hits) > 1:
        return None, "ambiguous"
    if not hits:
        return None, "not_found"
    return hits[0], "resolved"


def replace_in_runs(text_frame, find, replace):
    """Replace inside runs, preserving formatting; spans are merged conservatively."""
    if not find:
        return {"status": "skipped", "reason": "empty_find"}
    for para in text_frame.paragraphs:
        runs = list(para.runs)
        for run in runs:
            if find in run.text:
                run.text = run.text.replace(find, replace)
                return {"status": "done", "strategy": "single_run", "runs_touched": 1}
        joined = "".join(r.text for r in runs)
        if find in joined:
            start = joined.index(find)
            end = start + len(find)
            pos = 0
            span, first_idx = [], None
            for i, r in enumerate(runs):
                r_start, r_end = pos, pos + len(r.text)
                if r_end > start and r_start < end:
                    span.append((i, r_start, r_end))
                    if first_idx is None:
                        first_idx = i
                pos = r_end
            if first_idx is None:
                continue
            first = runs[first_idx]
            fi_start, fi_end = span[0][1], span[0][2]
            head = first.text[: start - fi_start]
            tail_run = runs[span[-1][0]]
            tail = tail_run.text[end - span[-1][1]:]
            first.text = head + replace + (tail if len(span) == 1 else "")
            for i, _, _ in span[1:]:
                runs[i].text = ""
            if len(span) > 1:
                runs[span[-1][0]].text = tail
            return {"status": "done", "strategy": "merged_span", "runs_touched": len(span),
                    "formatting_source": "first_run_of_span"}
    return {"status": "not_found"}


def set_text_preserving_first_run(text_frame, text):
    paras = list(text_frame.paragraphs)
    if not paras:
        text_frame.text = text
        return {"status": "done", "strategy": "fresh_frame"}
    first = paras[0]
    runs = list(first.runs)
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r.text = ""
        for p in paras[1:]:
            p._p.getparent().remove(p._p)
        return {"status": "done", "strategy": "first_run_replaced"}
    first.add_run().text = text
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    return {"status": "done", "strategy": "new_run_in_first_paragraph"}


def _media_partnames(prs):
    names = set()
    for part in prs.part.package.iter_parts():
        try:
            names.add(str(part.partname))
        except Exception:
            continue
    return names


def _image_sha(shape):
    try:
        blob = shape.part.related_part(shape._element.blipFill.blip.rEmbed).blob
        return hashlib.sha256(blob).hexdigest()
    except Exception:
        return None


def _shape_image_refcount(prs, shape):
    try:
        target = str(shape.part.related_part(shape._element.blipFill.blip.rEmbed).partname)
    except Exception:
        return 0, None
    count = 0
    for slide in prs.slides:
        for sh in slide.shapes:
            try:
                if str(sh.part.related_part(sh._element.blipFill.blip.rEmbed).partname) == target:
                    count += 1
            except Exception:
                continue
    return count, target


def replace_image(prs, slide, shape, new_image_path, force_isolate=True):
    """Point this one picture at a part holding the new bytes.

    The new image is added as its own part, so a slide that shared the old media part
    keeps the old picture; the caller verifies that by hashing both sides afterwards.
    """
    count, old_partname = _shape_image_refcount(prs, shape)
    old_sha = _image_sha(shape)
    got = slide.part.get_or_add_image_part(new_image_path)
    if isinstance(got, tuple):  # python-pptx returns (image_part, rId)
        new_part, rId = got
    else:
        new_part = got
        rId = slide.part.relate_to(new_part, RT.IMAGE)
    shape._element.blipFill.blip.rEmbed = rId
    new_sha = _image_sha(shape)
    isolated = str(new_part.partname) != str(old_partname)
    return {"status": "done",
            "strategy": "dedicated_part_for_new_bytes" if isolated else "reused_part_identical_bytes",
            "shared_refcount_before": count,
            "old_part": old_partname,
            "new_part": str(new_part.partname),
            "image_sha256_before": old_sha,
            "image_sha256_after": new_sha,
            "new_bytes_isolated": bool(isolated)}


def apply_operations(deck_path, plan, out_path, snapshot_path=None):
    """Apply the planned operations to a copy; return per-operation results."""
    if snapshot_path:
        os.makedirs(os.path.dirname(os.path.abspath(snapshot_path)), exist_ok=True)
        shutil.copy2(deck_path, snapshot_path)
    prs = Presentation(deck_path)
    results = []
    for op in plan.get("operations", []):
        kind = op.get("op")
        si = int(op.get("slide_index") or 0)
        if si >= len(prs.slides):
            results.append({"op": kind, "status": "failed", "reason": "slide_index_out_of_range"})
            continue
        slide = prs.slides[si]
        res = {"op": kind, "slide_index": si}
        if kind in ("replace_text", "set_text"):
            shape, how = find_shape(slide, op.get("shape_id"), op.get("shape_name"))
            if shape is None:
                results.append({**res, "status": "failed", "reason": how})
                continue
            if not shape.has_text_frame:
                results.append({**res, "status": "failed", "reason": "not_a_text_object"})
                continue
            res["shape_name"] = shape.name
            res["shape_id"] = shape.shape_id
            before = _rich_text(shape.text_frame)
            if kind == "replace_text":
                res.update(replace_in_runs(shape.text_frame, op.get("find"), op.get("replace") or ""))
                if res.get("status") == "done":
                    after = _rich_text(shape.text_frame)
                    if after == before:
                        res.update({"status": "no_change",
                                    "reason": "text identical after replacement"})
                    elif (op.get("replace") or "") and op["replace"] not in after:
                        res.update({"status": "failed", "reason": "replacement text absent after write"})
            else:
                removed_math = omml.remove_math(shape.text_frame._txBody)
                if removed_math:
                    res["equations_removed"] = removed_math
                res.update(set_text_preserving_first_run(shape.text_frame, op.get("text") or ""))
                if _rich_text(shape.text_frame) == before:
                    res.update({"status": "no_change", "reason": "text identical after write"})
        elif kind == "set_notes":
            notes = slide.notes_slide.notes_text_frame
            notes.text = op.get("text") or ""
            res.update({"status": "done", "strategy": "notes_replaced"})
        elif kind == "replace_image":
            shape, how = find_shape(slide, op.get("shape_id"), op.get("shape_name"))
            if shape is None:
                results.append({**res, "status": "failed", "reason": how})
                continue
            try:
                res.update(replace_image(prs, slide, shape, op["image"]))
                res["shape_name"] = shape.name
                got = shape.part.related_part(shape._element.blipFill.blip.rEmbed).blob
                want = open(op["image"], "rb").read()
                if hashlib.sha256(got).hexdigest() != hashlib.sha256(want).hexdigest():
                    res.update({"status": "failed", "reason": "image bytes after write do not match the replacement"})
            except Exception as exc:
                res.update({"status": "failed", "reason": str(exc)})
        else:
            res.update({"status": "failed", "reason": "unsupported_op"})
        results.append(res)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    prs.save(out_path)
    return {"schema": "scislideguard/edit-result/v1", "source": os.path.abspath(deck_path),
            "output": os.path.abspath(out_path), "operations": results,
            "all_ok": all(r.get("status") == "done" for r in results) if results else False}


def structural_snapshot(path):
    """Container-level facts used to distinguish re-serialisation from substantive change."""
    with zipfile.ZipFile(path) as zf:
        names = sorted(zf.namelist())
        info = {"members": len(names), "content_types_len": len(zf.read("[Content_Types].xml")) if "[Content_Types].xml" in names else 0,
                "slide_parts": [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)]}
    return info
