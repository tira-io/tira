from django.test import TestCase
from django.urls import get_resolver

from django_admin.legacy_scopes import PUBLIC, SCOPE_VIEWS


def _legacy_views():
    found = {}

    def walk(patterns, prefix=""):
        for p in patterns:
            if hasattr(p, "url_patterns"):
                walk(p.url_patterns, prefix + str(p.pattern))
                continue
            view = getattr(p.callback, "view_class", p.callback)
            if view.__module__.startswith("tira_app."):
                found[f"{view.__module__.rsplit('.', 1)[-1]}.{view.__name__}"] = prefix + str(p.pattern)

    walk(get_resolver().url_patterns)
    return found


# Deliberately unreachable with an API key: organizer management is for admins, registrations are session-only.
NOT_FOR_KEYS = {
    "admin_api.admin_add_organizer",
    "admin_api.admin_edit_organizer",
    "data_api.add_registration",
}


class TestLegacyScopeNames(TestCase):
    def test_every_listed_view_exists_and_every_view_is_listed(self):
        found = _legacy_views()
        listed = set(PUBLIC).union(*SCOPE_VIEWS.values())
        self.assertEqual([], sorted(listed - set(found)))
        self.assertEqual([], [(k, found[k]) for k in sorted(set(found) - listed - NOT_FOR_KEYS)])
