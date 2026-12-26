"""
Logging in and out. A login takes four steps:

1. The frontend opens `login`, which redirects the browser to the login provider.
2. The provider redirects the browser to `callback`, which remembers who logged in.
3. The callback redirects the browser to the frontend with a code.
4. The frontend exchanges the code for a token. The token itself therefore never appears in a URL.
"""

import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from typing_extensions import override

from .authentication import TokenAuthentication, profile_cache_key
from .models import Token, User, UserExternalID
from .providers import LoginProvider

CODE_LIFETIME = 60  # seconds
LOGIN_LIFETIME = timedelta(days=30)


def _get_provider(name: str) -> LoginProvider:
    try:
        return apps.get_app_config("tira_auth").login_providers[name]
    except KeyError:
        raise Http404("There is no such login provider.")


def _code_cache_key(code: str) -> str:
    return f"tira_auth.code.{code}"


@require_GET
def login(request: HttpRequest, provider_name: str) -> HttpResponse:
    provider = _get_provider(provider_name)
    # The frontend chooses this value and gets it back, so that it can recognize logins it did not start
    request.session["state"] = request.GET.get("state", "")
    callback_url = settings.BACKEND_URL + reverse("tira_auth:callback", args=[provider_name])
    return provider.login(request, callback_url)


@require_GET
def callback(request: HttpRequest, provider_name: str) -> HttpResponse:
    provider = _get_provider(provider_name)
    external_id, profile = provider.verify(request)
    account, _ = UserExternalID.objects.get_or_create(
        auth_provider=provider_name, external_id=external_id, defaults={"user": User.objects.create}
    )
    cache.set(profile_cache_key(account), profile, provider.profile_lifetime)
    for api_key in account.tokens.filter(groups__isnull=False):  # they lose the groups that their owner has left
        api_key.groups = sorted(profile.groups.intersection(api_key.groups))
        api_key.save(update_fields=["groups"])

    code = secrets.token_urlsafe()
    cache.set(_code_cache_key(code), account.pk, CODE_LIFETIME)
    query = urlencode({"code": code, "state": request.session.pop("state", "")})
    return HttpResponseRedirect(f"{settings.FRONTEND_URL}/login?{query}")


@csrf_exempt  # sent by the login provider, which signs its requests
@require_POST
def webhook(request: HttpRequest, provider_name: str) -> HttpResponse:
    """The provider reports that profiles have changed. They are fetched again when they are needed."""
    external_ids = _get_provider(provider_name).webhook(request)
    accounts = UserExternalID.objects.filter(auth_provider=provider_name, external_id__in=external_ids)
    cache.delete_many([profile_cache_key(account) for account in accounts])
    return HttpResponse(status=204)


class TokenView(APIView):
    authentication_classes = [TokenAuthentication]

    @override
    def get_permissions(self) -> list:
        return [AllowAny() if self.request.method == "POST" else IsAuthenticated()]

    def post(self, request: Request) -> Response:
        """Exchanges the code from the callback for a token."""
        cache_key = _code_cache_key(str(request.data.get("code")))
        account_id = cache.get(cache_key)
        # Only one request can delete the code, so it works once even if it is sent several times at once
        if account_id is None or not cache.delete(cache_key):
            raise ValidationError({"code": "The code is invalid, has expired or was already used."})

        token = Token.issue(
            login_id=account_id, name="Login", scopes=[Token.ANY_SCOPE], expires_at=timezone.now() + LOGIN_LIFETIME
        )
        return Response(
            {
                "access_token": token.key,
                "token_type": "Bearer",
                "expires_in": int(LOGIN_LIFETIME.total_seconds()),
            }
        )

    def delete(self, request: Request) -> Response:
        """Logs out: the token of this request stops working."""
        request.auth.delete()
        return Response(status=204)
