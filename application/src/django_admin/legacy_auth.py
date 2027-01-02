"""
Lets the legacy API (`tira_app`) be called with the tokens of `tira_auth`.

The legacy views decide who somebody is from the `X-Disraptor-*` headers that the Disraptor proxy of the forum used to
set. Here, `Authorization: Bearer <token>` is turned into these headers, so that the views do not have to change. The
headers a client sends are never used, with or without a token: whoever sends no token is a guest. The scopes of a
key decide which views it may call (see `legacy_scopes.py`). Keys that are limited to certain tasks, organizations or
datasets are not accepted, because legacy views do not know limits.
"""

import os

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import Resolver404, resolve
from rest_framework.exceptions import AuthenticationFailed

from tira_api._common.authentication import TokenAuthentication

from .legacy_scopes import may_call

_META_USER = "HTTP_X_DISRAPTOR_USER"
_META_GROUPS = "HTTP_X_DISRAPTOR_GROUPS"
_META_SECRET = "HTTP_X_DISRAPTOR_APP_SECRET_KEY"


def is_legacy_path(path: str) -> bool:
    try:
        return resolve(path).func.__module__.startswith("tira_app.")
    except Resolver404:
        return False


def _error(status: int, message: str) -> HttpResponse:
    response = JsonResponse({"errors": [{"status": str(status), "detail": message}]}, status=status)
    if status == 401:
        response["WWW-Authenticate"] = "Bearer"
    return response


class LegacyBearerAuthentication:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not is_legacy_path(request.path_info):
            return self.get_response(request)

        if request.META.get("HTTP_AUTHORIZATION", "").lower().startswith("bearer"):
            try:
                authenticated = TokenAuthentication().authenticate(request)
            except AuthenticationFailed as error:
                return _error(401, str(error.detail))
            if authenticated is None:
                return _error(401, "The token is invalid or has expired.")
            user, token = authenticated
            if token.limited_to is not None or not may_call(token, request):
                return _error(403, "This API key may not use this endpoint.")
            self._set_headers(request, user.profile.username, user.profile.groups)
            # Nobody can send a token without sending it on purpose, so there is nothing that CSRF could protect here
            request._dont_enforce_csrf_checks = True  # type: ignore[attr-defined]
        else:
            self._set_headers(request, "", [])

        return self.get_response(request)

    @staticmethod
    def _set_headers(request: HttpRequest, username: str, groups) -> None:
        for name in (_META_USER, _META_GROUPS, _META_SECRET):
            request.META.pop(name, None)
        secret = os.getenv("DISRAPTOR_APP_SECRET_KEY")
        if secret:  # the views only trust requests that know it, also for guests; without one, they trust nobody
            request.META[_META_SECRET] = secret
        if username:
            request.META[_META_USER] = username
            request.META[_META_GROUPS] = ",".join(sorted(group for group in groups if "," not in group))
        request.__dict__.pop("headers", None)  # it is computed from META on first use
