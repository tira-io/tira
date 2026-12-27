import logging
import re
from uuid import uuid4

from django.db import transaction
from django.db.models import Field, JSONField, Model, Q, QuerySet
from django.shortcuts import get_object_or_404
from django.utils.functional import cached_property
from django_filters import CharFilter, Filter, FilterSet
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer
from rest_framework.viewsets import GenericViewSet
from rest_framework_json_api.django_filters import DjangoFilterBackend
from rest_framework_json_api.exceptions import Conflict, exception_handler
from rest_framework_json_api.pagination import JsonApiLimitOffsetPagination
from rest_framework_json_api.parsers import JSONParser
from rest_framework_json_api.renderers import JSONRenderer
from rest_framework_json_api.serializers import ModelSerializer
from typing_extensions import override

from tira_app.model import Task
from tira_auth.authentication import TokenAuthentication

from .permissions import HasScope, IsAdmin, get_organizations, is_admin

_logger = logging.getLogger("tira")


class Pagination(JsonApiLimitOffsetPagination):
    default_limit = 50


class FilterBackend(DjangoFilterBackend):
    """All fields that a resource shows and its table contains are filters, e.g. `filter[name]=...`."""

    @override
    def get_filterset_class(self, view: GenericViewSet, queryset: QuerySet | None = None) -> type[FilterSet]:
        columns = {c.name: c for c in view.queryset.model._meta.fields if not isinstance(c, JSONField)}
        filters = {
            name: self._get_filter(columns[field.source])
            for name, field in view.get_serializer().fields.items()
            if field.source in columns
        }
        return type("ResourceFilterSet", (FilterSet,), filters)

    def _get_filter(self, column: Field) -> Filter:
        if column.is_relation:
            return CharFilter(column.name)  # the default is an error for unknown ids, which reveals hidden objects
        return FilterSet.filter_for_field(column, column.name)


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
    # Where to find the organization, task and dataset of an object, for API keys that are limited to some of them
    belongs_to: dict[str, str] = {}

    @override
    def get_permissions(self) -> list[BasePermission]:
        return [HasScope(), *super().get_permissions()]

    @override
    def get_queryset(self) -> QuerySet:
        """An API key that is limited to certain organizations, tasks or datasets only finds what belongs to them."""
        rows = super().get_queryset()
        if self.request.auth is None or self.request.auth.limited_to is None:
            return rows
        allowed = Q(pk__in=[])
        for limit in self.request.auth.limited_to:
            resource, id = limit.split("/")
            if resource in self.belongs_to:
                allowed |= Q(**{self.belongs_to[resource]: id})
        return rows.filter(allowed)

    @transaction.atomic
    def _save(self, serializer: BaseSerializer, **values: Model) -> None:
        """Checks the permissions for the result too, e.g. nobody can give a task to an organization of others."""
        saved = serializer.save(**values)
        self.check_object_permissions(self.request, saved)
        if not self.get_queryset().contains(saved):
            raise PermissionDenied("This API key is limited to other organizations, tasks or datasets.")

    perform_create = perform_update = _save

    @override
    def get_exception_handler(self):
        def handler(error: Exception, context: dict) -> Response:
            """A crash gets an id that is also in the log, so that a support ticket leads to the stack trace."""
            response = exception_handler(error, context)
            if response is None:  # nobody expected this error
                id = str(uuid4())
                request = context["request"]
                _logger.error("Error %s: %s %s", id, request.method, request.get_full_path(), exc_info=error)
                detail = "Something went wrong on our side. If you contact us, please include the id of this error."
                response = Response([{"id": id, "status": "500", "code": "error", "detail": detail}], status=500)
            return response

        return handler


class TaskResource(Resource):
    """A resource below a task, e.g. `/tasks/touche/runs`. Admins and the organizers of the task see all of it."""

    @cached_property
    def task(self) -> Task:
        return get_object_or_404(Task, pk=self.kwargs["task"])

    @override
    def perform_create(self, serializer: BaseSerializer) -> None:
        self._save(serializer, task=self.task)

    def _visible_to_non_organizers(self, rows: QuerySet) -> QuerySet:
        """What teams and guests see. Nothing, unless a resource allows more."""
        return rows.none()

    @property
    def sees_all_subresources(self) -> bool:
        """True iff the logged in user can see all subresources of the associated task."""
        return is_admin(self.request.user) or self.task.organizer_id in get_organizations(self.request.user)

    @override
    def get_queryset(self) -> QuerySet:
        rows = super().get_queryset().filter(task=self.task)
        return rows if self.sees_all_subresources else self._visible_to_non_organizers(rows)
