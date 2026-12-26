from abc import ABC, abstractmethod

from django.http import Http404, HttpRequest, HttpResponseRedirect

from ..models import Profile


class LoginProvider(ABC):
    """An external service that TIRA trusts to say who somebody is."""

    # Seconds until `refetch` is called again. Without `refetch`, users then have to log in again
    profile_lifetime = 15 * 60

    @abstractmethod
    def login(self, request: HttpRequest, callback_url: str) -> HttpResponseRedirect:
        """Sends the user to the external login page, which returns them to `callback_url`."""

    @abstractmethod
    def verify(self, request: HttpRequest) -> tuple[str, Profile]:
        """Returns the external id and the profile of the user who logged in."""

    def refetch(self, external_id: str) -> Profile | None:
        """Returns the current profile, or None if this provider only provides it during a login."""
        return None

    def webhook(self, request: HttpRequest) -> list[str]:
        """Returns the external ids of the users whose profile has changed, as reported by the provider."""
        raise Http404("This login provider has no webhook.")
