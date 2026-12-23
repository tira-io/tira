import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tira.tira_cli import run_local


class TestRunLocalCompileFromCode(unittest.TestCase):
    def test_compile_from_code_requires_admin_role(self):
        client = MagicMock()
        client.json_response.return_value = {"context": {"role": "guest"}}

        with patch("tira.tira_cli.RestClient", return_value=client):
            with self.assertRaisesRegex(ValueError, "--compile-from-code requires admin access"):
                run_local(
                    input="does-not-matter",
                    approach="task/team/software",
                    cpus=None,
                    memory=None,
                    out=None,
                    forward_environment_variable=None,
                    mount_directory=None,
                    mount_cache=None,
                    compile_from_code=True,
                )

        client.private_system_details.assert_not_called()
        client.build_docker_image_from_try_run_metadata.assert_not_called()

    def test_compile_from_code_uses_compiled_image_for_admin(self):
        client = MagicMock()
        client.json_response.return_value = {"context": {"role": "admin"}}
        client.private_system_details.return_value = {
            "docker_software_id": 1,
            "tira_image_name": "some/original-image:latest",
            "command": "run.sh",
            "forward_environment_variable": [],
            "try_run_metadata": {"uuid": "some-uuid"},
        }
        client.build_docker_image_from_try_run_metadata.return_value = "compiled-from-code-abcde"

        with tempfile.TemporaryDirectory() as input_dir, tempfile.TemporaryDirectory() as output_dir:
            client.datasets.return_value = {input_dir: {"run_format": [], "format_configuration": None}}
            client.local_execution.run.return_value = Path(output_dir)

            with patch("tira.tira_cli.RestClient", return_value=client), patch(
                "tira.check_format.check_format", return_value=(0, "ok")
            ):
                run_local(
                    input=input_dir,
                    approach="task/team/software",
                    cpus=None,
                    memory=None,
                    out=None,
                    forward_environment_variable=None,
                    mount_directory=None,
                    mount_cache=None,
                    compile_from_code=True,
                )

        client.private_system_details.assert_called_once_with("task/team/software")
        client.build_docker_image_from_try_run_metadata.assert_called_once()
        called_system_details = client.build_docker_image_from_try_run_metadata.call_args[0][0]
        self.assertEqual(called_system_details["try_run_metadata"]["uuid"], "some-uuid")

        client.local_execution.run.assert_called_once()
        self.assertEqual(client.local_execution.run.call_args.kwargs["image"], "compiled-from-code-abcde")


class TestRunLocalDockerOutput(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.client.public_system_details.return_value = {
            "docker_software_id": 1,
            "tira_image_name": "example/image",
            "command": "run.sh",
            "forward_environment_variable": ["EXAMPLE_TOKEN"],
            "mount_hf_model": "example/model",
        }
        self.client.local_execution.run.return_value = {"docker": "docker run --entrypoint sh image"}

    def run_local(self, input_dir, **kwargs):
        return run_local(
            input=input_dir,
            approach="task/team/software",
            cpus=2,
            memory="1g",
            out=None,
            forward_environment_variable=["EXAMPLE_TOKEN"],
            mount_directory=None,
            mount_cache=None,
            **kwargs,
        )

    def test_print_docker_includes_settings_and_names_but_not_values(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as input_dir, patch(
            "tira.tira_cli.RestClient", return_value=self.client
        ), patch("tira.io_utils.huggingface_model_mounts", return_value={}) as mounts, patch.dict(
            "os.environ", {"EXAMPLE_TOKEN": "private-value"}
        ), contextlib.redirect_stdout(
            output
        ):
            self.assertEqual(0, self.run_local(input_dir, print_docker=True))
        mounts.assert_called_once_with(["example/model"], lazy=True)
        command = output.getvalue()
        self.assertIn("-e EXAMPLE_TOKEN", command)
        self.assertNotIn("private-value", command)
        self.assertIn("--network none", command)
        self.assertIn("--cpus 2", command)
        self.assertIn("--memory 1g", command)

    def test_execution_requires_cached_models(self):
        with tempfile.TemporaryDirectory() as input_dir, patch(
            "tira.tira_cli.RestClient", return_value=self.client
        ), patch("tira.io_utils.huggingface_model_mounts", side_effect=ValueError("not cached")) as mounts:
            with self.assertRaisesRegex(ValueError, "not cached"):
                self.run_local(input_dir)
        mounts.assert_called_once_with(["example/model"], lazy=False)
        self.client.local_execution.run.assert_not_called()

    def test_print_docker_refuses_to_bypass_restricted_proxy(self):
        self.client.public_system_details.return_value["forward_environment_variable"] = ["ORBIT_API_BASE"]
        with tempfile.TemporaryDirectory() as input_dir, patch(
            "tira.tira_cli.RestClient", return_value=self.client
        ), patch("tira.io_utils.huggingface_model_mounts", return_value={}), patch.dict(
            "os.environ", {"ORBIT_API_BASE": "https://example.org"}
        ):
            with self.assertRaisesRegex(ValueError, "restricted network proxy"):
                run_local(
                    input=input_dir,
                    approach="task/team/software",
                    cpus=None,
                    memory=None,
                    out=None,
                    forward_environment_variable=["ORBIT_API_BASE"],
                    mount_directory=None,
                    mount_cache=None,
                    print_docker=True,
                )
