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

        response = self.create(login, groups=["tira_org_a"])

        self.assertEqual(201, response.status_code)
        created = response.json()["data"]
        self.assertEqual(200, self.rename_organization(created["attributes"]["key"]))
        shown = self.send("GET", f"tokens/{created['id']}", login).json()["data"]["attributes"]
        self.assertEqual({"name", "scopes", "groups", "limitedTo", "current", "createdAt", "expiresAt"}, shown.keys())
        self.assertEqual(("CI", ["organizations:write"], None), (shown["name"], shown["scopes"], shown["limitedTo"]))

    def test_a_key_is_limited_to_its_scopes(self):
        key = self.create(self.token("admins"), scopes=["tasks:read"]).json()["data"]["attributes"]["key"]

        self.assertEqual(200, self.send("GET", "tasks", key).status_code)
        self.assertEqual(403, self.send("GET", "organizations", key).status_code)

    def test_a_key_gets_no_groups_unless_chosen(self):
        login = self.token("tira_org_a", "tira_vm_b")

        self.create(login)
        self.create(login, name="empty", groups=[])

        self.assertEqual([], Token.objects.get(name="CI").groups)
        self.assertEqual([], Token.objects.get(name="empty").groups)

    def test_a_key_gets_the_chosen_groups_of_its_owner(self):
        login = self.token("tira_org_a", "tira_vm_b", "tira_vm_c")

        response = self.create(login, groups=["tira_vm_c", "tira_org_a", "tira_vm_c"])

        self.assertEqual(201, response.status_code)
        self.assertEqual(["tira_org_a", "tira_vm_c"], Token.objects.get(name="CI").groups)
        self.assertEqual(["tira_org_a", "tira_vm_c"], response.json()["data"]["attributes"]["groups"])

    def test_a_key_can_only_get_team_organization_and_reviewer_groups(self):
        login = self.token("admins", "staff", "tira_other", "tira_vm_a", "tira_org_a", "tira_reviewer")

        for groups in [["admins"], ["staff"], ["tira_other"], ["tira_vm_a", "admins"], ["tira_org"], ["Tira_org_a"]]:
            with self.subTest(groups):
                response = self.create(login, groups=groups)

                self.assertEqual(400, response.status_code)
                self.assertEqual("/data/attributes/groups", response.json()["errors"][0]["source"]["pointer"])
        self.assertEqual(201, self.create(login, groups=["tira_vm_a", "tira_org_a", "tira_reviewer"]).status_code)

    def test_a_key_cannot_get_groups_that_its_owner_lacks(self):
        login = self.token("tira_org_a")

        for groups in [["tira_org_b"], ["tira_org_a", "tira_vm_b"], ["admins"], ["tira_reviewer"]]:
            with self.subTest(groups):
                response = self.create(login, groups=groups)

                self.assertEqual(400, response.status_code)
                self.assertEqual("/data/attributes/groups", response.json()["errors"][0]["source"]["pointer"])
        self.assertFalse(Token.objects.filter(name="CI").exists())

    def test_invalid_groups_are_rejected(self):
        login = self.token("tira_org_a")

        for groups in [None, "tira_org_a", [None], [["tira_org_a"]]]:
            with self.subTest(groups):
                self.assertEqual(400, self.create(login, groups=groups).status_code)

    def test_a_key_works_only_with_its_groups(self):
        Organizer.objects.create(organizer_id="a")
        login = self.token("tira_org_a")
        without = self.create(login, name="without").json()["data"]["attributes"]["key"]
        with_group = self.create(login, name="with", groups=["tira_org_a"]).json()["data"]["attributes"]["key"]

        self.assertEqual(403, self.rename_organization(without))
        self.assertEqual(200, self.rename_organization(with_group))

    def test_a_key_loses_the_groups_its_owner_loses_but_never_gains_any(self):
        login = self.token("tira_org_a", "tira_org_b")
        key = self.create(login, groups=["tira_org_a"]).json()["data"]["attributes"]["key"]
        Organizer.objects.create(organizer_id="b")
        # the owner gains tira_org_b, the key does not
        self.assertEqual(
            403,
            self.send(
                "PATCH", "organizations/b", key, {"type": "organizations", "id": "b", "attributes": {"name": "N"}}
            ).status_code,
        )

    def test_users_see_the_groups_of_their_keys_and_logins_have_none(self):
        login = self.token("tira_org_a")
        self.create(login, groups=["tira_org_a"])

        listed = {
            t["attributes"]["name"]: t["attributes"]["groups"] for t in self.send("GET", "tokens", login).json()["data"]
        }

        self.assertEqual({"t": None, "CI": ["tira_org_a"]}, listed)

    def test_the_current_token_is_marked(self):
        first, second = self.token("tira_org_a"), self.token("tira_org_a")

        def current(login):
            tokens = self.send("GET", "tokens", login).json()["data"]
            return [t["id"] for t in tokens if t["attributes"]["current"]], [t["id"] for t in tokens]

        marked_first, ids = current(first)
        marked_second, _ = current(second)

        self.assertEqual(2, len(ids))
        self.assertEqual(1, len(marked_first))
        self.assertEqual(1, len(marked_second))
        self.assertNotEqual(marked_first, marked_second)
        self.assertTrue(self.send("GET", f"tokens/{marked_first[0]}", first).json()["data"]["attributes"]["current"])

    def test_every_token_tells_about_itself_without_a_scope(self):
        login = self.token("tira_org_a")
        created = self.create(login, name="minimal", scopes=["tasks:read"], limitedTo=["tasks/a"]).json()["data"]
        key = created["attributes"]["key"]

        self.assertEqual(403, self.send("GET", "tokens", key).status_code)
        response = self.send("GET", "tokens/current", key)

        self.assertEqual(200, response.status_code)
        data = response.json()["data"]
        self.assertEqual(created["id"], data["id"])
        attributes = data["attributes"]
        self.assertEqual(
            {"name", "scopes", "groups", "limitedTo", "current", "createdAt", "expiresAt", "owner"}, attributes.keys()
        )
        self.assertEqual(
            ("minimal", ["tasks:read"], ["tasks/a"]), tuple(attributes[k] for k in ["name", "scopes", "limitedTo"])
        )
        self.assertEqual(("jane", True), (attributes["owner"], attributes["current"]))
        self.assertNotIn(key, response.content.decode())

    def test_the_login_tells_about_itself(self):
        attributes = self.send("GET", "tokens/current", self.token("tira_org_a")).json()["data"]["attributes"]

        self.assertEqual((["*"], None), (attributes["scopes"], attributes["groups"]))

    def test_only_valid_tokens_tell_about_themselves(self):
        key = self.create(self.token("tira_org_a")).json()["data"]
        secret = key["attributes"]["key"]
        Token.objects.filter(pk=key["id"]).update(expires_at=timezone.now() - timedelta(seconds=1))

        self.assertEqual(401, self.send("GET", "tokens/current", secret).status_code)
        self.assertEqual(401, self.send("GET", "tokens/current", "unknown").status_code)
        self.assertEqual(401, self.send("GET", "tokens/current").status_code)

    def test_rejected_tokens_reveal_nothing(self):
        login = self.token("tira_org_a")
        key = self.create(login).json()["data"]
        secret = key["attributes"]["key"]
        self.assertEqual(204, self.send("DELETE", f"tokens/{key['id']}", login).status_code)

        for token in [secret, "unknown", "", secret[:-1], secret + "x"]:
            response = self.send("GET", "tokens/current", token)
            self.assertEqual(401, response.status_code)
            self.assertNotIn("data", response.json())
            self.assertNotIn("jane", response.content.decode())

    def test_current_is_read_only(self):
        login = self.token("tira_org_a")

        for method in ["POST", "PATCH", "PUT", "DELETE"]:
            self.assertEqual(405, self.send(method, "tokens/current", login).status_code, method)
        self.assertEqual(1, len(self.send("GET", "tokens", login).json()["data"]))

    def test_current_cannot_be_set(self):
        created = self.create(self.token("tira_org_a"), current=True).json()["data"]

        self.assertFalse(created["attributes"]["current"])

    def test_a_login_session_can_be_ended(self):
        first, second = self.token("tira_org_a"), self.token("tira_org_a")
        other = next(
            t["id"] for t in self.send("GET", "tokens", first).json()["data"] if not t["attributes"]["current"]
        )

        self.assertEqual(204, self.send("DELETE", f"tokens/{other}", first).status_code)
        self.assertEqual(401, self.send("GET", "user", second).status_code)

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

    def test_errors_point_to_the_field(self):
        login = self.token("admins")

        for field, value in [("scopes", ["tasks:reed"]), ("name", ""), ("limitedTo", ["tasks"]), ("expiresAt", None)]:
            with self.subTest(field):
                response = self.create(login, **{field: value})

                pointer = response.json()["errors"][0]["source"]["pointer"]
                self.assertRegex(pointer, rf"^/data/attributes/{field}(/\d+)?$")

    def test_browsers_may_manage_tokens_from_any_origin(self):
        for method in ["POST", "DELETE"]:
            with self.subTest(method):
                response = self.client.options(
                    "/v1/tokens/1",
                    headers={
                        "Origin": "https://www.tira.io",
                        "Access-Control-Request-Method": method,
                        "Access-Control-Request-Headers": "authorization,content-type",
                    },
                )

                self.assertEqual(200, response.status_code)
                self.assertEqual("*", response["Access-Control-Allow-Origin"])
                self.assertIn(method, response["Access-Control-Allow-Methods"])
                self.assertIn("authorization", response["Access-Control-Allow-Headers"])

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
