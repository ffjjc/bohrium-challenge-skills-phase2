# ScholarNarrative

Turn a paper, preprint or lab material into a talk that fits the audience and the clock:
an editable deck, a per-slide script, a Q&A brief, and an evidence chain that says which
claims were allowed on a slide and which were not.

> **Attempt 06 / V2.2.** This directory is the sixth-round optimization submission
> (`challenge-20870c35`). It adds auditable editorial priority: claims marked
> `priority: primary` lead same-stage ordering, the closing slide returns to that
> primary result unless `closing_claim` overrides it, and the opening script
> announces the real closing focus instead of the last minor result. Evidence gating
> is unchanged: priority never admits an unsupported claim. `content-selection-log.json`
> records the priority and bonus. Verified by T58, the full 58-test suite (58/58) and
> a fresh-material S1 run (`success`, 26/26) where the primary yield result now leads
> the talk and closes it. V2.1 paragraph-level deck grounding is retained.

- **It knows what cannot be said.** Every claim is checked against the cited passage:
  the numbers, their units, the comparison operator, the direction of the effect, and
  whether the passage is about the same thing at all — for headlines and messages even
  when they carry no number. A real locator with an unrelated sentence does not pass;
  neither does a correct body sentence under a title that reverses it or names another
  field. Only a fully `supported` claim reaches a slide: an association reworded as
  causation, or a universal generalisation, is rejected with `REWRITE REQUIRED` and has
  to be rewritten (title, message, notes, closing, Q&A together) and re-checked.
- **Pages are counted as a reader opens them.** Backup slides are opt-in: unless the task
  allows them, backup material goes to `backup-material.md` and the deck keeps the
  declared page count. When a starting deck is extended, the slides kept from it count
  toward both the page count and the speaking budget.
- **Time is a budget, not a hope.** Speaking time = duration − Q&A, fixed slides are
  charged first, every content page includes a 2 s transition, allocations are rounded
  down so the printed numbers can never exceed the budget, and Q&A preparation is kept
  honest: an answer without evidence stays `insufficient_evidence`.
- **The contract is read at runtime.** Nested objects stay objects (no flattened dotted
  root fields), arrays stay arrays, enum members are respected, `additionalProperties: false`
  is honoured, a file field must point at an artifact that actually parses, and anything
  that cannot be produced truthfully is reported in `gaps`.
- **Honest status.** `success`, `partial`, `material_missing`, `insufficient_evidence`,
  `failed` — a failed stage still writes a result that says what happened and keeps the
  artifacts produced before the stop.

## What you get

| Artifact | Content |
| --- | --- |
| `presentation.pptx` | editable deck built on the organizer's template layouts |
| `presentation.pdf`, `png/slide-NN.png` | real render (PowerPoint COM, LibreOffice or soffice) |
| `speaker-notes.md` / `.json` | per-slide script with the time slot each page owns |
| `qa-preparation.md` / `.json` | questions with evidence-bound answers or an explicit "not supported" |
| `backup-material.md` | backup claims as a separate document when extra slides are not allowed |
| `evidence-ledger.json` | page-level units (`S1-P3`, `F2-Fig.1`, `T2-Table1`), quantities, captions |
| `claim-evidence-map.json` | every claim, every check, the verdict and the required caveat |
| `slide-plan.json` | page order, per-page allocation, conflicts, visible/physical page counts |
| `quality-report.json`, `render-report.json`, `change-log.json` | verification results and repairs actually applied |
| `result.json` | the answer, serialised against the declared output contract |

## Install

Python 3.10+ is required. `python-pptx` is needed to build decks, `pypdf` for PDF text
fallback, and either PowerPoint (Windows) or LibreOffice for rendering.

```bash
pip install python-pptx pypdf
```

Place the skill folder anywhere your agent loads skills from (for example
`~/.claude/skills/scholar-narrative`, `/skills/weekly-skill` or `/app/submission`);
`SKILL.md` is the entry point and every script resolves its own location from there, so
no absolute path is assumed. The input case directory is opened read-only; the claims
set is written to the work directory.

## Use

```bash
# one case, end to end
python scripts/run_case.py --case-dir <case> --work <work> --out <out> \
    --template <case>/template.pptx

# or stage by stage
python scripts/m1_contract.py --case-dir <case> --work <work> --out <out>
python scripts/m2_evidence.py --work <work>
# ... author $WORK/claims.json from the ledger ...
python scripts/m2b_claim_check.py --work <work> --claims <work>/claims.json
python scripts/m3_audience.py --work <work>
python scripts/m4_narrative.py --work <work> --claims <work>/claims.json
python scripts/m5_plan.py --work <work> --claims <work>/claims.json
python scripts/m6_notes.py --work <work> --claims <work>/claims.json
python scripts/m7_deck.py --work <work> --out <out>/presentation.pptx --claims <work>/claims.json
python scripts/m8_verify.py --work <work> --pptx <out>/presentation.pptx --claims <work>/claims.json
python scripts/m8b_render.py --work <work> --pptx <out>/presentation.pptx --out-dir <out>
python scripts/m9_emit.py --work <work> --out <out>
```

Claims are written by the executing agent into `$WORK/claims.json`; the input case
directory stays read-only. `assets/example/` holds a minimal runnable case:

```bash
python scripts/run_case.py --case-dir assets/example --work work/example --out out/example \
    --claims assets/example/claims.json --skip-render
```

## Limits

What the deterministic layer can and cannot establish is stated in
`references/evidence-checks.md`: numeric, operator, direction and topical checks are
machine-checkable; whether a paraphrase is scientifically faithful is the executing
agent's judgement, recorded per claim in `agent_review` and anchored in the cited
passage. Figures are checked for resolution and placement, not for text inside the
image. A starting deck is preserved and extended, never reordered or trimmed.

## Design

Nine small modules, each with one job, chained by JSON artifacts: contract detection
(M1), evidence ledger (M2), claim screening (M2b), audience model (M3), narrative
selection (M4), time and page planning (M5), notes and Q&A (M6), deck build (M7),
verification (M8a) and rendering (M8b), result serialisation (M9).

Two rules run through all of them: the scripts never invent content to fill a gap, and
a check is never loosened to make a case pass — a failure is reported where it happened.

## Tests

The development suite (58 checks) drives the real scripts as separate processes on
synthetic materials (English and Chinese, text and PDF, with and without a template),
including adversarial claims, nested contracts, page-count policies, failing stages,
real speaker scripts, audience-dependent glossing, post-build injected text, and
paragraph-level text grounding. It lives with the development workspace, not in this
skill folder; see `references/troubleshooting.md` for the failure modes it covers.
The Attempt 06 suite passes 58/58 on the development machine; the official harness
score is not claimed here.

## License

MIT. See `LICENSE`.
