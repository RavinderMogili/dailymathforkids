# EDUMATH pilot: teacher-rated word problems

This directory holds an offline pipeline, parallel to
[`tools/word-problems/`](../word-problems/README.md), that turns the
`MaC == 1` subset of the **EDUMATH_annotations** dataset into multiple-choice
practice/daily-quiz questions in the app's runtime shape.

## Licensing status — GPL-3.0, merged per owner decision 2026-12-20

EDUMATH_annotations is released under **GPL-3.0** (see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)) — a copyleft license,
materially different from the MIT-licensed GSM8K content already shipped in
`data/practice-pool-extended.json`. This repository has no declared license
of its own, and the site runs a cash-prize program.

The content was originally staged-only pending a legal/licensing review.
**The repo owner then decided on 2026-12-20 to ship it:** adapted records are
now merged into `data/practice-pool-extended.json` (practice share), a
reserved daily-quiz set lives in `data/edumath-daily-library.json`, and
`practice.html` shows "Adapted from EDUMATH (Christ et al., GPL-3.0)"
attribution on edumath-sourced questions. The copyleft obligations remain —
keep `_license` fields and `THIRD_PARTY_NOTICES.md` intact, and do not
strip attribution from `practice.html`.

## Where the records went (973 adapted → two disjoint sets)

| Set | Count | File | Used by |
|---|---:|---|---|
| Practice share | 628 | merged into `data/practice-pool-extended.json` | `practice.html` / `practice-engine.js` (`EXTENDED_POOL_ENABLED`), filtered by grade + topic category |
| Daily library | 345 | `data/edumath-daily-library.json` | `scripts/gen_site.py` `inject_edumath_daily_questions` — 1 per grade per day for grades 3-5, deterministic day-rotation |

The split is disjoint by `_sourceId` (a question used in daily quizzes never
also appears on the practice pages) and deterministic
(`split_daily_library.py`, seed `20261220`, ~35% of each grade stratified by
difficulty so the library can fill an Easy/Medium/Hard slot).

Per grade: G3 88 library / 160 practice, G4 113 / 204, G5 144 / 264.
At 1 question/grade/day, the library covers ~3-5 months before repeating.

## Where this differs from the GSM8K pipeline

Unlike GSM8K (machine-generated Q&A pairs with no quality label), EDUMATH
rows that pass `MaC == 1` (**M**eets **a**ll **C**riteria) already carry a
**genuine human teacher judgement** — not a model self-rating. Per the
dataset's own columns and the EDUMATH paper, `MaC == 1` is set exactly when
a teacher annotator (or the adjudication process behind it) scored all four
of `solvability`, `accuracy`, `appropriateness`, and `standards_alignment`
as 1 (verified empirically on this download: zero MaC=1 rows have any of
those four columns != 1). **That teacher judgement — not anything this
pipeline computes — is the real correctness/appropriateness signal.** This
pipeline's job is to carry that rating forward faithfully, catch formatting
and duplication problems automatically, and read the final small shortlist
itself before presenting it — not to re-derive quality from scratch the way
`tools/word-problems/assess.py`'s heuristics have to for GSM8K.

There is a second, separate EDUMATH dataset — `EDUMATH_model_samples`
(`all_model_samples.csv`, 8,360 rows) — that does **not** have a real
teacher-assigned `MaC` column, only an LLM's own self-rating (`model_labels`)
and a trained classifier's label (`classifier_labels`, whose 0/1 encoding is
inverted relative to `model_labels` — 0 means "meets all criteria" there).
**This pipeline deliberately does not use that file.** If you see
`all_model_samples.csv` referenced anywhere, that is the wrong dataset for
a "teacher-rated" claim.

## Pipeline

```
assess_edumath.py    → output/assessed_records.jsonl (gitignored, regenerate locally)
                     → output/edumath_assessment_report.json (committed summary)
adapt_edumath.py     → output/candidates.jsonl (gitignored, regenerate locally)
select_review.py     → output/edumath_candidates_review.json (the original
                       50-item review shortlist, kept for the record)
                     → output/edumath_excluded.json (with reasons)
export_by_grade.py   → output/edumath_by_grade.json (ALL 973 candidates in
                       runtime shape, grouped by grade)
                     → output/edumath_by_grade_qa.txt (heuristic topic scan)
split_daily_library.py → data/edumath-daily-library.json (345, committed —
                       used by scripts/gen_site.py)
                     → output/edumath_practice_share.json (628, by grade)
merge_to_pool.py     → appends the practice share into
                       data/practice-pool-extended.json
                       (--replace-source edumath rebuilds cleanly)
```

