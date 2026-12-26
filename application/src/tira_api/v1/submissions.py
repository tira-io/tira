from django.db.models import QuerySet
from rest_framework.permissions import IsAuthenticated
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, SerializerMethodField
from rest_framework_json_api.views import ReadOnlyModelViewSet
from typing_extensions import override

from tira_app.model import Upload

from .._common.permissions import get_teams
from .._common.resource import ResourceSerializer, TaskResource
from .tasks import TaskSerializer

# Submissions are in several tables that all count from 1, so their ids start with a type, e.g. `upload-12`.
# These are the types and the columns of a run that refer to the tables.
SUBMISSION_COLUMNS = {"upload": "upload", "docker": "docker_software", "software": "software"}


class SubmissionSerializer(ResourceSerializer):
    id = SerializerMethodField()
    name = CharField(source="display_name")
    paper = CharField(source="paper_link")
    metadata = SerializerMethodField()
    team = CharField(source="vm_id")
    task = ResourceRelatedField(read_only=True)

    included_serializers = {"task": TaskSerializer}

    class Meta:
        model = Upload
        resource_name = "submissions"
        fields = ["id", "name", "description", "paper", "metadata", "team", "task"]

    def get_id(self, upload: Upload) -> str:
        return f"upload-{upload.pk}"

    def get_metadata(self, upload: Upload) -> dict[str, str] | None:
        return upload.get_upload_metadata()


class SubmissionView(TaskResource, ReadOnlyModelViewSet):
    """What the teams of a task submitted. A team only sees its own submissions, organizers see all of their task."""

    queryset = Upload.objects.filter(deleted=False).select_related("task__organizer").order_by("pk")
    serializer_class = SubmissionSerializer
    belongs_to = {"organizations": "task__organizer", "tasks": "task"}
    permission_classes = [IsAuthenticated]
    lookup_value_regex = "upload-[0-9]+"

    @override
    def _visible_to_non_organizers(self, submissions: QuerySet) -> QuerySet:
        # Non-organizers (and non-admins) can only see the submissions of their own teams
        return submissions.filter(vm__in=get_teams(self.request.user))

    @override
    def get_object(self) -> Upload:
        self.kwargs["pk"] = self.kwargs["pk"].removeprefix("upload-")
        return super().get_object()
