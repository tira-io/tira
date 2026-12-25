from django.db.models import Count, OuterRef, QuerySet, Subquery
from django.db.models.functions import Coalesce
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, IntegerField, URLField
from rest_framework_json_api.views import ModelViewSet

from tira_app.model import Dataset, DockerSoftware, Organizer, Software, Task, Upload

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly
from .._common.resource import Resource, ResourceSerializer
from .organizations import OrganizationSerializer


class TaskSerializer(ResourceSerializer):
    id = CharField(source="task_id", max_length=150)
    name = CharField(source="task_name", max_length=150)
    synopsis = CharField(source="task_description")
    website = URLField(source="web", max_length=150, required=False, allow_blank=True)
    organizer = ResourceRelatedField(queryset=Organizer.objects)
    dataset_count = IntegerField(read_only=True, default=0)
    submission_count = IntegerField(read_only=True, default=0)

    included_serializers = {"organizer": OrganizationSerializer}

    class Meta:
        model = Task
        resource_name = "tasks"
        fields = [
            "id",
            "name",
            "synopsis",
            "website",
            "featured",
            "is_ir_task",
            "organizer",
            "dataset_count",
            "submission_count",
        ]


def _count(rows: QuerySet, task_field: str = "task") -> Coalesce:
    """How many of these rows belong to a task. Joining all of them at once instead would multiply the rows."""
    of_task = rows.filter(**{task_field: OuterRef("pk")}).order_by().values(task_field)
    return Coalesce(Subquery(of_task.annotate(count=Count("pk")).values("count")), 0)


class TaskView(Resource, ModelViewSet):
    queryset = (
        Task.objects.select_related("organizer")
        .annotate(
            dataset_count=_count(
                Dataset.objects.filter(is_deprecated=False, is_visible_to_participants=True), "default_task"
            ),
            submission_count=_count(Software.objects.filter(deleted=False))
            + _count(DockerSoftware.objects.filter(deleted=False))
            + _count(Upload.objects.filter(deleted=False)),
        )
        .order_by("pk")
    )
    serializer_class = TaskSerializer
    permission_classes = [ReadOnly | IsAdmin | IsOrganizer]
    http_method_names = ["get", "head", "options", "post", "patch"]  # deleting a task would leave its runs behind
