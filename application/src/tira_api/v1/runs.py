import shutil
import zipfile
import zlib
from enum import StrEnum
from pathlib import Path

from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import FileField, Serializer
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, SerializerMethodField
from rest_framework_json_api.views import ReadOnlyModelViewSet
from tira.check_format import FormatMsgType, check_format
from tira.io_utils import get_tira_id
from typing_extensions import override

from tira_app.data.s3 import S3Database, upload_run_as_mirrored_resource
from tira_app.evaluation import enqueue_evaluation
from tira_app.model import Dataset, Review, Run, Upload

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly, get_teams
from .._common.resource import ResourceSerializer, TaskResource
from .datasets import DatasetSerializer
from .submissions import SUBMISSION_COLUMNS, check_may_upload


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


class RunUploadSerializer(Serializer):
    """The form that uploads a run. It is not JSON:API, because JSON cannot contain files."""

    dataset = CharField()
    file = FileField()

    def validate_dataset(self, id: str) -> Dataset:
        view: RunView = self.context["view"]
        dataset = Dataset.objects.filter(pk=id, default_task=view.task, is_deprecated=False).first()
        if dataset is None or not (dataset.is_visible_to_participants or view.sees_all_subresources):
            raise ValidationError("This task has no such dataset.")
        if not dataset.get_format():
            raise ValidationError("This dataset does not accept uploads.")
        return dataset

    @override
    def create(self, validated_data: dict) -> Run:
        dataset = validated_data["dataset"]
        run = Run.objects.create(
            run_id=get_tira_id(), upload=validated_data["upload"], task=validated_data["task"], input_dataset=dataset
        )
        Review.objects.create(
            run=run, reviewer_id="tira", review_date=timezone.now(), blinded=not dataset.auto_unblind_runs
        )
        return run


def _unpack(file: UploadedFile, directory: Path, default_name: str) -> None:
    """An upload is a ZIP or a single file, whose name does not matter."""
    if not zipfile.is_zipfile(file):
        FileSystemStorage(location=directory).save(default_name, file)
        return
    try:
        zipfile.ZipFile(file).extractall(directory)
    except (zipfile.BadZipFile, zlib.error, RuntimeError):  # damaged or encrypted
        raise ValidationError({"file": ["The ZIP cannot be read."]})


def _store_files(run: Run, file: UploadedFile) -> None:
    """Stores the files of a run, or nothing at all if they do not have the format that the dataset requires."""
    directory, dataset = run.get_path_in_file_system(), run.input_dataset
    try:
        _unpack(file, directory, dataset.default_upload_name)
        result, message = check_format(directory, dataset.get_format(), dataset.get_format_configuration())
        if result != FormatMsgType.OK:
            raise ValidationError({"file": [message]})
        upload_run_as_mirrored_resource(run)
    except Exception:
        shutil.rmtree(directory.parent, ignore_errors=True)
        raise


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
    permission_classes = [ReadOnly | IsAuthenticated]
    http_method_names = ["get", "head", "options", "post"]
    parser_classes = [MultiPartParser]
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

    @override
    @transaction.atomic
    def create(self, request: Request, **kwargs: str) -> Response:
        """Uploads a run, only below its submission."""
        type, _, id = kwargs.get("submission", "").partition("-")
        if type != "upload":
            raise MethodNotAllowed(request.method)
        teams = get_teams(request.user)
        uploads = Upload.objects.filter(task=self.task, deleted=False)
        upload = get_object_or_404(uploads if self.sees_all_subresources else uploads.filter(vm__in=teams), pk=id)
        if upload.vm_id not in teams:
            raise PermissionDenied("Only the team of a submission can upload its runs.")
        check_may_upload(upload.vm_id, self.task)

        form = RunUploadSerializer(data=request.data, context=self.get_serializer_context())
        form.is_valid(raise_exception=True)
        self._save(form, task=self.task, upload=upload)
        _store_files(form.instance, form.validated_data["file"])
        # Start the evaluation when the run is stored; the run is valid without scores
        transaction.on_commit(lambda: enqueue_evaluation(form.instance), robust=True)
        return Response(self.get_serializer(form.instance).data, status=201)
