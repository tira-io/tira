import json

from typing_extensions import override

from tira_app.model import Organizer, Registration, Task, Upload, VirtualMachine
from tira_auth.models import Token

from .utils import ApiTestCase


class TestSubmissions(ApiTestCase):
    @override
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

    def submit(self, token=None, task="touche", **attributes):
        data = {"type": "submissions", "attributes": {"name": "BM25", "team": "ours", **attributes}}
        return self.send("POST", f"tasks/{task}/submissions", token, data)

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

    def test_teams_create_submissions(self):
        response = self.submit(self.token("tira_vm_ours"), description="k1=1.2", paper="https://a.example/paper.pdf")

        self.assertEqual(201, response.status_code)
        submission = response.json()["data"]
        self.assertEqual(
            {
                "name": "BM25",
                "description": "k1=1.2",
                "paper": "https://a.example/paper.pdf",
                "metadata": None,
                "team": "ours",
            },
            submission["attributes"],
        )
        self.assertEqual("touche", submission["relationships"]["task"]["data"]["id"])
        self.assertIn(submission["id"], self.ids(self.send("GET", "tasks/touche/submissions", self.token("admins"))))

    def test_only_name_and_team_are_required(self):
        token = self.token("tira_vm_ours")
        attributes = self.submit(token).json()["data"]["attributes"]
        self.assertEqual(("", ""), (attributes["description"], attributes["paper"]))

        for wrong in [{"name": ""}, {"team": None}, {"paper": "javascript:alert(1)"}]:
            with self.subTest(wrong):
                self.assertEqual(400, self.submit(token, **wrong).status_code)

    def test_only_members_of_the_team_can_submit(self):
        for groups, status in [
            (["tira_vm_theirs"], 403),
            (["tira_org_webis"], 403),
            (["admins"], 403),
            (["tira_vm_theirs", "tira_vm_ours"], 201),
        ]:
            with self.subTest(groups):
                self.assertEqual(status, self.submit(self.token(*groups)).status_code)
        self.assertEqual(401, self.submit().status_code)
        self.assertEqual(404, self.submit(self.token("tira_vm_ours"), task="unknown").status_code)

    def test_new_teams_can_submit(self):
        self.assertEqual(201, self.submit(self.token("tira_vm_new"), team="new").status_code)

    def test_some_tasks_require_a_registration(self):
        token = self.token("tira_vm_ours")
        for rule in ["require_registration", "restrict_groups"]:
            with self.subTest(rule):
                Task.objects.create(task_id=rule, organizer_id="webis", allowed_task_teams="ours-2", **{rule: True})
                self.assertEqual(403, self.submit(token, task=rule).status_code)

                Task.objects.filter(pk=rule).update(allowed_task_teams="ours-2\nours")
                self.assertEqual(201, self.submit(token, task=rule).status_code)

        Task.objects.filter(pk="require_registration").update(allowed_task_teams="")
        Registration.objects.create(team_name="ours", initial_owner="1", registered_on_task_id="require_registration")
        self.assertEqual(201, self.submit(token, task="require_registration").status_code)

    def test_organizers_decide_whether_a_task_accepts_uploads(self):
        token = self.token("tira_vm_ours")
        for tabs, expected in [
            (None, 201),
            (["docker-submission", "upload-submission"], 201),
            (["upload-submission-simplified"], 201),
            (["docker-submission", "code-submission"], 403),
        ]:
            with self.subTest(tabs):
                Task.objects.filter(pk="touche").update(submission_tabs=json.dumps(tabs))
                self.assertEqual(expected, self.submit(token).status_code)

    def test_api_keys_need_the_scope_to_submit(self):
        self.assertEqual(201, self.submit(self.token("tira_vm_ours", scopes=["submissions:write"])).status_code)
        self.assertEqual(403, self.submit(self.token("tira_vm_ours", scopes=["submissions:read"])).status_code)

    def test_api_keys_for_other_tasks_cannot_submit(self):
        token = self.token("tira_vm_ours")
        Token.objects.update(limited_to=["tasks/pan"])

        self.assertEqual(403, self.submit(token).status_code)
        self.assertFalse(Upload.objects.filter(display_name="BM25").exists())

    def test_metadata_answers_the_questions_of_the_task(self):
        options = [{"id": "main", "display_value": "Main track"}, {"id": "bio", "display_value": "Biomedical track"}]
        questions = [
            {"name": "run_id", "display_name": "Run ID", "type": "text"},
            {"name": "track", "display_name": "Track", "type": "select", "options": options},
            {"name": "baseModel", "display_name": "Base model", "type": "text", "required": False},
        ]
        Task.objects.filter(pk="touche").update(upload_form_fields=json.dumps(questions))
        token = self.token("tira_vm_ours")

        for metadata in [{"track": "bio"}, {"track": "bio", "baseModel": "BM25"}]:
            with self.subTest(metadata):
                response = self.submit(token, metadata=metadata)
                self.assertEqual(metadata, response.json()["data"]["attributes"]["metadata"])

        for metadata, error in [
            ({}, "The task requires `track`."),
            ({"track": ""}, "The task requires `track`."),
            ({"track": "other"}, "`track` must be one of: main, bio."),
            ({"track": "bio", "source": "web"}, "The task does not ask for `source`."),
            ({"track": "bio", "baseModel": ["BM25"]}, "Not a valid string."),
        ]:
            with self.subTest(metadata):
                response = self.submit(token, metadata=metadata)
                self.assertEqual(400, response.status_code)
                self.assertEqual([error], [e["detail"] for e in response.json()["errors"]])

    def test_tasks_without_questions_accept_no_metadata(self):
        self.assertEqual(400, self.submit(self.token("tira_vm_ours"), metadata={"track": "bio"}).status_code)
