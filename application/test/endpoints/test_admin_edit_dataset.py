import json
import os

from django.test import TestCase
from utils_for_testing import set_up_tira_environment

import tira_app.model as modeldb


class TestAdminEditDataset(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_up_tira_environment()
        dataset = modeldb.Dataset.objects.filter(default_task__task_id="shared-task-1").first()
        evaluator = modeldb.Evaluator.objects.update_or_create(evaluator_id="edit-dataset-evaluator")[0]
        modeldb.VirtualMachineHasEvaluator.objects.create(
            evaluator=evaluator, vm=modeldb.VirtualMachine.objects.get(vm_id="PARTICIPANT-FOR-TEST-1")
        )
        dataset.evaluator = evaluator
        dataset.save()
        cls.dataset_id = dataset.dataset_id

    def setUp(self):
        self.url = f"/tira-admin/edit-dataset/{self.dataset_id}"

    def _post(self, **kwargs):
        body = {
            "name": "Edited Name",
            "task": "shared-task-1",
            "publish": True,
            "evaluator_command": "cmd",
            "evaluator_working_directory": "wd",
            "is_git_runner": False,
            "git_runner_image": "",
            "git_runner_command": "",
            "git_repository_id": "",
            "use_existing_repository": True,
            "upload_name": "predictions.jsonl",
            **kwargs,
        }
        response = self.client.post(
            self.url,
            json.dumps(body),
            content_type="application/json",
            HTTP_X_DISRAPTOR_APP_SECRET_KEY=os.getenv("DISRAPTOR_APP_SECRET_KEY"),
            HTTP_X_DISRAPTOR_USER="ignored-user.",
            HTTP_X_DISRAPTOR_GROUPS="tira_reviewer",
        )
        return json.loads(response.content)

    def test_dataset_is_edited(self):
        result = self._post(auto_unblind_runs=True, evaluation_queue="my-queue")

        self.assertEqual(0, result["status"], result)
        dataset = modeldb.Dataset.objects.get(dataset_id=self.dataset_id)
        self.assertEqual("Edited Name", dataset.display_name)
        self.assertTrue(dataset.auto_unblind_runs)
        self.assertEqual("my-queue", dataset.queue)

    def test_invalid_evaluation_queue_is_rejected(self):
        result = self._post(evaluation_queue="has whitespace")

        self.assertEqual(1, result["status"])
        self.assertEqual("Invalid dataset configuration.", result["message"])

    def test_invalid_dataset_format_is_rejected(self):
        result = self._post(format="no-such-format", format_configuration="{not json")

        self.assertEqual(1, result["status"])
        self.assertEqual("Invalid dataset configuration.", result["message"])

    def test_invalid_truth_format_is_rejected(self):
        result = self._post(truth_format="no-such-format", truth_format_configuration="{not json")

        self.assertEqual(1, result["status"])
        self.assertEqual("Invalid dataset configuration.", result["message"])

    def test_invalid_trusted_evaluator_is_rejected(self):
        result = self._post(trusted_measures=["no-such-measure"], additional_args="{not json")

        self.assertEqual(1, result["status"])
        self.assertEqual("Invalid dataset configuration.", result["message"])

    def test_unknown_task_is_rejected(self):
        result = self._post(task="does-not-exist")

        self.assertEqual(1, result["status"])
        self.assertIn("does not exist", result["message"])
