import hashlib
import hmac
import json
import secrets
from base64 import b64decode, b64encode
from urllib.parse import parse_qsl, urlencode, urljoin

import requests
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest, HttpResponseRedirect
from django.utils.crypto import constant_time_compare
from rest_framework.exceptions import AuthenticationFailed
from typing_extensions import override

from ..models import Profile
from ._login_provider import LoginProvider


class DiscourseConnect(LoginProvider):
    """Login with the account of a Discourse forum, see https://meta.discourse.org/t/32974."""

    def __init__(self, *, url: str, secret: str, webhook_secret: str, api_key: str) -> None:
        if not (secret and webhook_secret and api_key):
            raise ImproperlyConfigured("DiscourseConnect needs a secret, a webhook_secret and an api_key.")
        self.url = url
        self.secret = secret
        self.webhook_secret = webhook_secret
        self.api_key = api_key

    @staticmethod
    def _sign(secret: str, payload: bytes) -> str:
        return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()

    @override
    def login(self, request: HttpRequest, callback_url: str) -> HttpResponseRedirect:
        nonce = request.session["nonce"] = secrets.token_urlsafe()
        sso = b64encode(urlencode({"nonce": nonce, "return_sso_url": callback_url}).encode()).decode()
        query = urlencode({"sso": sso, "sig": self._sign(self.secret, sso.encode())})
        return HttpResponseRedirect(f"{self.url}/session/sso_provider?{query}")

    @override
    def verify(self, request: HttpRequest) -> tuple[str, Profile]:
        sso = request.GET.get("sso", "")
        if not constant_time_compare(self._sign(self.secret, sso.encode()), request.GET.get("sig", "")):
            raise PermissionDenied("The login was not signed by Discourse.")

        claims = dict(parse_qsl(b64decode(sso).decode()))
        nonce = request.session.pop("nonce", None)  # removed, so that every answer works only once
        if not nonce or claims.get("nonce") != nonce or "external_id" not in claims:
            raise PermissionDenied("The login was not started in this browser or was already used.")

        return claims["external_id"], Profile(
            username=claims["username"],
            name=claims.get("name", ""),
            avatar=claims.get("avatar_url", ""),
            groups=frozenset(filter(None, claims.get("groups", "").split(","))),
        )

    @override
    def refetch(self, external_id: str) -> Profile:
        response = requests.get(
            f"{self.url}/admin/users/{external_id}.json",
            headers={"Api-Key": self.api_key, "Api-Username": "system"},
            timeout=10,
        )
        if response.status_code == 404:
            raise AuthenticationFailed("This Discourse account does not exist anymore.")
        response.raise_for_status()
        user = response.json()
        if "suspended_at" in user:  # Discourse only sends this field for suspended users
            raise AuthenticationFailed("This Discourse account is suspended.")

        return Profile(
            username=user["username"],
            name=user["name"] or "",
            avatar=urljoin(self.url, user["avatar_template"].replace("{size}", "144")),
            groups=frozenset(group["name"] for group in user["groups"]),
        )

    @override
    def webhook(self, request: HttpRequest) -> list[str]:
        signature = f"sha256={self._sign(self.webhook_secret, request.body)}"
        if not constant_time_compare(signature, request.headers.get("X-Discourse-Event-Signature", "")):
            raise PermissionDenied("The event was not signed by Discourse.")

        group_user = json.loads(request.body).get("group_user")
        return [str(group_user["user_id"])] if group_user else []  # other events do not affect profiles
