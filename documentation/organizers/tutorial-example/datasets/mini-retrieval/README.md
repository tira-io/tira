---
configs:
- config_name: inputs
  data_files:
  - split: train
    path: "inputs/**"
- config_name: truths
  data_files:
  - split: train
    path: "truths/**"

tira_configs:
  resolve_inputs_to: "inputs"
  resolve_truths_to: "truths"
  default_upload_name: "run.txt"

  input_format:
    name: "arbitrary"  # two jsonl files (queries and documents) are no *.jsonl format
  truth_format:
    name: "qrels.txt"

  baseline:
    link: "../../baseline-retrieval"
    command: "python3 /retrieve.py --input $inputDataset --output $outputDir"
    format:
      name: "run.txt"
      config:
        minimum_queries: 4

  evaluator:
    measures: ["nDCG@10", "P@10", "RR"]
---

# Mini Retrieval

Four queries over ten documents with graded relevance judgments (`truths/qrels.txt`) for a standard IR task.
Runs are submitted in the TREC `run.txt` format.
