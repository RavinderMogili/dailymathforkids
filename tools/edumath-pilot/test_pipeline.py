"""
Unit tests for the EDUMATH pilot pipeline (assess_edumath.py / adapt_edumath.py
/ select_review.py). Standard-library unittest only, same convention as
tools/word-problems/test_pipeline.py.

Run with:
  python -m unittest tools.edumath_pilot.test_pipeline -v
or, from this directory:
  python -m unittest test_pipeline -v
"""
import json
import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "word-problems"))

import assess_edumath as ae  # noqa: E402
import adapt_edumath as ad  # noqa: E402
import split_daily_library as sdl  # noqa: E402


def make_row(**overrides):
    row = {
        "question": "What is 2 + 2?",
        "solution": "2 + 2 = 4\nThe final answer is 4.",
        "grade": "4",
        "math_topic": "1. Addition",
        "solvability": "1", "accuracy": "1", "appropriateness": "1",
        "standards_alignment": "1", "MaC": "1", "model_labels": "1",
        "disagreement": "0",
    }
    row.update(overrides)
    return row


class TestFinalAnswerParsing(unittest.TestCase):
    def test_plain_integer(self):
        val, shape = ae.parse_final_answer("Steps.\nThe final answer is 42.")
        self.assertEqual((val, shape), ("42", "int"))

    def test_currency(self):
        val, shape = ae.parse_final_answer("Steps.\nThe final answer is $6.75")
        self.assertEqual((val, shape), ("$6.75", "currency"))

    def test_fraction(self):
        val, shape = ae.parse_final_answer("Steps.\nThe final answer is 3/4.")
        self.assertEqual((val, shape), ("3/4", "fraction"))

    def test_mixed_number(self):
        val, shape = ae.parse_final_answer("Steps.\nThe final answer is 2 1/3.")
        self.assertEqual((val, shape), ("2 1/3", "mixed_number"))

    def test_unparseable_prose_answer_is_flagged_other(self):
        val, shape = ae.parse_final_answer(
            "Steps.\nThe final answer is 10 boxes with 3 left over."
        )
        self.assertEqual(shape, "other")

    def test_no_final_answer_line(self):
        val, shape = ae.parse_final_answer("Just some steps with no conclusion.")
        self.assertIsNone(val)
        self.assertIsNone(shape)


class TestCleanNumeric(unittest.TestCase):
    def test_currency_strips_dollar_sign(self):
        val, prefix, suffix = ae.clean_numeric("$6.75", "currency")
        self.assertEqual(val, Fraction("6.75"))
        self.assertEqual(prefix, "$")

    def test_mixed_number_converts_to_improper_fraction(self):
        val, prefix, suffix = ae.clean_numeric("2 1/3", "mixed_number")
        self.assertEqual(val, Fraction(7, 3))

    def test_percent_strips_sign(self):
        val, prefix, suffix = ae.clean_numeric("25%", "percent")
        self.assertEqual(val, Fraction(25))
        self.assertEqual(suffix, "%")


class TestTopicClassificationFix(unittest.TestCase):
    def test_percent_is_not_misclassified_as_money(self):
        # Reproduces the upstream classify_topic bug ("cent" substring match)
        # and confirms classify_topic_safe compensates for it.
        self.assertEqual(ae.classify_topic_safe("What is 25 percent of 80?"), "Percentages")

    def test_centimeters_is_not_misclassified_as_money(self):
        self.assertEqual(
            ae.classify_topic_safe("The rectangle is 10 centimeters long."),
            "Measurement",
        )

    def test_real_money_question_still_classified_as_money(self):
        self.assertEqual(ae.classify_topic_safe("A coin is worth 25 cents."), "Money")


class TestDifficultyCalibration(unittest.TestCase):
    def test_short_solution_is_easy(self):
        rec = ae.assess_row(0, make_row(solution="2 + 2 = 4\nThe final answer is 4."))
        self.assertEqual(rec["difficulty"], "easy")

    def test_long_solution_is_hard(self):
        long_solution = "\n".join([f"Step {i}: do something." for i in range(9)]) + \
            "\nThe final answer is 4."
        rec = ae.assess_row(0, make_row(solution=long_solution))
        self.assertEqual(rec["difficulty"], "hard")


