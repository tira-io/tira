"""
Attacks on the authentication of the legacy API: the secret of Disraptor must never be optional, and nothing a client
sends may turn it into somebody else, whatever the form of its headers, its credentials or its URL.
"""

import os
from unittest.mock import patch

from legacy_auth_helpers import SECRET, LegacyTokenTestCase
from parameterized import parameterized
from rest_framework import exceptions
from rest_framework.test import APIRequestFactory
from utils_for_testing import set_up_tira_environment

from tira_app.authentication import TrustedHeaderAuthentication, disraptor_secret_is_valid

ROLE = "/api/role"
FORGED = {"X-Disraptor-User": "mallory", "X-Disraptor-Groups": "admins,tira_reviewer"}


class TestTheSecretOfDisraptor(LegacyTokenTestCase):
    @parameterized.expand(
        [
            ("unset", None, SECRET, False),
            ("empty", "", "", False),
            ("empty with header", "", SECRET, False),
            ("no header", SECRET, None, False),
            ("empty header", SECRET, "", False),
            ("right", SECRET, SECRET, True),
            ("prefix", SECRET, SECRET[:-1], False),
            ("longer", SECRET, SECRET + "x", False),
            ("other case", SECRET, SECRET.swapcase(), False),
            ("padded", SECRET, f" {SECRET} ", False),
            ("not ascii", SECRET, "geheimnis-ü", False),
        ]
    )
    def test_only_the_configured_secret_is_valid(self, _, configured, provided, valid):
        environment = {} if configured is None else {"DISRAPTOR_APP_SECRET_KEY": configured}
        with patch.dict(os.environ, environment):
            if configured is None:
                os.environ.pop("DISRAPTOR_APP_SECRET_KEY", None)
            self.assertEqual(valid, disraptor_secret_is_valid(provided))

    def test_the_trusted_header_authentication_fails_closed(self):
        request = APIRequestFactory().get("/", HTTP_X_DISRAPTOR_USER="mallory", HTTP_X_DISRAPTOR_GROUPS="admins")
        with patch.dict(os.environ):
            os.environ.pop("DISRAPTOR_APP_SECRET_KEY", None)
            with self.assertRaises(exceptions.AuthenticationFailed):
                TrustedHeaderAuthentication().authenticate(request)

            for secret in ["", None, "wrong"]:
                extra = {} if secret is None else {"HTTP_X_DISRAPTOR_APP_SECRET_KEY": secret}
                with self.assertRaises(exceptions.AuthenticationFailed):
                    TrustedHeaderAuthentication().authenticate(APIRequestFactory().get("/", **extra))

    def test_the_trusted_header_authentication_takes_the_right_secret(self):
        self.use_secret()
        request = APIRequestFactory().get(
            "/", HTTP_X_DISRAPTOR_USER="jane", HTTP_X_DISRAPTOR_APP_SECRET_KEY=SECRET, HTTP_X_DISRAPTOR_GROUPS="a,b"
        )

        user, _ = TrustedHeaderAuthentication().authenticate(request)

        self.assertEqual("jane", user.username)


