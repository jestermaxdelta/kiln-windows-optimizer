import unittest

import comparison


class ComparisonTests(unittest.TestCase):
    def test_nearest_rank_and_units(self):
        runs = {"A": {"rows": [[i] for i in range(1, 31)]}, "B": {"rows": [[10, 0, None, 1]]}}
        _, a, b, delta = next(comparison.summary(runs))
        self.assertEqual(a, comparison.Reading(30, 15.5, 29))
        self.assertEqual(delta, "-5.50 pp")
        self.assertEqual(b.p95, 10)
        runs["A"]["rows"].append([None, None, None, 0])
        self.assertEqual(list(comparison.summary(runs))[3][-1], "+1.00")

    def test_missing_is_distinct_from_zero(self):
        rows = [[None], [0], [float("nan")], [], [float("inf")]]
        self.assertEqual(comparison.reading(rows, 0), comparison.Reading(1, 0, 0))
        self.assertEqual(comparison.reading(rows, 1), comparison.Reading(0, None, None))
        html = comparison.report({"B": {"rows": rows}})
        self.assertIn("0 / 1", html)
        self.assertIn("<b>—</b>", html)
        self.assertIn("No recording", html)

    def test_escaped_and_minimal(self):
        html = comparison.report({"A": {"date": "<script>", "rows": [["private"]], "name": "private"}})
        self.assertNotIn("private", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
