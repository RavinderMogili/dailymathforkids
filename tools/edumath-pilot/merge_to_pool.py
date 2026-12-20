"""
Merges the grade-wise staged EDUMATH records (edumath_by_grade.json) into
data/practice-pool-extended.json, alongside the existing GSM8K records.

Idempotent: skips any _sourceId already present in the pool. Run again after
re-exporting to pick up new candidates without duplicating.

NOTE: merging makes the records AVAILABLE to the site, but they only reach
visitors when EXTENDED_POOL_ENABLED / the extended-pool feature flag in
scripts/practice-engine.js is on. GPL-3.0 license terms still apply to the
edumath records (see THIRD_PARTY_NOTICES.md).

Usage:
  python tools/edumath-pilot/merge_to_pool.py \
      --in tools/edumath-pilot/output/edumath_by_grade.json \
      --pool data/practice-pool-extended.json
"""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp",
                    default=str(HERE / "output" / "edumath_by_grade.json"))
    ap.add_argument("--pool", dest="pool",
                    default=str(ROOT / "data" / "practice-pool-extended.json"))
    ap.add_argument("--replace-source", dest="replace_source", default=None,
                    help="drop existing pool records with this _source before "
                         "appending (used when the staged set was re-split)")
    args = ap.parse_args()

    pool = json.loads(open(args.pool, encoding="utf-8").read())
    by_grade = json.loads(open(args.inp, encoding="utf-8").read())

    if args.replace_source:
        before = len(pool)
        pool = [q for q in pool if q.get("_source") != args.replace_source]
        print(f"dropped {before - len(pool)} existing "
              f"'{args.replace_source}' records")

    existing_ids = {q["_sourceId"] for q in pool}
    added = 0
    for grade in sorted(by_grade):
        for rec in by_grade[grade]:
            if rec["_sourceId"] in existing_ids:
                continue
            pool.append(rec)
            existing_ids.add(rec["_sourceId"])
            added += 1

    with open(args.pool, "w", encoding="utf-8") as f:
        json.dump(pool, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"added {added} edumath records; pool now {len(pool)} total")


if __name__ == "__main__":
    main()
