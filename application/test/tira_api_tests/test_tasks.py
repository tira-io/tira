from tira_app.model import Dataset, DockerSoftware, Organizer, Software, Task, Upload, VirtualMachine

from .utils import ApiTestCase


class TestTasks(ApiTestCase):
    def setUp(self):
        super().setUp()
        a = Organizer.objects.create(organizer_id="a", name="A")
        b = Organizer.objects.create(organizer_id="b", name="B")
        Task.objects.create(task_id="a-1", task_name="A1", web="https://a.example", organizer=a, featured=True)
        Task.objects.create(task_id="b-1", task_name="B1", organizer=b, is_ir_task=True)

    def ids(self, query=""):
        return [task["id"] for task in self.send("GET", f"tasks{query}").json()["data"]]

    def create(self, token=None, organization="a", id="new", **attributes):
        data = {"type": "tasks", "id": id, "attributes": {"name": "New", "synopsis": "Something", **attributes}}
        if organization:
            data["relationships"] = {"organizer": {"data": {"type": "organizations", "id": organization}}}
        return self.send("POST", "tasks", token, data)

    def change(self, token=None, task="a-1", organization=None, **attributes):
        data = {"type": "tasks", "id": task, "attributes": attributes}
        if organization:
            data["relationships"] = {"organizer": {"data": {"type": "organizations", "id": organization}}}
        return self.send("PATCH", f"tasks/{task}", token, data)

    def test_everybody_can_read_tasks(self):
        self.assertEqual(["a-1", "b-1"], self.ids())

        task = self.send("GET", "tasks/a-1").json()["data"]

        expected = {
            "name": "A1",
            "synopsis": "",
            "website": "https://a.example",
            "featured": True,
            "isIrTask": False,
            "datasetCount": 0,
            "submissionCount": 0,
        }
        self.assertEqual(expected, task["attributes"])
        self.assertEqual({"organizer": {"data": {"type": "organizations", "id": "a"}}}, task["relationships"])

    def test_tasks_of_a_deleted_organization_can_be_read(self):
        Task.objects.create(task_id="c-1")

        self.assertIsNone(self.send("GET", "tasks/c-1").json()["data"]["relationships"]["organizer"]["data"])

    def test_the_organization_can_be_included(self):
        with self.assertNumQueries(2):  # the number of tasks and the tasks, independent of the number of organizations
            included = self.send("GET", "tasks?include=organizer").json()["included"]

        self.assertEqual(["A", "B"], [organization["attributes"]["name"] for organization in included])

    def test_filters(self):
        self.assertEqual(["a-1"], self.ids("?filter[organizer]=a"))
        self.assertEqual(["a-1"], self.ids("?filter[featured]=true"))
        self.assertEqual(["b-1"], self.ids("?filter[isIrTask]=true"))
        self.assertEqual(400, self.send("GET", "tasks?filter[datasetCount]=1").status_code)
        self.assertEqual(400, self.send("GET", "tasks?filter[vm]=1").status_code)

    def test_only_datasets_and_submissions_in_use_are_counted(self):
        team = VirtualMachine.objects.create(vm_id="team")
        task = {"task_id": "a-1", "vm": team}
        for deleted in [True, False, False]:
            DockerSoftware.objects.create(deleted=deleted, **task)
            Upload.objects.create(deleted=deleted, **task)
        Software.objects.create(software_id="s", **task)
        for name, is_deprecated in [("d1", False), ("d2", False), ("d3", False), ("old", True)]:
            Dataset.objects.create(dataset_id=name, default_task_id="a-1", is_deprecated=is_deprecated)
        Dataset.objects.create(dataset_id="hidden", default_task_id="a-1", is_visible_to_participants=False)

        attributes = self.send("GET", "tasks/a-1").json()["data"]["attributes"]

        self.assertEqual((3, 5), (attributes["datasetCount"], attributes["submissionCount"]))

    def test_organizers_can_only_create_tasks_for_their_own_organization(self):
        organizer = self.token("tira_org_a")

        self.assertEqual(401, self.create().status_code)
        self.assertEqual(403, self.create(self.token("tira_vm_a")).status_code)
        self.assertEqual(403, self.create(organizer, organization="b").status_code)
        self.assertFalse(Task.objects.filter(pk="new").exists())

        response = self.create(organizer, isIrTask=True)

        self.assertEqual(201, response.status_code)
        self.assertEqual(0, response.json()["data"]["attributes"]["datasetCount"])
        task = Task.objects.get(pk="new")
        self.assertEqual(("New", "a", True), (task.task_name, task.organizer_id, task.is_ir_task))

    def test_invalid_tasks_are_rejected(self):
        organizer = self.token("tira_org_a")

        self.assertEqual(400, self.create(organizer, organization=None).status_code)
        self.assertEqual(400, self.create(organizer, organization="unknown").status_code)
        self.assertEqual(400, self.create(organizer, id="..").status_code)
        self.assertEqual(400, self.create(organizer, name="").status_code)
        self.assertEqual(409, self.create(organizer, id="b-1").status_code)
        self.assertEqual("b", Task.objects.get(pk="b-1").organizer_id)

    def test_organizers_can_only_change_their_own_tasks(self):
        organizer = self.token("tira_org_a")

        self.assertEqual(401, self.change(name="New").status_code)
        self.assertEqual(403, self.change(organizer, "b-1", name="New").status_code)
        self.assertEqual(200, self.change(organizer, name="New").status_code)
        self.assertEqual(200, self.change(self.token("admins"), "b-1", name="New").status_code)
        self.assertEqual({"New"}, set(Task.objects.values_list("task_name", flat=True)))

    def test_organizers_can_only_move_tasks_between_their_own_organizations(self):
        self.assertEqual(403, self.change(self.token("tira_org_a"), organization="b").status_code)
        self.assertEqual(403, self.change(self.token("tira_org_b"), organization="b").status_code)
        self.assertEqual("a", Task.objects.get(pk="a-1").organizer_id)

        self.assertEqual(200, self.change(self.token("tira_org_a", "tira_org_b"), organization="b").status_code)
        self.assertEqual("b", Task.objects.get(pk="a-1").organizer_id)

    def test_tasks_cannot_be_deleted(self):
        self.assertEqual(405, self.send("DELETE", "tasks/a-1", self.token("admins")).status_code)
