from typing import Any

from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import CharField, SerializerMethodField, URLField
from rest_framework_json_api.views import ModelViewSet

from tira_app.model import Organizer, Task

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly
from .._common.resource import Resource, ResourceSerializer
from .organizations import OrganizationSerializer


def submission_form_of_task(task: Task) -> list[dict[str, Any]]:
    """The questions that a task asks about each submission. The answers are the `metadata` of the submission."""
    # TODO: migrate the form into this format
    return [
        {
            "name": field["name"],
            "label": field["display_name"],
            "type": field["type"],
            "required": field.get("required", True),
            "options": [{"id": option["id"], "label": option["display_value"]} for option in field.get("options", [])],
        }
        for field in task.get_upload_form_fields() or []
        if field["name"] not in ["run_id", "description"]  # legacy names of attributes that every submission has
    ]


class TaskSerializer(ResourceSerializer):
    id = CharField(source="task_id", max_length=150)
    name = CharField(source="task_name", max_length=150)
    synopsis = CharField(source="task_description")
    website = URLField(source="web", max_length=150, required=False, allow_blank=True)
    organizer = ResourceRelatedField(queryset=Organizer.objects)
    submission_form = SerializerMethodField()

    included_serializers = {"organizer": OrganizationSerializer}

    class Meta:
        model = Task
        resource_name = "tasks"
        fields = ["id", "name", "synopsis", "website", "featured", "submission_form", "organizer"]

    def get_submission_form(self, task: Task) -> list[dict]:
        return submission_form_of_task(task)


class TaskView(Resource, ModelViewSet):
    queryset = Task.objects.filter(is_deprecated=False).select_related("organizer").order_by("pk")
    serializer_class = TaskSerializer
    belongs_to = {"organizations": "organizer", "tasks": "pk"}
    permission_classes = [ReadOnly | IsAdmin | IsOrganizer]
    http_method_names = ["get", "head", "options", "post", "patch"]  # deleting a task would leave its runs behind
