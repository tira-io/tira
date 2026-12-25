from rest_framework.permissions import BasePermission
from rest_framework.viewsets import GenericViewSet
from rest_framework_json_api.django_filters import DjangoFilterBackend
from rest_framework_json_api.exceptions import exception_handler
from rest_framework_json_api.pagination import JsonApiPageNumberPagination
from rest_framework_json_api.parsers import JSONParser
from rest_framework_json_api.renderers import JSONRenderer

from tira_auth.authentication import TokenAuthentication

from .permissions import HasScope, IsAdmin


class Pagination(JsonApiPageNumberPagination):
    page_size = 50


class Resource(GenericViewSet):
    """
    What all resources of the v1 API have in common: they follow JSON:API and accept our tokens.

    These settings are not global because the legacy API needs others.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes: list = [IsAdmin]  # unless a resource allows more
    parser_classes = [JSONParser]
    renderer_classes = [JSONRenderer]
    filter_backends = [DjangoFilterBackend]
    pagination_class = Pagination
    lookup_value_regex = "[^/]+"  # ids may contain dots

    def get_permissions(self) -> list[BasePermission]:
        return [HasScope(), *super().get_permissions()]

    def get_exception_handler(self):
        return exception_handler
