"""The login providers. Each one sends users to an external login page and checks the answer that comes back."""

from ._discourse_connect import DiscourseConnect
from ._login_provider import LoginProvider

__all__ = ["DiscourseConnect", "LoginProvider"]