Reproducing this pipeline requires a local copy of `annotated_data.csv`
(not committed — see `.gitignore`):

```bash
# Download and verify (SHA-256 recorded in THIRD_PARTY_NOTICES.md):
curl -L -o tools/edumath-pilot/source/annotated_data.csv \
  "https://huggingface.co/datasets/bryanchrist/EDUMATH_annotations/resolve/main/annotated_data.csv?download=true"

python tools/edumath-pilot/assess_edumath.py --csv tools/edumath-pilot/source/annotated_data.csv --out tools/edumath-pilot/output
python tools/edumath-pilot/adapt_edumath.py --in tools/edumath-pilot/output/assessed_records.jsonl --out tools/edumath-pilot/output/candidates.jsonl
python tools/edumath-pilot/select_review.py --in tools/edumath-pilot/output/candidates.jsonl --approved-out tools/edumath-pilot/output/edumath_candidates_review.json --rejected-out tools/edumath-pilot/output/edumath_excluded.json --target 50
python tools/edumath-pilot/export_by_grade.py
python tools/edumath-pilot/split_daily_library.py
python tools/edumath-pilot/merge_to_pool.py --in tools/edumath-pilot/output/edumath_practice_share.json --replace-source edumath
```

`adapt_edumath.py` and `select_review.py` both seed Python's `random`
(`20261220`), so re-running against the same `annotated_data.csv` reproduces
the same 50-question shortlist byte-for-byte.

## Reuse of the existing GSM8K pipeline (tools/word-problems/)

Per the brief for this pilot, the following are imported and used
**directly, unmodified**, from `tools/word-problems/`:

- `assess.classify_topic` (wrapped — see "Known upstream quirks" below)
- `assess.screen_suitability`, `normalize_exact`, `normalize_template`,
  `shingles`, `jaccard`, `blocking_key` — exact-and-near-duplicate detection
- `adapt.gen_distractors` — mistake-pattern distractors (stopped-one-step-
  early, flipped-last-operation, scaled-perturbation) and the numeric
  equivalence de-dup that prevents `0.5` / `1/2` / `2/4` colliding as two
  "correct" choices
- `adapt.fmt_number`, `adapt.TOPIC_HINTS`

Nothing in `tools/word-problems/` was modified by this pilot.

## Three distinct review tiers — do not conflate them (same framing as the GSM8K README)

1. **Tier 0 — the dataset's own teacher annotation.** `MaC == 1` on
   1,552 of 3,014 rows. This is real human/teacher review, performed by the
   EDUMATH study's annotators, not by this pipeline. It is the primary
   reason this content is a stronger starting point than raw GSM8K.
2. **Tier 1 — automated checks (this pipeline, all 1,552 MaC=1 rows).**
   Deterministic code: answer-shape parseability, a regex-based equation
   cross-check (soft signal only — see below), exact/near-duplicate
   detection (within-batch AND against the already-shipped
   `data/practice-pool-extended.json`), the suitability keyword screen, and
   topic/difficulty classification.
3. **Tier 2 — my own read-through of the 50-item shortlist.** I (the
   assistant that built this pipeline) read all 50 selected questions
   before presenting them. This found and fixed two systemic bugs (see
   below) and four individually mistagged topics/hints — documented as
   `MANUAL_TOPIC_FIXES` in `select_review.py`, mirroring
   `tools/word-problems/finalize_pilot.py`'s `MANUAL_WORDING_FIXES`
   pattern. **This is not independent teacher/subject-matter review** —
   same caveat as the GSM8K README's tier 2.
4. **Tier 3 — human/teacher review of this pipeline's output.** Not
   performed. (The *source* rows already had teacher review upstream —
   tier 0 — but no one has reviewed what *this pipeline* produced from
   them: the generated distractors, hints, and step selection.)

### What the equation cross-check does and does not prove

