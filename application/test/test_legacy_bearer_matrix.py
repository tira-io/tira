"""
The access matrix of `api_access_matrix.py`, sent through the whole stack (middleware, authentication, views) with
tokens. It has to give exactly the status codes that the view-level matrix expects for the same groups, and nothing
that a token or a client may add changes that.
"""

import io
import re
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from typing import Any, Callable

from api_access_matrix import (
    ADMIN,
    GUEST,
    ORGANIZER,
    ORGANIZER_WRONG_TASK,
    PARTICIPANT,
    access_matrix_for_user,
)
from legacy_auth_helpers import SECRET, LegacyTokenTestCase
from utils_for_testing import assert_all_url_patterns_are_tested, set_up_tira_environment

FORGED = {
    "X-Disraptor-User": "mallory",
    "X-Disraptor-Groups": "admins,tira_reviewer",
    "X-Disraptor-App-Secret-Key": SECRET,
}
ADMIN_ROWS = access_matrix_for_user(ADMIN)
# The view-level matrix mocks the models; deleting a docker software that does not exist really is an internal error
REAL_STATUS_CODES = {("task/<str:task_id>/vm/<str:vm_id>/delete_software/docker/<str:docker_software_id>", 200): 500}
# Keys cannot reach these: organizers are managed by admins (whom keys cannot represent) and registrations use the login
NOT_FOR_KEYS = (
    "api/registration/add_registration/<str:vm_id>/<str:task_id>",
    "tira-admin/add-organizer/<str:organizer_id>",
    "tira-admin/edit-organizer/<str:organizer_id>",
)
USER = "ignored-user."  # the user in the headers of the view-level matrix


class MatrixThroughTheStack(LegacyTokenTestCase):
    """Runs the rows of one group. Subclasses decide how the request is authenticated and what it should yield."""

    # What the requests of the rows are sent with, and what the row should yield instead of the matrix, if anything
    expected_status_code: "int | None" = None
    secret = False
    is_key = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tested_urls = []
        set_up_tira_environment()

    def credentials(self) -> "tuple[str | None, dict]":
        """The token (None for no token) and the headers to send."""
        raise NotImplementedError

    def send_row(self, request):
        token, headers = self.credentials()
        original = request["request"]
        if self.secret:
            self.use_secret()
        kwargs = {"data": original.body, "content_type": original.content_type or "application/octet-stream"}
        # The view-level matrix mocks the models, so some rows keep a literal "<str:id>"; the real stack needs an id.
        path = re.sub(r"(<|%3C)str:[a-z_]+(>|%3E)", "0", original.path, flags=re.IGNORECASE)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return self.send(original.method, path, token, headers, **kwargs)

    def check(self, url_pattern, request, expected_status_code):
        response = self.send_row(request)

        if self.is_key and url_pattern in NOT_FOR_KEYS:
            expected_status_code = 403
        expected = self.expected_status_code or REAL_STATUS_CODES.get(
            (url_pattern, expected_status_code), expected_status_code
        )
        self.assertEqual(
            expected,
            response.status_code,
            f"{request['request'].method} {url_pattern} yielded {response.status_code}; Expected: {expected}",
        )
        self.tested_urls.append(url_pattern)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        assert_all_url_patterns_are_tested(cls.tested_urls)


def _matrix_for(name: str, rows: list, credentials: Callable, **attributes: Any) -> type:
    """A test class that sends all `rows` with `credentials(test)`. Its tests are added to it directly."""

    def method(url_pattern: str, request: dict, expected_status_code: int) -> Callable:
        return lambda self: self.check(url_pattern, request, expected_status_code)

    tests = {
        f"test_route_{i}_{re.sub('[^a-z0-9]+', '_', row[0].lower())}": method(row[0], row[2], row[3])
        for i, row in enumerate(rows)
    }
    return type(name, (MatrixThroughTheStack,), {"credentials": credentials, **attributes, **tests})


def _key_of(group: str) -> Callable:
    """The matrix' "guest" is a user without groups, as all its requests have the header `X-Disraptor-User`."""
    return lambda self: (self.token([group] if group else [], username=USER, key=True).key, {})


# 1. The same status codes as with the headers of Disraptor, for every group, and for logins as for keys
for _name, _group in [
    ("Guest", GUEST),
    ("Participant", PARTICIPANT),
    ("Organizer", ORGANIZER),
    ("OrganizerOfAnotherTask", ORGANIZER_WRONG_TASK),
]:
    globals()[f"TestMatrixWithKeyOf{_name}"] = _matrix_for(
        f"TestMatrixWithKeyOf{_name}", access_matrix_for_user(_group), _key_of(_group), is_key=True
    )

globals()["TestMatrixWithLoginOfParticipant"] = _matrix_for(
    "TestMatrixWithLoginOfParticipant",
    access_matrix_for_user(PARTICIPANT),
    lambda self: (self.token([PARTICIPANT], username=USER).key, {}),
)

# 2. What clients may add never changes the result: forged headers (with the secret, which they should not know)
globals()["TestMatrixWithKeyOfParticipantAndForgedAdminHeaders"] = _matrix_for(
    "TestMatrixWithKeyOfParticipantAndForgedAdminHeaders",
    access_matrix_for_user(PARTICIPANT),
    lambda self: (self.token([PARTICIPANT], username=USER, key=True).key, FORGED),
    secret=True,
    is_key=True,
)

# 3. Tokens that must be refused everywhere, also for public routes
globals()["TestMatrixWithExpiredToken"] = _matrix_for(
    "TestMatrixWithExpiredToken",
    ADMIN_ROWS,
    lambda self: (self.token([ADMIN], valid_for=timedelta(seconds=-1)).key, {}),
    expected_status_code=401,
)
globals()["TestMatrixWithUnknownToken"] = _matrix_for(
    "TestMatrixWithUnknownToken", ADMIN_ROWS, lambda self: ("unknown", {}), expected_status_code=401
)
globals()["TestMatrixWithKeyLimitedToATask"] = _matrix_for(
    "TestMatrixWithKeyLimitedToATask",
    ADMIN_ROWS,
    lambda self: (self.token([ADMIN], key=True, limited_to=["tasks/a"]).key, {}),
    expected_status_code=403,
)
