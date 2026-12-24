import hashlib
import hmac
import secrets
from base64 import b64decode, b64encode
from urllib.parse import parse_qsl, urlencode

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest, HttpResponseRedirect
from django.utils.crypto import constant_time_compare

from ..models import Profile
from ._login_provider import LoginProvider


class DiscourseConnect(LoginProvider):
    """Login with the account of a Discourse forum, see https://meta.discourse.org/t/32974."""

    def __init__(self, *, url: str, secret: str) -> None:
        if not secret:
            raise ImproperlyConfigured("DiscourseConnect needs a secret, otherwise anybody can forge a login.")
        self.url = url
        self.secret = secret

    def _sign(self, payload: str) -> str:
        return hmac.new(self.secret.encode(), payload.encode(), hashlib.sha256).hexdigest()

    def login(self, request: HttpRequest, callback_url: str) -> HttpResponseRedirect:
        nonce = request.session["nonce"] = secrets.token_urlsafe()
        sso = b64encode(urlencode({"nonce": nonce, "return_sso_url": callback_url}).encode()).decode()
        query = urlencode({"sso": sso, "sig": self._sign(sso)})
        return HttpResponseRedirect(f"{self.url}/session/sso_provider?{query}")

    def verify(self, request: HttpRequest) -> tuple[str, Profile]:
        sso = request.GET.get("sso", "")
        if not constant_time_compare(self._sign(sso), request.GET.get("sig", "")):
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
