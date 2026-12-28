from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, URLField
from rest_framework_json_api.views import ModelViewSet

from tira_app.model import Organizer, Task

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly
from .._common.resource import Resource, ResourceSerializer
from .organizations import OrganizationSerializer


class TaskSerializer(ResourceSerializer):
    id = CharField(source="task_id", max_length=150)
    name = CharField(source="task_name", max_length=150)
    synopsis = CharField(source="task_description")
    website = URLField(source="web", max_length=150, required=False, allow_blank=True)
    organizer = ResourceRelatedField(queryset=Organizer.objects)

    included_serializers = {"organizer": OrganizationSerializer}

    class Meta:
        model = Task
        resource_name = "tasks"
        fields = ["id", "name", "synopsis", "website", "featured", "organizer"]


class TaskView(Resource, ModelViewSet):
    queryset = Task.objects.filter(is_deprecated=False).select_related("organizer").order_by("pk")
    serializer_class = TaskSerializer
    belongs_to = {"organizations": "organizer", "tasks": "pk"}
    permission_classes = [ReadOnly | IsAdmin | IsOrganizer]
    http_method_names = ["get", "head", "options", "post", "patch"]  # deleting a task would leave its runs behind