class TestDuplicateDetection(unittest.TestCase):
    def test_exact_duplicate_within_batch_flagged(self):
        recs = [
            ae.assess_row(0, make_row(question="Tom has 3 apples and buys 2 more. How many now?")),
            ae.assess_row(1, make_row(question="Tom has 3 apples and buys 2 more. How many now?")),
        ]
        ae.find_duplicates_internal(recs)
        self.assertIsNone(recs[0]["flags"]["exact_duplicate_of"])
        self.assertEqual(recs[1]["flags"]["exact_duplicate_of"], recs[0]["id"])

    def test_duplicate_against_existing_pool_flagged(self):
        recs = [ae.assess_row(0, make_row(question="A bag full of sugar weighs 16 kg."))]
        existing_pool = [{"question": "A bag full of sugar weighs 16 kg."}]
        ae.find_duplicates_vs_pool(recs, existing_pool)
        self.assertTrue(recs[0]["flags"]["duplicate_of_existing_pool"])


class TestDecideStatus(unittest.TestCase):
    def test_suitability_hit_rejected(self):
        rec = ae.assess_row(0, make_row(question="He bought a beer for $5."))
        rec["flags"]["exact_duplicate_of"] = None
        rec["flags"]["duplicate_of_existing_pool"] = False
        status, reason = ae.decide_status(rec)
        self.assertEqual(status, "rejected")
        self.assertIn("suitability", reason)

    def test_unparseable_answer_rejected(self):
        rec = ae.assess_row(0, make_row(
            solution="Steps.\nThe final answer is 10 boxes with 3 left over."))
        rec["flags"]["exact_duplicate_of"] = None
        rec["flags"]["duplicate_of_existing_pool"] = False
        status, reason = ae.decide_status(rec)
        self.assertEqual(status, "rejected")

    def test_arithmetic_mismatch_is_needs_review_not_rejected(self):
        # A deliberate false-positive case for the naive equation regex (see
        # README "What the equation cross-check does and does not prove"):
        # must be a soft flag, not an auto-reject, since the dataset's own
        # teacher-verified `accuracy` rubric is the real correctness signal.
        rec = ae.assess_row(0, make_row(
            solution="Change left over: 15 - 14 = 1.\nThe final answer is 6."))
        rec["flags"]["exact_duplicate_of"] = None
        rec["flags"]["duplicate_of_existing_pool"] = False
        self.assertFalse(rec["arithmetic_consistent_with_last_equation"])
        status, reason = ae.decide_status(rec)
        self.assertEqual(status, "needs_review")

    def test_clean_record_is_auto_ok(self):
        rec = ae.assess_row(0, make_row())
        rec["flags"]["exact_duplicate_of"] = None
        rec["flags"]["duplicate_of_existing_pool"] = False
        status, reason = ae.decide_status(rec)
        self.assertEqual(status, "auto_ok")


class TestStepSelection(unittest.TestCase):
    def test_short_step_list_untouched(self):
        steps = ["a", "b", "c"]
        self.assertEqual(ad.select_steps(steps), steps)

    def test_long_list_keeps_all_numeric_lines_plus_endpoints(self):
        steps = [
            "To solve this, first find the total.",      # narrative, dropped
            "5 x 6 = 30",                                  # numeric, kept
            "This means there are 30 total.",               # narrative, dropped
            "2 x 6 = 12",                                   # numeric, kept
            "This means 12 were given away.",               # narrative, dropped
            "30 - 12 = 18",                                 # numeric, kept
            "Harry has 18 left.",                           # narrative, dropped
            "18 + 8 = 26",                                  # numeric, kept
        ]
        result = ad.select_steps(steps)
        self.assertEqual(result[0], steps[0])   # first line always kept
        self.assertEqual(result[-1], steps[-1])  # last line always kept
        for calc in ("5 x 6 = 30", "2 x 6 = 12", "30 - 12 = 18", "18 + 8 = 26"):
            self.assertIn(calc, result)

    def test_never_drops_a_middle_calculation_that_a_later_step_depends_on(self):
        # Regression for the truncation bug found during the tier-2 read of
        # the 50-item shortlist (edumath-01439): naive "first 3 + last 1"
        # dropped "30 - 12 = 18" even though the final kept step "18 + 8 = 26"
        # references the un-shown value 18.
        steps = [f"narrative {i}" for i in range(3)] + ["30 - 12 = 18", "narrative", "18 + 8 = 26"]
        result = ad.select_steps(steps)
        self.assertIn("30 - 12 = 18", result)


