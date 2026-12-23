#!/usr/bin/env python3
"""A first approach: the relevance of a passage is the fraction of query terms that it contains."""
import json
import os
import re
from pathlib import Path

input_dir = Path(os.environ["inputDataset"])
output_dir = Path(os.environ["outputDir"])
output_dir.mkdir(parents=True, exist_ok=True)


def terms(text: str) -> set:
    return set(re.findall(r"\w+", text.lower()))


with open(input_dir / "inputs.jsonl") as src, open(output_dir / "outputs.jsonl", "w") as target:
    for line in src:
        instance = json.loads(line)
        query_terms = terms(instance["query"])
        overlap = len(query_terms & terms(instance["unknown"])) / max(len(query_terms), 1)
        target.write(json.dumps({"id": instance["id"], "probability_relevant": overlap}) + "\n")
