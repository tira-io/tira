import json

from django.db.models import QuerySet
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, DictField, SerializerMethodField, URLField
from rest_framework_json_api.views import ModelViewSet
from typing_extensions import override

from tira_app.model import Task, Upload, VirtualMachine, normalize_upload_metadata

from .._common.permissions import get_teams
from .._common.resource import ResourceSerializer, TaskResource
from .tasks import TaskSerializer, submission_form_of_task

# Submissions are in several tables that all count from 1, so their ids start with a type, e.g. `upload-12`.
# These are the types and the columns of a run that refer to the tables.
SUBMISSION_COLUMNS = {"upload": "upload", "docker": "docker_software", "software": "software"}


def check_may_upload(team: str, task: Task) -> None:
    """Asserts that the task accepts uploads and the team is registered for it. Raises PermissionDenied otherwise."""
    tabs = task.get_submission_tabs()  # the ways to submit that the organizers chose, or None if they did not choose
    if tabs and not {"upload-submission", "upload-submission-simplified"}.intersection(tabs):
        raise PermissionDenied("This task does not accept uploads.")
    is_registered = team in task.allowed_task_teams.split() or task.registration_set.filter(pk=team).exists()
    if (task.require_registration or task.restrict_groups) and not is_registered:
        raise PermissionDenied("This team is not registered for the task.")


class MetadataField(DictField):
    """The answers to the questions that a task asks about each submission. The table stores them as text."""

    child = CharField(allow_blank=True)

    @override
    def to_representation(self, text: str) -> dict[str, str] | None:
        return normalize_upload_metadata(text)


class SubmissionSerializer(ResourceSerializer):
    id = SerializerMethodField()
    name = CharField(source="display_name")
    description = CharField(default="", allow_blank=True)
    paper = URLField(source="paper_link", default="", allow_blank=True)
    metadata = MetadataField(source="upload_metadata", default=dict)
    team = CharField(source="vm_id")
    task = ResourceRelatedField(read_only=True)

    included_serializers = {"task": TaskSerializer}

    class Meta:
        model = Upload
        resource_name = "submissions"
        fields = ["id", "name", "description", "paper", "metadata", "team", "task"]

    def get_id(self, upload: Upload) -> str:
        return f"upload-{upload.pk}"

    def validate_team(self, team: str) -> str:
        if team not in get_teams(self.context["request"].user):
            raise PermissionDenied("You are not a member of this team.")
        task = self.context["view"].task
        check_may_upload(team, task)
        return team

    def validate_metadata(self, metadata: dict[str, str]) -> str | None:
        questions = {question["name"]: question for question in submission_form_of_task(self.context["view"].task)}
        errors = [f"The task does not ask for `{name}`." for name in metadata if name not in questions]
        for name, question in questions.items():
            answer = metadata.get(name)
            options = [option["id"] for option in question["options"]]
            if not answer and question["required"]:
                errors.append(f"The task requires `{name}`.")
            elif answer and options and answer not in options:
                errors.append(f"`{name}` must be one of: {', '.join(options)}.")
        if errors:
            raise ValidationError(errors)
        return json.dumps(metadata) if metadata else None

    @override
    def create(self, validated_data: dict) -> Upload:
        # The table of teams. Teams that were created at the login provider are not in it yet
        VirtualMachine.objects.get_or_create(pk=validated_data["vm_id"])
        return super().create(validated_data)


class SubmissionView(TaskResource, ModelViewSet):
    """What the teams of a task submitted. A team only sees its own submissions, organizers see all of their task."""

    queryset = Upload.objects.filter(deleted=False).select_related("task__organizer").order_by("pk")
    serializer_class = SubmissionSerializer
    belongs_to = {"organizations": "task__organizer", "tasks": "task"}
    permission_classes = [IsAuthenticated]
    lookup_value_regex = "upload-[0-9]+"
    http_method_names = ["get", "head", "options", "post"]

    @override
    def _visible_to_non_organizers(self, submissions: QuerySet) -> QuerySet:
        # Non-organizers (and non-admins) can only see the submissions of their own teams
        return submissions.filter(vm__in=get_teams(self.request.user))

    @override
    def get_object(self) -> Upload:
        self.kwargs["pk"] = self.kwargs["pk"].removeprefix("upload-")
        return super().get_object()
