import re

from django.db import transaction
from django.db.models import QuerySet
from django_filters import FilterSet
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.serializers import BaseSerializer
from rest_framework.viewsets import GenericViewSet
from rest_framework_json_api.django_filters import DjangoFilterBackend
from rest_framework_json_api.exceptions import Conflict, exception_handler
from rest_framework_json_api.pagination import JsonApiLimitOffsetPagination
from rest_framework_json_api.parsers import JSONParser
from rest_framework_json_api.renderers import JSONRenderer
from rest_framework_json_api.serializers import ModelSerializer

from tira_auth.authentication import TokenAuthentication

from .permissions import HasScope, IsAdmin


class Pagination(JsonApiLimitOffsetPagination):
    default_limit = 50


class FilterBackend(DjangoFilterBackend):
    """All fields that a resource shows and its table contains are filters, e.g. `filter[name]=...`."""

    def get_filterset_class(self, view: GenericViewSet, queryset: QuerySet | None = None) -> type[FilterSet]:
        columns = {column.name: column for column in view.queryset.model._meta.fields}
        filters = {
            name: FilterSet.filter_for_field(columns[field.source], field.source)
            for name, field in view.get_serializer().fields.items()
            if field.source in columns
        }
        return type("ResourceFilterSet", (FilterSet,), filters)


class ResourceSerializer(ModelSerializer):
    def validate_id(self, value: str) -> str:
        """Only for resources whose id is a name that clients choose, e.g. `webis`. Other ids are generated."""
        if self.instance is None:
            if not re.fullmatch(r"\w[\w.-]*", value):  # used in URLs and paths, so never `..` or `a/b`
                raise ValidationError("Use letters, digits, `_`, `-` and `.`, but do not start with `-` or `.`.")
            if self.Meta.model.objects.filter(pk=value).exists():
                raise Conflict("This id is already taken.")
        return value


class Resource(GenericViewSet):
    """
    What all resources of the v1 API have in common: they follow JSON:API and accept our tokens.

    These settings are not global because the legacy API needs others.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes: list = [IsAdmin]  # unless a resource allows more
    parser_classes = [JSONParser]
    renderer_classes = [JSONRenderer]
    filter_backends = [FilterBackend]
    pagination_class = Pagination
    lookup_value_regex = "[^/]+"  # ids may contain dots

    def get_permissions(self) -> list[BasePermission]:
        return [HasScope(), *super().get_permissions()]

    @transaction.atomic
    def _save(self, serializer: BaseSerializer) -> None:
        """Checks the permissions for the result too, e.g. nobody can give a task to an organization of others."""
        self.check_object_permissions(self.request, serializer.save())

    perform_create = perform_update = _save

    def get_exception_handler(self):
        return exception_handler
