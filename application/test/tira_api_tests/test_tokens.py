from datetime import timedelta

from django.utils import timezone

from tira_api.v1.tokens import SCOPES
from tira_app.model import Organizer
from tira_auth.models import Token

from .utils import ApiTestCase


class TestTokens(ApiTestCase):
    def create(self, token=None, **attributes):
        expires_at = (timezone.now() + timedelta(days=30)).isoformat()
        attributes = {"name": "CI", "scopes": ["organizations:write"], "expiresAt": expires_at, **attributes}
        return self.send("POST", "tokens", token, {"type": "tokens", "attributes": attributes})

    def rename_organization(self, key):
        data = {"type": "organizations", "id": "a", "attributes": {"name": "New"}}
        return self.send("PATCH", "organizations/a", key, data).status_code

    def test_the_key_works_and_is_shown_only_once(self):
        Organizer.objects.create(organizer_id="a")
        login = self.token("tira_org_a")

        response = self.create(login)

        self.assertEqual(201, response.status_code)
        created = response.json()["data"]
        self.assertEqual(200, self.rename_organization(created["attributes"]["key"]))
        shown = self.send("GET", f"tokens/{created['id']}", login).json()["data"]["attributes"]
        self.assertEqual({"name", "scopes", "limitedTo", "createdAt", "expiresAt"}, shown.keys())
        self.assertEqual(("CI", ["organizations:write"], None), (shown["name"], shown["scopes"], shown["limitedTo"]))

    def test_a_key_is_limited_to_its_scopes(self):
        key = self.create(self.token("admins"), scopes=["tasks:read"]).json()["data"]["attributes"]["key"]

        self.assertEqual(200, self.send("GET", "tasks", key).status_code)
        self.assertEqual(403, self.send("GET", "organizations", key).status_code)

    def test_a_key_gets_the_groups_of_its_owner(self):
        self.create(self.token("tira_org_a", "tira_vm_b"))

        self.assertEqual(["tira_org_a", "tira_vm_b"], Token.objects.get(name="CI").groups)

    def test_keys_cannot_manage_tokens(self):
        key = self.create(self.token("admins"), scopes=SCOPES).json()["data"]
        secret = key["attributes"]["key"]

        self.assertEqual(403, self.create(secret).status_code)
        self.assertEqual(403, self.send("GET", "tokens", secret).status_code)
        self.assertEqual(403, self.send("DELETE", f"tokens/{key['id']}", secret).status_code)

    def test_guests_have_no_tokens(self):
        self.assertEqual(401, self.create().status_code)
        self.assertEqual(401, self.send("GET", "tokens").status_code)

    def test_invalid_keys_are_rejected(self):
        login = self.token("admins")

        for invalid in [
            {"scopes": ["*"]},
            {"scopes": ["tokens:read"]},
            {"scopes": ["tokens:write"]},
            {"scopes": ["tasks:reed"]},
            {"scopes": []},
            {"scopes": None},
            {"limitedTo": []},
            {"limitedTo": ["tasks"]},
            {"limitedTo": ["tasks/"]},
            {"limitedTo": ["tasks/a/b"]},
            {"limitedTo": ["users/1"]},
            {"name": ""},
            {"expiresAt": None},
            {"expiresAt": (timezone.now() - timedelta(minutes=1)).isoformat()},
            {"expiresAt": (timezone.now() + timedelta(days=367)).isoformat()},
        ]:
            with self.subTest(invalid):
                self.assertEqual(400, self.create(login, **invalid).status_code)

    def test_users_only_see_and_revoke_their_own_tokens(self):
        login, other = self.token("tira_org_a"), self.token("admins")
        id = self.create(login).json()["data"]["id"]

        self.assertEqual(["t"], self.names(other))
        self.assertEqual(404, self.send("GET", f"tokens/{id}", other).status_code)
        self.assertEqual(404, self.send("DELETE", f"tokens/{id}", other).status_code)
        self.assertEqual(["t", "CI"], self.names(login))

    def names(self, login, query=""):
        return [token["attributes"]["name"] for token in self.send("GET", f"tokens{query}", login).json()["data"]]

    def test_a_revoked_key_stops_working(self):
        login = self.token("admins")
        created = self.create(login, scopes=["tasks:read"]).json()["data"]

        self.assertEqual(204, self.send("DELETE", f"tokens/{created['id']}", login).status_code)
        self.assertEqual(401, self.send("GET", "tasks", created["attributes"]["key"]).status_code)

    def test_expired_tokens_are_not_listed(self):
        login = self.token("admins")
        self.create(login)
        Token.objects.filter(name="CI").update(expires_at=timezone.now())

        self.assertEqual(["t"], self.names(login))

    def test_filters(self):
        login = self.token("admins")
        self.create(login)

        self.assertEqual(["CI"], self.names(login, "?filter[name]=CI"))
        for hidden in ["hash", "groups", "key", "scopes"]:
            with self.subTest(hidden):
                self.assertEqual(400, self.send("GET", f"tokens?filter[{hidden}]=x", login).status_code)

    def test_tokens_cannot_be_changed(self):
        login = self.token("admins")
        id = self.create(login).json()["data"]["id"]
        data = {"type": "tokens", "id": id, "attributes": {"scopes": ["tasks:write"]}}

        self.assertEqual(405, self.send("PATCH", f"tokens/{id}", login, data).status_code)
