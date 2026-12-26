from enum import StrEnum

from django.db.models import Q, QuerySet
from django.http import FileResponse
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, SerializerMethodField
from rest_framework_json_api.views import ReadOnlyModelViewSet
from typing_extensions import override

from tira_app.data.s3 import S3Database, upload_run_as_mirrored_resource
from tira_app.model import Run, Upload

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly, get_teams
from .._common.resource import ResourceSerializer, TaskResource
from .datasets import DatasetSerializer
from .submissions import SUBMISSION_COLUMNS


class Access(StrEnum):
    """Who may download the files of a run. Admins and the organizers of its task always may."""

    ORGANIZERS = "organizers"  # nobody else, but the team sees that the run exists
    TEAM = "team"  # the team that submitted the run
    PUBLIC = "public"  # everyone, and everyone sees the run


def _access_of_run(run: Run) -> Access:
    # TODO: migrate access into a column instead of the legacy columns of the review
    review = getattr(run, "review", None)
    if review is None or review.blinded:
        return Access.ORGANIZERS
    return Access.PUBLIC if review.published else Access.TEAM


class HasReleasedFiles(BasePermission):
    """Runs whose files are not only for organizers. Others only find public runs and those of their own team."""

    @override
    def has_object_permission(self, request: Request, view: "RunView", run: Run) -> bool:
        return _access_of_run(run) != Access.ORGANIZERS


class SubmissionField(ResourceRelatedField):
    """Only the id of the submission. Including it in the response would reveal private submissions of public runs."""

    @override
    def to_representation(self, run: Run) -> dict[str, str]:
        ids = {type: getattr(run, f"{column}_id") for type, column in SUBMISSION_COLUMNS.items()}
        return {"type": "submissions", "id": next(f"{type}-{id}" for type, id in ids.items() if id)}


class RunSerializer(ResourceSerializer):
    id = CharField(source="run_id")
    team = CharField(source="team_id")
    system = SerializerMethodField()
    access = SerializerMethodField()
    dataset = ResourceRelatedField(source="input_dataset", read_only=True)
    submission = SubmissionField(source="*", model=Upload, read_only=True)

    included_serializers = {"dataset": DatasetSerializer}

    class Meta:
        model = Run
        resource_name = "runs"
        fields = ["id", "team", "system", "access", "dataset", "submission"]

    def get_system(self, run: Run) -> str:
        """The name of the submission. Software from the time of virtual machines only has an id."""
        return run.software.software_id if run.software else (run.docker_software or run.upload).display_name

    def get_access(self, run: Run) -> Access:
        return _access_of_run(run)


class RunView(TaskResource, ReadOnlyModelViewSet):
    """The outputs of submissions, each on one dataset. Teams see their own runs, and everyone sees the public ones."""

    queryset = (
        Run.objects.filter(deleted=False, input_dataset__is_deprecated=False)
        .exclude(upload=None, docker_software=None, software=None)  # evaluations, which are stored as runs too
        .select_related("upload", "docker_software", "software", "review", "input_dataset__default_task")
        .order_by("pk")
    )
    serializer_class = RunSerializer
    belongs_to = {"organizations": "task__organizer", "tasks": "task", "datasets": "input_dataset"}
    permission_classes = [ReadOnly]
    path_to_run = ""  # for evaluations, the submission is found through the run that they evaluate

    @override
    def get_queryset(self) -> QuerySet:
        rows = super().get_queryset()
        if "submission" in self.kwargs:
            type, id = self.kwargs["submission"].split("-")
            return rows.filter(**{f"{self.path_to_run}{SUBMISSION_COLUMNS[type]}__pk": id})
        return rows

    @override
    def _visible_to_non_organizers(self, runs: QuerySet) -> QuerySet:
        # Non-organizers (and non-admins) can only see public, unblinded runs, and their own. Never on hidden datasets
        teams = get_teams(self.request.user)
        is_own = Q(upload__vm__in=teams) | Q(docker_software__vm__in=teams) | Q(software__vm__in=teams)
        is_public = Q(review__published=True, review__blinded=False)
        return runs.filter(is_own | is_public, input_dataset__is_visible_to_participants=True)

    @action(detail=True, permission_classes=[IsAdmin | IsOrganizer | HasReleasedFiles])
    def files(self, request: Request, **kwargs: str) -> FileResponse:
        run = self.get_object()
        try:
            resource = run.mirrored_resource or upload_run_as_mirrored_resource(run)
        except FileNotFoundError:
            raise NotFound("The files of this run no longer exist.")
        return FileResponse(S3Database().read_mirrored_resource(resource), filename=f"{run.pk}.zip", as_attachment=True)
