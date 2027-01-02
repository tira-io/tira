from tira_api.v1.tokens import SCOPES
from tira_app.model import Organizer, Registration, Task

from .utils import ApiTestCase


class TestRegistrations(ApiTestCase):
    def setUp(self):
        super().setUp()
        for team in ["a", "b"]:
            Registration.objects.create(team_name=team, initial_owner="jane", email=f"{team}@a.example")

    def rename(self, token=None, team="a", attributes=None):
        data = {"type": "registrations", "id": team, "attributes": attributes or {"display-name": "New"}}
        return self.send("PATCH", f"registrations/{team}", token, data)

    def test_who_can_read_a_registration(self):
        for expected, token in {
            "guest": (401, None),
            "member of the team": (200, self.token("tira_vm_a")),
            "member of another team": (404, self.token("tira_vm_b")),
            "organizer": (403, self.token("tira_org_a")),
            "admin": (200, self.token("admins")),
        }.values():
            with self.subTest(expected=expected, token=token):
                self.assertEqual(expected, self.send("GET", "registrations/a", token).status_code)

    def test_a_registration_shows_its_task(self):
        task = Task.objects.create(task_id="t-1", task_name="T", organizer=Organizer.objects.create(organizer_id="o"))
        Registration.objects.filter(pk="a").update(registered_on_task=task)

        registered = self.send("GET", "registrations/a", self.token("tira_vm_a")).json()["data"]["relationships"]
        unregistered = self.send("GET", "registrations/b", self.token("tira_vm_b")).json()["data"]["relationships"]

        self.assertEqual({"type": "tasks", "id": "t-1"}, registered["registeredOnTask"]["data"])
        self.assertIsNone(unregistered["registeredOnTask"]["data"])

    def test_api_keys_cannot_use_registrations(self):
        key = self.token("tira_vm_a", scopes=list(SCOPES))

        self.assertEqual(403, self.send("GET", "registrations/a", key).status_code)
        self.assertEqual(403, self.rename(key).status_code)

    def test_members_only_list_their_own_teams(self):
        response = self.send("GET", "registrations", self.token("tira_vm_a"))

        self.assertEqual(["a"], [registration["id"] for registration in response.json()["data"]])

    def test_members_can_change_their_registration_but_not_the_id(self):
        self.assertEqual(200, self.rename(self.token("tira_vm_a")).status_code)
        self.assertEqual(404, self.rename(self.token("tira_vm_b")).status_code)
        self.rename(
            self.token("tira_vm_a"), attributes={"display-name": "Team A", "country": "DE", "members": "Jo\nAl"}
        )

        registration = Registration.objects.get(pk="a")
        self.assertEqual(
            ("Team A", "DE", "Jo\nAl"), (registration.display_name, registration.country, registration.team_members)
        )

        data = {"type": "registrations", "id": "b", "attributes": {"display-name": "Stolen"}}
        self.assertEqual(409, self.send("PATCH", "registrations/a", self.token("tira_vm_a"), data).status_code)
        self.assertEqual(None, Registration.objects.get(pk="b").display_name)

    def test_the_instructor_and_the_questions_can_be_left_blank(self):
        attributes = {"instructor-name": "", "instructor-email": "", "questions": ""}

        self.assertEqual(200, self.rename(self.token("tira_vm_a"), attributes=attributes).status_code)
        self.assertEqual("", Registration.objects.get(pk="a").questions)

    def test_registrations_cannot_be_created_or_deleted(self):
        token = self.token("admins")

        self.assertEqual(405, self.send("DELETE", "registrations/a", token).status_code)
        self.assertEqual(405, self.send("POST", "registrations", token, {"type": "registrations"}).status_code)
