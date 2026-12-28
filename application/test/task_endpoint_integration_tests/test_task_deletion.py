import json

from api_access_matrix import ADMIN, GUEST
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient
from utils_for_testing import method_for_url_pattern, mock_request, set_up_tira_environment

from tira_app import model as modeldb
from tira_app import tira_model
from tira_app.data.HybridDatabase import TaskDeletionError, TaskHasActiveDatasetsError

task_function = method_for_url_pattern("api/task/<str:task_id>")
task_list_function = method_for_url_pattern("api/task-list")
delete_function = method_for_url_pattern("tira-admin/delete-task/<str:task_id>")
restore_function = method_for_url_pattern("tira-admin/restore-task/<str:task_id>")
deleted_tasks_function = method_for_url_pattern("tira-admin/deleted-tasks")


def _create_task(task_id: str):
    tira_model.create_task(
        task_id, "task_name", "task_description", False, "master-vm-for-task-1", "organizer", "website",
        False, False, False, "help_command", "", "",
    )  # fmt: skip


class TestTaskDeletion(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_up_tira_environment()

    def test_task_with_active_dataset_can_not_be_deleted(self):
        _create_task("task-with-active-dataset")
        tira_model.add_dataset("task-with-active-dataset", "dataset-active", "training", "dataset-active", "upload")

        with self.assertRaises(TaskHasActiveDatasetsError) as context:
            tira_model.delete_task("task-with-active-dataset")

        self.assertIn("Delete all datasets first", str(context.exception))
        self.assertTrue(tira_model.task_exists("task-with-active-dataset"))
        self.assertFalse(tira_model.task_is_deleted("task-with-active-dataset"))

        response = delete_function(
            mock_request(
                ADMIN,
                "tira-admin/delete-task/<str:task_id>",
                method="POST",
                params={"task_id": "task-with-active-dataset"},
            ),
            task_id="task-with-active-dataset",
        )
        self.assertIn(b"Delete all datasets first", response.content)
        self.assertIn(b'"status": 1', response.content)

    def test_deletion_renames_task_and_keeps_references(self):
        _create_task("task-to-delete")
        dataset, _ = tira_model.add_dataset(
            "task-to-delete", "dataset-to-delete", "training", "dataset-to-delete", "upload"
        )
        tira_model.delete_dataset(dataset["dataset_id"])
        dataset = modeldb.Dataset.objects.get(dataset_id=dataset["dataset_id"])
        self.assertTrue(dataset.is_deprecated)

        new_task_id = tira_model.delete_task("task-to-delete")

        self.assertEqual("task-to-delete__DELETED__1", new_task_id)
        self.assertFalse(tira_model.task_exists("task-to-delete"))
        self.assertTrue(modeldb.Task.objects.get(task_id=new_task_id).is_deprecated)
        dataset.refresh_from_db()
        self.assertEqual(new_task_id, dataset.default_task.task_id)
        self.assertEqual(1, modeldb.TaskHasDataset.objects.filter(task=new_task_id).count())

    def test_task_id_is_free_after_deletion_and_counter_is_incremented(self):
        _create_task("task-reused")
        self.assertEqual("task-reused__DELETED__1", tira_model.delete_task("task-reused"))
        _create_task("task-reused")
        self.assertEqual("task-reused__DELETED__2", tira_model.delete_task("task-reused"))

    def test_deleted_task_is_hidden_and_listed_for_admins(self):
        _create_task("task-hidden")
        tira_model.delete_task("task-hidden")

        listed = [t["task_id"] for t in tira_model.get_tasks()]
        self.assertNotIn("task-hidden__DELETED__1", listed)
        self.assertIn("task-hidden__DELETED__1", [t["task_id"] for t in tira_model.get_tasks(include_deprecated=True)])

        task_list = task_list_function(mock_request(GUEST, "api/task-list"))
        self.assertNotIn(b"task-hidden", task_list.content)

        guest = task_function(
            mock_request(GUEST, "api/task/<str:task_id>", params={"task_id": "x"}), task_id="task-hidden__DELETED__1"
        )
        self.assertIn(b"task_id does not exist", guest.content)
        admin = task_function(
            mock_request(ADMIN, "api/task/<str:task_id>", params={"task_id": "x"}), task_id="task-hidden__DELETED__1"
        )
        self.assertNotIn(b"task_id does not exist", admin.content)

        overview = deleted_tasks_function(mock_request(ADMIN, "tira-admin/deleted-tasks"))
        self.assertIn(b'"original_task_id": "task-hidden"', overview.content)

    def test_restore(self):
        _create_task("task-restore")
        deleted_id = tira_model.delete_task("task-restore")
        _create_task("task-restore")

        with self.assertRaises(TaskDeletionError):
            tira_model.restore_task(deleted_id)

        tira_model.delete_task("task-restore")
        self.assertEqual("task-restore", tira_model.restore_task(deleted_id))
        self.assertFalse(modeldb.Task.objects.get(task_id="task-restore").is_deprecated)

    def test_restore_view_reports_success_and_failure(self):
        _create_task("task-restore-view")
        deleted_id = tira_model.delete_task("task-restore-view")
        _create_task("task-restore-view")
        url = "tira-admin/restore-task/<str:task_id>"

        def restore():
            request = mock_request(ADMIN, url, method="POST", params={"task_id": deleted_id})
            return json.loads(restore_function(request, task_id=deleted_id).content)

        blocked = restore()
        self.assertEqual(1, blocked["status"])
        self.assertTrue(blocked["message"])

        modeldb.Task.objects.filter(task_id="task-restore-view").delete()
        restored = restore()
        self.assertEqual(0, restored["status"])
        self.assertEqual("task-restore-view", restored["context"]["task_id"])

    def test_v1_endpoint_soft_deletes_and_refuses_active_datasets(self):
        _create_task("task-v1")
        dataset, _ = tira_model.add_dataset("task-v1", "dataset-v1", "training", "dataset-v1", "upload")
        client = APIClient()
        client.force_authenticate(user=User.objects.create_user("v1-admin", is_staff=True))

        refused = client.delete("/v1/tasks/task-v1/")
        self.assertEqual(409, refused.status_code)
        self.assertIn("Delete all datasets first", json.dumps(refused.json()))
        self.assertEqual(200, client.get("/v1/tasks/task-v1/").status_code)

        tira_model.delete_dataset(dataset["dataset_id"])
        self.assertEqual(204, client.delete("/v1/tasks/task-v1/").status_code)
        self.assertEqual(404, client.get("/v1/tasks/task-v1/").status_code)
        self.assertEqual(404, client.delete("/v1/tasks/task-v1/").status_code)
        self.assertTrue(modeldb.Task.objects.get(task_id="task-v1__DELETED__1").is_deprecated)

    def test_v1_endpoint_reports_deletion_errors_as_bad_request(self):
        task_id = "t" * 145
        _create_task(task_id)
        client = APIClient()
        client.force_authenticate(user=User.objects.create_user("v1-admin-2", is_staff=True))

        self.assertEqual(400, client.delete(f"/v1/tasks/{task_id}/").status_code)

    def test_deleted_task_is_not_in_the_task_list_endpoint(self):
        _create_task("task-in-list")
        deleted_id = tira_model.delete_task("task-in-list")

        context = json.loads(task_list_function(mock_request(GUEST, "api/task-list")).content)["context"]

        self.assertNotIn(deleted_id, [t["task_id"] for t in context["task_list"]])

    def test_too_long_task_id_fails_and_changes_nothing(self):
        task_id = "t" * 145
        _create_task(task_id)

        with self.assertRaises(TaskDeletionError):
            tira_model.delete_task(task_id)

        self.assertFalse(modeldb.Task.objects.get(task_id=task_id).is_deprecated)

    def test_all_references_of_a_task_are_moved(self):
        # fails when a model references Task through something else than a plain foreign key
        for related in modeldb.Task._meta.related_objects:
            self.assertFalse(related.many_to_many, related.related_model)
            self.assertTrue(related.one_to_many, related.related_model)
