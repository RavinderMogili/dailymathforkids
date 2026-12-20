"""
Splits the staged EDUMATH records (edumath_by_grade.json) into two disjoint
sets:

- a daily-quiz library (RESERVE_FRACTION per grade, stratified by difficulty
  so the library can replace an Easy/Medium/Hard slot in the daily rotation)
  -> data/edumath-daily-library.json (flat list, runtime shape)
- the practice share -> output/edumath_practice_share.json ({grade: [...]},
  same shape as the input, for merge_to_pool.py)

The split is deterministic (seeded RNG) so re-runs produce the same sets.
No record appears in both sets.

Usage:
  python tools/edumath-pilot/split_daily_library.py \
      --in tools/edumath-pilot/output/edumath_by_grade.json \
      --library-out data/edumath-daily-library.json \
      --practice-out tools/edumath-pilot/output/edumath_practice_share.json
"""
import argparse
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

RESERVE_FRACTION = 0.35
SEED = 20261220


def split_grade(records, rng):
    """Stratified split within one grade: per difficulty bucket, shuffle and
    take ~RESERVE_FRACTION for the library."""
    by_diff = defaultdict(list)
    for r in records:
        by_diff[r["_difficulty"]].append(r)
    library, practice = [], []
    for diff in ("easy", "medium", "hard"):
        bucket = by_diff.get(diff, [])
        bucket = sorted(bucket, key=lambda r: r["_sourceId"])
        rng.shuffle(bucket)
        n = math.ceil(len(bucket) * RESERVE_FRACTION)
        library.extend(bucket[:n])
        practice.extend(bucket[n:])
    return library, practice


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp",
                    default=str(HERE / "output" / "edumath_by_grade.json"))
    ap.add_argument("--library-out", dest="lib_out",
                    default=str(ROOT / "data" / "edumath-daily-library.json"))
    ap.add_argument("--practice-out", dest="prac_out",
                    default=str(HERE / "output" / "edumath_practice_share.json"))
    args = ap.parse_args()

    by_grade = json.loads(open(args.inp, encoding="utf-8").read())
    rng = random.Random(SEED)

    library_all, practice_by_grade = [], {}
    for g, records in sorted(by_grade.items(), key=lambda kv: int(kv[0])):
        lib, prac = split_grade(records, rng)
        library_all.extend(lib)
        practice_by_grade[g] = prac

    # Guard: the two sets must be disjoint
    lib_ids = {r["_sourceId"] for r in library_all}
    prac_ids = {r["_sourceId"] for rs in practice_by_grade.values() for r in rs}
    assert not (lib_ids & prac_ids), "overlap between library and practice sets"

    with open(args.lib_out, "w", encoding="utf-8") as f:
        json.dump(library_all, f, indent=2, ensure_ascii=False)
        f.write("\n")
    with open(args.prac_out, "w", encoding="utf-8") as f:
        json.dump(practice_by_grade, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"library: {len(library_all)} -> {args.lib_out}")
    print(f"practice: {sum(len(v) for v in practice_by_grade.values())} -> {args.prac_out}")
    for g in sorted(practice_by_grade, key=int):
        lib_g = [r for r in library_all if str(r["grade"]) == g]
        print(f"  G{g}: library {len(lib_g)} "
              f"{dict(Counter(r['_difficulty'] for r in lib_g))} | "
              f"practice {len(practice_by_grade[g])} "
              f"{dict(Counter(r['_difficulty'] for r in practice_by_grade[g]))}")


if __name__ == "__main__":
    main()
