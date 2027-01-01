from django.db.models import QuerySet
from rest_framework_json_api.serializers import CharField
from rest_framework_json_api.views import ModelViewSet

from tira_app.model import Registration

from .._common.permissions import IsAdmin, IsTeamMember, ReadOnly, UpdateOnly, get_teams, is_admin
from .._common.resource import Resource, ResourceSerializer


class RegistrationSerializer(ResourceSerializer):
    id = CharField(source="team_name", read_only=True)  # the team name that the team chose when it registered
    participation = CharField(source="participates_for", allow_blank=True, allow_null=True)
    members = CharField(source="team_members", allow_blank=True, allow_null=True)  # one per line

    class Meta:
        model = Registration
        resource_name = "registrations"
        fields = [
            "id",
            "display_name",
            "email",
            "affiliation",
            "country",
            "employment",
            "participation",
            "members",
            "instructor_name",
            "instructor_email",
            "questions",
        ]
        # Only students and course participants have an instructor, and the questions are optional
        extra_kwargs = {field: {"allow_blank": True} for field in ["instructor_name", "instructor_email", "questions"]}


class RegistrationView(Resource, ModelViewSet):
    """The details that a team gave when it registered. Its members can read and change them."""

    queryset = Registration.objects.order_by("pk")
    serializer_class = RegistrationSerializer
    belongs_to = {"tasks": "registered_on_task"}
    http_method_names = ["get", "patch", "head", "options"]
    permission_classes = [IsAdmin | (IsTeamMember & (ReadOnly | UpdateOnly))]  # type: ignore[operator]

    def get_queryset(self) -> QuerySet:
        rows = super().get_queryset()
        return rows if is_admin(self.request.user) else rows.filter(team_name__in=get_teams(self.request.user))
