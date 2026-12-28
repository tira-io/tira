import logging

from django.urls import path
from rest_framework import pagination, status
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.serializers import CharField, ModelSerializer, SerializerMethodField
from rest_framework_json_api.views import ModelViewSet

from ... import model as modeldb
from ... import tira_model
from ._evaluations import EvaluationSerializer
from ._organizers import OrganizerSerializer

logger = logging.getLogger(__name__)


class DatasetNameOnlySerializer(ModelSerializer):
    id = CharField(source="dataset_id")

    class Meta:
        model = modeldb.Dataset
        fields = ["id", "display_name"]


class TaskSerializer(ModelSerializer):
    id = CharField(source="task_id")
    name = CharField(source="task_name")
    description = CharField(source="task_description")
    organizer = OrganizerSerializer()
    website = CharField(source="web")
    datasets = DatasetNameOnlySerializer(source="dataset_set", many=True, required=False, read_only=True)
    upload_form_fields = SerializerMethodField()

    def get_upload_form_fields(self, obj):
        return obj.get_upload_form_fields()

    class Meta:
        model = modeldb.Task
        fields = "__all__"


class RegistrationSerializer(ModelSerializer):

    class Meta:
        model = modeldb.Registration
        fields = "__all__"


class _TaskView(ModelViewSet):
    queryset = modeldb.Task.objects.filter(is_deprecated=False)
    serializer_class = TaskSerializer
    pagination_class = pagination.CursorPagination
    permission_classes = [IsAdminUser]  # TODO: set to something sensible
    lookup_field = "task_id"

    def destroy(self, request, *args, **kwargs):
        task = self.get_object()
        try:
            tira_model.delete_task(task.task_id)
        except tira_model.TaskHasActiveDatasetsError as e:
            logger.warning("Task deletion conflict for task_id=%s: %s", task.task_id, e)
            return Response(
                {"errors": [{"status": "409", "detail": "Task cannot be deleted while active datasets exist."}]},
                status=status.HTTP_409_CONFLICT
            )
        except tira_model.TaskDeletionError:
            logger.exception("Task deletion failed for task_id=%s", task.task_id)
            return Response(
                {"errors": [{"status": "400", "detail": "Task deletion failed due to an internal validation error."}]},
                status=status.HTTP_400_BAD_REQUEST
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class _EvaluationView(ModelViewSet):
    serializer_class = EvaluationSerializer
    pagination_class = pagination.CursorPagination
    permission_classes = [IsAdminUser]  # TODO: set to something sensible
    lookup_field = "task_id"

    def get_queryset(self):
        return modeldb.Evaluation.objects.filter(run__task=self.kwargs[self.lookup_field])


class _RegistrationView(ModelViewSet):
    serializer_class = RegistrationSerializer
    pagination_class = pagination.CursorPagination
    permission_classes = [IsAdminUser]  # TODO: set to something sensible
    lookup_field = "task_id"

    def get_queryset(self):
        return modeldb.Registration.objects.filter(registered_on_task=self.kwargs[self.lookup_field])


endpoints = [
    path("", _TaskView.as_view({"get": "list", "post": "create"})),
    path("<str:task_id>/", _TaskView.as_view({"get": "retrieve", "delete": "destroy"})),
    path("<str:task_id>/evaluations", _EvaluationView.as_view({"get": "list"})),
    path("<str:task_id>/registrations", _RegistrationView.as_view({"get": "list", "post": "create"})),
    # path("<str:task_id>/submissions", _SubmissionView.as_view({'get': 'list', 'post': 'create'})),
]
