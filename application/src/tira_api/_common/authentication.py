from dataclasses import replace

from tira_auth.authentication import TokenAuthentication as BaseTokenAuthentication
from tira_auth.models import Token, User

from .permissions import is_grantable_group


class TokenAuthentication(BaseTokenAuthentication):
    """An API key only has the groups that it can carry, whatever was stored for it (e.g., `admins` never counts)."""

    def authenticate_credentials(self, key: str) -> tuple[User, Token]:
        user, token = super().authenticate_credentials(key)
        if token.groups is not None:
            user.profile = replace(user.profile, groups=frozenset(filter(is_grantable_group, user.profile.groups)))
        return user, token
