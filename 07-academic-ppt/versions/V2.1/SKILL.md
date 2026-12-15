---
name: scislideguard
description: Build or edit an academic PowerPoint deck on a supplied .pptx template so that every claim traces to a source passage, numbers match the source, and edits change only the authorised object. Use when the task supplies a paper, data table or existing deck together with a template and asks for a presentation, speaker notes, a figure slide, or a targeted edit of an existing slide. Do not use for free-form slide design without source material, for spreadsheet analysis, or for tasks whose deliverable is a document rather than a deck.
---

# SciSlideGuard

Version 2.1. Evidence-grounded academic presentation generation and editing.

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

## Execution order

1. read the real inputs (`case.json` plus `material.json` and `artifacts/slide-workorder.json`
   when present) and the supplied template or deck;
2. extract the evidence ledger (page, section, bounding box, numbers and units);
3. plan: an agent plans semantically, or the deterministic planner is used as a fallback;
4. validate the plan against the ledger (unknown evidence ids, untraceable numbers, slide
   count, language);
5. generate natively on the template's layouts, or edit the one authorised object;
6. render for real (PowerPoint COM, LibreOffice, or the runtime's renderer);
7. validate science, scope and visuals;
8. publish `result.json` and re-validate the published file against the contract.

### Agent-side planning interface

An agent running in the harness can own step 3 instead of accepting rule-based selection:

```bash
python scripts/planning_api.py prepare --case /input/case.json --work /app/work
python scripts/planning_api.py revise  --work /app/work --plan /app/work/revised-plan.json
python scripts/planning_api.py execute --case /input/case.json --work /app/work \
        --out /app/output --plan /app/work/revised-plan.json
```

`prepare` writes `planning-brief.json`: every evidence record with id, section, page, quote
and numeric values, the template layouts, and the plan schema. `revise` accepts a plan whose
slides carry `role`, `title`, `claim`, `bullets`, `evidence_ids` and a `transform` of
`verbatim`, `summarize`, `translate` or `restructure`; a verbatim claim must occur in the
cited text, a summarised or translated claim must keep every number inside the cited
evidence, and the slide count and language must match the request. A plan that fails these
checks is rejected with the list of problems and nothing is rendered. `execute` runs
prepare, revises the plan and then the full native pipeline with `--plan`. Without a plan
the deterministic planner is used unchanged, so the agent path is optional rather than a
replacement.

## The output contract is discovered, not assumed

`material.json` and `artifacts/slide-workorder.json` next to `case.json` are read when the
runtime supplies them, so material paths and requirements are found even when `case.json`
carries none.

`case.json` carries an `output_contract` whose shape varies between cases: a `fields` map, a
flat `{"field": "type"}` shorthand, a bare list of required names, or nothing at all. The
official public interface example names seven root fields — `case_id`, `status`,
`editable_source`, `export_artifact`, `content_map`, `compliance_checks`, `exceptions` — as
a plain list of names; those names are supported explicitly with the artifacts mapped onto
them, and the descriptive list is treated as a list of required fields rather than as a JSON
Schema.

When the contract is a schema (nested `properties`/`fields`, `items`, `required`, `type`,
`enum`, `additionalProperties`, `nullable`), `scripts/contract_adapter.py` validates the result
recursively: object properties, array items, nested `required` keys, type mismatches,
enumeration violations, disallowed additional properties and `null` in a non-nullable field
are all reported with their JSON path. A declared field that cannot be filled is emitted as
`null` and reported, and the run is downgraded from `success` to `partial`. The `result.json`
that was written is re-read and validated again after publication; if it fails, the status is
downgraded and the problems are recorded in `_meta.run.contract_problems`.

## What is checked, and what is not

**Claims.** `scripts/evidence_ledger.py` extracts passages with page and bounding box, splits
them into sentences, and records their numeric values and units. The deterministic planner
copies a source sentence whole; it never paraphrases, and a sentence longer than the box is
cut at a clause boundary only beyond 300 characters. An agent-authored claim may summarise,
translate or reorder, but only through `planning_api.revise`, which requires the evidence ids
and a recorded transform. A caption that promises error bars over a mean-only chart is
replaced by an explicit data-disclosure note and never by invented spread bars.

**Numbers.** `scripts/validate.py` re-parses every number in the finished deck and requires a
matching value and unit in the ledger, with the unit conversions in `config/defaults.json`.
Numbers in a slide's own claims are additionally checked against the evidence *that slide
cites*, so a value taken from a different sample or condition is flagged
`claim_number_not_in_cited_evidence` for review. A number already present in a supplied deck
counts as sourced by that deck.

**Charts.** Every native chart in the finished deck is bound to the supplied data: category
order, series count, series names and every series point are compared with the data file; a
chart that matches no source is `chart_unbound`, a missing or extra series is
`chart_series_count_mismatch`, a renamed series is `chart_series_name_mismatch` and a point
that differs is `chart_data_mismatch` (all P0). Error bars are drawn natively
(`c:errBars`, custom plus/minus values) from a spread column supplied with the series
(`stdev`, `std_dev`, `sd`, `std`, `sem`, `stderr`, `std_error`, `error`, `err`, `yerr`,
`uncertainty`, or a top-level `yerr` aligned with the series) only when every point of that
series has a value; the drawn values are compared with the source and a missing or altered
bar is P0 `chart_error_bars_missing` / `chart_error_bar_value_mismatch` / `chart_error_bar_unbound`.
A chart that carries error bars when the data file has no spread column is P0
`fabricated_error_bars`. When the data holds means only, no bars are drawn and a caption that
promises them is replaced by an explicit data-disclosure note (or flagged P1
`caption_claims_error_bars_not_drawn` if the caption was supplied as fixed text).

**Equations.** In generated decks, a formula span inside a sentence is converted to native
Office Math (OMML, `a14:m` inside the text body) by `scripts/omml.py`: identifiers, numbers,
operators, relations, parentheses/brackets, fractions and sub/superscripts become a real
typeset equation that stays editable in PowerPoint and inherits the run's font size. The
conversion is conservative: a span is converted only when it states a relation (`=`, `<=`,
`>=`, `≈`, `→`), survives trimming of prose words, and re-linearises to the same digits as
the source; otherwise the sentence stays plain text. Each conversion is recorded in
`generation-report.json` (`equations`, `native_equations`), the inspector linearises every
OMML element (`omml.linearize_omml`), and `validate.py` checks that every recorded equation
is present in the PPTX with the same symbol/number signature (P0 `equation_missing`).
`set_text` removes stale OMML when it rewrites an object; `replace_text` leaves math intact.

**Plan and artifact agree.** `scripts/validate.py` re-reads the finished PPTX and the rendered
PDF and compares them with the slide plan: a content slide with a title and no body text is
`slide_body_empty`, a number or content word of the plan missing from the objects is
`content_number_missing` / `content_words_missing`, and a number present in the PPTX but
absent from the rendered PDF page is `rendered_content_missing`. All are P0. The example
that motivated this check: a slide whose only support was its own claim used to render as a
title with an empty body; the planner now always carries the claim into the body and the
validator would reject an empty one.

**Planning-time checks.** `planning_api.validate_plan` checks titles, claims and every bullet:
verbatim text must occur in the cited passage, every number must appear in the cited
evidence, a number qualified by a subject (`Sample A`, Chinese body/sample labels) must come
from a record naming the same subject, the text must share content words with its evidence
(so an unrelated fluent sentence is rejected), and the script of the text must match the
requested language. Source locators are recomputed from the evidence ids the agent actually
cited; the rule-based plan's locators are never inherited.

**Edits.** `scripts/pptx_edit.py` writes to the resolved object and verifies the write by
reading it back and hashing image bytes. The target is resolved strictly: physical page
numbers by default, Chinese `第N页` and `Slide N` / `Page N` accepted, body numbering only when
the instruction says `content slide N` or `正文第 N 页`; there is no cover offset, no
neighbouring-page fallback and no first-candidate choice. A text fragment or picture that
appears in more than one object, or not at all on the referenced page, yields no operation and
an explicit ambiguity. An instruction may carry several clauses separated by `;`/`；`/`。`/
newline/`and`: each clause is resolved on its own page and must resolve cleanly; if any clause
is ambiguous, missing, or conflicts with another clause on the same object, the whole edit is
refused with zero operations and the clause-level reason recorded. A clause that names a page
and supplies speaker-note text becomes a `set_notes` operation, which replaces that slide's
notes only. `scripts/pptx_diff.py` compares the object index before and after and authorises
the object **and the attribute** named by the operation: a style, geometry, chart or table
change on the authorised object is reported as `attribute_changed_outside_authorisation`.
Notes changes are authorised only for the slide named by a `set_notes` operation. Structural
parts (`ppt/presentation.xml`, `ppt/slideMasters/*`, `ppt/slideLayouts/*`, `ppt/theme/*`,
`ppt/notesMasters/*`) are hashed from their canonical XML and diffed separately: any change to
a master, layout, theme, notes master or deck size is recorded in `part_changes` and
`master_or_theme_changes` and classified as an unauthorised `structural_change`, never as an
allowed edit side effect.

## What this does not guarantee

- Semantic entailment is not decided mechanically: a claim is checked for provenance, not for
  whether the sentence means what the author intended. Anything the checks cannot settle is
  marked `needs_review` for a human.
- Chart checks cover the plotted values, categories and error-bar claims; a caption assertion
  that is not numeric (a trend word, a mechanism) is not verified against the series.
- Visual checking needs a real renderer. On a host without PowerPoint COM or LibreOffice the
  visual verdict is `BLOCKED`, and on Linux the container's renderer has not been exercised by
  this package's tests, so an overflow check there is geometric only. Overflow and bounds come
  from the layout engine's own metrics, not from a pixel model.
- Language is recorded and enforced on plans, but the deterministic planner does not translate
  a source sentence; a non-English deck is produced through `planning_api` with
  `transform: translate` or not at all. Agent-planned decks get speaker notes in the plan's
  language by default.
- Subject binding is a rule over named subjects (`Sample A`, `样品A`), not a semantic model: a
  claim that swaps two unnamed experimental conditions with identical wording can still pass
  the numeric check and is marked for review rather than certified.
- A renderer that returns no per-shape metrics (LibreOffice in this build) yields `PARTIAL`
  or `WARN`, never a full visual `PASS`; geometric checks from the PPTX remain valid.
- The wall-clock budget is enforced globally: render subprocess timeouts are cut to the
  remaining time of the run, and the repair loop stops when less than 60 s is left. The
  official harness's model-request and token budgets are not visible to this skill and are
  not claimed to be tracked.
- Multiple-instruction editing is limited to clauses that each carry a page reference (or a
  unique text pair) and an explicit replacement; compression or audience rewriting of an
  existing deck, animations and SmartArt are not implemented.
- OMML conversion covers relations, fractions, sub/superscripts and delimited groups; other
  constructs (matrices, integrals with limits, multi-line aligned equations) are left as plain
  text rather than guessed.
- Error bars are drawn only when the spread column is complete for every point; a partial
  spread column is disclosed and not drawn, and the spread's statistical meaning is taken
  from the column name rather than inferred.

## Failure handling

| Situation | Behaviour |
|---|---|
| No renderer (no PowerPoint COM, no LibreOffice) | Visual judgement is reported `BLOCKED`; the run cannot report `success` |
| Renderer dies between rounds | Render runs in a child process with bounded retries; the failure is recorded, not hidden |
| Instruction states no replacement text or image | No destructive operation is planned; the ambiguity is reported |
| Referenced page has no matching object, or the hint is out of range | No operation; the deck is left untouched and the run reports `failed` with the reason |
| More than one object matches the fragment or picture | No operation; the ambiguity is recorded rather than picking the first |
| Native chart matches no supplied data, or a point differs | P0 `chart_unbound` / `chart_data_mismatch`; the run cannot report `success` |
| Supplied spread column present but a chart point lacks its error bar, or bar values differ | P0 `chart_error_bars_missing` / `chart_error_bar_value_mismatch` |
| Error bars drawn where the data has no spread column | P0 `fabricated_error_bars` |
| A recorded native equation is missing or altered in the PPTX | P0 `equation_missing` |
| One clause of a multi-clause edit is ambiguous or conflicts | Zero operations; the whole edit is refused with the clause-level reason |
| A master, layout, theme, notes master or slide size changes | Unauthorised `structural_change` recorded; run cannot report `success` |
| Contract schema violated after publication | Published `result.json` re-validated, status downgraded, problems recorded |
| Declared required field unfillable | Field null, reason recorded, status `partial` |
| A write does not change the object | Operation reported `no_change`, never `done` |
| Repair does not converge | The last validated state is kept and the remaining defect is reported as P0 |

## Files

- `scripts/run.py` — pipeline entry point: probe, contract, evidence, inspect, plan, generate
  or edit, render, validate, bounded repair, publish.
- `scripts/contract_adapter.py` — case parsing, contract normalisation, result assembly.
- `scripts/evidence_ledger.py` — PDF/table/text ingestion, locators, numbers and units.
- `scripts/pptx_inspect.py` — template inventory and object index.
- `scripts/slide_planner.py` — slide roles, layout scoring, sentence selection, strict edit planning.
- `scripts/planning_api.py` — agent-callable `prepare` / `revise` / `execute` planning interface.
- `scripts/pptx_generate.py` — native generation on the template's own layouts.
- `scripts/omml.py` — conservative formula-span to OMML conversion and linearisation.
- `scripts/pptx_edit.py` — transactional object-level editing (text, image, notes).
- `scripts/pptx_diff.py` — semantic diff and scope report.
- `scripts/pptx_render.py` — PDF and per-slide PNG rendering plus renderer-side metrics.
- `scripts/validate.py` — structure, science and visual checks.
- `scripts/versioning.py` — snapshots, rollback, change and version records.
- `scripts/runtime_probe.py` — runtime capability probe.
- `config/defaults.json` — budgets, thresholds, unit conversions, layout rules.

Details: `reference/contract-handling.md`, `reference/evidence-ledger.md`,
`reference/layout-and-generation.md`, `reference/editing-and-scope.md`,
`reference/validation-and-repair.md`. A worked request is in `examples/minimal-example.md`.
