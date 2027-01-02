import os

from django.conf import settings
from django.core.cache import cache

from tira_app.model import Dataset, DockerSoftware, Review, Run, Task, Upload, VirtualMachine

from .utils import ApiTestCase

# The Disraptor proxy sets it on all requests to the legacy API
PROXY = {"X-Disraptor-App-Secret-Key": os.environ["DISRAPTOR_APP_SECRET_KEY"]}


class TestServerInfo(ApiTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def test_health(self):
        self.assertEqual(204, self.client.get("/health").status_code)

    def test_clients_find_the_api_and_the_login_providers(self):
        response = self.client.get("/.well-known/tira-configuration").json()

        self.assertEqual(f"{settings.BACKEND_URL}/v1", response["apiUrl"])
        self.assertEqual(f"{settings.BACKEND_URL}/auth/token", response["tokenUrl"])
        login_url = f"{settings.BACKEND_URL}/auth/test/login"
        self.assertIn({"name": "test", "url": login_url}, response["loginProviders"])

    def test_the_published_urls_exist(self):
        response = self.client.get("/.well-known/tira-configuration").json()

        path = response["apiUrl"].removeprefix(settings.BACKEND_URL)
        self.assertEqual(200, self.client.get(f"{path}/organizations").status_code)
        path = response["tokenUrl"].removeprefix(settings.BACKEND_URL)
        self.assertEqual(400, self.client.post(path).status_code)

    def test_info_counts_tasks_and_visible_datasets(self):
        Task.objects.create(task_id="t")
        Task.objects.create(task_id="t__DELETED__1", is_deprecated=True)
        Dataset.objects.create(dataset_id="d")
        Dataset.objects.create(dataset_id="hidden", is_visible_to_participants=False)
        Dataset.objects.create(dataset_id="deprecated", is_deprecated=True)

        response = self.client.get("/info").json()

        self.assertEqual((1, 1), (response["taskCount"], response["datasetCount"]))
        self.assertIn("nDCG@10", response["trustedEvaluators"]["Retrieval"])

    def test_info_only_counts_systems_with_a_published_evaluation(self):
        team = VirtualMachine.objects.create(vm_id="team")
        upload = Upload.objects.create(vm=team, display_name="A")
        software = DockerSoftware.objects.create(vm=team, display_name="B")
        unpublished = DockerSoftware.objects.create(vm=team, display_name="C")
        runs = [
            {"upload": upload},
            {"upload": upload},
            {"docker_software": software},
            {"docker_software": unpublished},
            {},
        ]
        for i, system in enumerate(runs):
            run = Run.objects.create(run_id=f"run-{i}", **system)
            evaluation = Run.objects.create(run_id=f"evaluation-{i}", input_run=run)
            Review.objects.create(run=evaluation, published=system.get("docker_software") != unpublished)

        self.assertEqual(2, self.client.get("/info").json()["publicSystemCount"])

    def test_the_legacy_api_is_open_to_other_websites_that_send_a_token(self):
        for url in ["/v1/organizations", "/v1/datasets/all", "/v1/systems/all", "/api/role", "/api/task-list"]:
            with self.subTest(url):
                response = self.client.get(url, headers={"Origin": "https://other.example", **PROXY})
                self.assertEqual(200, response.status_code)
                self.assertEqual("*", response.headers["Access-Control-Allow-Origin"])
                self.assertNotIn("Access-Control-Allow-Credentials", response.headers)

                preflight = self.client.options(
                    url,
                    headers={
                        "Origin": "https://other.example",
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "authorization",
                    },
                )
                self.assertEqual(200, preflight.status_code)
                self.assertIn("authorization", preflight.headers["Access-Control-Allow-Headers"])

    def test_other_websites_can_read_them(self):
        for url in ["/info", "/.well-known/tira-configuration"]:
            with self.subTest(url):
                response = self.client.get(url, headers={"Origin": "https://other.example"})
                self.assertEqual("*", response.headers["Access-Control-Allow-Origin"])
