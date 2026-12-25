"""
The building blocks for permissions. Each resource combines them, e.g. `ReadOnly | IsAdmin | IsOrganizer`.

They only see the groups in the profile of a user. What a group means is decided here and nowhere else.
"""

from django.db.models import Model
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from tira_auth.models import Guest, User

_ADMIN_GROUPS = {"admins", "tira_reviewer"}
_ORGANIZATION_PREFIX = "tira_org_"


def get_organizations(user: User | Guest) -> set[str]:
    """The ids of the organizations that a user belongs to."""
    return {
        group.removeprefix(_ORGANIZATION_PREFIX)
        for group in user.profile.groups
        if group.startswith(_ORGANIZATION_PREFIX)
    }


def is_admin(user: User | Guest) -> bool:
    return not _ADMIN_GROUPS.isdisjoint(user.profile.groups)


class ReadOnly(BasePermission):
    def has_permission(self, request: Request, view: APIView) -> bool:
        return request.method in SAFE_METHODS


class UpdateOnly(BasePermission):
    """For combinations: `UpdateOnly & IsOrganizer` lets organizers change something, but not create or delete it."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return request.method == "PATCH"


class IsAdmin(BasePermission):
    def has_permission(self, request: Request, view: APIView) -> bool:
        return is_admin(request.user)


class IsOrganizer(BasePermission):
    """Members of the organization that an object belongs to. The object needs an `organizer_id`."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return bool(get_organizations(request.user))

    def has_object_permission(self, request: Request, view: APIView, obj: Model) -> bool:
        return obj.organizer_id in get_organizations(request.user)


class HasScope(BasePermission):
    """Restricts tokens to their scopes, e.g. `tasks:read`. The token of a login has the scope `*`: everything."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        if request.auth is None:
            return True  # a guest; the other permissions decide
        access = "read" if request.method in SAFE_METHODS else "write"
        return not {"*", f"{view.serializer_class.Meta.resource_name}:{access}"}.isdisjoint(request.auth.scopes)
