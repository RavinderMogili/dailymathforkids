"""
Exports ALL adapted EDUMATH candidates (candidates.jsonl) grouped by grade,
in the app's runtime question shape — the grade-wise staging file discussed
for possible practice-pool use.

IMPORTANT — same staging-only caveat as select_review.py: this does NOT write
to data/practice-pool-extended.json and is NOT loaded by any runtime code
path. GPL-3.0 content is held for legal review before being wired into the
live site (decision of 2026-12-20; see README.md).

Also prints a summary per grade plus a light heuristic QA scan for
topic-tag/hint mismatches of the kind fixed manually for the 50-item
shortlist (keyword false positives like 'bought' -> Money with no currency).
Suspicious records are listed in the console and in
output/edumath_by_grade_qa.txt; they are NOT modified — a human pass is
recommended before any merge.

Usage:
  python tools/edumath-pilot/export_by_grade.py \
      --in tools/edumath-pilot/output/candidates.jsonl \
      --out tools/edumath-pilot/output/edumath_by_grade.json
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "word-problems"))
from select_review import to_runtime_shape  # noqa: E402

# Same false-positive shapes found in the tier-2 read-through of the 50:
# Money tagged with no currency/price vocabulary, Fractions tagged with no
# fraction characters or fraction vocabulary in the question.
CURRENCY_RE = re.compile(
    r"\$|cent|penn|nickel|dime|quarter\b|dollar|euro|price|cost|paid|pay|"
    r"spend|spent|charge|buy|bought|sell|sold|sale|discount|tip\b|tax|"
    r"allowance|savings|wallet|money|cash|fare|fee\b|ticket",
    re.IGNORECASE)
FRACTION_RE = re.compile(
    r"\d\s*/\s*\d|½|¼|¾|⅓|⅔|⅛|fraction|half|halves|quarter of|third of|"
    r"fourth of|fifth of|sixth of|eighth of|tenth of|numerator|denominator",
    re.IGNORECASE)


def qa_mismatch(rec):
    """Return a reason string if the topic tag looks like a keyword false
    positive, else None."""
    q = rec["question"]
    topic = rec["topic"]
    if topic == "Money" and not CURRENCY_RE.search(q):
        return "topic=Money but no currency/price vocabulary in question"
    if topic == "Fractions" and not FRACTION_RE.search(q):
        return "topic=Fractions but no fraction notation/vocabulary in question"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp",
                    default=str(HERE / "output" / "candidates.jsonl"))
    ap.add_argument("--out", dest="out",
                    default=str(HERE / "output" / "edumath_by_grade.json"))
    ap.add_argument("--qa-out", dest="qa_out",
                    default=str(HERE / "output" / "edumath_by_grade_qa.txt"))
    args = ap.parse_args()

    cands = [json.loads(l) for l in open(args.inp, encoding="utf-8")]
    by_grade = defaultdict(list)
    qa_hits = []
    for rec in cands:
        by_grade[rec["grade"]].append(to_runtime_shape(rec))
        reason = qa_mismatch(rec)
        if reason:
            qa_hits.append((rec["id"], rec["grade"], reason,
                            rec["question"][:110]))

    out = {str(g): recs for g, recs in sorted(by_grade.items())}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)

    print(f"wrote {args.out}")
    print(f"{'grade':>5} {'count':>6}  {'easy':>4} {'med':>4} {'hard':>4}  topics")
    for g, recs in sorted(by_grade.items()):
        diff = Counter(r["_difficulty"] for r in recs)
        topics = Counter(r["_sourceTopic"] for r in recs)
        print(f"{g:>5} {len(recs):>6}  {diff.get('easy',0):>4} "
              f"{diff.get('medium',0):>4} {diff.get('hard',0):>4}  "
              f"{dict(topics.most_common())}")

    with open(args.qa_out, "w", encoding="utf-8") as f:
        f.write(f"Heuristic topic/hint mismatch scan - {len(qa_hits)} hits "
                f"(manual review recommended, records NOT modified)\n\n")
        for qid, g, reason, snippet in qa_hits:
            f.write(f"{qid} [G{g}] {reason}\n  {snippet}\n\n")
    print(f"\nQA heuristic mismatches: {len(qa_hits)} (see {args.qa_out})")
    print(f"TOTAL: {sum(len(v) for v in by_grade.values())} records")


if __name__ == "__main__":
    main()
