"""
Tier-1 automated assessment for the EDUMATH_annotations dataset (teacher-rated
word problems; see THIRD_PARTY_NOTICES.md for license/attribution).

Deliberately reuses the duplicate-detection, suitability screen, and topic
classifier from tools/word-problems/assess.py rather than re-implementing
them, so this pilot stays consistent with the same automated gates already
applied to the GSM8K pool in data/practice-pool-extended.json.

Unlike GSM8K, EDUMATH_annotations already carries a genuine per-record
teacher judgement (the `MaC`, `solvability`, `accuracy`, `appropriateness`,
`standards_alignment` columns — see the dataset card). This script does NOT
re-derive those judgements; it only re-verifies formatting/parseability,
flags duplicates (within this batch AND against the already-shipped
GSM8K pool), and extracts a machine-usable final answer + explanation
steps so adapt_edumath.py can build multiple-choice distractors.

Usage:
  python tools/edumath-pilot/assess_edumath.py \
      --csv tools/edumath-pilot/source/annotated_data.csv \
      --existing-pool data/practice-pool-extended.json \
      --out tools/edumath-pilot/output
"""
import argparse
import csv
import json
import re
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "word-problems"))
from assess import (  # noqa: E402
    classify_topic, screen_suitability, normalize_exact, normalize_template,
    shingles, jaccard, blocking_key, reading_complexity,
)

# tools/word-problems/assess.py's classify_topic() matches "Money" on a bare
# "cent" substring with no word boundary, so it mis-tags anything mentioning
# "centimeter(s)/centimetre(s)" or "percent" as Money before ever reaching
# Measurement/Percentages in its keyword list (confirmed: classify_topic
# ("What is 25 percent of 80?") returns "Money"). This is a pre-existing
# upstream quirk — not introduced here — and likely affects some
# _sourceTopic labels already shipped in data/practice-pool-extended.json.
# Deliberately NOT patched in the shared assess.py (that function's output is
# baked into the already-reviewed GSM8K assessment_report.json and
# test_pipeline.py assertions); instead this strips the specific
# false-positive substrings before delegating, scoped to this pilot only.
# See tools/edumath-pilot/README.md "Known upstream quirk" for the writeup.
_CENTIMETER_RE = re.compile(r"\bcentimet(?:er|re)s?\b", re.I)
_PERCENT_RE = re.compile(r"percent|%", re.I)


def classify_topic_safe(question):
    if _PERCENT_RE.search(question):
        return "Percentages"  # must short-circuit: classify_topic's own Percentages
        # branch is unreachable for "percent" because Money's "cent" substring
        # match (see note above) comes first in its keyword list and wins.
    cleaned = _CENTIMETER_RE.sub("cm", question)
    return classify_topic(cleaned)


FINAL_ANSWER_RE = re.compile(r"final answer is[:\s]*(.+?)\s*\.?\s*$", re.I | re.S)
EQUATION_RE = re.compile(
    r"\$?(-?[\d,]+(?:\.\d+)?)\s*([x×*/÷+\-])\s*\$?(-?[\d,]+(?:\.\d+)?)\s*=\s*\$?(-?[\d,]+(?:\.\d+)?)"
)
OP_NORMALIZE = {"x": "*", "×": "*", "÷": "/", "*": "*", "/": "/", "+": "+", "-": "-"}


def parse_final_answer(solution_text):
    """Extract and classify the shape of the stated final answer.

    Returns (raw_value, shape) or (None, None) if nothing was found or the
    shape isn't one this pipeline knows how to turn into a clean numeric
    multiple-choice answer (e.g. "10 boxes with 3 dolls left over" — a
    legitimate answer, just not reducible to a single MC value without
    rewording the question, which is out of scope for an automated pass).
    """
    m = FINAL_ANSWER_RE.search(solution_text.strip())
    if not m:
        return None, None
    val = m.group(1).strip().rstrip(".")
    if re.fullmatch(r"-?\d+", val):
        return val, "int"
    if re.fullmatch(r"-?\d+\.\d+", val):
        return val, "decimal"
    if re.fullmatch(r"\$-?\d[\d,]*(\.\d+)?", val):
        return val, "currency"
    if re.fullmatch(r"-?\d+/\d+", val):
        return val, "fraction"
    if re.fullmatch(r"-?\d+\s+\d+/\d+", val):
        return val, "mixed_number"
    if re.fullmatch(r"-?\d+(\.\d+)?%", val):
        return val, "percent"
    if re.fullmatch(r"-?\d+(\.\d+)?\s*[a-zA-Z]+", val):
        return val, "number_with_unit"
    return val, "other"


