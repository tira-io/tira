from tira_app.model import Organizer

from .utils import ApiTestCase


class TestOrganizations(ApiTestCase):
    def setUp(self):
        super().setUp()
        Organizer.objects.create(organizer_id="a", name="A", web="https://a.example")
        Organizer.objects.create(organizer_id="a_b", name="A.B", web="https://b.example")

    def rename(self, token=None, organization="a"):
        data = {"type": "organizations", "id": organization, "attributes": {"name": "New"}}
        return self.send("PATCH", f"organizations/{organization}", token, data)

    def test_everybody_can_list_organizations(self):
        response = self.send("GET", "organizations")

        self.assertEqual(200, response.status_code)
        self.assertEqual("application/vnd.api+json", response.headers["Content-Type"])
        self.assertEqual(["a", "a_b"], [organization["id"] for organization in response.json()["data"]])

    def test_an_organization_has_only_public_attributes(self):
        data = self.send("GET", "organizations/a").json()["data"]

        self.assertEqual("organizations", data["type"])
        self.assertEqual({"name": "A", "years": "2022", "website": "https://a.example"}, data["attributes"])
        self.assertNotIn("relationships", data)

    def test_organizations_can_be_filtered(self):
        response = self.send("GET", "organizations?filter[name]=A.B")

        self.assertEqual(["a_b"], [organization["id"] for organization in response.json()["data"]])

    def test_unknown_organizations_are_a_json_api_error(self):
        response = self.send("GET", "organizations/unknown")

        self.assertEqual(404, response.status_code)
        self.assertEqual("404", response.json()["errors"][0]["status"])

    def test_who_can_change_an_organization(self):
        for expected, token in {
            "guest": (401, None),
            "invalid token": (401, "tira_guessed"),
            "user": (403, self.token("tira_vm_a")),
            "other organization": (403, self.token("tira_org_b")),
            "organization that starts with the same name": (403, self.token("tira_org_a_b")),
            "organizer": (200, self.token("tira_org_a")),
            "admin": (200, self.token("admins")),
            "reviewer": (200, self.token("tira_reviewer")),
        }.values():
            with self.subTest(expected=expected, token=token):
                self.assertEqual(expected, self.rename(token).status_code)

    def test_changes_are_saved(self):
        self.rename(self.token("tira_org_a"))

        self.assertEqual("New", Organizer.objects.get(pk="a").name)

    def test_tokens_are_limited_to_their_scopes(self):
        for scopes, read, write in [
            (["organizations:read"], 200, 403),
            (["organizations:write"], 403, 200),
            (["tasks:read", "tasks:write"], 403, 403),
            ([], 403, 403),
        ]:
            token = self.token("tira_org_a", scopes=scopes)
            with self.subTest(scopes):
                self.assertEqual(read, self.send("GET", "organizations", token).status_code)
                self.assertEqual(write, self.rename(token).status_code)

    def test_organizations_cannot_be_created_or_deleted(self):
        admin = self.token("admins")

        self.assertEqual(405, self.send("POST", "organizations", admin).status_code)
        self.assertEqual(405, self.send("DELETE", "organizations/a", admin).status_code)

    def test_the_headers_of_disraptor_are_ignored(self):
        response = self.client.patch(
            "/api/v1/organizations/a", headers={"X-Disraptor-User": "admin", "X-Disraptor-Groups": "admins"}
        )

        self.assertEqual(401, response.status_code)
