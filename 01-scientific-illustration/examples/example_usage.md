# Example usage

## 1. The bundled demo case

```bash
python scripts/pipeline.py demo --out ./demo-out
```

What it does: reads `examples/demo_case/input/materials.md` (a synthetic mTORC1 /
autophagy paragraph, marked as an example in the file itself), indexes it, builds
`examples/demo_case/spec.json`, validates, renders and writes `result.json`.

Expected outcome: `status: success`, `P0/P1/P2: 0/0/0`, three artefacts, evidence
resolution 100 %.

## 2. A mechanism figure, step by step

```bash
python scripts/pipeline.py intake --input ./case --work ./work
```

`work/digest.json` now lists sentences as `EVD-0001`… Read them, then write:

```json
{
  "title": "EGFR-MAPK signalling with negative feedback",
  "layout": {"mode": "layered", "columns": 3},
  "groups": [{"id": "nucleus", "label": "Nucleus", "type": "compartment"}],
  "entities": [
    {"id": "egfr", "label": "EGFR", "category": "receptor", "evidence": ["EVD-0001"]},
    {"id": "ras",  "label": "RAS",  "category": "protein",  "evidence": ["EVD-0002"]},
    {"id": "erk",  "label": "ERK",  "category": "enzyme",   "evidence": ["EVD-0004"]},
    {"id": "fos",  "label": "FOS",  "category": "gene",     "group": "nucleus", "evidence": ["EVD-0006"]}
  ],
  "relations": [
    {"source": "egfr", "target": "ras", "type": "activation", "label": "via GRB2/SOS", "evidence": ["EVD-0002"]},
    {"source": "erk",  "target": "fos", "type": "activation", "evidence": ["EVD-0006"]}
  ]
}
```

```bash
python scripts/pipeline.py build --input ./case --work ./work --out ./out --spec spec.json
```

Inspect `out/figure.svg` (open in a browser), `out/figure.png` (print preview) and
`out/ir.json` (what the tool believes the figure says).

## 3. A chart from a CSV

```json
{
  "title": "Dose-dependent viability loss",
  "data": [{"id": "D1", "path": "measurements.csv", "chart": "bar",
            "category_column": "Treatment",
            "value_columns": ["Viability (%)", "Apoptosis (%)"],
            "y_label": "Percentage of cells (%)"}],
  "export": {"preset": "single_column"}
}
```

The legend is generated from the series. If a column name is wrong, the build stops with
IR030 rather than plotting the other columns.

## 4. Editing

```json
{"operations": [
  {"op": "set_label", "target": "erk", "text": "ERK1/2"},
  {"op": "move", "target": "raf", "dx": 14, "dy": 18}
]}
```

```bash
python scripts/pipeline.py edit --input ./case --work ./work --out ./out \
       --ops ops.json --ir ./out/ir.json
```

`out/edit_log.json` shows each operation, the per-element diff, the unchanged ratio and
any change outside scope. Everything not named in `ops.json` keeps its geometry.

For an SVG this tool did not produce, use `--mode dom`; only the named elements change.

## 5. Reproducing a figure from a PDF

Drop the PDF into the input folder and run `intake`. Each page becomes sentences with
page locators; cite them exactly as for a text source. A scanned PDF without a text
layer yields no evidence ids and is reported as such — the tool does not guess.
