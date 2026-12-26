from tira_app.model import Organizer, Task, Upload, VirtualMachine

from .utils import ApiTestCase


class TestSubmissions(ApiTestCase):
    def setUp(self):
        super().setUp()
        for organizer, task in [("webis", "touche"), ("other", "pan")]:
            Organizer.objects.create(organizer_id=organizer, name=organizer)
            Task.objects.create(task_id=task, organizer_id=organizer)
        self.ours = self.create_submission("ours", "touche", upload_metadata='{"base_model": "BM25"}')
        self.theirs = self.create_submission("theirs", "touche")
        self.create_submission("ours", "touche", deleted=True)
        self.create_submission("ours", "pan")

    def create_submission(self, team, task, **kwargs):
        VirtualMachine.objects.get_or_create(vm_id=team)
        upload = Upload.objects.create(vm_id=team, task_id=task, display_name="My run", **kwargs)
        return f"upload-{upload.pk}"

    def ids(self, response):
        self.assertEqual(200, response.status_code)
        return [submission["id"] for submission in response.json()["data"]]

    def test_shows_a_submission(self):
        response = self.send("GET", f"tasks/touche/submissions/{self.ours}", self.token("tira_vm_ours"))

        self.assertEqual(
            {
                "type": "submissions",
                "id": self.ours,
                "attributes": {
                    "name": "My run",
                    "description": "description missing",
                    "paper": "",
                    "metadata": {"base_model": "BM25"},
                    "team": "ours",
                },
                "relationships": {"task": {"data": {"type": "tasks", "id": "touche"}}},
            },
            response.json()["data"],
        )

    def test_teams_see_their_own_and_organizers_see_all_submissions_of_a_task(self):
        for group, expected in [
            ("tira_vm_ours", [self.ours]),
            ("tira_org_webis", [self.ours, self.theirs]),
            ("admins", [self.ours, self.theirs]),
            ("tira_org_other", []),
        ]:
            with self.subTest(group):
                self.assertEqual(expected, self.ids(self.send("GET", "tasks/touche/submissions", self.token(group))))

    def test_hides_what_does_not_exist_or_belongs_to_others(self):
        token = self.token("tira_vm_ours")
        for url in [
            "tasks/unknown/submissions",
            "tasks/touche/submissions/upload-9999",
            f"tasks/touche/submissions/{self.theirs}",
            f"tasks/pan/submissions/{self.ours}",
        ]:
            with self.subTest(url):
                self.assertEqual(404, self.send("GET", url, token).status_code)

    def test_guests_have_no_access(self):
        self.assertEqual(401, self.send("GET", "tasks/touche/submissions").status_code)

    def test_api_keys_need_the_scope(self):
        token = self.token("tira_vm_ours", scopes=["submissions:read"])
        self.assertEqual([self.ours], self.ids(self.send("GET", "tasks/touche/submissions", token)))

        token = self.token("tira_vm_ours", scopes=["tasks:read"])
        self.assertEqual(403, self.send("GET", "tasks/touche/submissions", token).status_code)
