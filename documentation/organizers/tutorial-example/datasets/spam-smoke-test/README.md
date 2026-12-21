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
  default_upload_name: "predictions.jsonl"

  input_format:
    name: "*.jsonl"
    config:
      required_fields: ["id", "text"]
  truth_format:
    name: "*.jsonl"
    config:
      required_fields: ["id", "label"]
      id_field: "id"
      value_field: "label"

  baseline:
    link: "../../baseline"
    command: "python3 /predict.py --input $inputDataset --output $outputDir"
    format:
      name: "*.jsonl"
      config:
        required_fields: ["id", "label"]
        id_field: "id"
        value_field: "label"

  evaluator:
    measures: ["accuracy", "precision", "recall", "f1"]
---

# Spam Smoke Test

Eight artificial messages for the tutorial. `inputs/instances.jsonl` contains `id` and `text`, the private
`truths/labels.jsonl` contains `id` and `label` (`1` for spam, `0` for ham).
