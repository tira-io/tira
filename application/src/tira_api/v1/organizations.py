from rest_framework_json_api.exceptions import Conflict
from rest_framework_json_api.serializers import CharField, URLField
from rest_framework_json_api.views import ModelViewSet
from typing_extensions import override

from tira_app.model import Organizer

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly, UpdateOnly
from .._common.resource import Resource, ResourceSerializer


class OrganizationSerializer(ResourceSerializer):
    id = CharField(source="organizer_id", max_length=280)
    website = URLField(source="web", max_length=300)

    class Meta:
        model = Organizer
        resource_name = "organizations"
        fields = ["id", "name", "years", "website"]
        extra_kwargs = {"name": {"required": True}, "years": {"required": True}}


class OrganizationView(Resource, ModelViewSet):
    queryset = Organizer.objects.order_by("pk")
    serializer_class = OrganizationSerializer
    belongs_to = {"organizations": "pk"}
    permission_classes = [ReadOnly | IsAdmin | (UpdateOnly & IsOrganizer)]  # type: ignore[operator]

    @override
    def perform_destroy(self, organization: Organizer) -> None:
        if organization.task_set.exists():
            raise Conflict("This organization still has tasks.")
        organization.delete()
