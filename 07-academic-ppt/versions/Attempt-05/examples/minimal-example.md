# Worked request

A ten-minute group-meeting deck from a paper, on the lab template.

## Input

```json
{
  "case_id": "demo-01",
  "task": "Build an academic presentation from the supplied paper.",
  "paper_path": "papers/paper.pdf",
  "template_path": "templates/lab-16x9.pptx",
  "figure_paths": ["figures/fig1.png", "figures/fig2.png"],
  "data_path": "data/fig1-data.csv",
  "requirements": {"audience": "group meeting", "duration_min": 10, "slide_count": 8, "language": "en"},
  "output_contract": {
    "required": ["case_id", "status", "slides", "evidence", "validation", "artifacts"],
    "fields": {
      "case_id": {"type": "string", "required": true},
      "status": {"type": "string", "enum": ["success", "partial", "failed"]},
      "slides": {"type": "array", "required": true},
      "evidence": {"type": "object", "required": true},
      "validation": {"type": "object", "required": true},
      "artifacts": {"type": "object", "required": true}
    }
  }
}
```

## Run

```bash
python scripts/run.py --case input/case.json --work work --out output
```

## What happens

1. Probe finds the renderer and the fonts it can use.
2. The contract is read as the `fields` form; six fields are expected.
3. The paper becomes an evidence ledger: passages with page and box, three figure captions,
   numbers with units. Running headers and author lines are dropped.
4. The template is inventoried: two masters, layout order that does not start with a title
   layout, theme fonts Georgia/Calibri.
5. Eight slides are planned: title, question, approach, three result slides tied to Figures 1-3,
   limitations, take-home. Figure 1 has numeric data, so it becomes a native bar chart; Figures
   2 and 3 become picture slides with their captions.
6. Every bullet is a source sentence, copied. Nothing is paraphrased.
7. The deck is generated on the template's own layouts, rendered to PDF and PNG, and checked.
8. `output/result.json` reports status, the eight slides with their evidence ids, the evidence
   map, the validation report and artifact paths.

## What it will refuse to do

If the paper reports `1.05 S cm-1` and a draft bullet says `about 1 S cm-1`, the validator
fails the run: `1` has no source. If Figure 1 had no numeric data, it would be placed as an
image rather than redrawn from guessed values.
