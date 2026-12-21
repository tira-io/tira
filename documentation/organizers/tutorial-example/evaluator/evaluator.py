#!/usr/bin/env python3
"""Evaluator of the spam tutorial: computes accuracy, precision, recall, and F1 of the label 1 (spam), ham is 0."""
import argparse
import json
from pathlib import Path


def load_labels(file: Path) -> dict:
    ret = {}
    with open(file) as f:
        for line_number, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                ret[str(entry["id"])] = entry["label"]
            except (ValueError, KeyError, TypeError):
                raise ValueError(f'{file.name}, line {line_number}: expected a json object with "id" and "label".')
    return ret


def evaluate(predictions: dict, truths: dict) -> dict:
    missing = sorted(set(truths) - set(predictions))
    if missing:
        raise ValueError(f"The run misses predictions for {len(missing)} instances, e.g., the id {missing[0]}.")

    invalid = sorted({label for label in predictions.values() if label not in (0, 1)})
    if invalid:
        raise ValueError(f'The label {invalid[0]} is invalid, the labels must be 0 (ham) or 1 (spam).')

    tp = sum(1 for i, label in truths.items() if label == 1 and predictions[i] == 1)
    fp = sum(1 for i, label in truths.items() if label == 0 and predictions[i] == 1)
    fn = sum(1 for i, label in truths.items() if label == 1 and predictions[i] == 0)
    correct = sum(1 for i, label in truths.items() if predictions[i] == label)

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"accuracy": correct / len(truths), "precision": precision, "recall": recall, "f1": f1}


def write_evaluation(evaluation: dict, output: Path, output_format: str) -> None:
    output.mkdir(parents=True, exist_ok=True)
    if output_format == "json":
        (output / "evaluation.json").write_text(json.dumps(evaluation))
        return

    with open(output / "evaluation.prototext", "w") as f:
        for key, value in evaluation.items():
            f.write(f'measure {{\n  key: "{key}"\n  value: "{round(value, 4)}"\n}}\n')


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, type=Path, help="The directory with predictions.jsonl ($inputRun).")
    parser.add_argument("--truths", required=True, type=Path, help="The directory with labels.jsonl ($inputDataset).")
    parser.add_argument("--output", required=True, type=Path, help="The output directory ($outputDir).")
    parser.add_argument("--output-format", default="prototext", choices=["prototext", "json"])
    args = parser.parse_args()

    try:
        result = evaluate(load_labels(args.run / "predictions.jsonl"), load_labels(args.truths / "labels.jsonl"))
    except (ValueError, OSError) as e:
        # TIRA shows the output of the evaluator to participants, so explain the problem instead of a stack trace
        print(f"The run is not valid: {e}")
        raise SystemExit(1)

    write_evaluation(result, args.output, args.output_format)
