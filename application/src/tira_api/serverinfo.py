"""
What clients can ask the server before they use the API. These endpoints are public, unversioned and plain JSON.

Do not add anything sensitive.
"""

from django.apps import apps
from django.conf import settings
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import path, reverse
from django.views.decorators.cache import cache_page
from django.views.decorators.http import require_safe
from tira import __version__ as tira_version
from tira.check_format import SUPPORTED_FORMATS
from tira.evaluation_output import SUPPORTED_OUTPUT_FORMATS

from tira_app.model import TRUSTED_EVALUATORS, Dataset, Run, Task


@require_safe
def health(request: HttpRequest) -> HttpResponse:
    """Answers as soon as the server is running."""
    return HttpResponse(status=204)


def _count_public_systems() -> int:
    """Systems with at least one published evaluation. Systems of a team with the same name count as one."""
    return (
        Run.objects.filter(run__review__published=True)  # the evaluations of a run are runs as well
        .exclude(Q(software=None) & Q(docker_software=None) & Q(upload=None))
        .values(
            "software__vm",
            "software__software_id",
            "docker_software__vm",
            "docker_software__display_name",
            "upload__vm",
            "upload__display_name",
        )
        .distinct()
        .count()
    )


@require_safe
@cache_page(15 * 60)  # counting takes a while
def info(request: HttpRequest) -> JsonResponse:
    return JsonResponse(
        {
            "version": tira_version,
            "restApiVersion": "v1.0.0-draft",
            "publicSystemCount": _count_public_systems(),
            "datasetCount": Dataset.objects.filter(is_deprecated=False, is_visible_to_participants=True).count(),
            "taskCount": Task.objects.filter(is_deprecated=False).count(),
            "supportedFormats": sorted(SUPPORTED_FORMATS),
            "supportedEvaluationOutputFormats": SUPPORTED_OUTPUT_FORMATS,
            "trustedEvaluators": TRUSTED_EVALUATORS,
        }
    )


@require_safe
def configuration(request: HttpRequest) -> JsonResponse:
    """Everything a client needs to know to use this server, similar to `/.well-known/openid-configuration`."""
    return JsonResponse(
        {
            "apiUrl": f"{settings.BACKEND_URL}/v1",
            "tokenUrl": settings.BACKEND_URL + reverse("tira_auth:token"),
            "loginProviders": [
                {"name": name, "url": settings.BACKEND_URL + reverse("tira_auth:login", args=[name])}
                for name in apps.get_app_config("tira_auth").login_providers
            ],
        }
    )


urlpatterns = [
    path("health", health),
    path("info", info),
    path(".well-known/tira-configuration", configuration),
]
