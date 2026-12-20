import unittest

from benchmarks.scoring import score, validate_cases

CHECK_IDS = [f"G{i:02d}" for i in range(1, 13)]


class ScoreTests(unittest.TestCase):
    def test_single_pass(self):
        self.assertEqual(score(["A"], {"A": "PASS"}), "PASS")

    def test_all_pass(self):
        required = ["A", "B", "C"]
        outcomes = {assertion_id: "PASS" for assertion_id in required}
        self.assertEqual(score(required, outcomes), "PASS")

    def test_any_fail_returns_fail(self):
        self.assertEqual(
            score(["A", "B"], {"A": "PASS", "B": "FAIL"}),
            "FAIL",
        )

    def test_error_returns_fail(self):
        self.assertEqual(
            score(["A", "B"], {"A": "PASS", "B": "ERROR"}),
            "FAIL",
        )

    def test_fail_takes_precedence_over_blocked_and_pass(self):
        outcomes = {"A": "PASS", "B": "BLOCKED", "C": "FAIL"}
        self.assertEqual(score(["A", "B", "C"], outcomes), "FAIL")

    def test_error_takes_precedence_over_blocked_and_pass(self):
        outcomes = {"A": "PASS", "B": "BLOCKED", "C": "ERROR"}
        self.assertEqual(score(["A", "B", "C"], outcomes), "FAIL")

    def test_all_blocked_returns_blocked(self):
        outcomes = {"A": "BLOCKED", "B": "BLOCKED"}
        self.assertEqual(score(["A", "B"], outcomes), "BLOCKED")

    def test_all_skipped_returns_blocked(self):
        outcomes = {"A": "SKIP", "B": "SKIP"}
        self.assertEqual(score(["A", "B"], outcomes), "BLOCKED")

    def test_missing_required_outcomes_are_blocked(self):
        self.assertEqual(score(["A", "B"], {}), "BLOCKED")

    def test_partial_when_pass_and_blocked(self):
        self.assertEqual(
            score(["A", "B"], {"A": "PASS", "B": "BLOCKED"}),
            "PARTIAL",
        )

    def test_partial_when_pass_and_skipped(self):
        self.assertEqual(
            score(["A", "B"], {"A": "PASS", "B": "SKIP"}),
            "PARTIAL",
        )

    def test_partial_when_pass_and_missing_outcome(self):
        self.assertEqual(score(["A", "B"], {"A": "PASS"}), "PARTIAL")

    def test_extra_outcomes_do_not_affect_result(self):
        outcomes = {"A": "PASS", "EXTRA": "FAIL"}
        self.assertEqual(score(["A"], outcomes), "PASS")

    def test_rejects_empty_required(self):
        with self.assertRaises(ValueError):
            score([], {})

    def test_rejects_duplicate_required(self):
        with self.assertRaises(ValueError):
            score(["A", "B", "A"], {"A": "PASS", "B": "PASS"})

    def test_rejects_non_list_required(self):
        for bad in (None, "A", ("A",)):
            with self.subTest(required=bad), self.assertRaises(ValueError):
                score(bad, {"A": "PASS"})

    def test_rejects_empty_or_non_string_required_id(self):
        for bad in ("", "   ", None, 123):
            with self.subTest(assertion_id=bad), self.assertRaises(ValueError):
                score([bad], {})

    def test_rejects_non_dict_outcomes(self):
        for bad in (None, [], "PASS"):
            with self.subTest(outcomes=bad), self.assertRaises(ValueError):
                score(["A"], bad)

    def test_rejects_unsupported_status(self):
        for status in ("UNKNOWN", "pass", "OK"):
            with self.subTest(status=status), self.assertRaises(ValueError):
                score(["A"], {"A": status})

    def test_rejects_non_string_status(self):
        for status in (None, 1, ["PASS"]):
            with self.subTest(status=status), self.assertRaises(ValueError):
                score(["A"], {"A": status})

    def test_rejects_unsupported_status_on_extra_outcome(self):
        outcomes = {"A": "PASS", "EXTRA": "UNKNOWN"}
        with self.assertRaises(ValueError):
            score(["A"], outcomes)


class ValidateCasesTests(unittest.TestCase):
    def make_row(self, **overrides):
        row = {
            "id": "case-001",
            "title": "示例用例",
            "checks": list(CHECK_IDS),
        }
        row.update(overrides)
        return row

    def test_valid_rows(self):
        validate_cases([self.make_row(id=i, checks=["one"]) for i in CHECK_IDS])

    def test_reject_invalid_sets(self):
        for ids in ([], CHECK_IDS[:-1], CHECK_IDS + ["G13"], CHECK_IDS[:-1] + ["G01"]):
            with self.assertRaises(ValueError):
                validate_cases([self.make_row(id=i) for i in ids])

    def test_rejects_non_list_rows(self):
        for bad in (None, (), "rows", {}):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                validate_cases(bad)

    def test_rejects_non_dict_row(self):
        with self.assertRaises(ValueError):
            validate_cases(["not a dict"])

    def test_rejects_missing_required_fields(self):
        for field in ("id", "title", "checks"):
            with self.subTest(field=field):
                row = self.make_row()
                del row[field]
                with self.assertRaises(ValueError):
                    validate_cases([row])

    def test_rejects_invalid_id_and_title(self):
        for field in ("id", "title"):
            for bad in ("", "   ", None, 123):
                with self.subTest(field=field, value=bad), self.assertRaises(ValueError):
                    validate_cases([self.make_row(**{field: bad})])

    def test_rejects_non_list_or_empty_checks(self):
        for bad in (None, tuple(CHECK_IDS), "G01", [], {}):
            with self.subTest(checks=bad), self.assertRaises(ValueError):
                validate_cases([self.make_row(checks=bad)])

    def test_rejects_blank_or_non_string_check(self):
        for bad in ("", "   ", None, 123):
            with self.subTest(check=bad):
                checks = list(CHECK_IDS)
                checks[0] = bad
                with self.assertRaises(ValueError):
                    validate_cases([self.make_row(checks=checks)])

    def test_rejects_duplicate_checks(self):
        checks = list(CHECK_IDS) + ["G01"]
        with self.assertRaises(ValueError) as ctx:
            validate_cases([self.make_row(checks=checks)])
        self.assertIn("duplicate", str(ctx.exception))
