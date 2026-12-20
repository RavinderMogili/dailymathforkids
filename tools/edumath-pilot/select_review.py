"""
Selects a grade/topic-balanced shortlist of 50 EDUMATH candidates from
candidates.jsonl and writes it in the app's runtime question shape (see
to_runtime_shape below — same field set as
tools/word-problems/finalize_pilot.py's to_runtime_shape, plus EDUMATH-only
provenance fields prefixed with `_edumath` for traceability).

IMPORTANT — this does NOT write to data/practice-pool-extended.json and is
NOT loaded by any runtime code path (scripts/practice-engine.js,
scripts/gen_site.py). Per an explicit decision on 2026-12-20, GPL-3.0-licensed
content is held for legal review before being wired into the live site. This
script only produces a reviewable staging file; see README.md.

Usage:
  python tools/edumath-pilot/select_review.py \
      --in tools/edumath-pilot/output/candidates.jsonl \
      --approved-out tools/edumath-pilot/output/edumath_candidates_review.json \
      --rejected-out tools/edumath-pilot/output/edumath_excluded.json \
      --target 50
"""
import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "word-problems"))
from adapt import TOPIC_HINTS  # noqa: E402

random.seed(20261220)

# EDUMATH_annotations' MaC=1 set only covers grades 3-5 (see assessment
# report) — proportional to how much of the pool each grade carries in
# candidates.jsonl, skewed slightly up for grade 5 since it's the largest.
GRADE_TARGETS = {3: 13, 4: 16, 5: 21}
MAX_SHARE_PER_TOPIC = 0.4  # same cap as tools/word-problems/pick_pilot.py

# Tier-2 manual read-through (see README "Tier 2: manual read-through of the
# 50-item shortlist"): tools/word-problems/assess.py's classify_topic() has a
# few keyword-boundary false positives (e.g. "buy"/"bought" with no actual
# currency mentioned, or the ordinal word "third" in "third row" matching the
# Fractions pattern) that, for these specific shortlisted records, produced a
# topic tag — and therefore a mismatched hint — that would confuse a kid
# reading it. id -> (corrected_topic, reason).
MANUAL_TOPIC_FIXES = {
    "edumath-01439": ("Multiplication & Division",
        "Tagged 'Money' only because the question says Harry 'buys' more "
        "wands; no currency anywhere in the problem. The actual math is "
        "multiplying boxes by wands-per-box, so the 'Money' hint ('remember "
        "the $ sign') would be actively confusing."),
    "edumath-01539": ("Measurement",
        "Tagged 'Money' only because the question says the Dragonfly needs "
        "to 'buy' stones; no currency involved — it's an area-of-a-rectangle "
        "problem in feet."),
    "edumath-00450": ("Counting & Comparison",
        "Tagged 'Money' only because of 'sold'; no currency involved — it's "
        "an add-then-subtract total-count problem."),
    "edumath-02090": ("Word Problems (general)",
        "Tagged 'Fractions' only because 'third' (as in 'third row', an "
        "ordinal position) matched the Fractions keyword pattern; the "
        "question has no fraction content at all — it's an arithmetic "
        "sequence/pattern problem."),
}


def to_runtime_shape(rec):
    topic = rec["topic"]
    hint = rec["hint"]
    fix = MANUAL_TOPIC_FIXES.get(rec["id"])
    if fix:
        topic = fix[0]
        hint = TOPIC_HINTS.get(topic, TOPIC_HINTS["Word Problems (general)"])
    return {
        "grade": rec["grade"],
        "topic": "Word Problems",
        "question": rec["question"],
        "questionFr": rec["questionFr"],
        "choices": rec["choices"],
        "answer": rec["answer"],
        "hint": hint,
        "steps": rec["steps"],
        "_source": "edumath",
        "_sourceId": rec["id"],
        "_sourceTopic": topic,
        "_difficulty": rec["difficulty"],
        "_license": "GPL-3.0 (see tools/edumath-pilot/THIRD_PARTY_NOTICES.md)",
        # EDUMATH-specific provenance, kept for the legal/licensing review
        # and for traceability back to the exact source row + teacher rubric.
        # Trim or keep at merge time, pending that review.
        "_edumathRowIndex": rec["source"]["row_index"],
        "_edumathStandardTopic": rec["edumath_topic"],
        "_edumathRubric": rec["edumath_rubric"],
    }


def pick_balanced(recs, target):
    by_topic = defaultdict(list)
    random.shuffle(recs)
    for rec in recs:
        by_topic[rec["topic"]].append(rec)
    cap = max(1, int(target * MAX_SHARE_PER_TOPIC))
    taken_by_topic = defaultdict(int)
    chosen = []
    topics = list(by_topic.keys())
    idx = 0
    while len(chosen) < target and any(by_topic[t] for t in topics):
        t = topics[idx % len(topics)]
        idx += 1
        if by_topic[t] and taken_by_topic[t] < cap:
            chosen.append(by_topic[t].pop())
            taken_by_topic[t] += 1
        if idx > target * 20:
            break
    return chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="infile", required=True)
    ap.add_argument("--approved-out", required=True)
    ap.add_argument("--rejected-out", required=True)
    ap.add_argument("--target", type=int, default=50)
    args = ap.parse_args()

    by_grade = defaultdict(list)
    with open(args.infile, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            by_grade[rec["grade"]].append(rec)

    base_total = sum(GRADE_TARGETS.values())
    scaled = {g: (t * args.target) // base_total for g, t in GRADE_TARGETS.items()}
    remainder = args.target - sum(scaled.values())
    if remainder:
        scaled[max(GRADE_TARGETS, key=GRADE_TARGETS.get)] += remainder

    selected = []
    rejected = []
    for grade, target in scaled.items():
        pool = by_grade.get(grade, [])
        chosen = pick_balanced(list(pool), target)
        chosen_ids = {c["id"] for c in chosen}
        selected.extend(chosen)
        for rec in pool:
            if rec["id"] not in chosen_ids:
                rejected.append({"id": rec["id"], "question": rec["question"],
                                  "reason": "not needed to reach pilot shortlist capacity for this grade/topic mix",
                                  "stage": "capacity_trim"})

    runtime_records = [to_runtime_shape(r) for r in selected]
    with open(args.approved_out, "w", encoding="utf-8") as f:
        json.dump(runtime_records, f, indent=2, ensure_ascii=False)
    with open(args.rejected_out, "w", encoding="utf-8") as f:
        json.dump(rejected, f, indent=2, ensure_ascii=False)

    by_grade_count = defaultdict(int)
    by_topic_count = defaultdict(int)
    for r in selected:
        by_grade_count[r["grade"]] += 1
        by_topic_count[r["topic"]] += 1
    print(f"Selected {len(selected)} -> {args.approved_out}")
    print("By grade:", dict(sorted(by_grade_count.items())))
    print("By topic:", dict(by_topic_count))
    print(f"Excluded (capacity, not quality): {len(rejected)} -> {args.rejected_out}")


if __name__ == "__main__":
    main()
