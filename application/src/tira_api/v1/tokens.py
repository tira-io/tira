from datetime import datetime, timedelta

from django.db.models import QuerySet
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework_json_api.serializers import CharField, ChoiceField, ListField, ModelSerializer, RegexField
from rest_framework_json_api.views import ModelViewSet
from typing_extensions import override

from tira_auth.models import Token

from .._common.resource import Resource

# What an API key can be allowed to do. Never add `ANY_SCOPE` or `"tokens"`: a stolen key could be used to create others
SCOPES = [
    "datasets:read",
    "evaluations:read",
    "organizations:read",
    "organizations:write",
    "runs:read",
    "runs:write",
    "submissions:read",
    "submissions:write",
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

    class Meta:
        model = Token
        resource_name = "tokens"
        fields = ["name", "scopes", "limited_to", "created_at", "expires_at", "key"]

    def validate_expires_at(self, value: datetime) -> datetime:
        if not timezone.now() < value <= timezone.now() + MAX_LIFETIME:
            raise ValidationError("Choose a time in the future, but at most one year from now.")
        return value

    @override
    def create(self, validated_data: dict) -> Token:
        """An API key gets the current groups of its owner. It never gains any, but loses those its owner loses."""
        request = self.context["request"]
        return Token.issue(login=request.auth.login, groups=sorted(request.user.profile.groups), **validated_data)


class TokenView(Resource, ModelViewSet):
    """The logins and API keys of the user. API keys cannot use this, because they cannot have a scope for it."""

    queryset = Token.objects.order_by("pk")
    serializer_class = TokenSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "head", "options", "post", "delete"]

    @override
    def get_queryset(self) -> QuerySet:
        return super().get_queryset().filter(login__user=self.request.user, expires_at__gt=timezone.now())
