import io
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile

from tira_app.data.s3 import S3Database
from tira_app.model import (
    Dataset,
    DockerSoftware,
    MirroredResource,
    Organizer,
    Review,
    Run,
    Software,
    Task,
    Upload,
    VirtualMachine,
)
from tira_auth.models import Token

from .utils import ApiTestCase


class TestRuns(ApiTestCase):
    def setUp(self):
        super().setUp()
        for organizer, task in [("webis", "touche"), ("other", "pan")]:
            Organizer.objects.create(organizer_id=organizer, name=organizer)
            Task.objects.create(task_id=task, organizer_id=organizer)
        Dataset.objects.create(dataset_id="args", default_task_id="touche")
        Dataset.objects.create(dataset_id="secret", default_task_id="touche", is_visible_to_participants=False)
        for team in ["ours", "theirs"]:
            VirtualMachine.objects.create(vm_id=team)
            upload = Upload.objects.create(vm_id=team, task_id="touche", display_name="BM25")
            self.create_run(f"{team}-organizers", upload=upload)
            self.create_run(f"{team}-team", upload=upload, blinded=False)
            self.create_run(f"{team}-public", upload=upload, blinded=False, published=True)
            self.create_run(f"{team}-secret", upload=upload, blinded=False, published=True, dataset="secret")
        self.ours, self.upload = Upload.objects.order_by("pk")

    def create_run(self, id, task="touche", dataset="args", blinded=True, published=False, **kwargs):
        run = Run.objects.create(run_id=id, task_id=task, input_dataset_id=dataset, **kwargs)
        Review.objects.create(run=run, blinded=blinded, published=published)
        return run

    def ids(self, url="tasks/touche/runs", token=None):
        response = self.send("GET", url, token)
        self.assertEqual(200, response.status_code)
        return {run["id"] for run in response.json()["data"]}

    def test_shows_a_run(self):
        self.assertEqual(
            {
                "type": "runs",
                "id": "ours-public",
                "attributes": {"team": "ours", "system": "BM25", "access": "public"},
                "relationships": {
                    "dataset": {"data": {"type": "datasets", "id": "args"}},
                    "submission": {"data": {"type": "submissions", "id": f"upload-{self.ours.pk}"}},
                },
            },
            self.send("GET", "tasks/touche/runs/ours-public").json()["data"],
        )

    def test_everyone_sees_public_runs_teams_their_own_and_organizers_all(self):
        public = {"ours-public", "theirs-public"}
        everything = {
            f"{team}-{name}" for team in ["ours", "theirs"] for name in ["organizers", "team", "public", "secret"]
        }

        self.assertEqual(public, self.ids())
        for group, expected in [
            ("tira_org_other", public),
            ("tira_vm_ours", public | {"ours-organizers", "ours-team"}),
            ("tira_org_webis", everything),
            ("admins", everything),
        ]:
            with self.subTest(group):
                self.assertEqual(expected, self.ids(token=self.token(group)))

    def test_access_follows_the_review(self):
        blinded = self.create_run("blinded-and-published", upload=self.upload, blinded=True, published=True)
        Run.objects.create(run_id="unreviewed", task_id="touche", input_dataset_id="args", upload=self.upload)

        token = self.token("tira_vm_theirs")
        for id, access in [
            ("theirs-organizers", "organizers"),
            ("theirs-team", "team"),
            ("theirs-public", "public"),
            (blinded.pk, "organizers"),
            ("unreviewed", "organizers"),
        ]:
            with self.subTest(id):
                run = self.send("GET", f"tasks/touche/runs/{id}", token).json()["data"]
                self.assertEqual(access, run["attributes"]["access"])
        self.assertEqual({"ours-public", "theirs-public"}, self.ids())

    def test_shows_the_runs_of_software(self):
        docker = DockerSoftware.objects.create(vm_id="ours", task_id="touche", display_name="ColBERT")
        software = Software.objects.create(vm_id="ours", task_id="touche", software_id="software1")
        self.create_run("docker", docker_software=docker)
        self.create_run("vm", software=software)

        for id, system, submission in [
            ("docker", "ColBERT", f"docker-{docker.pk}"),
            ("vm", "software1", f"software-{software.pk}"),
        ]:
            with self.subTest(id):
                token = self.token("tira_vm_ours")
                run = self.send("GET", f"tasks/touche/runs/{id}", token).json()["data"]
                self.assertEqual({"team": "ours", "system": system, "access": "organizers"}, run["attributes"])
                self.assertEqual(submission, run["relationships"]["submission"]["data"]["id"])
                self.assertEqual({id}, self.ids(f"tasks/touche/submissions/{submission}/runs", token))

    def test_the_runs_of_a_submission_have_the_same_permissions(self):
        url = f"tasks/touche/submissions/upload-{self.ours.pk}/runs"

        self.assertEqual({"ours-public"}, self.ids(url))
        self.assertEqual({"ours-public"}, self.ids(url, self.token("tira_vm_theirs")))
        self.assertEqual({"ours-organizers", "ours-team", "ours-public"}, self.ids(url, self.token("tira_vm_ours")))
        self.assertEqual(4, len(self.ids(url, self.token("tira_org_webis"))))
        self.assertEqual(200, self.send("GET", f"{url}/ours-public").status_code)
        self.assertEqual(404, self.send("GET", f"{url}/ours-team").status_code)
        self.assertEqual(404, self.send("GET", f"{url}/theirs-public").status_code)
        self.assertEqual(404, self.send("GET", f"{url}/ours-team/files").status_code)
        self.assertEqual(set(), self.ids("tasks/touche/submissions/upload-99999999999999999999/runs"))

    def test_public_runs_do_not_reveal_their_submission(self):
        self.assertEqual(400, self.send("GET", "tasks/touche/runs?include=submission").status_code)

    def test_hides_what_does_not_exist_or_is_no_run(self):
        self.create_run("evaluation", input_run_id="ours-public", blinded=False, published=True)
        self.create_run("deleted", upload=self.upload, deleted=True, blinded=False, published=True)

        for url in [
            "tasks/unknown/runs",
            "tasks/pan/runs/ours-public",
            "tasks/touche/runs/unknown",
            "tasks/touche/runs/ours-team",
            "tasks/touche/runs/ours-secret",
            "tasks/touche/runs/evaluation",
            "tasks/touche/runs/deleted",
        ]:
            with self.subTest(url):
                self.assertEqual(404, self.send("GET", url).status_code)

    def test_the_filter_does_not_reveal_hidden_datasets(self):
        self.assertEqual({"ours-public", "theirs-public"}, self.ids("tasks/touche/runs?filter[dataset]=args"))
        self.assertEqual(set(), self.ids("tasks/touche/runs?filter[dataset]=secret"))
        self.assertEqual(set(), self.ids("tasks/touche/runs?filter[dataset]=unknown"))

    def test_the_number_of_queries_does_not_depend_on_the_number_of_runs(self):
        url = "tasks/touche/runs?include=dataset"
        with self.assertNumQueries(3):  # the task, the number of runs and the runs
            self.assertEqual(2, len(self.ids(url)))
        for i in range(5):
            self.create_run(f"run-{i}", upload=self.upload, blinded=False, published=True)
        with self.assertNumQueries(3):
            self.assertEqual(7, len(self.ids(url)))

    def test_access_decides_who_can_download_the_files(self):
        Run.objects.update(mirrored_resource=MirroredResource.objects.create(md5_sum="1", size=1))
        for group, run, expected in [
            (None, "ours-public", 200),
            (None, "ours-team", 404),
            (None, "ours-secret", 404),
            ("tira_vm_ours", "ours-organizers", 403),
            ("tira_vm_ours", "ours-team", 200),
            ("tira_vm_ours", "ours-secret", 404),
            ("tira_vm_ours", "theirs-public", 200),
            ("tira_vm_ours", "theirs-team", 404),
            ("tira_org_other", "ours-organizers", 404),
            ("tira_org_webis", "ours-organizers", 200),
            ("tira_org_webis", "ours-secret", 200),
            ("admins", "ours-organizers", 200),
        ]:
            with self.subTest(group=group, run=run), patch.object(S3Database, "read_mirrored_resource") as read:
                read.return_value = io.BytesIO(b"files")

                response = self.send("GET", f"tasks/touche/runs/{run}/files", self.token(group) if group else None)

                self.assertEqual(expected, response.status_code)
                self.assertEqual(expected == 200, read.called)
                if expected == 200:
                    self.assertEqual(b"files", b"".join(response.streaming_content))
                    self.assertEqual("application/zip", response["Content-Type"])

    @patch.object(S3Database, "read_mirrored_resource", side_effect=lambda _: io.BytesIO(b"files"))
    @patch.object(S3Database, "upload_mirrored_resource")
    def test_the_first_download_uploads_the_files_to_s3(self, upload, _):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(self.settings(TIRA_ROOT=root))
        url = "tasks/touche/runs/ours-public/files"
        self.assertEqual(404, self.send("GET", url).status_code)  # there are no files yet

        (root / "data" / "runs" / "args" / "ours" / "ours-public" / "output").mkdir(parents=True)
        self.assertEqual(200, self.send("GET", url).status_code)
        self.assertEqual(200, self.send("GET", url).status_code)
        upload.assert_called_once()


