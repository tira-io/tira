"""Who somebody is: users, the tokens they authenticate with, and what their login provider says about them."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser, PermissionsMixin
from django.db import models


def is_grantable_group(group: str) -> bool:
    """The only groups an API key can carry: teams, organizations, and the reviewers."""
    return group == "tira_reviewer" or group.startswith(("tira_vm_", "tira_org_"))


@dataclass(frozen=True)
class Profile:
    """What a login provider says about a user. It is cached, but never stored with the user."""

    username: str = ""
    name: str = ""
    avatar: str = ""
    groups: frozenset[str] = frozenset()


class User(AbstractBaseUser, PermissionsMixin):
    """Somebody TIRA knows. Deliberately only an id: how they log in is in UserExternalID, the rest in the profile."""

    # Django's fields for local passwords and permissions are not used: remove their columns
    password = last_login = is_superuser = groups = user_permissions = None

    USERNAME_FIELD = "id"
    profile = Profile()  # replaced on every request, see TokenAuthentication


class UserExternalID(models.Model):
    """
    Maps an external identity (provider plus the id there, e.g. a Discourse user id) to an internal `User`. Users can
    **only** log in through an external provider: Discourse Connect or OIDC.

    Modelled after the `user_external_ids` table in Synapse.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="external_ids")
    auth_provider = models.SlugField()
    external_id = models.CharField(max_length=255)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["auth_provider", "external_id"], name="one_user_per_account")]

    def __str__(self) -> str:
        return f"{self.auth_provider}:{self.external_id}"


class Guest(AnonymousUser):
    """Somebody without a token."""

    profile = Profile()


class Token(models.Model):
    """A login or an API key. Only the hash is stored, so a leaked database does not leak any token.

    It belongs to the account it was created with, because the groups of that account decide what it may do.
    """

    ANY_SCOPE = "*"  # for logins: the token may do whatever its user may do

    login = models.ForeignKey(UserExternalID, on_delete=models.CASCADE, related_name="tokens")
    name = models.CharField(max_length=100)
    hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField()
    groups = models.JSONField(null=True)  # API keys: the granted groups; logins: None, the profile decides
    limited_to = models.JSONField(null=True)  # API keys: e.g. `["tasks/touche"]`; None: usable for everything
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    @staticmethod
    def digest(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def issue(cls, **fields) -> Token:
        """Creates a token. Its `key` is only available on the returned object, never again."""
        key = f"tira_{secrets.token_urlsafe(32)}"
        token = cls.objects.create(hash=cls.digest(key), **fields)
        token.key = key
        return token
