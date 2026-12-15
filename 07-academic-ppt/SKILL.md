---
name: scislideguard
description: Build or edit an academic PowerPoint deck on a supplied .pptx template so that every claim traces to a source passage, numbers match the source, and edits change only the authorised object. Use when the task supplies a paper, data table or existing deck together with a template and asks for a presentation, speaker notes, a figure slide, or a targeted edit of an existing slide. Do not use for free-form slide design without source material, for spreadsheet analysis, or for tasks whose deliverable is a document rather than a deck.
---

# SciSlideGuard

Evidence-grounded academic presentation generation and editing.

The deck is an argument about a paper, so every sentence that looks like a finding must be
one the paper actually states, every number must appear in the source, and every edit must
leave the rest of the file byte-for-byte explainable. This skill enforces those three
properties mechanically rather than by careful writing.

## When this applies

Use it when the request provides at least one of: a paper PDF, a data table or chart
payload, an existing deck. And at least one of: a template to build on, an existing deck to
edit. Typical requests: "make a 10-slide group-meeting deck from this paper on this
template", "add a figure slide for Figure 3", "replace the figure on slide 1 without
touching the other slide that uses the same image".

It does not apply to: designing slides from imagination, building a deck without a template
or an existing deck, converting a deck to another format, or any task where the deliverable
is prose rather than a .pptx.

## How it is invoked

```bash
python scripts/run.py --case /input/case.json [--task-md /input/task.md] \
                      --work /app/work --out /app/output
```

`/app/output/result.json` is the deliverable; `/app/output/presentation.pptx` plus its PDF
export and per-slide PNGs are the artifacts. The entry point is also importable:
`run.run(case_path, task_md_path, work_dir, out_dir, config_path)`.

Inputs are read, never modified: the supplied deck is copied before any edit, and the
original is kept as a named version.

## The output contract is discovered, not assumed

`material.json` and `artifacts/slide-workorder.json` next to `case.json` are read when the
runtime supplies them, so material paths and requirements are found even when `case.json`
carries none. Nested `required` keys inside an object or array item are checked and reported.

`case.json` carries an `output_contract` whose shape varies between cases: a `fields` map, a
flat `{"field": "type"}` shorthand, a bare list of required names, or nothing at all. The
official public interface example names seven root fields — `case_id`, `status`,
`editable_source`, `export_artifact`, `content_map`, `compliance_checks`, `exceptions` — and
those names are supported explicitly with the same artifacts mapped onto them.
`scripts/contract_adapter.py` normalises all of these, maps canonical values onto the field
names the case declares, and never invents a name the case did not declare. A declared field
that cannot be filled is emitted as `null` and reported, and the run is downgraded from
`success` to `partial` rather than claiming a conformant result.

## The three guarantees, and what enforces each

**Claims are verbatim.** `scripts/evidence_ledger.py` extracts passages with page and
bounding box, splits them into sentences, and records their numeric values and units.
`scripts/slide_planner.py` selects sentences by score and copies them; it never paraphrases.
A sentence is truncated only when it exceeds the box, and an expression is kept whole rather
than cut mid-formula. Every slide records the evidence ids it used.

**Numbers match the source.** `scripts/validate.py` re-parses every number in the finished
deck and requires a matching value and unit in the ledger, with the unit conversions listed
in `config/defaults.json`. A number already present in a supplied deck counts as sourced by
that deck. Anything else is a P0 defect.

**Edits stay inside their scope.** `scripts/pptx_edit.py` writes to the resolved object and
verifies the write by reading it back and hashing image bytes. `scripts/pptx_diff.py`
compares the object index before and after, so XML re-serialisation is not reported as a
change and any unrelated object that changed is reported as unauthorised.

## Failure handling

| Situation | Behaviour |
|---|---|
| No renderer (no PowerPoint COM, no LibreOffice) | Visual judgement is reported `BLOCKED`; the run cannot report `success` |
| Renderer dies between rounds | Render runs in a child process with bounded retries; the failure is recorded, not hidden |
| Instruction states no replacement text or image | No destructive operation is planned; the ambiguity is reported |
| Target object cannot be resolved uniquely | No operation; ambiguity recorded, run reports the reason |
| A write does not change the object | Operation reported `no_change`, never `done` |
| Declared required field unfillable | Field null, reason recorded, status `partial` |
| Repair does not converge | The last validated state is kept and the remaining defect is reported as P0 |

## Files

- `scripts/run.py` — pipeline entry point: probe, contract, evidence, inspect, plan, generate
  or edit, render, validate, bounded repair, publish.
- `scripts/contract_adapter.py` — case parsing, contract normalisation, result assembly.
- `scripts/evidence_ledger.py` — PDF/table/text ingestion, locators, numbers and units.
- `scripts/pptx_inspect.py` — template inventory and object index.
- `scripts/slide_planner.py` — slide roles, layout scoring, sentence selection, edit planning.
- `scripts/pptx_generate.py` — native generation on the template's own layouts.
- `scripts/pptx_edit.py` — transactional object-level editing.
- `scripts/pptx_diff.py` — semantic diff and scope report.
- `scripts/pptx_render.py` — PDF and per-slide PNG rendering plus renderer-side metrics.
- `scripts/validate.py` — structure, science and visual checks.
- `scripts/versioning.py` — snapshots, rollback, change and version records.
- `scripts/runtime_probe.py` — runtime capability probe.
- `config/defaults.json` — budgets, thresholds, unit conversions, layout rules.

Details: `reference/contract-handling.md`, `reference/evidence-ledger.md`,
`reference/layout-and-generation.md`, `reference/editing-and-scope.md`,
`reference/validation-and-repair.md`. A worked request is in `examples/minimal-example.md`.
