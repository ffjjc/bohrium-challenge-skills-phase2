# SciSlideGuard — reference: contract handling

The evaluator installs this skill as `/skills/weekly-skill` and runs it once per case with
`/input/case.json`, an optional `/input/task.md`, a work directory and an output directory.
No static result schema is published, so the contract is read from the case at run time.

## Inputs actually used

| Source | Used for |
|---|---|
| `case.json` | material paths, requirements, edit instruction, output contract |
| `task.md`, when present | cross-check of case id and slide count; conflicts are recorded, not resolved silently |
| paper PDF | evidence ledger: passages, captions, numbers with units |
| data table / chart payload | native tables and charts |
| figure images | picture slides when no numeric data exists for that figure |
| template `.pptx` | masters, layouts, placeholders, theme |
| deck `.pptx` | edit target and the baseline for "numbers already in the deck" |

Material paths are found by key name anywhere in the case tree, including list-valued keys
such as `figure_paths: [...]` or `image_path`. A path that cannot be resolved is reported;
nothing is dropped silently. Unknown top-level keys are recorded in
`unknown_top_keys` so a renamed field can be seen rather than inferred.

## Contract normalisation

`normalize_output_contract` accepts:

1. `{"fields": {"name": {"type": ...}}, "required": [...]}` — the documented form;
2. `{"name": "string"}` — shorthand, type only;
3. `{"required": [...]}` — names only, types unknown;
4. a bare list of field names — the form used by the official public interface example;
5. absent — the canonical payload is emitted whole and the run says so.

Nested `required` keys declared inside an object field or inside an array's item object are
checked against the produced value; missing ones are reported as
`nested_required_missing` and never silently accepted.

## Sidecar documents

When the runtime supplies `material.json` or `artifacts/slide-workorder.json` next to
`case.json` (the formal input layout described by the official execution contract), they are
read and scanned for material paths and requirements. A referenced `material*.json` or
`*workorder*.json` is parsed one further level. Absence of these files is normal and costs
nothing.

## Official root field names

The public interface example declares `case_id`, `status`, `editable_source`,
`export_artifact`, `content_map`, `compliance_checks`, `exceptions`. Each is produced:

| Field | Content |
|---|---|
| `editable_source` | the native `.pptx`, with byte size and SHA-256 |
| `export_artifact` | the rendered PDF (pages, SHA-256), the preview PNG set and the renderer used |
| `content_map` | per slide: role, title, claims, and the evidence records with page, section, label and quote |
| `compliance_checks` | structure / science / visual / template / scope check results |
| `exceptions` | every P1 issue, renderer gap and instruction ambiguity a reviewer must know |

Each declared field is resolved through an alias table
(`case_id`/`caseId`/`id`, `slides`/`pages`, `validation`/`checks`, ...). A value that no
declared name can receive is not emitted under an invented key.

## Assembly rules

- Declared fields are filled from the canonical payload; unresolved optional fields are
  omitted, unresolved required fields are `null` with a recorded reason.
- `case_id` is always present, verbatim from the case.
- `_meta` records generator, contract mode, resolved fields, unfilled required fields, run
  status, validation counts, scope status and metrics. It is omitted when the contract sets
  `additionalProperties: false`.
- If a declared required field cannot be filled, the run's status is downgraded to `partial`
  and the reason is written into `_meta.run.downgraded_because`.

## Outputs

`/app/output/result.json`, `presentation.pptx`, `presentation.pdf`, `previews/slide-N.png`,
plus `slide-plan.json`, `evidence-map.json`, `validation-report.json`, `change-log.json` and
`version-record.json` for inspection by a reviewer.
