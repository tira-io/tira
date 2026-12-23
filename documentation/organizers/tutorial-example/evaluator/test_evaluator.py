import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_malformed_labels_are_rejected(self):
        for labels in ([[], {}], [None, "spam"]):
            with self.subTest(labels=labels):
                with self.assertRaisesRegex(ValueError, "is invalid"):
                    evaluate({**TRUTHS, "1": labels[0], "2": labels[1]}, TRUTHS)

    def test_cli_reports_malformed_label_without_traceback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "predictions.jsonl").write_text(json.dumps({"id": "1", "label": []}) + "\n")
            (root / "labels.jsonl").write_text(json.dumps({"id": "1", "label": 1}) + "\n")
            result = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("evaluator.py")),
                 "--run", str(root), "--truths", str(root), "--output", str(root / "output")],
                capture_output=True, text=True,
            )
            self.assertEqual(1, result.returncode)
            self.assertIn("The run is not valid:", result.stdout)
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
