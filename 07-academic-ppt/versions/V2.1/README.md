# SciSlideGuard

Version 2.1. Evidence-grounded academic presentation generation and editing, packaged as a Skill.

The point of the skill is that the slides it produces can be checked. A finding on a slide is a
sentence the source paper states, or a summary/translation recorded against the evidence it
came from; every number is matched against the source; every edit names one object and the
attribute it may change. Each of those is checked against the produced artifact rather than
asserted in a report. What the checks cannot settle — semantic entailment, a non-numeric
caption claim, and any visual verdict without a real renderer — is reported as `needs_review`,
`BLOCKED` or unverified instead of being counted as passed; `SKILL.md` lists those limits.

## Quick start

```bash
python -m pip install -r requirements.txt
python scripts/run.py --case /input/case.json --task-md /input/task.md \
                      --work /app/work --out /app/output
```

Outputs: `result.json` (contract-driven), `presentation.pptx`, `presentation.pdf`,
`previews/slide-N.png`, and inspection files (`slide-plan.json`, `evidence-map.json`,
`validation-report.json`, `change-log.json`, `version-record.json`).

## Pipeline

```
probe -> contract -> evidence -> inspect template/deck -> plan (agent or deterministic)
      -> generate | edit -> render -> validate -> bounded repair -> publish -> re-validate result.json
```

| Stage | Module | What it establishes |
|---|---|---|
| probe | `runtime_probe.py` | which renderer and fonts exist right now |
| contract | `contract_adapter.py` | the result shape this case expects |
| evidence | `evidence_ledger.py` | passages, captions, numbers with units, locators |
| inspect | `pptx_inspect.py` | template layouts/theme; deck object index |
| plan | `slide_planner.py` | slide roles, layouts, verbatim sentences, edit operations |
| generate | `pptx_generate.py` | native slides on the template's own layouts, native charts with data-bound error bars, OMML equations |
| edit | `pptx_edit.py` | verified object-level writes with media isolation (text, image, notes) |
| diff | `pptx_diff.py` | authorised versus unauthorised change, structural-part diff |
| render | `pptx_render.py` | PDF, per-slide PNG, text-bound metrics |
| validate | `validate.py` | structure, science, visual |
| versioning | `versioning.py` | snapshots, rollback, change and version records |

## Design decisions worth knowing

- **Verbatim claims.** The planner copies source sentences. It truncates only when a sentence
  exceeds the box, and never cuts an expression mid-formula.
- **Geometry-driven layout choice.** Layouts are scored on placeholder kinds and usable body
  area; layout order only breaks ties. A template that starts with a content layout and one
  that starts with `Title Only` behave alike.
- **Placeholders survive.** When a slide splits into text and a figure, the body placeholder is
  narrowed rather than deleted, so the outline view still shows the text.
- **Native over raster.** A figure with numeric data becomes a native chart; a spread column
  supplied with the series becomes native custom error bars verified against the source; an
  image is used only when there is nothing to redraw from.
- **Equations are real equations.** A formula span that states a relation is converted to
  native Office Math (OMML) and checked back against the generation report; prose and notation
  that are not safely convertible stay plain text.
- **Verified writes.** An edit is not "done" because a call returned; it is done when the
  object reads back changed and the other objects did not. Multi-clause instructions are
  resolved clause by clause and refused whole if any clause is ambiguous.
- **Design identity is protected.** Masters, layouts, themes, notes master and slide size are
  hashed from canonical XML before and after an edit; any change is unauthorised.
- **Honest status.** No renderer means `BLOCKED`, an unfillable declared field means `partial`,
  a missing replacement in the instruction means no destructive edit at all.

## Layout

```
SKILL.md                     skill instructions
SUBMISSION.md                submission statement (Chinese)
scripts/                     the pipeline (14 modules, including omml.py)
config/defaults.json         budgets, thresholds, unit conversions, layout rules
reference/                   contract, ledger, generation, editing, validation
examples/minimal-example.md  a worked request
requirements.txt, LICENSE
```

## Status of verification

Verified locally on Windows 11 with Python 3.12, PowerPoint 16.0 COM as renderer: eleven synthetic
cases (L01-L09 plus L01S with spread data and L04M multi-clause text+notes edit), a 36-test main
suite, 15 V2.1 feature tests (native OMML, data-bound error bars, structural-part diff,
multi-clause and notes editing), the 12-test V2.0 regression re-run on the V2.1 outputs, 5
official-interface tests, and the V1.0 baseline study. The official Linux container, its fonts
and its renderer have not been exercised; the `environment/resources.yaml` of the runtime was
not available. Treat local timings and visual results as indicative of the code, not of the
evaluation environment.

The fixtures are synthetic and labelled as such in their own content. They are not real
publications and the numbers in them are invented for testing.
