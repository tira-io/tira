"""Helpers to call the legacy API with tokens, as the CLI does."""

import os
from datetime import timedelta
from unittest.mock import Mock, patch

from django.apps import apps
from django.test import Client, TestCase
from django.utils import timezone

from tira_api._common.permissions import is_grantable_group
from tira_api.v1.tokens import SCOPES
from tira_auth.models import Profile, Token, User, UserExternalID
from tira_auth.providers import LoginProvider

SECRET = "the-secret-of-disraptor"


class LegacyTokenTestCase(TestCase):
    """Creates logins and keys of users with certain groups. Their external id is `username|group;group`."""

    def setUp(self):
        provider = Mock(spec=LoginProvider, profile_lifetime=0)

        def refetch(external_id):
            username, groups = external_id.split("|")
            return Profile(username=username, groups=frozenset(filter(None, groups.split(";"))))

        provider.refetch.side_effect = refetch
        self.enterContext(patch.dict(apps.get_app_config("tira_auth").login_providers, {"test": provider}))
        self.client = Client(enforce_csrf_checks=True, raise_request_exception=False)

    def use_secret(self):
        """As in production: the views only trust requests that know the secret of Disraptor."""
        self.enterContext(patch.dict(os.environ, {"DISRAPTOR_APP_SECRET_KEY": SECRET}))

    def login(self, groups=(), username="jane"):
        return UserExternalID.objects.get_or_create(
            auth_provider="test",
            external_id=f"{username}|{';'.join(groups)}",
            defaults={"user": User.objects.create},
        )[0]

    def token(
        self, groups=(), username="jane", key=False, key_groups=None, scopes=None, limited_to=None, valid_for=None
    ):
        """A login, or an API key with all scopes and all grantable groups of its owner unless chosen otherwise."""
        is_key = key or key_groups is not None or scopes is not None or limited_to is not None
        return Token.issue(
            login=self.login(groups, username),
            name="t",
            scopes=(list(SCOPES) if scopes is None else scopes) if is_key else [Token.ANY_SCOPE],
            groups=(
                ([g for g in groups if is_grantable_group(g)] if key_groups is None else key_groups) if is_key else None
            ),
            limited_to=limited_to,
            expires_at=timezone.now() + (valid_for or timedelta(days=1)),
        )

    def send(self, method, path, token=None, headers=None, **extra):
        headers = dict(headers or {})
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return self.client.generic(method, path, headers=headers, **extra)