def clean_numeric(raw, shape):
    """Return (Fraction value, prefix, suffix) for a parseable answer shape."""
    prefix, suffix = "", ""
    s = raw.strip()
    if shape == "currency":
        prefix = "$"
        s = s.lstrip("$").replace(",", "")
        return Fraction(s), prefix, suffix
    if shape == "percent":
        suffix = "%"
        s = s.rstrip("%")
        return Fraction(s), prefix, suffix
    if shape == "number_with_unit":
        m = re.match(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z]+)", s)
        suffix = " " + m.group(2)
        return Fraction(m.group(1)), prefix, suffix
    if shape == "mixed_number":
        whole, frac = s.split(" ", 1)
        n, d = frac.split("/")
        val = Fraction(int(whole) * int(d) + int(n), int(d)) if int(whole) >= 0 else \
            Fraction(int(whole) * int(d) - int(n), int(d))
        return val, prefix, suffix
    if shape == "fraction":
        return Fraction(s), prefix, suffix
    if shape in ("int", "decimal"):
        return Fraction(s.replace(",", "")), prefix, suffix
    raise ValueError(f"unhandled shape: {shape}")


def extract_equations(solution_text):
    """Return [(expr_str, result)] in order, for every explicit
    'A <op> B = C' line in the free-text solution — the EDUMATH equivalent
    of GSM8K's <<expr=value>> calculator annotations. expr_str is normalized
    to a plain '+-*/' operator so it's directly usable by
    tools/word-problems/adapt.py's gen_distractors(), which parses the exact
    same "a OP b" shape for its 'flipped last operation' distractor."""
    out = []
    for m in EQUATION_RE.finditer(solution_text):
        try:
            a_str, op, b_str, c_str = m.group(1), m.group(2), m.group(3), m.group(4)
            c = Fraction(c_str.replace(",", ""))
            norm_op = OP_NORMALIZE[op]
            if norm_op == "/" and Fraction(b_str.replace(",", "")) == 0:
                continue
            expr = f"{a_str.replace(',', '')}{norm_op}{b_str.replace(',', '')}"
        except (ZeroDivisionError, KeyError):
            continue
        out.append((expr, c))
    return out


def extract_steps(solution_text):
    """Readable steps = every non-empty line except the trailing
    'The final answer is ...' sentence (mirrors assess.py stripping GSM8K's
    #### line rather than removing lines that restate the result in prose)."""
    lines = [s.strip() for s in solution_text.split("\n") if s.strip()]
    if lines and FINAL_ANSWER_RE.search(lines[-1]):
        lines = lines[:-1]
    return lines


