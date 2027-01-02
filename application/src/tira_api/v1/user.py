from rest_framework.mixins import RetrieveModelMixin
from rest_framework.permissions import IsAuthenticated
from rest_framework_json_api.serializers import CharField, ModelSerializer, SerializerMethodField

from tira_auth.models import User

from .._common.permissions import get_organizations, get_teams, is_admin, is_grantable_group
from .._common.resource import Resource


class UserSerializer(ModelSerializer):
    username = CharField(source="profile.username")
    name = CharField(source="profile.name")
    avatar = CharField(source="profile.avatar")
    admin = SerializerMethodField(method_name="is_admin")
    organizations = SerializerMethodField(method_name="get_organizations")
    teams = SerializerMethodField(method_name="get_teams")
    groups = SerializerMethodField(method_name="get_groups")

    class Meta:
        model = User
        resource_name = "users"
        fields = ["username", "name", "avatar", "admin", "organizations", "teams", "groups"]

    def is_admin(self, user: User) -> bool:
        return is_admin(user)

    def get_organizations(self, user: User) -> list[str]:
        return sorted(get_organizations(user))

    def get_teams(self, user: User) -> list[str]:
        return sorted(get_teams(user))

    def get_groups(self, user: User) -> list[str]:
        """The values that `groups` of an API key accepts."""
        return sorted(filter(is_grantable_group, user.profile.groups))


class UserView(Resource, RetrieveModelMixin):
    """The user who sent the request."""

    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self) -> User:
        return self.request.user
