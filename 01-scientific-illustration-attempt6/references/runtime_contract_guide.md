# Runtime contract guide

The skill is written to run unchanged in three environments: a local folder, the
official container (`/input`, `/app/work`, `/app/output`), and a test harness that
passes explicit paths. Nothing assumes a working directory.

## 1. Directory resolution

| Role | Flag | Order |
|---|---|---|
| input | `--input` | the flag, then `/input` if it exists, then `./input` |
| work | `--work` | the flag, then `/app/work`, then `./work` (created) |
| output | `--out` | the flag, then `/app/output`, then `./output` (created) |

A path that does not exist is created for work and output; a missing input is an
error (exit 2), never an empty run.

## 2. case.json

```json
{
  "case_id": "T04-SYNTHETIC-CHART-001",
  "task": "Draw a bar chart from the supplied CSV.",
  "output_contract": { "type": "object", "properties": { "...": {} } }
}
```

- `case_id` is copied verbatim into `result.json`. When absent, the id is derived
  from the input folder name and `case_id_source` says so.
- `task` (or `task.md`) is the work order. If it names a specific figure, a specific
  relationship, or a specific source file, the spec should follow it literally.
- `output_contract` is optional. When present it is used; when absent the result
  carries `fallback_semantic_v1` and states that no official schema was available.

## 3. output_contract adaptation

The contract may arrive in any of these shapes, all handled:

1. a JSON file next to `case.json` (`output_contract.json`, `contract.json`);
2. a nested object inside `case.json` (search is recursive over known keys);
3. a fenced ```json block inside `task.md`;
4. a JSON-Schema document (`properties` + `required`), a flat `{field: description}`
   map, or a list of field names.

Filling works by semantic similarity between the schema field names and the six
slots this skill always computes:

| Slot | Typical contract names |
|---|---|
| `case_id` | case_id, id, task_id, instance |
| `status` | status, result, outcome |
| `artifacts` | artifacts, files, outputs, figures, paths |
| `sources` | sources, evidence, references, provenance |
| `uncertainties` | uncertainties, caveats, limitations, notes |
| `changes` | changes, edits, diff, modifications |

`result.json.output_contract` records `schema_source` (`case_output_contract`,
`sibling_file`, `task_markdown`, or `fallback_semantic_v1`), the fields it filled,
any field it could not map, and any required field left empty. A required field with
no plausible source is reported as unfilled rather than filled with an empty string.

## 4. result.json

```json
{
  "case_id": "...",
  "status": "success | partial | failed",
  "status_reason": "...",
  "task_type": "generate",
  "summary": "...",
  "artifacts": [{"id": "svg", "path": "figure.svg", "bytes": 0, "sha256": "...", "width": 680.3}],
  "sources": {"materials": [...], "evidence": [...], "coverage": {...}},
  "uncertainties": [...],
  "changes": [...],
  "validation": {"ok": true, "counts": {"P0": 0}, "findings": [], "metrics": {}},
  "environment": {...},
  "diagram": {...},
  "output_contract": {...},
  "layout": {"mode": "layered", "warnings": [], "scale": 1.0},
  "timing": {"seconds": 1.4}
}
```

Status semantics:

- `success` — SVG produced, no P0, all requested formats passed inspection.
- `partial` — delivered with a stated gap: remaining P0, a failed export, a degrading
  finding (e.g. CJK text without a CJK font), or `--skip-render`.
- `failed` — no editable SVG could be produced.

`status_reason` always names the first cause. A `partial` that hides its reason is a bug.

## 5. Budgets

| Limit | Value | How the skill stays inside it |
|---|---|---|
| model requests | 64 per case | the pipeline is deterministic; one build is four tool calls |
| wall clock | 900 s | a 15-element figure builds and exports in ~2 s locally |
| response tokens | 16384 | `result.md` is short; the JSON is written to disk |
| text files | ≤ 50, ≤ 500 KB each, ≤ 2 MB total | 11 outputs, largest well under 500 KB |
| symlinks | none | all paths are regular files |

## 6. Portability and path rules

- Every path in `result.json` is relative to the output directory.
- `prepare` (1.5.0) is the recommended first call: it runs the same intake and writes
  `brief.md`, `task_brief.json` and `spec.skeleton.json`; candidates are unverified and
  must be checked against the quoted `EVD-####` ids before building.
- Material discovery, CSV dataset paths and output references must resolve inside the
  authorised input (`/input`) and output (`/app/output`) directories. `../`, absolute
  escapes, symlinks and junctions are rejected; rejected `case.json` references are
  listed in `digest.json.warnings`, rejected dataset specs degrade the run to `partial`.
- Status is reconciled after writing: the CLI summary, `result.json`, `run_report.json`
  and exit code all report the post-contract, post-write status. Imported
  `output_contract` objects are projected recursively (nested objects/arrays,
  `additionalProperties: false`, local `$ref`, `allOf`); `jsonschema` validates when installed.
- No absolute personal path, hostname or user name appears in the deliverables; absolute
  paths in the `environment` block describe the runtime that produced the file.
- Rendering degrades through a documented chain (cairosvg → browser → Pillow for PNG;
  internal vector writer → browser print → cairosvg for PDF) and reports which backend
  was used and why the others were rejected.
