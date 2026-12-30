from datetime import timedelta

from django.utils import timezone

from tira_api.v1.tokens import SCOPES
from tira_app.model import Dataset, Organizer, Task

from .utils import ApiTestCase


class TestLimitedTokens(ApiTestCase):
    """API keys of an admin, so that nothing but the limit restricts them."""

    def setUp(self):
        super().setUp()
        for organization in ["a", "b"]:
            Organizer.objects.create(organizer_id=organization)
            for task in [f"{organization}-1", f"{organization}-2"]:
                Task.objects.create(task_id=task, organizer_id=organization)
                Dataset.objects.create(
                    dataset_id=f"{task}-test", default_task_id=task, is_visible_to_participants=False
                )

    def key(self, *limited_to):
        expires_at = (timezone.now() + timedelta(days=30)).isoformat()
        attributes = {
            "name": "CI",
            "scopes": SCOPES,
            "expiresAt": expires_at,
            "limitedTo": limited_to,
            "groups": ["tira_reviewer"],
        }
        response = self.send(
            "POST", "tokens", self.token("tira_reviewer"), {"type": "tokens", "attributes": attributes}
        )
        return response.json()["data"]["attributes"]["key"]

    def ids(self, resource, key):
        return [row["id"] for row in self.send("GET", resource, key).json()["data"]]

    def test_a_key_only_finds_what_belongs_to_its_limits(self):
        for limits, organizations, tasks, datasets in [
            (["organizations/a"], ["a"], ["a-1", "a-2"], ["a-1-test", "a-2-test"]),
            (["tasks/a-1"], [], ["a-1"], ["a-1-test"]),
            (["datasets/a-1-test"], [], [], ["a-1-test"]),
            (["organizations/a", "tasks/b-1"], ["a"], ["a-1", "a-2", "b-1"], ["a-1-test", "a-2-test", "b-1-test"]),
            (["tasks/a-1", "datasets/b-2-test"], [], ["a-1"], ["a-1-test", "b-2-test"]),
            (["tasks/unknown"], [], [], []),
        ]:
            with self.subTest(limits):
                key = self.key(*limits)

                self.assertEqual(organizations, self.ids("organizations", key))
                self.assertEqual(tasks, self.ids("tasks", key))
                self.assertEqual(datasets, self.ids("datasets", key))

    def change(self, key, task, organization=None):
        data = {"type": "tasks", "id": task, "attributes": {"name": "New"}}
        if organization:
            data["relationships"] = {"organizer": {"data": {"type": "organizations", "id": organization}}}
        return self.send("PATCH", f"tasks/{task}", key, data).status_code

    def test_a_key_can_only_change_what_belongs_to_its_limits(self):
        key = self.key("tasks/a-1")

        self.assertEqual(200, self.change(key, "a-1"))
        self.assertEqual(404, self.change(key, "a-2"))
        self.assertEqual("", Task.objects.get(pk="a-2").task_name)

    def test_a_key_cannot_move_a_task_out_of_its_limits(self):
        self.assertEqual(403, self.change(self.key("organizations/a"), "a-1", organization="b"))
        self.assertEqual("a", Task.objects.get(pk="a-1").organizer_id)

    def create(self, key, organization):
        organizer = {"data": {"type": "organizations", "id": organization}}
        data = {
            "type": "tasks",
            "id": "new",
            "attributes": {"name": "New", "synopsis": "New"},
            "relationships": {"organizer": organizer},
        }
        return self.send("POST", "tasks", key, data).status_code

    def test_a_key_can_only_create_what_belongs_to_its_limits(self):
        self.assertEqual(403, self.create(self.key("organizations/a"), "b"))
        self.assertEqual(403, self.create(self.key("tasks/a-1"), "a"))
        self.assertFalse(Task.objects.filter(pk="new").exists())
        self.assertEqual(201, self.create(self.key("organizations/a"), "a"))

    def test_a_limit_does_not_grant_anything(self):
        expires_at = (timezone.now() + timedelta(days=30)).isoformat()
        attributes = {
            "name": "CI",
            "scopes": SCOPES,
            "expiresAt": expires_at,
            "limitedTo": ["organizations/b"],
            "groups": ["tira_org_a"],
        }
        data = {"type": "tokens", "attributes": attributes}
        key = self.send("POST", "tokens", self.token("tira_org_a"), data).json()["data"]["attributes"]["key"]

        self.assertEqual(403, self.change(key, "b-1"))
        self.assertEqual([], self.ids("datasets", key))
