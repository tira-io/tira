from base64 import b64decode, b64encode
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import RequestFactory, SimpleTestCase

from tira_auth.models import Profile
from tira_auth.providers import DiscourseConnect


class TestDiscourseConnect(SimpleTestCase):
    def setUp(self):
        self.provider = DiscourseConnect(url="https://forum.example", secret="s3cret")
        self.session = {}

    def request(self, **query):
        request = RequestFactory().get("/callback", query)
        request.session = self.session
        return request

    def start_login(self):
        """Returns the query parameters that Discourse receives."""
        response = self.provider.login(self.request(), "https://api.example/callback")
        return dict(parse_qsl(urlsplit(response.url).query))

    def answer(self, signed_by=None, **claims):
        """Answers like Discourse does after a successful login."""
        claims = {"nonce": self.session.get("nonce", ""), "external_id": "7", "username": "ada", **claims}
        sso = b64encode(urlencode(claims).encode()).decode()
        return self.request(sso=sso, sig=(signed_by or self.provider)._sign(sso))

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
        somebody_else = DiscourseConnect(url="https://forum.example", secret="guessed")

        with self.assertRaises(PermissionDenied):
            self.provider.verify(self.answer(signed_by=somebody_else))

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
        with self.assertRaises(ImproperlyConfigured):
            DiscourseConnect(url="https://forum.example", secret="")
