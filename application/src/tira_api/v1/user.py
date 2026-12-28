from rest_framework.mixins import RetrieveModelMixin
from rest_framework.permissions import IsAuthenticated
from rest_framework_json_api.serializers import CharField, ModelSerializer, SerializerMethodField
from typing_extensions import override

from tira_auth.models import User

from .._common.permissions import get_organizations, get_teams, is_admin
from .._common.resource import Resource


class UserSerializer(ModelSerializer):
    username = CharField(source="profile.username")
    name = CharField(source="profile.name")
    avatar = CharField(source="profile.avatar")
    admin = SerializerMethodField(method_name="is_admin")
    organizations = SerializerMethodField(method_name="get_organizations")
    teams = SerializerMethodField(method_name="get_teams")

    class Meta:
        model = User
        resource_name = "users"
        fields = ["username", "name", "avatar", "admin", "organizations", "teams"]

    def is_admin(self, user: User) -> bool:
        return is_admin(user)

    def get_organizations(self, user: User) -> list[str]:
        return sorted(get_organizations(user))

    def get_teams(self, user: User) -> list[str]:
        return sorted(get_teams(user))


class UserView(Resource, RetrieveModelMixin):
    """The user who sent the request."""

    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_object(self) -> User:
        return self.request.user
