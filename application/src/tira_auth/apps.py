from __future__ import annotations

from typing import TYPE_CHECKING

from django.apps import AppConfig
from django.conf import settings
from django.utils.module_loading import import_string
from typing_extensions import override

if TYPE_CHECKING:  # importing it at runtime would load the models too early
    from .providers import LoginProvider


class TiraAuthConfig(AppConfig):
    name = "tira_auth"
    login_providers: dict[str, LoginProvider]

    @override
    def ready(self) -> None:
        """Creates the configured login providers. A wrong configuration therefore stops the startup."""
        self.login_providers = {
            name: import_string(provider["class"])(**provider["settings"])
            for name, provider in settings.LOGIN_PROVIDERS.items()
        }
