"""
The login providers. Each one sends users to an external login page and checks the answer that comes back.

TODO: Add `OpenIDConnect`, a `LoginProvider` based on Authlib, and an entry in `login_providers` of the configuration.
    OpenID Connect cannot look up users later on, so leave out `refetch` and `webhook` and set `profile_lifetime` to
    about 8 hours.
"""

from ._discourse_connect import DiscourseConnect
from ._login_provider import LoginProvider

__all__ = ["DiscourseConnect", "LoginProvider"]