EDUMATH solutions don't have GSM8K's `<<expr=value>>` calculator
annotations, so `assess_edumath.py` instead regexes for explicit
`"A <op> B = C"` lines in the free-text solution and compares the last
one's result to the stated final answer — the closest available analogue.

**This check is intentionally a soft `needs_review` flag, not an
auto-reject.** An early version of this pipeline treated a mismatch as a
rejection and it auto-rejected ~190 perfectly correct records, because the
heuristic "the last equation in the text computes the final answer" is
often false for EDUMATH's multi-part solutions — e.g. the last arithmetic
line in the text computes an aside (change left over, a rounding step, an
intermediate LCM conversion) rather than the actual answer. Since the
dataset's own teacher-verified `accuracy` column is the real correctness
signal for every `MaC == 1` row, this check is kept only as a secondary,
non-blocking signal (`review_status: "needs_review"`, not `"rejected"`).
See `test_pipeline.py::TestDecideStatus::test_arithmetic_mismatch_is_needs_review_not_rejected`
for the regression test.

### Known upstream quirks in the reused `classify_topic` (not patched upstream)

While manually reading the 50-item shortlist, two pre-existing keyword-
matching imprecisions in `tools/word-problems/assess.py`'s `classify_topic`
surfaced (confirmed empirically, not introduced by this pilot):

1. **`"cent"` has no word boundary** in the Money pattern, so any mention of
   `"centimeter(s)"/"centimetre(s)"` or the word `"percent"` matches Money
   before ever reaching Measurement/Percentages in the keyword list —
   e.g. `classify_topic("What is 25 percent of 80?")` returns `"Money"`.
2. **Ordinal words collide with fraction words** — e.g. `"\bthird\b"` in the
   Fractions pattern matches `"the third row"` (an ordinal position), not
   just `"a third"` (the fraction).

These likely also affect some `_sourceTopic` labels already shipped in
`data/practice-pool-extended.json`, since `classify_topic` is the same
function used there. **This pilot does not patch `tools/word-problems/
assess.py`** — doing so would silently change the already-reviewed,
documented GSM8K pool's topic labels and invalidate its committed
`assessment_report.json` numbers and `test_pipeline.py` assertions, which
is out of scope for this task. Instead:

- `assess_edumath.py` defines `classify_topic_safe()`, a thin wrapper that
  short-circuits on `"percent"`/`"%"` and strips
  `"centimeter(s)"/"centimetre(s)"` before delegating to the shared
  `classify_topic` — scoped to this pilot only.
- The four shortlisted records individually affected by quirk #2 (and a
  near-miss of quirk #1 via `"buy"/"bought"` with no real currency present)
  were corrected via `MANUAL_TOPIC_FIXES` in `select_review.py`, with the
  reasoning recorded per-record.
- **Recommendation, not performed here:** a maintainer could consider
  adding the missing `\b` word-boundary anchors directly to
  `tools/word-problems/assess.py`'s `TOPIC_KEYWORDS`/`UNIT_WORDS` patterns
  (also affects `\bmeter|\bmetre|\bkilogram|\bliter|\blitre|\binch|\bfoot|
  \byard|\bmile` missing a *trailing* boundary — e.g. `"milestone"` matches
  `\bmile`). That is a change to already-shipped, tested code and was
  intentionally left for a separate, explicit decision.

### Fixing a systemic steps-truncation bug (found and fixed in this pilot's own code)

`tools/word-problems/adapt.py`'s step-selection ("keep the first 3 lines
plus the last line") is calibrated to GSM8K's terse, few-line solutions.
EDUMATH writes many more short one-sentence lines per solution (median ~6-7
vs. GSM8K's ~2-4 — see `readable_step_count_distribution` in
`edumath_assessment_report.json`); reusing that exact cap verbatim
**silently dropped the actual arithmetic** for 43 of the first 50
shortlisted records, leaving explanations that referenced numbers never
shown being computed (e.g. a kept final step `"18 + 8 = 26"` when the step
computing `18` had been cut).

Fixed in `adapt_edumath.py`'s own `select_steps()` (not a shared-code
change): instead of a fixed first-N/last-1 slice, keep **every line
containing a digit** (the actual calculations) plus the first line (problem
setup) and the last line (conclusion), with no further length cap — a
complete multi-part explanation beats an artificially short broken one. See
`test_pipeline.py::TestStepSelection` for regression coverage.

