# Scientific visualisation rules used by this skill

These are the conventions the layout engine and the validator enforce. They are
deliberately conservative: a figure that follows them is readable in print and
does not encode meaning in colour alone.

## 1. Semantic grammar

Every element carries three independent signals:

| Signal | Encodes | Example |
|---|---|---|
| shape | entity category | enzyme = hexagon, gene = rounded box, compartment = dashed box |
| colour | entity category | enzymes green, receptors orange, genes blue (Okabe–Ito) |
| marker | relation type | arrowhead = activation, bar = inhibition, diamond = binding |

Because the three signals are redundant, the figure survives greyscale printing
and colour-vision deficiency. No relation is ever distinguished by colour alone.

## 2. Relation vocabulary

| Type | Marker | Meaning |
|---|---|---|
| activation | filled arrowhead | promotes, activates, induces |
| inhibition | T bar | inhibits, represses, reduces |
| binding | open diamond at the target | binds, forms a complex with |
| sequence | open arrowhead | next step in a procedure |
| transport | open arrowhead, dashed tail | moves between compartments |
| modification | filled arrowhead, labelled | phosphorylates, cleaves, methylates |
| regulation | open arrowhead | modulates without a stated direction |
| feedback | filled arrowhead, dashed | a loop back onto an upstream element |
| coexpression | plain line | observed together, no causal claim |
| membership | dotted line | part-of relation |
| association | plain line | reported association, no direction |

Inferred and conflicting relations are dashed. A conflict also carries a `?`
next to its label, and the legend states what the dashes mean.

## 3. Typography

- Base size 10.4 px at 96 dpi ≈ 7.8 pt; the minimum allowed body size is 7.4 px ≈ 5.5 pt.
- A figure that would need smaller text is re-laid out (more rows, or split into panels)
  rather than shrunk. The layout engine records the scale it applied.
- Labels are centred inside their shape; multi-word labels wrap at word boundaries,
  at most three lines.
- Units stay attached to their axis label, not to individual tick values.

## 4. Composition

- Flow reads left to right, top to bottom. Rows are never reversed: a right-to-left
  row forces the reader to reverse direction mid-figure.
- Connectors are routed around unrelated nodes. A collision is reported (SV010), not hidden.
- Compartment boxes enclose only their members. When members are scattered, the group
  becomes a dashed label chip rather than a box that would misstate containment.
- The legend repeats every encoding actually used, generated from the drawing, not typed.
- Titles state what the figure shows; the subtitle carries the provenance note
  (source file, page, "synthetic example"), never a claim.

## 5. Print sizes

| Preset | Width | Use |
|---|---|---|
| single_column | 90 mm | one-column journal figure |
| double_column | 180 mm | two-column journal figure (default) |
| slide | 254 mm | 16:9 talk slide |
| canvas_1200 | 1200 px | screen/HTML embedding |

The canvas is computed at 96 dpi so that 1 px = 0.2646 mm; the PDF page box is
the same width in millimetres. A 180 mm figure at 300 dpi is 2126 px wide.

## 6. Data figures

- Bars start at zero. The axis maximum is chosen from 1/2/2.5/5 × 10^k steps so the
  tallest bar sits just under the top tick.
- Values are printed above bars only while they stay legible (≤ 18 bars).
- Missing values are gaps and are reported; they are never imputed or dropped silently.
- Series colours come from the same palette as entity categories, and the legend is
  rebuilt from the current data on every edit.

## 7. What this skill refuses to do

- Draw a relation that has no support in the material without marking it.
- Put a number in a label that the cited evidence does not contain.
- Claim a render succeeded when the file failed inspection.
- Recolour or restyle anything outside the edit request.
