from datetime import timedelta
from unittest.mock import Mock, patch

from django.apps import apps
from django.test import TestCase
from django.utils import timezone

from tira_auth.models import Profile, Token, User, UserExternalID
from tira_auth.providers import LoginProvider


class ApiTestCase(TestCase):
    """Sends requests to the v1 API as users with certain groups."""

    def setUp(self):
        provider = Mock(spec=LoginProvider, profile_lifetime=0)
        provider.refetch.side_effect = lambda groups: Profile(
            username="jane",
            name="Jane Doe",
            avatar="https://a.example/jane.png",
            groups=frozenset(groups.split(",")),
        )
        self.enterContext(patch.dict(apps.get_app_config("tira_auth").login_providers, {"test": provider}))

    def token(self, *groups, scopes=("*",)):
        """Returns the token of a user with these groups. Their external id contains the groups."""
        login, _ = UserExternalID.objects.get_or_create(
            auth_provider="test", external_id=",".join(groups), defaults={"user": User.objects.create}
        )
        expires_at = timezone.now() + timedelta(days=1)
        return Token.issue(login=login, name="t", scopes=list(scopes), expires_at=expires_at).key

    def send(self, method, url, token=None, data=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.generic(
            method,
            f"/api/v1/{url}",
            self.client._encode_json({"data": data}, "application/json") if data else "",
            content_type="application/vnd.api+json",
            headers=headers,
        )
