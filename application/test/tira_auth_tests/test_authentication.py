from datetime import timedelta
from unittest.mock import Mock, patch

from django.apps import apps
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from tira_auth.authentication import TokenAuthentication, profile_cache_key
from tira_auth.models import Profile, Token, User, UserExternalID
from tira_auth.providers import LoginProvider

LOGIN_PROVIDERS = apps.get_app_config("tira_auth").login_providers


class TestTokenAuthentication(TestCase):
    def setUp(self):
        self.login = UserExternalID.objects.create(
            user=User.objects.create(), auth_provider="discourse", external_id="7"
        )
        self.profile = Profile("ada", groups=frozenset({"admins", "tira_org_webis"}))
        self.provider = Mock(spec=LoginProvider, profile_lifetime=60)
        self.provider.refetch.side_effect = lambda external_id: self.profile
        self.enterContext(patch.dict(LOGIN_PROVIDERS, {"discourse": self.provider}))

    def issue(self, valid_for=timedelta(days=1), **fields):
        return Token.issue(
            login=self.login, name="t", scopes=["*"], expires_at=timezone.now() + valid_for, **fields
        ).key

    def authenticate(self, key, keyword="Bearer"):
        request = RequestFactory().get("/", headers={"Authorization": f"{keyword} {key}"})
        return TokenAuthentication().authenticate(request)

    def test_a_login_has_the_current_profile(self):
        user, token = self.authenticate(self.issue())

        self.assertEqual((self.login.user, self.login), (user, token.login))
        self.assertEqual(self.profile, user.profile)

    def test_requests_without_a_bearer_token_are_anonymous(self):
        self.assertIsNone(TokenAuthentication().authenticate(RequestFactory().get("/")))
        self.assertIsNone(self.authenticate(self.issue(), keyword="Token"))

    def test_the_profile_is_cached(self):
        key = self.issue()
        self.authenticate(key)
        self.authenticate(key)
        self.provider.refetch.assert_called_once_with("7")

        cache.delete(profile_cache_key(self.login))
        self.authenticate(key)
        self.assertEqual(2, self.provider.refetch.call_count)

    def test_the_provider_decides_how_long_a_profile_is_cached(self):
        self.provider.profile_lifetime = 0
        key = self.issue()
        self.authenticate(key)
        self.authenticate(key)

        self.assertEqual(2, self.provider.refetch.call_count)

    def test_unknown_and_expired_tokens_are_rejected(self):
        for key in ["tira_guessed", self.issue(valid_for=timedelta(seconds=-1))]:
            with self.subTest(key), self.assertRaises(AuthenticationFailed):
                self.authenticate(key)

    def test_disabling_a_provider_disables_its_tokens(self):
        key = self.issue()

        with patch.dict(LOGIN_PROVIDERS, clear=True), self.assertRaises(AuthenticationFailed):
            self.authenticate(key)

    def test_an_api_key_only_has_granted_groups_that_its_owner_still_has(self):
        user, _ = self.authenticate(self.issue(groups=["tira_org_webis", "tira_org_left"]))

        self.assertEqual({"tira_org_webis"}, user.profile.groups)

    def test_an_api_key_without_groups_has_none(self):
        user, _ = self.authenticate(self.issue(groups=[]))

        self.assertEqual(frozenset(), user.profile.groups)

    def test_an_api_key_ignores_groups_other_than_teams_organizations_and_reviewers(self):
        self.profile = Profile(
            "ada", groups=frozenset({"admins", "staff", "tira_vm_a", "tira_org_webis", "tira_reviewer", "tira_other"})
        )
        old_key = self.issue(groups=["admins", "staff", "tira_other", "tira_vm_a", "tira_org_webis", "tira_reviewer"])

        user, _ = self.authenticate(old_key)

        self.assertEqual({"tira_vm_a", "tira_org_webis", "tira_reviewer"}, user.profile.groups)
        self.assertIn("admins", self.authenticate(self.issue())[0].profile.groups)  # logins are not restricted

    def test_without_a_profile_only_api_keys_work(self):
        self.profile = None

        user, _ = self.authenticate(self.issue(groups=["tira_org_webis"]))
        self.assertEqual({"tira_org_webis"}, user.profile.groups)
        with self.assertRaises(AuthenticationFailed):
            self.authenticate(self.issue())

    def test_a_wrong_configuration_stops_the_startup(self):
        without_secrets = {
            "class": "tira_auth.providers.DiscourseConnect",
            "settings": {"url": "https://forum.example", "secret": "", "webhook_secret": "", "api_key": ""},
        }

        with override_settings(LOGIN_PROVIDERS={"discourse": without_secrets}), self.assertRaises(ImproperlyConfigured):
            apps.get_app_config("tira_auth").ready()
