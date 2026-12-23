---
configs:
- config_name: inputs
  data_files:
  - split: test
    path: "inputs/**"
- config_name: truths
  data_files:
  - split: test
    path: "truths/**"

tira_configs:
  resolve_inputs_to: "inputs"
  resolve_truths_to: "truths"
  default_upload_name: "predictions.jsonl"

  input_format:
    name: "*.jsonl"
    config:
      required_fields: ["id", "text"]
  truth_format:
    name: "*.jsonl"
    config:
      required_fields: ["id", "label"]

  baseline:
    link: "../../baseline"
    command: "python3 /predict.py --input $inputDataset --output $outputDir"
    format:
      name: "*.jsonl"
      config:
        required_fields: ["id", "label"]

  evaluator:
    image: "../../evaluator"
    command: "python3 /evaluator.py --run ${inputRun} --truths ${inputDataset} --output ${outputDir}"
---

# Spam Test Split

The split `test` registers a test dataset in TIRA (a split whose name contains `train` registers a training dataset).
In a real task, the truths of a test dataset are confidential: keep them out of the public repository and run
`tira-cli dataset-submission` from a private checkout that contains them.
