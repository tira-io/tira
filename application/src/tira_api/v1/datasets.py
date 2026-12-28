from enum import StrEnum

from django.db.models import Q, QuerySet
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, SerializerMethodField
from rest_framework_json_api.views import ReadOnlyModelViewSet
from typing_extensions import override

from tira_app.model import Dataset

from .._common.permissions import ReadOnly, get_organizations, is_admin
from .._common.resource import Resource, ResourceSerializer
from .tasks import TaskSerializer


class Access(StrEnum):
    """Who may see a dataset and download its files. Admins and the organizers of its task always may."""

    HIDDEN = "hidden"  # nobody else knows that the dataset exists
    CONFIDENTIAL = "confidential"  # everyone sees the dataset, but nobody else can download its files
    PUBLIC = "public"  # everyone sees the dataset and can download all its files


class DatasetSerializer(ResourceSerializer):
    id = CharField(source="dataset_id")
    name = CharField(source="display_name")
    # TODO: migrate access into a column instead of the legacy columns
    access = SerializerMethodField(method_name="get_access")
    chatnoir_index = CharField(source="chatnoir_id")
    ir_datasets_ids = SerializerMethodField(method_name="get_ir_datasets_ids")
    task = ResourceRelatedField(source="default_task", read_only=True)

    included_serializers = {"task": TaskSerializer}

    class Meta:
        model = Dataset
        resource_name = "datasets"
        fields = ["id", "name", "description", "access", "chatnoir_index", "ir_datasets_ids", "task"]

    def get_access(self, dataset: Dataset) -> Access:
        if not dataset.is_visible_to_participants:
            return Access.HIDDEN
        return Access.CONFIDENTIAL if dataset.is_confidential else Access.PUBLIC

    def get_ir_datasets_ids(self, dataset: Dataset) -> list[str]:
        return [id for id in (dataset.ir_datasets_id, dataset.ir_datasets_id_2) if id]


class DatasetView(Resource, ReadOnlyModelViewSet):
    queryset = Dataset.objects.filter(is_deprecated=False).select_related("default_task__organizer").order_by("pk")
    serializer_class = DatasetSerializer
    belongs_to = {"organizations": "default_task__organizer", "tasks": "default_task", "datasets": "pk"}
    permission_classes = [ReadOnly]

    @override
    def get_queryset(self) -> QuerySet:
        datasets = super().get_queryset()
        if is_admin(self.request.user):
            return datasets
        is_organizer = Q(default_task__organizer__in=get_organizations(self.request.user))
        return datasets.filter(Q(is_visible_to_participants=True) | is_organizer)
