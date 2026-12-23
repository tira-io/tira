#!/usr/bin/env python3
"""Naive retrieval baseline: ranks documents by the number of query terms they contain."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--input", required=True, type=Path, help="The directory with queries and documents ($inputDataset).")
parser.add_argument("--output", required=True, type=Path, help="The directory for run.txt ($outputDir).")
args = parser.parse_args()


def read_jsonl(file: Path) -> list:
    with open(file) as f:
        return [json.loads(line) for line in f if line.strip()]


queries = read_jsonl(args.input / "queries.jsonl")
documents = read_jsonl(args.input / "documents.jsonl")

args.output.mkdir(parents=True, exist_ok=True)
with open(args.output / "run.txt", "w") as run:
    for query in queries:
        terms = set(query["query"].lower().split())
        scored = [(len(terms & set(d["text"].lower().split())), d["docno"]) for d in documents]
        scored.sort(key=lambda s: (-s[0], s[1]))
        for rank, (score, docno) in enumerate(scored[:10], start=1):
            run.write(f"{query['qid']} Q0 {docno} {rank} {score} naive-term-overlap\n")
