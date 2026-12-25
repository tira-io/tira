from rest_framework.mixins import UpdateModelMixin
from rest_framework_json_api.serializers import ModelSerializer, URLField
from rest_framework_json_api.views import ReadOnlyModelViewSet

from tira_app.model import Organizer

from .._common.permissions import IsAdmin, IsOrganizer, ReadOnly
from .._common.resource import Resource


class OrganizationSerializer(ModelSerializer):
    website = URLField(source="web", max_length=300)

    class Meta:
        model = Organizer
        resource_name = "organizations"
        fields = ["name", "years", "website"]


class OrganizationView(Resource, UpdateModelMixin, ReadOnlyModelViewSet):
    queryset = Organizer.objects.order_by("pk")
    serializer_class = OrganizationSerializer
    permission_classes = [ReadOnly | IsAdmin | IsOrganizer]
    filterset_fields = ["name"]
