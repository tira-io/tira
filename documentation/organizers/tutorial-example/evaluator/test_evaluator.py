import unittest

from evaluator import evaluate

TRUTHS = {"1": 1, "2": 0, "3": 1, "4": 0}


class EvaluatorTest(unittest.TestCase):
    def test_perfect_run(self):
        self.assertEqual(1.0, evaluate(dict(TRUTHS), TRUTHS)["f1"])

    def test_run_with_one_false_positive(self):
        run = {**TRUTHS, "2": 1}
        result = evaluate(run, TRUTHS)
        self.assertEqual(0.75, result["accuracy"])
        self.assertAlmostEqual(2 / 3, result["precision"])
        self.assertEqual(1.0, result["recall"])

    def test_incomplete_run_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate({"1": 1}, TRUTHS)

    def test_invalid_label_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate({**TRUTHS, "1": "maybe"}, TRUTHS)


if __name__ == "__main__":
    unittest.main()
