from tira_app.model import Organizer, Task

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

    def test_every_attribute_is_a_filter(self):
        queries = [
            "filter[name]=A.B",
            "filter[website]=https://b.example",
            "filter[id]=a_b",
            "filter[name]=A.B&fields[organizations]=years",
        ]
        for query in queries:
            with self.subTest(query):
                response = self.send("GET", f"organizations?{query}")
                self.assertEqual(["a_b"], [organization["id"] for organization in response.json()["data"]])

    def test_hidden_fields_and_typos_are_no_filters(self):
        for name in ["git_integrations", "web", "nmae"]:
            with self.subTest(name):
                self.assertEqual(400, self.send("GET", f"organizations?filter[{name}]=x").status_code)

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

    def create(self, token=None, id="new", **attributes):
        attributes = {"name": "New", "years": "2026", "website": "https://new.example", **attributes}
        return self.send("POST", "organizations", token, {"type": "organizations", "id": id, "attributes": attributes})

    def test_only_admins_can_create_organizations(self):
        self.assertEqual(401, self.create().status_code)
        self.assertEqual(403, self.create(self.token("tira_org_a")).status_code)

        response = self.create(self.token("admins"))

        self.assertEqual(201, response.status_code)
        self.assertEqual("new", response.json()["data"]["id"])
        self.assertEqual("https://new.example", Organizer.objects.get(pk="new").web)

    def test_creating_does_not_overwrite_an_existing_organization(self):
        self.assertEqual(409, self.create(self.token("admins"), id="a").status_code)
        self.assertEqual("A", Organizer.objects.get(pk="a").name)

    def test_invalid_organizations_are_rejected(self):
        admin = self.token("admins")

        for invalid in [{"id": "a/b"}, {"id": ".."}, {"id": ""}, {"name": ""}, {"website": "javascript:alert(1)"}]:
            with self.subTest(invalid):
                self.assertEqual(400, self.create(admin, **invalid).status_code)
        response = self.send("POST", "organizations", admin, {"type": "organizations", "attributes": {}})
        missing = {error["source"]["pointer"] for error in response.json()["errors"]}
        expected = {
            "/data/attributes/id",
            "/data/attributes/name",
            "/data/attributes/years",
            "/data/attributes/website",
        }
        self.assertEqual(expected, missing)

    def delete(self, token=None):
        return self.send("DELETE", "organizations/a", token).status_code

    def test_only_admins_can_delete_organizations(self):
        self.assertEqual(401, self.delete())
        self.assertEqual(403, self.delete(self.token("tira_org_a")))
        self.assertEqual(204, self.delete(self.token("admins")))
        self.assertFalse(Organizer.objects.filter(pk="a").exists())

    def test_organizations_with_tasks_cannot_be_deleted(self):
        Task.objects.create(task_id="t", organizer_id="a")

        self.assertEqual(409, self.delete(self.token("admins")))
        self.assertEqual("a", Task.objects.get(pk="t").organizer_id)

    def test_patch_only_changes_what_was_sent(self):
        self.rename(self.token("tira_org_a"))

        organization = Organizer.objects.get(pk="a")
        self.assertEqual(
            ("New", "2022", "https://a.example"), (organization.name, organization.years, organization.web)
        )

    def test_organizations_with_an_unusual_id_can_be_changed(self):
        Organizer.objects.create(organizer_id="a, b")

        self.assertEqual(200, self.rename(self.token("admins"), "a, b").status_code)

    def test_the_id_cannot_be_changed(self):
        data = {"type": "organizations", "id": "b", "attributes": {"name": "New"}}

        self.assertEqual(409, self.send("PATCH", "organizations/a", self.token("admins"), data).status_code)

    def test_put_and_json_patch_are_not_supported(self):
        admin = self.token("admins")
        data = {"type": "organizations", "id": "a", "attributes": {"name": "New"}}

        self.assertEqual(405, self.send("PUT", "organizations/a", admin, data).status_code)
        response = self.client.patch(
            "/v1/organizations/a",
            [{"op": "replace", "path": "/name", "value": "New"}],
            content_type="application/json-patch+json",
            headers={"Authorization": f"Bearer {admin}"},
        )
        self.assertEqual(415, response.status_code)

    def test_the_headers_of_disraptor_are_ignored(self):
        response = self.client.patch(
            "/v1/organizations/a", headers={"X-Disraptor-User": "admin", "X-Disraptor-Groups": "admins"}
        )

        self.assertEqual(401, response.status_code)
