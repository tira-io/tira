import json
import zipfile
from contextlib import nullcontext
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from api_access_matrix import ADMIN, GUEST
from django.apps import apps
from django.db import connection, transaction
from django.test import TestCase
from utils_for_testing import method_for_url_pattern, mock_request, set_up_tira_environment

from tira_app import model as modeldb
from tira_app import tira_model
from tira_app.data.HybridDatabase import TaskDeletionError, TaskHasActiveDatasetsError
from tira_app.endpoints.admin_api import update_file_listing_for_dataset
from tira_app.endpoints.diffir_api import load_irds_metadata_of_task
from tira_app.endpoints.v1._datasets import upload_dataset_part_as_mirrored_resource

task_function = method_for_url_pattern("api/task/<str:task_id>")
task_list_function = method_for_url_pattern("api/task-list")
delete_function = method_for_url_pattern("tira-admin/delete-task/<str:task_id>")
restore_function = method_for_url_pattern("tira-admin/restore-task/<str:task_id>")
deleted_tasks_function = method_for_url_pattern("tira-admin/deleted-tasks")
public_submissions_function = method_for_url_pattern("api/task/<str:task_id>/public-submissions")
public_submission_function = method_for_url_pattern(
    "api/task/<str:task_id>/submission-details/<str:user_id>/<str:display_name>"
)
add_registration_function = method_for_url_pattern("api/registration/add_registration/<str:vm_id>/<str:task_id>")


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

    def test_deleted_task_public_submissions_are_admin_only(self):
        _create_task("task-public-submissions")
        deleted_id = tira_model.delete_task("task-public-submissions")
        public_submission = {"display_name": "public-software", "vm_id": "participant"}

        with patch(
            "tira_app.endpoints.data_api.model.model.get_public_docker_softwares", return_value=[public_submission]
        ) as get_public_submissions:
            guest_list = public_submissions_function(
                mock_request(GUEST, "api/task/<str:task_id>/public-submissions", params={"task_id": deleted_id}),
                task_id=deleted_id,
            )
            guest_details = public_submission_function(
                mock_request(
                    GUEST,
                    "api/task/<str:task_id>/submission-details/<str:user_id>/<str:display_name>",
                    params={"task_id": deleted_id, "user_id": "participant", "display_name": "public-software"},
                ),
                task_id=deleted_id,
                user_id="participant",
                display_name="public-software",
            )
            self.assertIn(b"task_id does not exist", guest_list.content)
            self.assertIn(b"task_id does not exist", guest_details.content)
            get_public_submissions.assert_not_called()

            admin_list = public_submissions_function(
                mock_request(ADMIN, "api/task/<str:task_id>/public-submissions", params={"task_id": deleted_id}),
                task_id=deleted_id,
            )
            admin_details = public_submission_function(
                mock_request(
                    ADMIN,
                    "api/task/<str:task_id>/submission-details/<str:user_id>/<str:display_name>",
                    params={"task_id": deleted_id, "user_id": "participant", "display_name": "public-software"},
                ),
                task_id=deleted_id,
                user_id="participant",
                display_name="public-software",
            )

        self.assertEqual([public_submission], json.loads(admin_list.content)["context"]["public_submissions"])
        self.assertEqual(public_submission, json.loads(admin_details.content)["context"]["submission"])

    def test_registration_for_deleted_task_is_rejected_before_writes(self):
        _create_task("task-registration-deleted")
        deleted_id = tira_model.delete_task("task-registration-deleted")
        request = mock_request(
            ADMIN,
            "api/registration/add_registration/<str:vm_id>/<str:task_id>",
            method="POST",
            body='{"group": "new-group"}',
            params={"task_id": deleted_id, "vm_id": "vm"},
        )

        with patch("tira_app.endpoints.data_api.model.discourse_api_client") as discourse_client, patch(
            "tira_app.endpoints.data_api.model.add_registration"
        ) as add_registration:
            response = add_registration_function(request, task_id=deleted_id, vm_id="vm")

        self.assertEqual(1, json.loads(response.content)["status"])
        self.assertIn("task_id does not exist", json.loads(response.content)["message"])
        discourse_client.assert_not_called()
        add_registration.assert_not_called()

    def test_registration_for_active_task_allows_vm_placeholder(self):
        task_id = "task-registration-active"
        _create_task(task_id)
        request = mock_request(
            ADMIN,
            "api/registration/add_registration/<str:vm_id>/<str:task_id>",
            method="POST",
            body='{"group": "new-group"}',
            params={"task_id": task_id, "vm_id": "vm"},
        )

        with patch("tira_app.endpoints.data_api.model.discourse_api_client") as discourse_client, patch(
            "tira_app.endpoints.data_api.model.add_registration"
        ) as add_registration, patch(
            "tira_app.endpoints.data_api.auth.create_docker_group", return_value={"group": "new-group"}
        ), patch(
            "tira_app.endpoints.data_api.auth.notify_organizers_of_new_participants"
        ):
            discourse_client.return_value.group_exists.return_value = False
            response = add_registration_function(request, task_id=task_id, vm_id="vm")

        self.assertEqual(0, json.loads(response.content)["status"])
        self.assertEqual(task_id, add_registration.call_args.args[0]["task_id"])

    def test_registration_succeeds_when_the_organizers_cannot_be_notified(self):
        task_id = "task-registration-notify"
        _create_task(task_id)
        request = mock_request(
            ADMIN,
            "api/registration/add_registration/<str:vm_id>/<str:task_id>",
            method="POST",
            body='{"group": "new-group"}',
            params={"task_id": task_id, "vm_id": "vm"},
        )

        with patch("tira_app.endpoints.data_api.model.discourse_api_client") as discourse_client, patch(
            "tira_app.endpoints.data_api.model.add_registration"
        ), patch("tira_app.endpoints.data_api.auth.create_docker_group", return_value={"group": "new-group"}), patch(
            "tira_app.endpoints.data_api.auth.notify_organizers_of_new_participants", side_effect=ValueError("no")
        ):
            discourse_client.return_value.group_exists.return_value = False
            response = add_registration_function(request, task_id=task_id, vm_id="vm")

        self.assertEqual(0, json.loads(response.content)["status"])

    def test_messages_to_the_forum_do_not_claim_to_be_warnings(self):
        client = tira_model.discourse_api_client()

        with patch.object(client, "_post", return_value=SimpleNamespace(text='{"id": 1}')) as post:
            client.write_message("title", "text", "tira_org_x")

        sent = post.call_args.args[1]
        self.assertEqual(("false", "false"), (sent["is_warning"], sent["unlist_topic"]))

        with patch.object(client, "_post", return_value=SimpleNamespace(text='{"errors": ["no"]}')):
            with self.assertRaises(ValueError):
                client.write_message("title", "text", "tira_org_x")

    def test_restore(self):
        _create_task("task-restore")
        deleted_id = tira_model.delete_task("task-restore")
        _create_task("task-restore")

        with self.assertRaises(TaskDeletionError):
            tira_model.restore_task(deleted_id)

        tira_model.delete_task("task-restore")
        self.assertEqual("task-restore", tira_model.restore_task(deleted_id))
        self.assertFalse(modeldb.Task.objects.get(task_id="task-restore").is_deprecated)

    def test_dataset_storage_survives_deletion_reuse_and_restore(self):
        task_id = "task-storage"
        _create_task(task_id)
        first, paths = tira_model.add_dataset(task_id, "storage-first", "training", "first", "upload")
        first_id = first["dataset_id"]
        (Path(paths[0]) / "metadata.json").write_text('{"owner": "first"}')
        (Path(paths[1]) / "first-truth.txt").write_text("truth")
        tira_model.delete_dataset(first_id)
        deleted_first = tira_model.delete_task(task_id)

        def assert_first_storage():
            dataset = modeldb.Dataset.objects.get(dataset_id=first_id)
            self.assertEqual(task_id, dataset.local_storage_task_id)
            self.assertEqual({"owner": "first"}, load_irds_metadata_of_task(dataset.default_task_id, first_id))
            update_file_listing_for_dataset(first_id)
            dataset.refresh_from_db()
            self.assertIn("first-truth.txt", dataset.file_listing)

        assert_first_storage()
        _create_task(task_id)
        second, second_paths = tira_model.add_dataset(task_id, "storage-second", "training", "second", "upload")
        (Path(second_paths[0]) / "metadata.json").write_text('{"owner": "second"}')
        tira_model.delete_dataset(second["dataset_id"])
        deleted_second = tira_model.delete_task(task_id)

        assert_first_storage()
        self.assertEqual({"owner": "second"}, load_irds_metadata_of_task(deleted_second, second["dataset_id"]))
        archive_dir = Path(paths[0]).parent

        def verify_archive(path):
            with zipfile.ZipFile(path) as archive:
                self.assertIn(f"{first_id}/first-truth.txt", archive.namelist())
            raise RuntimeError("archive checked")

        try:
            with patch(
                "tira_app.endpoints.v1._datasets.tempfile.TemporaryDirectory", return_value=nullcontext(archive_dir)
            ):
                with patch("tira_app.endpoints.v1._datasets.upload_mirrored_resource", side_effect=verify_archive):
                    with self.assertRaisesRegex(RuntimeError, "archive checked"):
                        upload_dataset_part_as_mirrored_resource(deleted_first, first_id, "truth")
        finally:
            (archive_dir / f"{first_id}.zip").unlink(missing_ok=True)

        self.assertEqual(task_id, tira_model.restore_task(deleted_first))
        assert_first_storage()
        self.assertEqual({"owner": "second"}, load_irds_metadata_of_task(deleted_second, second["dataset_id"]))

    def test_dataset_storage_and_references_roll_back_together(self):
        task_id = "task-storage-rollback"
        _create_task(task_id)
        dataset, paths = tira_model.add_dataset(task_id, "storage-rollback", "training", "rollback", "upload")
        (Path(paths[0]) / "metadata.json").write_text('{"owner": "rollback"}')
        tira_model.delete_dataset(dataset["dataset_id"])

        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with transaction.atomic():
                tira_model.delete_task(task_id)
                raise RuntimeError("rollback")

        db_dataset = modeldb.Dataset.objects.get(dataset_id=dataset["dataset_id"])
        self.assertIsNone(db_dataset.storage_task_id)
        self.assertEqual(task_id, db_dataset.default_task_id)
        self.assertFalse(modeldb.Task.objects.get(task_id=task_id).is_deprecated)
        self.assertEqual({"owner": "rollback"}, load_irds_metadata_of_task(task_id, dataset["dataset_id"]))

    def test_existing_deleted_task_storage_is_backfilled(self):
        task_id = "legacy__DELETED__1"
        _create_task(task_id)
        dataset, _ = tira_model.add_dataset(task_id, "legacy-storage", "training", "legacy", "upload")
        modeldb.Task.objects.filter(task_id=task_id).update(is_deprecated=True)

        migration = import_module("tira_app.migrations.0057_dataset_storage_task_id")
        migration.preserve_deleted_task_storage(apps, SimpleNamespace(connection=connection))

        db_dataset = modeldb.Dataset.objects.get(dataset_id=dataset["dataset_id"])
        self.assertEqual("legacy", db_dataset.local_storage_task_id)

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
        self.assertEqual(
            "The task task-restore-view can not be restored because a task with this id exists already.",
            blocked["message"],
        )

        modeldb.Task.objects.filter(task_id="task-restore-view").delete()
        restored = restore()
        self.assertEqual(0, restored["status"])
        self.assertEqual("task-restore-view", restored["context"]["task_id"])

    def test_restore_view_rejects_get(self):
        task_id = "task-restore-get"
        request = mock_request(
            ADMIN, "tira-admin/restore-task/<str:task_id>", method="GET", params={"task_id": task_id}
        )

        response = restore_function(request, task_id=task_id)

        self.assertEqual(405, response.status_code)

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