class TestDistractorGeneration(unittest.TestCase):
    def test_exactly_one_correct_choice(self):
        rec = {
            "id": "edumath-00000", "review_status": "auto_ok",
            "source": {"row_index": 0},
            "final_answer_raw": "6", "final_answer_shape": "int",
            "equations": [["10-4", "6"]], "readable_steps": ["10-4=6."],
            "grade": 5, "topic": "Money", "difficulty": "easy",
            "edumath_topic": "x", "edumath_rubric": {"MaC": 1},
            "flags": {}, "arithmetic_consistent_with_last_equation": True,
            "original": {"question": "q", "solution": "10-4=6.\nThe final answer is 6."},
        }
        candidate, err = ad.adapt_record(rec)
        self.assertIsNone(err)
        self.assertEqual(len(candidate["choices"]), 4)
        matches = [c for c in candidate["choices"] if c == candidate["answer"]]
        self.assertEqual(len(matches), 1)

    def test_not_auto_ok_is_skipped(self):
        rec = {"id": "x", "review_status": "needs_review"}
        candidate, err = ad.adapt_record(rec)
        self.assertIsNone(candidate)
        self.assertIn("not auto_ok", err)


def make_runtime_rec(i, diff):
    return {"_sourceId": f"edumath-{i:05d}", "_difficulty": diff,
            "grade": 4, "topic": "Word Problems"}


class TestDailyLibrarySplit(unittest.TestCase):
    """The daily library and practice share must be disjoint, cover every
    input record exactly once, and keep a proportional difficulty mix (so
    the library can fill an Easy/Medium/Hard slot in the daily rotation)."""

    def _records(self):
        recs = []
        i = 0
        for diff, n in (("easy", 20), ("medium", 50), ("hard", 30)):
            for _ in range(n):
                recs.append(make_runtime_rec(i, diff))
                i += 1
        return recs

    def test_disjoint_and_complete(self):
        import random
        recs = self._records()
        lib, prac = sdl.split_grade(recs, random.Random(1))
        lib_ids = {r["_sourceId"] for r in lib}
        prac_ids = {r["_sourceId"] for r in prac}
        self.assertFalse(lib_ids & prac_ids)
        self.assertEqual(lib_ids | prac_ids,
                         {r["_sourceId"] for r in recs})

    def test_stratified_by_difficulty(self):
        import random
        from collections import Counter
        recs = self._records()
        lib, prac = sdl.split_grade(recs, random.Random(1))
        lib_diffs = Counter(r["_difficulty"] for r in lib)
        # ~35% of each bucket: easy 7, medium 18, hard 11 (ceil)
        self.assertEqual(lib_diffs["easy"], 7)
        self.assertEqual(lib_diffs["medium"], 18)
        self.assertEqual(lib_diffs["hard"], 11)
        self.assertEqual(len(lib) + len(prac), len(recs))

    def test_deterministic(self):
        import random
        recs = self._records()
        lib1, _ = sdl.split_grade(recs, random.Random(sdl.SEED))
        lib2, _ = sdl.split_grade(recs, random.Random(sdl.SEED))
        self.assertEqual([r["_sourceId"] for r in lib1],
                         [r["_sourceId"] for r in lib2])


if __name__ == "__main__":
    unittest.main()
