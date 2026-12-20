"""
Turns auto_ok EDUMATH_annotations records (see assess_edumath.py) into the
app's multiple-choice practice-question format.

Reuses tools/word-problems/adapt.py's gen_distractors() and TOPIC_HINTS
directly rather than re-implementing distractor generation — the same
mistake-pattern distractors (stopped-one-step-early, flipped last operation,
scaled perturbation) and the same mathematical-equivalence de-dup (so
0.5 / 1/2 / 2/4 can never collide as two "correct" choices) apply here too.

This performs NO semantic verification beyond what assess_edumath.py already
ran. Every record it outputs is status "candidate_ready_for_review" — see
select_review.py for the final selection + the sanity-read pass.

Usage:
  python tools/edumath-pilot/adapt_edumath.py \
      --in tools/edumath-pilot/output/assessed_records.jsonl \
      --out tools/edumath-pilot/output/candidates.jsonl
"""
import argparse
import json
import random
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "word-problems"))
from adapt import gen_distractors, fmt_number, TOPIC_HINTS  # noqa: E402

random.seed(20261220)  # deterministic distractor generation, same convention as adapt.py

CLEAN_NUMERIC_IMPORT_ERROR = None
try:
    from assess_edumath import clean_numeric
except ImportError as e:  # pragma: no cover
    CLEAN_NUMERIC_IMPORT_ERROR = e


def select_steps(all_steps):
    """Pick a complete, coherent subset of explanation lines.

    EDUMATH solutions are much more line-by-line verbose than GSM8K's (one
    sentence per micro-step rather than a few annotated calculations), so
    adapt.py's "first 3 + last 1" cap — fine for GSM8K — silently drops the
    middle computations here and leaves a non-sequitur explanation (e.g. a
    final step "18 + 8 = 26" where "18" was never shown being derived).
    Instead: keep every line that contains a digit (the actual arithmetic,
    which is the pedagogical point of "steps") plus the first line (problem
    setup) and the last line (conclusion), deduplicated, with NO further
    length cap — a complete multi-part explanation is more useful than a
    short broken one. See README.md "Fixing a systemic steps-truncation bug"
    for the empirical finding (43/50 shortlisted records had more than 4
    original lines) that led to this change.
    """
    if len(all_steps) <= 4:
        return all_steps
    has_digit = lambda s: any(ch.isdigit() for ch in s)
    kept = [s for i, s in enumerate(all_steps) if i == 0 or has_digit(s) or i == len(all_steps) - 1]
    seen, result = set(), []
    for s in kept:
        if s not in seen:
            seen.add(s)
            result.append(s)
    return result


def format_choice(value, prefix, suffix):
    return f"{prefix}{fmt_number(value)}{suffix}"


def adapt_record(rec):
    if rec["review_status"] != "auto_ok":
        return None, f"not auto_ok ({rec['review_status']})"
    try:
        final, prefix, suffix = clean_numeric(rec["final_answer_raw"], rec["final_answer_shape"])
    except (ValueError, ZeroDivisionError) as e:
        return None, f"final answer not numeric ({e})"

    calc_values = [(expr, Fraction(result)) for expr, result in rec["equations"]]
    distractors = gen_distractors(final, calc_values, n=3)
    if len(distractors) < 3:
        return None, f"could not generate 3 unique distractors (got {len(distractors)})"

    choices = [format_choice(final, prefix, suffix)] + [format_choice(d, prefix, suffix) for d in distractors]
    # Final safety net: re-verify exactly one choice is numerically equal to
    # the answer and all four are numerically distinct (same equivalence
    # check adapt.py runs for GSM8K, e.g. guards against 0.5 / 1/2 / 2/4
    # colliding as two "correct" choices).
    numeric_choices = [final] + distractors
    if numeric_choices.count(final) != 1 or len(set(numeric_choices)) != 4:
        return None, "distractor equivalence check failed"

    random.shuffle(choices)

    steps = select_steps(rec["readable_steps"])

    candidate = {
        "id": rec["id"],
        "source": {
            "dataset": "EDUMATH_annotations",
            "row_index": rec["source"]["row_index"],
            "license": "GPL-3.0",
            "attribution": "Christ et al., EDUMATH: Generating Standards-aligned Educational "
                            "Math Word Problems, ACL 2026 (arXiv:2510.06965); "
                            "huggingface.co/datasets/bryanchrist/EDUMATH_annotations",
        },
        "original": {"question": rec["original"]["question"], "solution": rec["original"]["solution"]},
        "grade": rec["grade"],
        "edumath_topic": rec["edumath_topic"],
        "edumath_rubric": rec["edumath_rubric"],
        "topic": rec["topic"],
        "difficulty": rec["difficulty"],
        "question": rec["original"]["question"],
        "questionFr": "",
        "choices": choices,
        "answer": format_choice(final, prefix, suffix),
        "hint": TOPIC_HINTS.get(rec["topic"], TOPIC_HINTS["Word Problems (general)"]),
        "steps": steps,
        "validation": {
            "teacher_rubric_MaC": rec["edumath_rubric"]["MaC"],
            "distractors_mathematically_distinct": True,
            "automated_flags": rec["flags"],
            "arithmetic_consistent_with_last_equation": rec["arithmetic_consistent_with_last_equation"],
        },
        "review_status": "candidate_ready_for_review",
    }
    return candidate, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="infile", required=True)
    ap.add_argument("--out", dest="outfile", required=True)
    args = ap.parse_args()
    if CLEAN_NUMERIC_IMPORT_ERROR:
        raise CLEAN_NUMERIC_IMPORT_ERROR

    per_grade = defaultdict(int)
    skipped_reasons = defaultdict(int)
    written = 0

    with open(args.infile, encoding="utf-8") as fin, open(args.outfile, "w", encoding="utf-8") as fout:
        for line in fin:
            rec = json.loads(line)
            candidate, err = adapt_record(rec)
            if candidate is None:
                skipped_reasons[err] += 1
                continue
            fout.write(json.dumps(candidate, ensure_ascii=False) + "\n")
            per_grade[rec["grade"]] += 1
            written += 1

    print(f"Wrote {written} candidates to {args.outfile}")
    print("Per grade:", dict(sorted(per_grade.items())))
    if skipped_reasons:
        print("Skipped (not auto_ok or adaptation failed):")
        for reason, count in sorted(skipped_reasons.items(), key=lambda kv: -kv[1])[:10]:
            print(f"  {count:4d}  {reason}")


if __name__ == "__main__":
    main()
