from datetime import timedelta

from api_access_matrix import API_ACCESS_MATRIX
from legacy_auth_helpers import SECRET, LegacyTokenTestCase
from utils_for_testing import set_up_tira_environment

from django_admin.legacy_auth import is_legacy_path

ROLE = "/api/role"
FORGED = {
    "X-Disraptor-User": "mallory",
    "X-Disraptor-Groups": "admins,tira_reviewer",
    "X-Disraptor-App-Secret-Key": SECRET,
}


class TestLegacyBearerAuthentication(LegacyTokenTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_up_tira_environment()

    def role(self, response):
        self.assertEqual(200, response.status_code, response.content)
        return response.json()["role"]

    def assertRefused(self, response, status):
        self.assertEqual(status, response.status_code)
        for secret in ["role", "jane", "mallory", "context", "tira_reviewer"]:
            self.assertNotIn(secret, response.content.decode())

    def test_a_key_of_an_admin_acts_as_the_admin(self):
        self.assertEqual("admin", self.role(self.send("GET", ROLE, self.token(["tira_reviewer"], key=True).key)))
        self.assertEqual("admin", self.role(self.send("GET", ROLE, self.token(["tira_reviewer"], scopes=["*"]).key)))

    def test_a_login_acts_as_its_user(self):
        self.assertEqual("admin", self.role(self.send("GET", ROLE, self.token(["tira_reviewer"]).key)))
        self.assertEqual("user", self.role(self.send("GET", ROLE, self.token(["tira_vm_a"]).key)))

    def test_a_key_acts_only_with_its_groups(self):
        key = self.token(["tira_reviewer", "tira_vm_a"], key_groups=["tira_vm_a"]).key

        self.assertEqual("user", self.role(self.send("GET", ROLE, key)))

    def test_a_user_named_like_an_admin_is_no_admin(self):
        for username in ["admins", "tira_reviewer"]:
            self.assertEqual("user", self.role(self.send("GET", ROLE, self.token([], username=username).key)))

    def test_a_group_with_a_comma_does_not_become_two_groups(self):
        self.assertEqual("user", self.role(self.send("GET", ROLE, self.token(["x,tira_reviewer"]).key)))

    def test_rejected_tokens_reveal_nothing(self):
        revoked = self.token(["tira_reviewer"])
        revoked.delete()
        key = self.token(["tira_reviewer"]).key
        expired = self.token(["tira_reviewer"], valid_for=timedelta(seconds=-1)).key

        for token in [revoked.key, expired, "unknown", "", key[:-1], key + "x", key.upper()]:
            with self.subTest(token):
                self.assertRefused(self.send("GET", ROLE, token), 401)
                self.assertRefused(self.send("POST", ROLE, token), 401)

    def test_a_broken_bearer_header_is_refused_and_other_schemes_are_no_credentials(self):
        key = self.token(["tira_reviewer"]).key

        for header in ["Bearer", "bearerx " + key, f"Bearer {key}, Bearer {key}"]:
            with self.subTest(header):
                self.assertRefused(self.send("GET", ROLE, headers={"Authorization": header}), 401)
        self.use_secret()
        for header in ["Basic " + key, "Token " + key, key]:
            with self.subTest(header):
                headers = {"Authorization": header, "X-Disraptor-App-Secret-Key": SECRET}
                self.assertEqual("guest", self.role(self.send("GET", ROLE, headers=headers)))

    def test_keys_limited_to_resources_are_refused(self):
        token = self.token(["tira_reviewer"], limited_to=["tasks/a"])

        self.assertRefused(self.send("GET", ROLE, token.key), 403)
        self.assertRefused(self.send("POST", ROLE, token.key), 403)

    def test_a_key_needs_the_scope_of_the_route_in_addition_to_its_groups(self):
        groups = ["tira_vm_a"]
        route = "/api/task-list"  # tasks:read
        for scopes, status in [(["tasks:read"], 200), (["datasets:read"], 403), ([], 403)]:
            with self.subTest(scopes):
                self.assertEqual(status, self.send("GET", route, self.token(groups, scopes=scopes).key).status_code)

    def test_a_key_without_any_scope_still_reaches_the_public_routes(self):
        self.assertEqual("user", self.role(self.send("GET", ROLE, self.token(["tira_vm_a"], scopes=[]).key)))

    def test_a_read_scope_does_not_allow_changes(self):
        route = "/v1/admin/docker-software-review/1"  # in reviews:read and reviews:write, but only GET in the former
        reader = self.token(["tira_reviewer"], scopes=["reviews:read"]).key
        writer = self.token(["tira_reviewer"], scopes=["reviews:write"]).key

        self.assertEqual(403, self.send("PUT", route, reader).status_code)
        self.assertNotEqual(403, self.send("PUT", route, writer).status_code)

    def test_logins_need_no_scope(self):
        self.assertEqual(200, self.send("GET", "/api/task-list", self.token(["tira_vm_a"]).key).status_code)

    def test_the_new_api_still_takes_limited_keys(self):
        key = self.token(["tira_reviewer"], scopes=["tasks:read"]).key

        self.assertEqual(200, self.send("GET", "/v1/tasks", key).status_code)
        self.assertEqual(401, self.send("GET", "/v1/tasks", "unknown").status_code)

    def test_bearer_requests_need_no_csrf_token_but_cookies_do(self):
        key = self.token(["tira_reviewer"]).key

        with_token = self.send("POST", ROLE, key)
        without = self.send("POST", ROLE)

        self.assertEqual(200, with_token.status_code)
        self.assertEqual(403, without.status_code)  # a form that a browser sends along with its cookies

    def test_forged_headers_do_not_count_when_a_token_is_sent(self):
        self.use_secret()
        participant = self.token(["tira_vm_a"]).key

        self.assertEqual("user", self.role(self.send("GET", ROLE, participant, headers=FORGED)))
        self.assertEqual(
            "user", self.role(self.send("GET", ROLE, participant, headers={"x-disraptor-groups": "admins"}))
        )
        self.assertEqual(
            "user",
            self.role(self.send("GET", ROLE, participant, HTTP_X_DISRAPTOR_GROUPS="admins", HTTP_X_DISRAPTOR_USER="m")),
        )

    def test_the_headers_of_disraptor_are_never_used(self):
        self.use_secret()

        for headers in [
            FORGED,
            {k: v for k, v in FORGED.items() if k != "X-Disraptor-App-Secret-Key"},
            {**FORGED, "X-Disraptor-App-Secret-Key": "guess"},
            {**FORGED, "X-Disraptor-App-Secret-Key": ""},
        ]:
            with self.subTest(headers):
                self.assertEqual("guest", self.role(self.send("GET", ROLE, headers=headers)))
        self.assertEqual("admin", self.role(self.send("GET", ROLE, self.token(["tira_reviewer"]).key)))

    def test_cookies_are_no_credentials(self):
        self.use_secret()
        self.client.cookies["sessionid"] = "anything"

        self.assertEqual("guest", self.role(self.send("GET", ROLE, headers={"X-Disraptor-App-Secret-Key": SECRET})))

    def test_every_legacy_route_is_recognized_and_the_new_ones_are_not(self):
        for url_pattern, _, roles, _ in API_ACCESS_MATRIX:
            path = next(iter(roles.values()))["params"]["request"].path
            self.assertTrue(is_legacy_path(path), f"{url_pattern}: {path}")
        for path in ["/v1/tasks", "/v1/tokens/current", "/v1/user", "/auth/token", "/info", "/does/not/exist"]:
            self.assertFalse(is_legacy_path(path), path)
