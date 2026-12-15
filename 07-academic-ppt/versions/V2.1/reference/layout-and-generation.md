# SciSlideGuard — reference: layout and generation

## Template inventory

`inspect_template` records masters, layouts, placeholder kinds and geometry, theme fonts and
colours, and a `template_fingerprint` over the parts that carry design identity. Generation
uses the supplied template in place: masters, theme and layout order are never rewritten.

## Layout choice is geometric

`select_layout` scores every layout of the template against what a slide needs:

- `title` placeholder present, worth more than anything else;
- a body placeholder that is actually usable: `body_area_ratio >= min_body_area_ratio`
  (0.15). A caption strip under a picture is not a content body;
- placeholder kinds that match the content (picture, table, chart);
- the body area fraction as a mild preference.

Layout order contributes `-0.001 * global_order`, which only breaks ties. A template whose
first layout is the content layout and one whose first layout is `Title Only` therefore
produce the same choices for the same needs. `assume_fixed_layout_order` is `false` in the
configuration, and the test suite checks that a fixed-order assumption degrades fidelity.

## Placement

- Title: the layout's title placeholder; the point size is chosen so the estimated wrapped
  height fits the placeholder, so a long title wraps instead of running off the page.
- Text plus visual: the body area is split horizontally. The body **placeholder is kept** and
  narrowed to the text region, so the outline view and placeholder semantics survive; the
  figure occupies the rest. It is removed only when the placeholder geometry is unusable for
  that template, and the substitution is recorded.
- No body placeholder at all: content is still placed in a plain text box and the layout
  mismatch is recorded as a warning, because dropping planned content is worse than placing
  it off-design.
- Visual priority: numeric data for a figure becomes a **native chart** (editable, axis title
  taken from the series name when it carries units); when the series supplies a complete spread
  column, native custom error bars are drawn from those values and recorded in the generation
  report; otherwise a table source becomes a native table; only then is the supplied image
  placed, with its caption.
- Captions are real text objects with the caption's own wording, sized to fit their box.
- Formula spans inside text bullets are converted to native Office Math (OMML) when the span
  states a relation and re-linearises to the same digits; the surrounding prose stays as text
  in the same paragraph, and the equation inherits the run's font size.

## Speaker notes

Every slide gets notes describing its role and, for result slides, the quantity, unit and
condition to state aloud. Notes are written into the deck, not only into `result.json`.

## What generation refuses to do

- invent text that is not a source sentence;
- take a figure's numbers from anywhere but the data source;
- silently discard planned content when a layout disappoints;
- write a caption the paper does not contain.