class TestAttacksOnTheLegacyApi(LegacyTokenTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_up_tira_environment()

    def assertNotAdmin(self, response):
        """Refused, or served as anybody but the admin."""
        if response.status_code == 200:
            self.assertNotEqual("admin", response.json()["role"])
        else:
            self.assertIn(response.status_code, (401, 403, 404, 405, 302))
        self.assertNotIn("mallory", response.content.decode())

    def without_secret(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("DISRAPTOR_APP_SECRET_KEY", None)

    def test_without_a_configured_secret_forged_headers_are_refused(self):
        self.without_secret()

        for headers in [
            FORGED,
            {**FORGED, "X-Disraptor-App-Secret-Key": ""},
            {**FORGED, "X-Disraptor-App-Secret-Key": "None"},
        ]:
            self.assertEqual(403, self.send("GET", ROLE, headers=headers).status_code)
        self.assertEqual(403, self.send("GET", ROLE).status_code)

    def test_without_a_configured_secret_tokens_are_refused_and_not_trusted(self):
        self.without_secret()

        response = self.send("GET", ROLE, self.token(["tira_reviewer"]).key, headers=FORGED)

        self.assertEqual(403, response.status_code)

    def test_with_an_empty_configured_secret_nothing_is_trusted(self):
        self.enterContext(patch.dict(os.environ, {"DISRAPTOR_APP_SECRET_KEY": ""}))

        self.assertEqual(403, self.send("GET", ROLE, headers={**FORGED, "X-Disraptor-App-Secret-Key": ""}).status_code)
        self.assertEqual(403, self.send("GET", ROLE, self.token(["tira_reviewer"]).key).status_code)

    def test_forged_headers_with_any_secret_make_a_guest(self):
        self.use_secret()

        for secret in ["", "wrong", SECRET[:-1], SECRET + "x", SECRET.upper(), f" {SECRET}", SECRET]:
            headers = {**FORGED, "X-Disraptor-App-Secret-Key": secret}
            self.assertEqual("guest", self.role(self.send("GET", ROLE, headers=headers)), secret)

    @parameterized.expand(
        [
            ("lower case", {"x-disraptor-user": "mallory", "x-disraptor-groups": "admins,tira_reviewer"}),
            ("upper case", {"X-DISRAPTOR-USER": "mallory", "X-DISRAPTOR-GROUPS": "admins,tira_reviewer"}),
            ("underscores", {"X_Disraptor_User": "mallory", "X_Disraptor_Groups": "admins,tira_reviewer"}),
            ("secret only", {"X-Disraptor-App-Secret-Key": SECRET}),
            ("everything", {**FORGED, "X-Disraptor-App-Secret-Key": SECRET}),
        ]
    )
    def test_forged_variants_of_the_headers_never_beat_a_token(self, _, headers):
        self.use_secret()
        key = self.token(["tira_vm_a"], key=True).key

        response = self.send("GET", ROLE, key, headers=headers)

        self.assertEqual(200, response.status_code)
        self.assertEqual("user", response.json()["role"])

    def test_headers_set_in_the_environment_of_the_request_never_beat_a_token(self):
        self.use_secret()
        key = self.token(["tira_vm_a"], key=True).key
        extra = {
            "HTTP_X_DISRAPTOR_USER": "mallory",
            "HTTP_X_DISRAPTOR_GROUPS": "admins",
            "HTTP_X_DISRAPTOR_APP_SECRET_KEY": "wrong",
            "X_DISRAPTOR_GROUPS": "admins",
        }

        response = self.send("GET", ROLE, key, **extra)

        self.assertEqual("user", response.json()["role"])

    def test_headers_are_not_taken_from_the_url_or_the_body(self):
        self.use_secret()
        query = "?X-Disraptor-User=mallory&X-Disraptor-Groups=admins&token=" + self.token(["tira_reviewer"]).key
        body = {"X-Disraptor-User": "mallory", "X-Disraptor-Groups": "admins", "key": self.token(["tira_reviewer"]).key}

        self.assertEqual("guest", self.role(self.send("GET", ROLE + query)))
        self.assertEqual(403, self.send("POST", ROLE, data=body, content_type="application/json").status_code)  # CSRF

    @parameterized.expand(
        [
            ("upper case", "BEARER {}"),
            ("mixed case", "bEaReR {}"),
            ("tabs and spaces", "Bearer \t {}"),
        ]
    )
    def test_the_scheme_is_case_insensitive_and_the_token_is_stripped(self, _, template):
        key = self.token(["tira_reviewer"], key=True).key

        response = self.client.get(ROLE, headers={"Authorization": template.format(key)})

        self.assertEqual("admin", self.role(response))

    def role(self, response):
        self.assertEqual(200, response.status_code, response.content)
        return response.json()["role"]

    @parameterized.expand(
        [
            ("without a token", "Bearer"),
            ("without a space", "Bearertoken"),
            ("empty", "Bearer "),
            ("two tokens", "Bearer a b"),
            ("a comma", "Bearer a,b"),
            ("the same twice", "Bearer {0}, Bearer {0}"),
            ("a prefix", "Bearer {1}"),
            ("a suffix", "Bearer {0}x"),
            ("a null byte", "Bearer {0}\x00"),
            ("the secret", f"Bearer {SECRET}"),
        ]
    )
    def test_malformed_bearer_credentials_never_fall_back_to_the_headers(self, _, template):
        self.use_secret()
        key = self.token(["tira_reviewer"], key=True).key
        headers = {**FORGED, "X-Disraptor-App-Secret-Key": SECRET, "Authorization": template.format(key, key[:-1])}

        response = self.client.get(ROLE, headers=headers)

        self.assertNotAdmin(response)
        if "{0}" not in template or template.endswith("x") or template.endswith("\x00"):
            self.assertEqual(401, response.status_code)

    def test_a_key_never_gets_the_admin_group_of_the_forum(self):
        self.assertEqual("user", self.role(self.send("GET", ROLE, self.token(["admins"], key=True).key)))

    def test_a_stored_key_never_carries_the_groups_of_admins(self):
        key = self.token(["admins", "tira_reviewer", "tira_vm_a"], key_groups=["admins", "tira_vm_a"]).key

        self.assertEqual("user", self.role(self.send("GET", ROLE, key)))
        self.assertFalse(self.send("GET", "/v1/user", key).json()["data"]["attributes"]["admin"])

    def test_a_key_does_not_gain_the_groups_its_owner_lacks(self):
        key = self.token([], key_groups=["tira_reviewer", "tira_org_x", "tira_vm_x"]).key

        self.assertEqual("user", self.role(self.send("GET", ROLE, key)))

    @parameterized.expand(
        [
            ("upper case", "TIRA_REVIEWER"),
            ("padded", " tira_reviewer"),
            ("trailing space", "tira_reviewer "),
            ("a newline", "tira_reviewer\n"),
            ("the group of a prefix", "tira_reviewer_x"),
            ("another prefix", "xtira_reviewer"),
            ("a lookalike", "tira_reviewеr"),
            ("a comma", "tira_vm_a,tira_reviewer"),
        ]
    )
    def test_groups_that_only_look_like_admin_groups_do_not_make_an_admin(self, _, group):
        for key in [self.token([group], key=True), self.token([group])]:
            self.assertNotEqual("admin", self.role(self.send("GET", ROLE, key.key)))

    @parameterized.expand(
        [
            ("a double slash", "//api/role"),
            ("a double slash inside", "/api//role"),
            ("a trailing slash", "/api/role/"),
            ("encoded", "/api/%72ole"),
            ("a dot segment", "/api/../api/role"),
            ("another dot segment", "/v1/../api/role"),
            ("a semicolon", "/api/role;x=1"),
            ("a fragment", "/api/role#x"),
            ("upper case", "/API/ROLE"),
        ]
    )
    def test_other_forms_of_the_url_are_never_served_to_a_forgery(self, _, path):
        self.use_secret()

        for headers in [FORGED, {**FORGED, "X-Disraptor-App-Secret-Key": "wrong"}]:
            self.assertNotAdmin(self.send("GET", path, headers=headers))
        self.assertNotAdmin(self.send("GET", path, "not-a-token"))

    def test_a_token_never_makes_the_new_api_use_the_legacy_headers(self):
        self.use_secret()

        response = self.send("GET", "/v1/tokens/current", self.token(["tira_reviewer"]).key, headers=FORGED)

        self.assertNotIn("mallory", response.content.decode())

    def test_preflight_requests_do_not_authenticate_anybody(self):
        self.use_secret()

        response = self.send("OPTIONS", ROLE, headers={**FORGED, "X-Disraptor-App-Secret-Key": "wrong"})

        self.assertNotEqual(500, response.status_code)
        self.assertNotIn("mallory", response.content.decode())

    def test_responses_to_bearer_requests_are_not_cached_for_others(self):
        key = self.token(["tira_reviewer"], key=True).key

        response = self.send("GET", ROLE, key)

        self.assertNotIn("public", response.get("Cache-Control", ""))

    def test_a_token_in_the_cookie_or_the_session_is_no_credential(self):
        key = self.token(["tira_reviewer"], key=True).key
        self.client.cookies["Authorization"] = f"Bearer {key}"
        self.client.cookies["token"] = key

        self.assertEqual("guest", self.role(self.send("GET", ROLE)))

    def test_even_the_right_secret_with_a_user_makes_a_guest(self):
        self.use_secret()

        response = self.send("GET", ROLE, headers={**FORGED, "X-Disraptor-App-Secret-Key": SECRET})

        self.assertEqual("guest", self.role(response))

    def test_tokens_are_not_confused_by_the_headers_of_the_proxy(self):
        self.use_secret()
        key = self.token(["tira_vm_a"], key=True).key

        response = self.send("GET", ROLE, key, headers={**FORGED, "X-Disraptor-App-Secret-Key": SECRET})

        self.assertEqual("user", self.role(response))

    def test_two_requests_in_a_row_do_not_share_an_identity(self):
        self.use_secret()
        admin = self.token(["tira_reviewer"], key=True).key
        user = self.token(["tira_vm_a"], username="john", key=True).key

        proxy = {"X-Disraptor-App-Secret-Key": SECRET}

        roles = [self.role(self.send("GET", ROLE, key, headers=proxy)) for key in [admin, user, admin, None, user]]

        self.assertEqual(["admin", "user", "admin", "guest", "user"], roles)

    def test_the_secret_is_never_part_of_a_response(self):
        self.use_secret()
        key = self.token(["tira_reviewer"], key=True).key

        for response in [
            self.send("GET", ROLE, key),
            self.send("GET", ROLE, "unknown"),
            self.send("GET", ROLE, key, headers=FORGED),
            self.send("GET", ROLE, headers={"X-Disraptor-App-Secret-Key": "wrong"}),
        ]:
            self.assertNotIn(SECRET, response.content.decode())
            self.assertNotIn(SECRET, str(response.headers))