### Recalibrated difficulty thresholds

`tools/word-problems/assess.py`'s difficulty heuristic (`<=2 steps easy,
<=4 medium, else hard`) is also calibrated to GSM8K's step-count
distribution. Applied unmodified to EDUMATH, it classified 1,182/1,552
(76%) of `MaC=1` records as `"hard"` — not a meaningful split.
`assess_edumath.py` uses thresholds derived from *this* dataset's own
step-count distribution instead (`<=4 easy, <=7 medium, else hard`),
producing a roughly even 24% / 43% / 33% easy/medium/hard split (see
`edumath_assessment_report.json`). Like the original heuristic, this is a
provisional complexity proxy, not a curriculum-validated difficulty rating.

## Candidate funnel

| Stage | Count | What happened |
|---|---:|---|
| `annotated_data.csv` total rows | 3,014 | All teacher-annotated EDUMATH rows |
| Rows with `MaC == 1` | 1,552 | Teacher-verified solvable, accurate, appropriate, standards-aligned (tier 0) |
| `auto_ok` after tier 1 | 979 | Passed answer-parseability, duplicate, and suitability checks |
| Adapted into MC candidates | 973 | `adapt_edumath.py` (6 lost to insufficient unique distractors) |
| Selected for the review shortlist | 50 | `select_review.py`, grade/topic-balanced |
| Manually corrected in tier 2 | 4 topic/hint mismatches + 1 steps-truncation class-fix (43 records) | See "Known upstream quirks" / "Fixing a systemic steps-truncation bug" above |
| **Shipped: daily library** | **345** | `data/edumath-daily-library.json` (grades 3-5, ~35% stratified) |
| **Shipped: practice pool** | **628** | merged into `data/practice-pool-extended.json` |

See [`output/edumath_assessment_report.json`](output/edumath_assessment_report.json)
for the full automated-check numbers on all 1,552 `MaC=1` rows, including:

- **Answer shape:** 970 plain integers, 235 decimals, 123 fractions, 48
  currency, 5 mixed numbers, 1 number-with-unit, 1 unparseable, and 169
  ("other") that state a real but non-single-value answer (e.g. "10 boxes
  with 3 dolls left over") — not reducible to a single MC choice without
  rewording the question, so excluded rather than guessed at.
- **Duplicates:** 0 exact, 38 near-duplicates within the batch, 0 exact
  duplicates against the existing `data/practice-pool-extended.json`.
- **Suitability:** 3 keyword hits, all false positives on inspection
  ("laser guns" in a toy context, "photo shoot", "basketball shots") — kept
  rejected anyway per the same conservative keyword-screen philosophy
  documented in the GSM8K README.
- **Grade coverage:** only grades 3-5 (`MaC=1` has zero rows for any other
  grade in this dataset).

## Pilot composition (50 selected)

| Grade | Count |
|-------|-------|
| 3     | 13    |
| 4     | 16    |
| 5     | 21    |

| Topic | Count |
|---|---:|
| Time | 8 |
| Money | 7 |
| Measurement | 7 |
| Multiplication & Division | 6 |
| Fractions | 6 |
| Word Problems (general) | 5 |
| Counting & Comparison | 3 |
| Geometry | 3 |
| Percentages | 3 |
| Ratios & Rates | 2 |

## Verification run on this shortlist

- Schema: every record has exactly 4 distinct choices, the answer appears
  in choices exactly once, choices are numerically distinct (the same
  `0.5`/`1/2`/`2/4`-style equivalence guard as GSM8K), hint and steps are
  non-empty, grade is 3-5, difficulty is one of easy/medium/hard.
- No duplicate `_sourceId` or question text within the 50.
- Every record's `_edumathRubric.MaC == 1`.
- `tools/edumath-pilot/test_pipeline.py`: 25 unit tests (answer-shape
  parsing, numeric cleaning, the `classify_topic_safe` quirk fixes,
  recalibrated difficulty, duplicate detection against both the batch and
  the existing pool, the needs-review-not-rejected regression for the
  equation cross-check, and the steps-truncation regression).