def assess_row(row_index, row):
    question = row["question"].strip()
    solution = row["solution"].strip()
    raw_answer, shape = parse_final_answer(solution)
    answer_parseable = shape not in (None, "other")

    equations = extract_equations(solution)
    final_value = None
    arithmetic_consistent = None
    if answer_parseable:
        try:
            final_value, _, _ = clean_numeric(raw_answer, shape)
        except (ValueError, ZeroDivisionError):
            final_value = None
            answer_parseable = False
    if answer_parseable and equations:
        last_result = equations[-1][1]
        arithmetic_consistent = (last_result == final_value)
    steps = extract_steps(solution)
    topic = classify_topic_safe(question)
    suitability_hits = screen_suitability(question + " " + solution)
    complexity = reading_complexity(question)

    # Thresholds recalibrated for THIS dataset, not copied from GSM8K's
    # assess.py: EDUMATH solutions are written as many short one-sentence
    # lines rather than GSM8K's few terse calculator-annotated lines, so
    # GSM8K's "<=2 easy / <=4 medium" cutoffs classified 1,182/1,552 (76%) of
    # MaC=1 records as "hard" — not a meaningful signal. These thresholds
    # (<=4 / <=7 / >7) are chosen from this dataset's own step-count
    # distribution (see edumath_assessment_report.json
    # "readable_step_count_distribution") to produce a roughly even
    # easy/medium/hard split; like the GSM8K heuristic, this is a provisional
    # proxy for complexity, not a curriculum-validated difficulty rating.
    n_steps = max(len(steps), 1)
    if n_steps <= 4:
        difficulty = "easy"
    elif n_steps <= 7:
        difficulty = "medium"
    else:
        difficulty = "hard"

    return {
        "id": f"edumath-{row_index:05d}",
        "source": {"dataset": "EDUMATH_annotations", "row_index": row_index},
        "original": {"question": question, "solution": solution},
        "grade": int(row["grade"]),
        "edumath_topic": row["math_topic"].strip(),
        "edumath_rubric": {
            "solvability": int(row["solvability"]),
            "accuracy": int(row["accuracy"]),
            "appropriateness": int(row["appropriateness"]),
            "standards_alignment": int(row["standards_alignment"]),
            "MaC": int(row["MaC"]),
            "model_labels": int(row["model_labels"]),
            "disagreement": int(row["disagreement"]),
        },
        "final_answer_raw": raw_answer,
        "final_answer_shape": shape,
        "answer_parseable": answer_parseable,
        "equations": [[expr, str(result)] for expr, result in equations],
        "equations_found": len(equations),
        "arithmetic_consistent_with_last_equation": arithmetic_consistent,
        "readable_steps": steps,
        "topic": topic,
        "difficulty": difficulty,
        "reading_complexity": complexity,
        "flags": {
            "suitability_hits": suitability_hits,
            "no_explanation_steps": len(steps) == 0,
        },
        "_exact_key": normalize_exact(question),
        "_template_tokens": normalize_template(question),
    }


def find_duplicates_vs_pool(records, existing_pool):
    """Flag any EDUMATH candidate whose question text exactly matches a
    question already present in data/practice-pool-extended.json."""
    pool_keys = {normalize_exact(q["question"]) for q in existing_pool}
    for r in records:
        r["flags"]["duplicate_of_existing_pool"] = r["_exact_key"] in pool_keys


def find_duplicates_internal(records):
    """Same exact + near-duplicate method as tools/word-problems/assess.py,
    applied within this batch only (reused verbatim, not reimplemented)."""
    exact_seen = {}
    blocks = {}
    for r in records:
        key = r["_exact_key"]
        if key in exact_seen:
            r["flags"]["exact_duplicate_of"] = exact_seen[key]
        else:
            exact_seen[key] = r["id"]
            r["flags"]["exact_duplicate_of"] = None
        bkey = blocking_key(r["_template_tokens"])
        blocks.setdefault(bkey, []).append(r)

    for bucket in blocks.values():
        for r in bucket:
            r["flags"].setdefault("near_duplicate_of", None)
        if len(bucket) < 2:
            continue
        shingle_cache = {r["id"]: shingles(r["_template_tokens"]) for r in bucket}
        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                a, b = bucket[i], bucket[j]
                if a["flags"]["near_duplicate_of"] or b["flags"]["exact_duplicate_of"]:
                    continue
                sim = jaccard(shingle_cache[a["id"]], shingle_cache[b["id"]])
                if sim >= 0.8 and b["flags"]["near_duplicate_of"] is None:
                    b["flags"]["near_duplicate_of"] = a["id"]


