"""Finds out who sent a request, based on the token in its `Authorization: Bearer ...` header."""

from __future__ import annotations

from dataclasses import replace

from django.apps import apps
from django.core.cache import cache
from django.utils import timezone
from rest_framework import authentication
from rest_framework.exceptions import AuthenticationFailed

from .models import Profile, Token, User, UserExternalID, is_grantable_group


def profile_cache_key(login: UserExternalID) -> str:
    return f"tira_auth.profile.{login.pk}"


def get_profile(login: UserExternalID) -> Profile | None:
    provider = apps.get_app_config("tira_auth").login_providers[login.auth_provider]
    return cache.get_or_set(
        profile_cache_key(login), lambda: provider.refetch(login.external_id), provider.profile_lifetime
    )


class TokenAuthentication(authentication.TokenAuthentication):
    keyword = "Bearer"

    def authenticate_credentials(self, key: str) -> tuple[User, Token]:
        enabled_providers = apps.get_app_config("tira_auth").login_providers
        token = (
            Token.objects.select_related("login__user")
            .filter(hash=Token.digest(key), expires_at__gt=timezone.now())
            .filter(login__auth_provider__in=enabled_providers)  # disabling a provider disables its tokens
            .first()
        )
        if token is None:
            raise AuthenticationFailed("The token is invalid or has expired.")

        profile = get_profile(token.login)
        if token.groups is not None:  # an API key: never more than it was granted
            granted = frozenset(filter(is_grantable_group, token.groups))  # also for keys created before this rule
            profile = replace(profile, groups=granted & profile.groups) if profile else Profile(groups=granted)
        if profile is None:
            raise AuthenticationFailed("Please log in again.")

        user = token.login.user
        user.profile = profile
        return user, token
