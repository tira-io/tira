FROM python:3.12-slim

COPY run.py /run.py

# TIRA passes the data via the environment variables inputDataset and outputDir.
ENTRYPOINT ["python3", "/run.py"]
