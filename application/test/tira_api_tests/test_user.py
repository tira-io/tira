from .utils import ApiTestCase


class TestUser(ApiTestCase):
    def test_guests_have_to_log_in(self):
        self.assertEqual(401, self.send("GET", "user").status_code)

    def test_a_user_sees_what_they_belong_to(self):
        response = self.send("GET", "user", self.token("tira_org_b", "tira_org_a", "tira_vm_c", "unrelated"))

        self.assertEqual(200, response.status_code)
        self.assertEqual("users", response.json()["data"]["type"])
        self.assertEqual(
            {
                "username": "jane",
                "name": "Jane Doe",
                "avatar": "https://a.example/jane.png",
                "admin": False,
                "organizations": ["a", "b"],
                "teams": ["c"],
                "groups": ["tira_org_a", "tira_org_b", "tira_vm_c", "unrelated"],
            },
            response.json()["data"]["attributes"],
        )

    def test_everybody_only_sees_themselves(self):
        ids = {self.send("GET", "user", self.token(group)).json()["data"]["id"] for group in ["x", "y"]}

        self.assertEqual(2, len(ids))

    def test_admins_are_recognized(self):
        response = self.send("GET", "user", self.token("admins"))

        self.assertTrue(response.json()["data"]["attributes"]["admin"])

    def test_tokens_need_the_scope(self):
        for scope, status in [("users:read", 200), ("organizations:read", 403)]:
            with self.subTest(scope):
                self.assertEqual(status, self.send("GET", "user", self.token("a", scopes=[scope])).status_code)
