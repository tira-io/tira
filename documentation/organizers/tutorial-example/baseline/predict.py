#!/usr/bin/env python3
"""Naive spam baseline: a message that contains the word "free" is spam (label 1), everything else is ham (label 0)."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--input", required=True, type=Path, help="The directory with instances.jsonl ($inputDataset).")
parser.add_argument("--output", required=True, type=Path, help="The directory for predictions.jsonl ($outputDir).")
args = parser.parse_args()

args.output.mkdir(parents=True, exist_ok=True)
with open(args.input / "instances.jsonl") as src, open(args.output / "predictions.jsonl", "w") as target:
    for line in src:
        instance = json.loads(line)
        label = 1 if "free" in instance["text"].lower() else 0
        target.write(json.dumps({"id": instance["id"], "label": label}) + "\n")