@patch.object(S3Database, "upload_mirrored_resource")
class TestUploadRuns(ApiTestCase):
    VALID = b"".join(b"%d Q0 doc-1 1 0.9 BM25\n" % query for query in range(5))

    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(self.settings(TIRA_ROOT=self.root))
        self.task = Task.objects.create(
            task_id="touche", organizer=Organizer.objects.create(organizer_id="webis", name="Webis")
        )
        options = {"default_task": self.task, "format": '["run.txt"]', "default_upload_name": "run.txt"}
        Dataset.objects.create(dataset_id="args", **options)
        Dataset.objects.create(dataset_id="secret", is_visible_to_participants=False, **options)
        Dataset.objects.create(dataset_id="no-format", default_task=self.task)
        Dataset.objects.create(dataset_id="other-task", format='["run.txt"]')
        VirtualMachine.objects.create(vm_id="ours")
        self.submission = Upload.objects.create(vm_id="ours", task=self.task, display_name="BM25")

    def upload(self, *groups, content=VALID, dataset="args", submission=None, token=None):
        url = f"/v1/tasks/touche/submissions/{submission or f'upload-{self.submission.pk}'}/runs"
        data = {"dataset": dataset, "file": SimpleUploadedFile("my-file", content)}
        token = token or (self.token(*groups) if groups else None)
        return self.client.post(url, data, headers={"Authorization": f"Bearer {token}"} if token else {})

    def zip(self, **files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as f:
            for name, content in files.items():
                f.writestr(name.replace("_", "."), content)
        return buffer.getvalue()

    def assert_nothing_is_stored(self, s3):
        self.assertFalse(Run.objects.exists())
        self.assertEqual([], [path for path in self.root.rglob("*") if path.is_file()])
        s3.assert_not_called()

    def test_uploads_a_file_or_a_zip(self, s3):
        for content in [self.VALID, self.zip(run_txt=self.VALID)]:
            with self.subTest(content):
                response = self.upload("tira_vm_ours", content=content)

                self.assertEqual(201, response.status_code)
                data = response.json()["data"]
                self.assertEqual({"team": "ours", "system": "BM25", "access": "organizers"}, data["attributes"])
                self.assertEqual("args", data["relationships"]["dataset"]["data"]["id"])
                run = Run.objects.get(pk=data["id"])
                self.assertEqual(self.VALID, (run.get_path_in_file_system() / "run.txt").read_bytes())
                s3.assert_called_with(run.mirrored_resource)

    def test_the_dataset_decides_whether_teams_can_download_their_runs(self, _):
        Dataset.objects.update(auto_unblind_runs=True)
        self.assertEqual("team", self.upload("tira_vm_ours").json()["data"]["attributes"]["access"])

    def test_rejects_files_with_the_wrong_format(self, s3):
        valid = self.zip(run_txt=self.VALID)
        for content, error in [
            (b"wrong", 'expected 6 columns, but found a line "wrong"'),
            (self.zip(other_txt=self.VALID), "No file run.txt"),
            (valid.replace(b"BM25", b"BM26"), "The ZIP cannot be read."),
        ]:
            with self.subTest(content):
                response = self.upload("tira_vm_ours", content=content)

                self.assertEqual(400, response.status_code)
                self.assertEqual("application/vnd.api+json", response["Content-Type"])
                [error_object] = response.json()["errors"]
                self.assertIn(error, error_object.pop("detail"))
                self.assertEqual(
                    {"status": "400", "code": "invalid", "source": {"pointer": "/data/attributes/file"}}, error_object
                )
                self.assert_nothing_is_stored(s3)

    @patch("tira_api.v1.runs.enqueue_evaluation")
    def test_valid_runs_are_evaluated(self, enqueue_evaluation, _):
        with self.captureOnCommitCallbacks(execute=True):
            self.upload("tira_vm_ours", content=b"wrong")
        enqueue_evaluation.assert_not_called()

        with self.captureOnCommitCallbacks(execute=True):
            self.upload("tira_vm_ours")
        enqueue_evaluation.assert_called_once_with(Run.objects.get())

    @patch("tira_api.v1.runs.enqueue_evaluation", side_effect=ConnectionError)
    def test_a_run_is_kept_if_no_worker_can_be_reached(self, *_):
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(201, self.upload("tira_vm_ours").status_code)
        self.assertTrue(Run.objects.exists())

    def test_nothing_remains_if_s3_fails(self, s3):
        s3.side_effect = ConnectionError
        self.assertEqual(500, self.upload("tira_vm_ours").status_code)
        self.assertFalse(Run.objects.exists())
        self.assertEqual([], list(self.root.rglob("run.txt")))

    def test_only_accepts_datasets_of_the_task_that_the_user_sees(self, s3):
        errors = set()
        for dataset in ["secret", "other-task", "unknown"]:
            response = self.upload("tira_vm_ours", dataset=dataset)
            self.assertEqual(400, response.status_code)
            errors.add(response.json()["errors"][0]["detail"])
        self.assertEqual({"This task has no such dataset."}, errors)
        self.assertEqual(400, self.upload("tira_vm_ours", dataset="no-format").status_code)
        self.assert_nothing_is_stored(s3)

        self.assertEqual(201, self.upload("tira_vm_ours", "tira_org_webis", dataset="secret").status_code)

    def test_only_the_team_can_upload(self, s3):
        self.assertEqual(401, self.upload().status_code)
        for group, expected in [("tira_vm_theirs", 404), ("tira_org_webis", 403), ("admins", 403)]:
            with self.subTest(group):
                self.assertEqual(expected, self.upload(group).status_code)
        self.assertEqual(404, self.upload("tira_vm_ours", submission="upload-9999").status_code)
        self.assertEqual(405, self.upload("tira_vm_ours", submission=f"docker-{self.submission.pk}").status_code)
        for rule in [{"require_registration": True}, {"submission_tabs": '["docker-submission"]'}]:
            with self.subTest(rule):
                Task.objects.update(**{"require_registration": False, "submission_tabs": None, **rule})
                self.assertEqual(403, self.upload("tira_vm_ours").status_code)
        self.assert_nothing_is_stored(s3)

    def test_api_keys_need_the_scope_and_the_dataset(self, s3):
        self.assertEqual(403, self.upload(token=self.token("tira_vm_ours", scopes=["runs:read"])).status_code)
        token = self.token("tira_vm_ours", scopes=["runs:write"])
        Token.objects.update(limited_to=["datasets/other"])
        self.assertEqual(403, self.upload(token=token).status_code)
        self.assert_nothing_is_stored(s3)

        Token.objects.update(limited_to=["datasets/args"])
        self.assertEqual(201, self.upload(token=token).status_code)

    def test_runs_are_only_uploaded_below_a_submission(self, _):
        headers = {"Authorization": f"Bearer {self.token('tira_vm_ours')}"}
        for url in ["runs", "evaluations", f"submissions/upload-{self.submission.pk}/evaluations"]:
            with self.subTest(url):
                self.assertEqual(405, self.client.post(f"/v1/tasks/touche/{url}", headers=headers).status_code)
