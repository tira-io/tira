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

  baseline:
    link: "../../baseline"
    command: "python3 /predict.py --input $inputDataset --output $outputDir"
    format:
      name: "*.jsonl"
      config:
        required_fields: ["id", "label"]

  evaluator:
    image: "../../evaluator"  # a directory with a Dockerfile is built locally; use image:tag for a published image
    command: "python3 /evaluator.py --run ${inputRun} --truths ${inputDataset} --output ${outputDir}"
---

# Spam with a Custom Evaluator

The same data as `spam-smoke-test`, but evaluated by the Docker image built from `evaluator/`.
