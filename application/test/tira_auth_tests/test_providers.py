import json
from base64 import b64decode, b64encode
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import RequestFactory, SimpleTestCase
from requests import HTTPError, Response
from rest_framework.exceptions import AuthenticationFailed

from tira_auth.models import Profile
from tira_auth.providers import DiscourseConnect

CONFIG = {"url": "https://forum.example", "secret": "s3cret", "webhook_secret": "h00k", "api_key": "k3y"}


class TestDiscourseConnect(SimpleTestCase):
    def setUp(self):
        self.provider = DiscourseConnect(**CONFIG)
        self.session = {}

    def request(self, **query):
        request = RequestFactory().get("/callback", query)
        request.session = self.session
        return request

    def start_login(self):
        """Returns the query parameters that Discourse receives."""
        response = self.provider.login(self.request(), "https://api.example/callback")
        return dict(parse_qsl(urlsplit(response.url).query))

    def answer(self, secret=CONFIG["secret"], **claims):
        """Answers like Discourse does after a successful login."""
        claims = {"nonce": self.session.get("nonce", ""), "external_id": "7", "username": "ada", **claims}
        sso = b64encode(urlencode(claims).encode()).decode()
        return self.request(sso=sso, sig=DiscourseConnect._sign(secret, sso.encode()))

    def test_login_tells_discourse_where_to_return_to(self):
        payload = dict(parse_qsl(b64decode(self.start_login()["sso"]).decode()))

        self.assertEqual({"nonce": self.session["nonce"], "return_sso_url": "https://api.example/callback"}, payload)

    def test_verify_returns_the_account(self):
        self.start_login()

        external_id, profile = self.provider.verify(
            self.answer(name="Ada L.", avatar_url="https://forum.example/a.png", groups="admins,tira_org_webis")
        )

        self.assertEqual("7", external_id)
        expected_groups = frozenset({"admins", "tira_org_webis"})
        self.assertEqual(Profile("ada", "Ada L.", "https://forum.example/a.png", expected_groups), profile)

    def test_name_avatar_and_groups_are_optional(self):
        self.start_login()

        self.assertEqual(("7", Profile("ada")), self.provider.verify(self.answer(groups="")))

    def test_a_forged_answer_is_rejected(self):
        self.start_login()

        with self.assertRaises(PermissionDenied):
            self.provider.verify(self.answer(secret="guessed"))

    def test_an_answer_works_only_once(self):
        self.start_login()
        answer = self.answer()
        self.provider.verify(answer)

        with self.assertRaises(PermissionDenied):
            self.provider.verify(answer)

    def test_an_answer_for_another_browser_is_rejected(self):
        self.start_login()

        with self.assertRaises(PermissionDenied):
            self.provider.verify(self.answer(nonce="from-another-browser"))

    def test_an_answer_without_a_started_login_is_rejected(self):
        with self.assertRaises(PermissionDenied):
            self.provider.verify(self.answer())

    def test_our_own_request_is_not_an_answer(self):
        request = self.start_login()

        with self.assertRaises(PermissionDenied):
            self.provider.verify(self.request(**request))

    def test_a_missing_secret_stops_the_startup(self):
        for name in ["secret", "webhook_secret", "api_key"]:
            with self.subTest(name), self.assertRaises(ImproperlyConfigured):
                DiscourseConnect(**{**CONFIG, name: ""})

    def refetch(self, status_code=200, **changes):
        """Refetches a profile while Discourse answers with the given status and user."""
        user = {"username": "ada", "name": None, "avatar_template": "/a/{size}.png", "groups": [{"name": "admins"}]}
        response = Response()
        response.status_code = status_code
        response._content = json.dumps({**user, **changes}).encode()
        with patch("requests.get", Mock(return_value=response)) as get:
            profile = self.provider.refetch("7")
        self.assertEqual("https://forum.example/admin/users/7.json", get.call_args.args[0])
        return profile

    def test_refetch_returns_the_current_profile(self):
        expected = Profile("ada", "", "https://forum.example/a/144.png", frozenset({"admins"}))

        self.assertEqual(expected, self.refetch())

    def test_deleted_and_suspended_accounts_cannot_authenticate(self):
        with self.assertRaises(AuthenticationFailed):
            self.refetch(status_code=404)
        with self.assertRaises(AuthenticationFailed):
            self.refetch(suspended_at="2026-01-01T00:00:00Z")

    def test_an_unavailable_discourse_is_an_error(self):
        with self.assertRaises(HTTPError):
            self.refetch(status_code=500)

    def event(self, payload, secret=CONFIG["webhook_secret"]):
        body = json.dumps(payload).encode()
        signature = f"sha256={DiscourseConnect._sign(secret, body)}"
        return RequestFactory().post(
            "/webhook", body, content_type="application/json", headers={"X-Discourse-Event-Signature": signature}
        )

    def test_webhook_reports_whose_groups_changed(self):
        self.assertEqual(["7"], self.provider.webhook(self.event({"group_user": {"user_id": 7, "group_id": 1}})))

    def test_webhook_ignores_other_events(self):
        self.assertEqual([], self.provider.webhook(self.event({"ping": "OK"})))

    def test_forged_events_are_rejected(self):
        with self.assertRaises(PermissionDenied):
            self.provider.webhook(self.event({"group_user": {"user_id": 7}}, secret="guessed"))
