from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseRedirect
from django.test import TestCase, override_settings
from django.utils import timezone

from tira_auth.models import Profile, Token, User, UserExternalID
from tira_auth.providers import LoginProvider


@override_settings(BACKEND_URL="https://api.example", FRONTEND_URL="https://www.example")
class TestViews(TestCase):
    def setUp(self):
        self.profile = Profile("ada", groups=frozenset({"tira_org_webis"}))
        self.provider = Mock(spec=LoginProvider, profile_lifetime=60)
        self.provider.login.return_value = HttpResponseRedirect("https://forum.example/login")
        self.provider.verify.side_effect = lambda request: ("7", self.profile)
        self.provider.refetch.side_effect = lambda external_id: self.profile
        self.enterContext(patch.dict(apps.get_app_config("tira_auth").login_providers, {"discourse": self.provider}))

    def login(self):
        """Logs in up to the redirect to the frontend. Returns the query parameters that the frontend receives."""
        self.client.get("/auth/discourse/login", {"state": "chosen-by-frontend"})
        response = self.client.get("/auth/discourse/callback")
        self.assertTrue(response.url.startswith("https://www.example/login?"), response.url)
        return dict(parse_qsl(urlsplit(response.url).query))

    def exchange(self, code):
        return self.client.post("/auth/token", {"code": code}, content_type="application/json")

    def logout(self, key):
        return self.client.delete("/auth/token", headers={"Authorization": f"Bearer {key}"})

    def api_key(self, groups):
        login = UserExternalID.objects.get()
        return Token.issue(login=login, name="k", scopes=[], groups=groups, expires_at=timezone.now() + timedelta(1))

    def test_login_redirects_to_the_provider(self):
        response = self.client.get("/auth/discourse/login")

        self.assertRedirects(response, "https://forum.example/login", fetch_redirect_response=False)
        self.assertEqual("https://api.example/auth/discourse/callback", self.provider.login.call_args.args[1])

    def test_the_frontend_gets_its_state_back(self):
        self.assertEqual("chosen-by-frontend", self.login()["state"])

    def test_the_code_can_be_exchanged_for_a_token(self):
        response = self.exchange(self.login()["code"])

        self.assertEqual(200, response.status_code)
        self.assertEqual(("Bearer", 30 * 24 * 60 * 60), (response.json()["token_type"], response.json()["expires_in"]))
        token = Token.objects.get(hash=Token.digest(response.json()["access_token"]))
        self.assertEqual(("discourse:7", None), (str(token.login), token.groups))

    def test_a_code_works_only_once(self):
        code = self.login()["code"]
        self.exchange(code)

        self.assertEqual(400, self.exchange(code).status_code)

    def test_invalid_codes_are_rejected(self):
        self.assertEqual(400, self.exchange("guessed").status_code)
        self.assertEqual(400, self.client.post("/auth/token").status_code)

    def test_logging_in_again_does_not_create_another_user(self):
        self.login()
        self.login()

        self.assertEqual(1, User.objects.count())

    def test_a_rejected_login_creates_nothing(self):
        self.provider.verify.side_effect = PermissionDenied

        self.assertEqual(403, self.client.get("/auth/discourse/callback").status_code)
        self.assertEqual(0, User.objects.count())

    def test_api_keys_lose_the_groups_their_owner_has_left(self):
        self.login()
        api_key = self.api_key(["tira_org_left", "tira_org_webis"])
        login = Token.objects.get(hash=Token.digest(self.exchange(self.login()["code"]).json()["access_token"]))

        api_key.refresh_from_db()
        login.refresh_from_db()
        self.assertEqual((["tira_org_webis"], None), (api_key.groups, login.groups))

    def test_logout_disables_only_this_token(self):
        first, second = (self.exchange(self.login()["code"]).json()["access_token"] for _ in range(2))

        self.assertEqual(204, self.logout(first).status_code)
        self.assertEqual(401, self.logout(first).status_code)
        self.assertEqual(204, self.logout(second).status_code)

    def test_logout_needs_a_token(self):
        self.assertEqual(401, self.client.delete("/auth/token").status_code)

    def test_any_website_may_exchange_a_code(self):
        headers = {
            "Origin": "https://somebody.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        }

        response = self.client.options("/auth/token", headers=headers)

        self.assertEqual("*", response.headers["Access-Control-Allow-Origin"])
        self.assertIn("authorization", response.headers["Access-Control-Allow-Headers"])
        self.assertNotIn("Access-Control-Allow-Credentials", response.headers)

    def test_other_websites_may_not_call_urls_that_accept_cookies(self):
        for url in ["/auth/discourse/callback", "/api/role"]:
            with self.subTest(url):
                response = self.client.get(url, headers={"Origin": "https://somebody.example"})

                self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_the_webhook_makes_tira_fetch_the_profile_again(self):
        key = self.exchange(self.login()["code"]).json()["access_token"]
        self.provider.webhook.return_value = ["7", "unknown"]

        self.assertEqual(204, self.client.post("/auth/discourse/webhook").status_code)

        self.provider.refetch.assert_not_called()
        self.logout(key)
        self.provider.refetch.assert_called_once_with("7")

    def test_the_webhook_needs_no_csrf_token(self):
        self.provider.webhook.side_effect = Http404
        self.client.handler.enforce_csrf_checks = True

        self.assertEqual(404, self.client.post("/auth/discourse/webhook").status_code)

    def test_unknown_providers_do_not_exist(self):
        self.assertEqual(404, self.client.get("/auth/unknown/login").status_code)
        self.assertEqual(404, self.client.get("/auth/unknown/callback").status_code)
        self.assertEqual(404, self.client.post("/auth/unknown/webhook").status_code)
