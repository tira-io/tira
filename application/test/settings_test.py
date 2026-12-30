"""The production settings, except for what tests need differently."""

import os

from django_admin.settings import *  # noqa: F401,F403

# The legacy API does not trust any request without the secret of Disraptor, so the tests have one
os.environ.setdefault("DISRAPTOR_APP_SECRET_KEY", "secret-of-the-tests")

# Small, fixed values that the tests refer to
AVAILABLE_RESOURCES = {
    "small-resources": {
        "cores": 1,
        "ram": 10,
        "gpu": 0,
        "data": "no",
        "description": "Small (1 CPU Cores, 10GB of RAM)",
        "key": "small-resources",
    }
}
PUBLIC_TRAINING_DATA = {"jena-topics-20231026-test", "leipzig-topics-20231025-test"}
REFERENCE_DATASETS: dict[str, str] = {}
CODE_SUBMISSION_REFERENCE_REPOSITORIES = {
    "ir-lab-jena-leipzig-wise-2023": "mam10eks/tira-software-submission-template",
    "webpage-classification": "OpenWebSearch/irixys23-tira-submission-template",
}