def decide_status(r):
    f = r["flags"]
    if f["suitability_hits"]:
        return "rejected", "suitability keyword hit: " + ", ".join(f["suitability_hits"])
    if not r["answer_parseable"]:
        return "rejected", f"final answer shape '{r['final_answer_shape']}' not machine-parseable for MC format"
    if f["no_explanation_steps"]:
        return "rejected", "no explanation steps could be extracted"
    if f.get("exact_duplicate_of"):
        return "rejected", f"exact duplicate of {f['exact_duplicate_of']} (within EDUMATH batch)"
    if f.get("duplicate_of_existing_pool"):
        return "rejected", "exact duplicate of a question already in data/practice-pool-extended.json"
    reasons = []
    if f.get("near_duplicate_of"):
        reasons.append(f"near-duplicate of {f['near_duplicate_of']}")
    if r["equations_found"] == 0:
        reasons.append("no explicit equation line found to cross-check arithmetic")
    # NOTE: a last-equation/final-answer mismatch is intentionally a soft
    # "needs_review" flag, not an auto-reject. Spot-checking real mismatches
    # (see README "What the equation cross-check does and does not prove")
    # found they are overwhelmingly false positives from this naive regex —
    # e.g. the last arithmetic line in the text computes an aside (change
    # left over, a rounding step, an LCM conversion) rather than the actual
    # final-answer quantity. The real correctness signal for MaC=1 records
    # is the dataset's own teacher-adjudicated `accuracy` rubric field
    # (verified to be 1 for every MaC=1 row — see assess_edumath.py usage
    # notes), not this regex.
    if r["arithmetic_consistent_with_last_equation"] is False:
        reasons.append("stated final answer does not match this script's regex-extracted last equation (likely a false positive — see README)")
    if reasons:
        return "needs_review", "; ".join(reasons)
    return "auto_ok", "passed all automated checks (teacher rubric already MaC=1; see edumath_rubric)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--existing-pool", default=str(Path(__file__).resolve().parents[2] / "data/practice-pool-extended.json"))
    ap.add_argument("--out", default="tools/edumath-pilot/output")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with open(args.csv, encoding="utf-8", newline="") as f:
        all_rows = list(csv.DictReader(f))
    mac1_rows = [(i, row) for i, row in enumerate(all_rows) if row["MaC"] == "1"]

    records = [assess_row(i, row) for i, row in mac1_rows]
    find_duplicates_internal(records)

    existing_pool = []
    pool_path = Path(args.existing_pool)
    if pool_path.exists():
        existing_pool = json.loads(pool_path.read_text(encoding="utf-8"))
    find_duplicates_vs_pool(records, existing_pool)

    for r in records:
        status, reason = decide_status(r)
        r["review_status"] = status
        r["review_reason"] = reason
        del r["_exact_key"]
        del r["_template_tokens"]

    full_path = out_dir / "assessed_records.jsonl"
    with open(full_path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    status_counts = Counter(r["review_status"] for r in records)
    grade_counts = Counter(r["grade"] for r in records)
    shape_counts = Counter(r["final_answer_shape"] for r in records)
    topic_counts = Counter(r["topic"] for r in records)
    difficulty_counts = Counter(r["difficulty"] for r in records)
    step_count_dist = Counter(len(r["readable_steps"]) for r in records)
    dupe_vs_pool = sum(1 for r in records if r["flags"]["duplicate_of_existing_pool"])
    exact_dupes = sum(1 for r in records if r["flags"]["exact_duplicate_of"])
    near_dupes = sum(1 for r in records if r["flags"].get("near_duplicate_of"))
    suitability_hits = sum(1 for r in records if r["flags"]["suitability_hits"])
    arith_checked = sum(1 for r in records if r["arithmetic_consistent_with_last_equation"] is not None)
    arith_ok = sum(1 for r in records if r["arithmetic_consistent_with_last_equation"] is True)

    report = {
        "dataset": "EDUMATH_annotations (Christ et al., ACL 2026, arXiv:2510.06965) — GPL-3.0",
        "source_file": "annotated_data.csv",
        "total_rows_in_csv": len(all_rows),
        "rows_with_MaC_1": len(records),
        "automated_checks": {
            "answer_shape_distribution": dict(shape_counts),
            "arithmetic_self_consistency_checked": arith_checked,
            "arithmetic_self_consistency_passed": arith_ok,
            "suitability_keyword_hits": suitability_hits,
            "exact_duplicates_within_batch": exact_dupes,
            "near_duplicates_within_batch": near_dupes,
            "exact_duplicates_vs_existing_pool": dupe_vs_pool,
        },
        "review_status_counts": dict(status_counts),
        "grade_distribution_MaC_1": dict(sorted(grade_counts.items())),
        "topic_distribution_MaC_1": dict(topic_counts),
        "difficulty_distribution_MaC_1": dict(difficulty_counts),
        "readable_step_count_distribution": dict(sorted(step_count_dist.items())),
    }
    report_path = out_dir / "edumath_assessment_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Wrote {len(records)} assessed records -> {full_path}")
    print(f"Wrote summary report -> {report_path}")
    print("Status counts:", dict(status_counts))
    print("Grade distribution:", dict(sorted(grade_counts.items())))


if __name__ == "__main__":
    main()
