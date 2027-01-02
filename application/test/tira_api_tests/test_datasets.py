import os

from tira_app.model import Dataset, Organizer, Task

from .utils import ApiTestCase


class TestDatasets(ApiTestCase):
    def setUp(self):
        super().setUp()
        for organization in ["a", "b"]:
            Organizer.objects.create(organizer_id=organization)
            Task.objects.create(task_id=f"{organization}-1", organizer_id=organization)
        self.create("open", display_name="Open", description="*New*", is_confidential=False, ir_datasets_id="x/y")
        self.create("test", task="b-1")
        self.create("hidden", is_visible_to_participants=False)
        self.create("old", is_deprecated=True)

    def create(self, id, task="a-1", **fields):
        Dataset.objects.create(dataset_id=id, default_task_id=task, **fields)

    def ids(self, query="", token=None):
        return [dataset["id"] for dataset in self.send("GET", f"datasets{query}", token).json()["data"]]

    def test_everybody_can_read_datasets(self):
        dataset = self.send("GET", "datasets/open").json()["data"]

        expected = {
            "name": "Open",
            "description": "*New*",
            "access": "public",
            "chatnoirIndex": None,
            "irDatasetsIds": ["x/y"],
        }
        self.assertEqual(expected, dataset["attributes"])
        self.assertEqual({"task": {"data": {"type": "tasks", "id": "a-1"}}}, dataset["relationships"])

    def test_only_admins_and_the_organizers_of_the_task_see_hidden_datasets(self):
        for groups, is_visible in [
            (None, False),
            (["tira_vm_a"], False),
            (["tira_org_b"], False),
            (["tira_org_a"], True),
            (["admins"], True),
        ]:
            with self.subTest(groups):
                token = self.token(*groups) if groups else None

                self.assertEqual(["hidden"] * is_visible + ["open", "test"], self.ids(token=token))
                self.assertEqual(["hidden"] * is_visible + ["open"], self.ids("?filter[task]=a-1", token))
                self.assertEqual(200 if is_visible else 404, self.send("GET", "datasets/hidden", token).status_code)

    def test_access(self):
        self.create("hidden-and-open", is_visible_to_participants=False, is_confidential=False)

        datasets = self.send("GET", "datasets", self.token("tira_org_a")).json()["data"]

        self.assertEqual(
            {"hidden": "hidden", "hidden-and-open": "hidden", "open": "public", "test": "confidential"},
            {dataset["id"]: dataset["attributes"]["access"] for dataset in datasets},
        )

    def test_hidden_datasets_without_a_task_are_only_visible_to_admins(self):
        self.create("lost", task=None, is_visible_to_participants=False)

        self.assertNotIn("lost", self.ids(token=self.token("tira_org_a")))
        self.assertIn("lost", self.ids(token=self.token("admins")))

    def test_deprecated_datasets_do_not_exist(self):
        self.assertEqual(404, self.send("GET", "datasets/old", self.token("admins")).status_code)

    def test_filters(self):
        self.assertEqual(["open"], self.ids("?filter[name]=Open"))
        self.assertEqual(["test"], self.ids("?filter[task]=b-1"))
        self.assertEqual(400, self.send("GET", "datasets?filter[isVisibleToParticipants]=false").status_code)

    def test_the_tasks_and_their_organizers_can_be_included(self):
        with self.assertNumQueries(2):  # the number of datasets, and the datasets with their tasks and organizers
            included = self.send("GET", "datasets?include=task.organizer").json()["included"]

        self.assertEqual({"a", "a-1", "b", "b-1"}, {resource["id"] for resource in included})

    def test_datasets_cannot_be_changed(self):
        for method, url in [("POST", "datasets"), ("PATCH", "datasets/open"), ("DELETE", "datasets/open")]:
            with self.subTest(method):
                self.assertEqual(403, self.send(method, url, self.token("admins")).status_code)

    def test_api_keys_need_the_scope(self):
        self.assertEqual(403, self.send("GET", "datasets", self.token("a", scopes=["tasks:read"])).status_code)
        self.assertEqual(200, self.send("GET", "datasets", self.token("a", scopes=["datasets:read"])).status_code)

    def test_the_legacy_endpoints_still_work(self):
        proxy = {"X-Disraptor-App-Secret-Key": os.environ["DISRAPTOR_APP_SECRET_KEY"]}
        datasets = self.client.get("/v1/datasets/all", headers=proxy).json()
        self.assertIn("open", [dataset["dataset_id"] for dataset in datasets])
        self.assertEqual("open", self.client.get("/v1/datasets/view/open", headers=proxy).json()["dataset_id"])
