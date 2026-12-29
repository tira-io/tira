from datetime import datetime, timedelta

from django.db.models import QuerySet
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework_json_api.serializers import (
    CharField,
    ChoiceField,
    ListField,
    ModelSerializer,
    RegexField,
    SerializerMethodField,
)
from rest_framework_json_api.views import ModelViewSet

from tira_auth.models import Token

from .._common.resource import Resource

# What an API key can be allowed to do. Never add `ANY_SCOPE` or `tokens`: a stolen key could be used to create others
SCOPES = [
    "datasets:read",
    "organizations:read",
    "organizations:write",
    "tasks:read",
    "tasks:write",
    "users:read",
]
MAX_LIFETIME = timedelta(days=366)


class TokenSerializer(ModelSerializer):
    key = CharField(read_only=True)  # only known, and therefore only shown, right after the token was created
    scopes = ListField(child=ChoiceField(choices=SCOPES), allow_empty=False)
    # The key can only be used for these and what belongs to them. Without this field, it can be used for everything
    limited_to = ListField(
        child=RegexField(r"^(organizations|tasks|datasets)/[^/]+$"), allow_empty=False, required=False
    )

    # The groups of the owner that the key may use, as in `groups` of `/v1/user`. Logins have none (null): they use all
    groups = ListField(child=CharField(), required=False)
    current = SerializerMethodField(method_name="is_current")  # the token that sent this request, i.e. the own session

    class Meta:
        model = Token
        resource_name = "tokens"
        fields = ["name", "scopes", "groups", "limited_to", "current", "created_at", "expires_at", "key"]

    def is_current(self, token: Token) -> bool:
        return token.pk == self.context["request"].auth.pk

    def validate_groups(self, value: list[str]) -> list[str]:
        unknown = set(value) - self.context["request"].user.profile.groups
        if unknown:
            raise ValidationError(f"You do not belong to: {', '.join(sorted(unknown))}.")
        return sorted(set(value))

    def validate_expires_at(self, value: datetime) -> datetime:
        if not timezone.now() < value <= timezone.now() + MAX_LIFETIME:
            raise ValidationError("Choose a time in the future, but at most one year from now.")
        return value

    def create(self, validated_data: dict) -> Token:
        """An API key only gets the groups that its owner chose. It never gains any, but loses those its owner loses."""
        validated_data.setdefault("groups", [])
        return Token.issue(login=self.context["request"].auth.login, **validated_data)


class TokenView(Resource, ModelViewSet):
    """The logins and API keys of the user. API keys cannot use this, because they cannot have a scope for it."""

    queryset = Token.objects.order_by("pk")
    serializer_class = TokenSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "head", "options", "post", "delete"]

    def get_queryset(self) -> QuerySet:
        return super().get_queryset().filter(login__user=self.request.user, expires_at__gt=timezone.now())
