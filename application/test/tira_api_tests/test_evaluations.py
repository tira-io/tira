import io
from unittest.mock import patch

from tira_app.data.s3 import S3Database
from tira_app.model import Dataset, Evaluation, MirroredResource, Organizer, Review, Run, Task, Upload, VirtualMachine

from .utils import ApiTestCase


class TestEvaluations(ApiTestCase):
    """The names of the evaluations say who they are visible to. All runs are only for organizers."""

    def setUp(self):
        super().setUp()
        Organizer.objects.create(organizer_id="webis", name="Webis")
        Task.objects.create(task_id="touche", organizer_id="webis")
        Dataset.objects.create(dataset_id="args", default_task_id="touche")
        Dataset.objects.create(dataset_id="secret", default_task_id="touche", is_visible_to_participants=False)
        for team in ["ours", "theirs"]:
            VirtualMachine.objects.create(vm_id=team)
            upload = Upload.objects.create(vm_id=team, task_id="touche", display_name="BM25")
            run = self.create_run(f"{team}-run", upload=upload)
            self.create_run(f"{team}-organizers", input_run=run)
            self.create_run(f"{team}-team", input_run=run, blinded=False)
            self.create_run(f"{team}-public", input_run=run, blinded=False, published=True)
            self.create_run(f"{team}-blinded", input_run=run, blinded=True, published=True)
            self.create_run(f"{team}-secret", input_run=run, blinded=False, published=True, dataset="secret")

    def create_run(self, id, dataset="args", blinded=True, published=False, **kwargs):
        run = Run.objects.create(run_id=id, task_id="touche", input_dataset_id=dataset, **kwargs)
        Review.objects.create(run=run, blinded=blinded, published=published)
        return run

    def ids(self, query="", token=None):
        response = self.send("GET", f"tasks/touche/evaluations{query}", token)
        self.assertEqual(200, response.status_code)
        return {evaluation["id"] for evaluation in response.json()["data"]}

    def test_shows_an_evaluation(self):
        for key, value in [("nDCG@10", "0.4"), ("num_q", "50"), ("runtime", "nan"), ("best_model", "BM25")]:
            Evaluation.objects.create(run_id="ours-public", measure_key=key, measure_value=value)

        self.assertEqual(
            {
                "type": "evaluations",
                "id": "ours-public",
                "attributes": {
                    "team": "ours",
                    "system": "BM25",
                    "access": "public",
                    "measures": {"nDCG@10": 0.4, "num_q": 50, "runtime": "nan", "best_model": "BM25"},
                },
                "relationships": {
                    "dataset": {"data": {"type": "datasets", "id": "args"}},
                    "run": {"data": {"type": "runs", "id": "ours-run"}},
                },
            },
            self.send("GET", "tasks/touche/evaluations/ours-public").json()["data"],
        )

    def test_everyone_sees_public_scores_teams_only_released_ones_and_organizers_all(self):
        public = {"ours-public", "theirs-public"}
        names = ["organizers", "team", "public", "blinded", "secret"]
        everything = {f"{team}-{name}" for team in ["ours", "theirs"] for name in names}

        self.assertEqual(public, self.ids())
        for group, expected in [
            ("tira_vm_other", public),
            ("tira_vm_ours", public | {"ours-team"}),
            ("tira_org_webis", everything),
            ("admins", everything),
        ]:
            with self.subTest(group):
                self.assertEqual(expected, self.ids(token=self.token(group)))

    def test_hides_what_does_not_exist_or_is_no_evaluation(self):
        deleted = self.create_run("deleted-run", upload=Upload.objects.first(), deleted=True)
        self.create_run("of-deleted-run", input_run=deleted, blinded=False, published=True)
        self.create_run("of-unknown-run", input_run=Run.objects.create(run_id="unknown"), blinded=False, published=True)

        token = self.token("admins")
        for id in ["ours-run", "of-deleted-run", "of-unknown-run"]:
            with self.subTest(id):
                self.assertEqual(404, self.send("GET", f"tasks/touche/evaluations/{id}", token).status_code)

    @patch.object(S3Database, "read_mirrored_resource", side_effect=lambda _: io.BytesIO(b"files"))
    def test_who_sees_an_evaluation_can_download_its_files(self, _):
        Run.objects.update(mirrored_resource=MirroredResource.objects.create(md5_sum="1", size=1))
        for group, id, expected in [
            ("tira_vm_ours", "ours-public", 200),
            ("tira_vm_ours", "ours-team", 200),
            ("tira_vm_ours", "ours-organizers", 404),
            ("tira_vm_ours", "ours-blinded", 404),
            ("tira_vm_ours", "theirs-team", 404),
            ("tira_org_webis", "ours-organizers", 200),
        ]:
            with self.subTest(group=group, id=id):
                response = self.send("GET", f"tasks/touche/evaluations/{id}/files", self.token(group))
                self.assertEqual(expected, response.status_code)

    def test_the_evaluations_of_a_submission_have_the_same_permissions(self):
        url = f"tasks/touche/submissions/upload-{Upload.objects.get(vm='ours').pk}/evaluations"
        for group, expected in [
            ("tira_vm_theirs", {"ours-public"}),
            ("tira_vm_ours", {"ours-public", "ours-team"}),
            ("tira_org_webis", {f"ours-{name}" for name in ["organizers", "team", "public", "blinded", "secret"]}),
        ]:
            with self.subTest(group):
                response = self.send("GET", url, self.token(group))
                self.assertEqual(expected, {evaluation["id"] for evaluation in response.json()["data"]})

    def test_filters_for_the_leaderboard_and_the_page_of_a_run(self):
        self.assertEqual({"ours-public", "theirs-public"}, self.ids("?filter[dataset]=args"))
        self.assertEqual(set(), self.ids("?filter[dataset]=secret"))
        self.assertEqual({"ours-public"}, self.ids("?filter[run]=ours-run"))

    def test_the_number_of_queries_does_not_depend_on_the_number_of_evaluations(self):
        with self.assertNumQueries(4):  # the task, the number of evaluations, the evaluations and their scores
            self.assertEqual(2, len(self.ids("?include=dataset,run")))
        for i in range(5):
            self.create_run(f"evaluation-{i}", input_run_id="ours-run", blinded=False, published=True)
        with self.assertNumQueries(4):
            self.assertEqual(7, len(self.ids("?include=dataset,run")))
