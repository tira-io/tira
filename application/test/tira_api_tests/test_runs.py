import io
import tempfile
from pathlib import Path
from unittest.mock import patch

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
