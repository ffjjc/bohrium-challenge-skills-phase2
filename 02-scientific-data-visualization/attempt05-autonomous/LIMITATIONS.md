# Limitations

Each item states what is not established, and what the skill does instead of
pretending otherwise.

## Validation scope

- **Unit conversion factors are checked against a fixed table of units.** The
  table covers mass (kg, g, mg, ug, ng, pg), volume (l to pl), length (m to pm),
  amount (mol, mmol, umol, nmol), time (s, ms, min, h, day) and the `u`/`µ`/`μ`
  aliases. A conversion between units outside this table is accepted on its
  stated factor if it is authorised and its `from`/`to` agree with the header and
  the declared unit; the factor itself cannot be verified against a ratio the
  table does not know. A conversion factor that contradicts the table is refused.
- **A unit-less error column cannot be compared.** When the error column has no
  unit in its header the run records `error_unit_missing` and keeps the number as
  given; only a column that states a different unit is checked or refused.
- **Axis calibration depends on the drawn ticks.** When an axis has fewer than two
  parseable tick labels, or the fit residual exceeds 2 % of the span, geometry
  checks become `FAIL` with the residual stated (three or more ticks) or
  `UNVERIFIED` (fewer). A missing tick cannot silently pass.
- **Geometry tolerance is 0.5 % of the axis span.** A drawn element that is wrong
  by less than that is not detected. An injection that shifts a bar by 0.2 pt and
  one that appends whitespace to a title are both known to go unnoticed.
- **Text presence is not glyph shape.** Coverage is measured from the character
  map each font file declares. A font that maps a code point to an empty or
  placeholder glyph still reports coverage; the placeholder fonts matplotlib ships
  (`Last Resort High-Efficiency`) are detected and excluded, other empty glyphs are
  not. What is checked: the required strings are on the page, a named family covers
  every drawn character, the renderer reported no replaced glyph, and the strings
  reach the PDF text layer. What is not: the visual shape of a glyph, or whether a
  middle dot is drawn centred.
- **Coverage measurement needs font metrics.** It uses matplotlib's font index
  when that imports, otherwise the platform font directories read with Pillow.
  When neither is available the text checks are `UNVERIFIED`, the run cannot claim
  `complete`, and the report says coverage was not measured.
- **The cross-format checks compare ink, not intent.** Two figures that draw the
  same shapes in the same layout are indistinguishable by raster overlap. On 30
  pairs of the same figure the minimum overlap was 0.770 and the median of
  cross-figure pairs 0.333, which is why the thresholds are 0.70 / 0.55; a
  substituted file that happens to draw a near-identical layout can still pass.
  The 0.55–0.70 band is reported as `UNVERIFIED`, never as `PASS`. The SVG
  re-render check (`EXP-CONS-3`) uses the same measure and has the same blind spot.
- **A check that cannot run is never a pass.** `NOT_RUN` and `UNVERIFIED` are
  counted separately from `PASS` and are listed in the report's totals.

## Method conventions

- Box statistics use quartile type 7 with 1.5·IQR whiskers. This is a stated
  convention, not an official requirement; another convention would move the box
  edges.
- Heatmap colour is a linear blue→red ramp between the matrix minimum and
  maximum. The validator tests that the colour is a monotone linear function of
  the value, not that it matches a particular palette. The colour scale is drawn
  as vector rectangles so that no raster is embedded in the SVG.
- Grouped-bar horizontal offsets are a rendering choice; the validator checks the
  vertical encoding and the side-by-side order, not the exact offset.
- Only one x-axis unit per panel is supported. A second unit needs a second panel
  or a twin axis, which this version does not provide.
- A numeric x axis refuses bar, grouped-bar, stacked-bar, heatmap, boxplot and pie
  marks: those marks have no meaning on a continuous axis without binning, which
  would be an assumption the skill does not make.
- A datetime x column is converted to days since the first timestamp. The unit is
  stated in the axis label; a case that wants calendar dates on the ticks is not
  supported.
- The degraded SVG backend draws `bar`, `grouped_bar`, `stacked_bar`, `line`,
  `scatter` and `errorbar`. A heatmap, box plot or pie requested from it is
  reported `material_missing` with the active backend named.

## Environment

- **The official evaluation container was never observed.** Every environment
  statement here was measured on the local host, and `probe` re-measures it on the
  host that runs the skill. `pandas`, `scipy`, `seaborn`, `openpyxl` and `fitz`
  are absent locally and are not required; `cairosvg` is used for the derived PNG
  and PDF when present.
- **CJK availability is host-dependent.** The family is chosen by measurement, so
  a host with a CJK face gets correct glyphs and a host without one gets a report
  that names the undrawable code points and a status that is not `complete`. No
  font is shipped and no font path is hard-coded.
- **Legacy `.xls` is not read.** Only `.xlsx` is supported; a `.xls` input stops
  the run with a stated reason rather than being parsed by guesswork.

## Contract and scoring

- **The declared `interface-example` data resource was never obtainable.** The
  challenge lists one `data` resource of that name, but no downloadable dataset
  exists for it: the platform dataset registry has no such entry, the Wenyon
  catalogue (25,411 datasets) has none, and `config.json` pins no dataset. The
  statement's own description of the interface is therefore the only source for
  it, and this skill is written against the contract each case carries.
- **The official per-case result schema is unknown.** The stage-0 investigation
  could not obtain it. `result.json` is built recursively from whatever
  `output_contract` the case carries; when the case states none, an explicitly
  marked internal structure is written. No official schema validation is
  performed or claimed.
- **The contract interpreter decides a subset of JSON Schema.** `type`,
  `properties`, `required`, `items`, `enum` and `additionalProperties` are
  enforced; `$ref`, `oneOf`, `anyOf`, `allOf`, `not`, `patternProperties`,
  `pattern`, `format`, numeric and length bounds, `$defs` and conditional keywords
  are reported as undecided and the audit sets `strict: false`. A contract that
  leans on those keywords is only partly checked, and the report says which parts.
- **An enum without a truthful member is handled by omission.** When the case's
  enum lists no member that describes the outcome, the field is left out and the
  audit records why, rather than picking the nearest-sounding member.
- **A field-list contract carries only names.** With `["case_id", "status", "svg"]`
  the caller receives those fields; the explanation of a non-`complete` status
  lives in `failure.json` and `contract_audit.json`, because adding fields the
  contract did not declare would break the contract.
- **Local test results do not predict the platform score.** The local suite
  measures the skill's own behaviour against its own build; it says nothing about
  a hidden judge, a hidden case, or a rubric that was never published.
- **`case_id` is the only officially confirmed field name.** Everything else in
  the fallback structure is engineering convention.
- **A foreign SVG carries no data.** `edit-svg` can prove that the requested
  elements changed and the rest did not; it cannot recompute a value, because no
  table was supplied, and the result states that limitation.
- **A logarithmic x axis is drawn by the default backend only.** `log_x` uses
  decade ticks (0.1, 1, 10, 100); the degraded SVG fallback refuses `log_x` with
  an explicit error instead of drawing the axis on a linear scale.
- **A title wider than the canvas is not shrunk.** The renderer reports it and
  the clipped tail is missing from the PDF text layer, so the run ends as
  `validation_failed`; shorten the title or widen the figure.
