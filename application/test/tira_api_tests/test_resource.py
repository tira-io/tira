from unittest.mock import patch

from tira_api._common.resource import Resource
from tira_api.v1 import router
from tira_api.v1.organizations import OrganizationView
from tira_api.v1.tokens import SCOPES

from .utils import ApiTestCase


class TestResource(ApiTestCase):
    def test_only_admins_have_access_unless_a_resource_allows_more(self):
        self.enterContext(patch.object(OrganizationView, "permission_classes", Resource.permission_classes))

        self.assertEqual(401, self.send("GET", "organizations").status_code)
        self.assertEqual(403, self.send("GET", "organizations", self.token("tira_org_a")).status_code)
        self.assertEqual(200, self.send("GET", "organizations", self.token("admins")).status_code)

    def test_every_view_is_a_resource(self):
        for name, view, _ in router.registry:
            with self.subTest(name):
                self.assertTrue(issubclass(view, Resource))

    def test_api_keys_can_be_allowed_to_read_every_resource_except_tokens(self):
        resources = {view.serializer_class.Meta.resource_name for _, view, _ in router.registry}
        for resource in resources - {"tokens"}:
            with self.subTest(resource):
                self.assertIn(f"{resource}:read", SCOPES)

    @patch("tira_api.v1.tasks.TaskView.list", side_effect=RuntimeError("a secret"))
    def test_the_id_of_a_crash_leads_to_its_stack_trace(self, _):
        with self.assertLogs("tira", "ERROR") as logs:
            response = self.send("GET", "tasks")

        self.assertEqual(500, response.status_code)
        self.assertEqual("application/vnd.api+json", response["Content-Type"])
        self.assertNotContains(response, "a secret", status_code=500)
        [error] = response.json()["errors"]
        [log] = logs.output
        self.assertIn(error["id"], log)
        self.assertIn("GET /v1/tasks", log)
        self.assertIn("RuntimeError: a secret", log)
