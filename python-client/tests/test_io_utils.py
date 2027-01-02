import ast
import io
import os
import shutil
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import CalledProcessError
from unittest.mock import Mock, patch

from tira.check_format import _fmt
from tira.io_utils import (
    TeeStringIO,
    _md5_of_file,
    resolve_cache_dir,
    resolve_mirrored_resources,
    sanitize_text,
    verify_docker_installation,
    verify_docker_mounts_are_read_and_writable,
    verify_images_can_be_build_and_pushed,
    verify_tira_installation,
    verify_tirex_tracker,
    zip_dir,
)

from .format_check import IR_METADATA_MULTIPLE_VALID

RESOURCE_LOADING_FROM_WEBIS = Path(__file__).parent / "resources" / "resource-loading-from-webis"
TRUTHS_ZIP_URL = "https://files.webis.de/data-in-progress/data-research/web-search/reneuir-25/truths.zip"
TRUTHS_ZIP_MD5 = "f28e36759760c9520e7831aba86c4d23"


class TestIoUtils(unittest.TestCase):
    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_installation_reports_docker_socket(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = True
        integration.get_container_cli.return_value = "docker"
        integration.get_valid_docker_socket.return_value = "unix:///var/run/docker.sock"
        integration.oci_runtime.return_value = None

        self.assertEqual(
            (_fmt.OK, "Docker is installed (socket: unix:///var/run/docker.sock)."),
            verify_docker_installation(),
        )

        integration.oci_runtime.return_value = "runsc"
        self.assertEqual(
            (_fmt.OK, "Docker is installed (socket: unix:///var/run/docker.sock, OCI runtime: runsc)."),
            verify_docker_installation(),
        )

    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_installation_reports_podman_socket(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = True
        integration.get_container_cli.return_value = "podman"
        integration.get_valid_docker_socket.return_value = "unix:///run/user/1000/podman/podman.sock"
        integration.oci_runtime.return_value = None

        self.assertEqual(
            (_fmt.OK, "Podman is installed (socket: unix:///run/user/1000/podman/podman.sock)."),
            verify_docker_installation(),
        )

    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_installation_reports_variant_without_socket(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = True
        integration.get_container_cli.return_value = "docker"
        integration.get_valid_docker_socket.return_value = None
        integration.oci_runtime.return_value = None

        self.assertEqual((_fmt.OK, "Docker is installed."), verify_docker_installation())

    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_mounts_reports_ok_for_working_tmp_dir(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = True
        integration.get_container_cli.return_value = "docker"

        self.assertEqual(
            (_fmt.OK, "Docker mounts are read- and writable."),
            verify_docker_mounts_are_read_and_writable(),
        )
        integration.verify_tmp_directory_is_usable_by_docker.assert_called_once_with()

    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_mounts_reports_podman_in_message(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = True
        integration.get_container_cli.return_value = "podman"

        self.assertEqual(
            (_fmt.OK, "Podman mounts are read- and writable."),
            verify_docker_mounts_are_read_and_writable(),
        )

    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_mounts_reports_error_with_tmpdir_reason(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = True
        integration.get_container_cli.return_value = "docker"
        integration.verify_tmp_directory_is_usable_by_docker.side_effect = ValueError("the mount was empty.")

        status, msg = verify_docker_mounts_are_read_and_writable()

        self.assertEqual(_fmt.ERROR, status)
        self.assertIn("Docker mounts are not read- and writable", msg)
        self.assertIn("TMPDIR", msg)
        self.assertIn("the mount was empty.", msg)

    @patch("tira.local_execution_integration.LocalExecutionIntegration")
    def test_verify_docker_mounts_reports_error_when_docker_not_installed(self, integration_class):
        integration = integration_class.return_value
        integration.docker_is_installed_failsave.return_value = False

        status, msg = verify_docker_mounts_are_read_and_writable()

        self.assertEqual(_fmt.ERROR, status)
        integration.verify_tmp_directory_is_usable_by_docker.assert_not_called()

    def test_verify_images_uses_fully_qualified_base_image(self):
        tira = Mock()
        tira.metadata_for_task.return_value = {"status": 0, "context": {"docker": {}}}
        tira.docker_registry.return_value = "registry.example.org"
        tira.local_execution.push_image.return_value = "registry.example.org/test-image"

        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            patch("tira.io_utils.api_key_is_valid", return_value=(_fmt.OK, "authenticated")),
            patch("tira.io_utils.verify_docker_installation", return_value=(_fmt.OK, "Podman is installed.")),
            patch("tira.rest_api_client.Client", return_value=tira),
            patch("tira.third_party_integrations.temporary_directory", return_value=tmp_dir),
        ):
            actual = verify_images_can_be_build_and_pushed("task", "team")
            docker_file = tira.local_execution.build_docker_image.call_args.args[2]
            docker_file_contents = docker_file.read_text()

        self.assertEqual((_fmt.OK, "Images can be uploaded for team team."), actual)
        self.assertIn("FROM docker.io/bash:alpine3.16", docker_file_contents)

    def test_verify_images_explains_that_a_task_without_code_submissions_has_no_registry(self):
        tira = Mock()
        tira.metadata_for_task.return_value = {"status": 0, "context": {"docker": False}}

        with (
            patch("tira.io_utils.api_key_is_valid", return_value=(_fmt.OK, "authenticated")),
            patch("tira.io_utils.verify_docker_installation", return_value=(_fmt.OK, "Podman is installed.")),
            patch("tira.rest_api_client.Client", return_value=tira),
        ):
            status, msg = verify_images_can_be_build_and_pushed("task", "team")

        self.assertEqual(_fmt.ERROR, status)
        self.assertIn("Code submissions are not enabled for the task task", msg)
        tira.local_execution.build_docker_image.assert_not_called()

    def test_verify_tira_installation_local_only_skips_remote_checks(self):
        with (
            patch("tira.io_utils.api_key_is_valid") as api_key,
            patch("tira.io_utils.tira_home_exists", return_value=(_fmt.OK, "home")) as tira_home,
            patch(
                "tira.io_utils.verify_docker_installation",
                return_value=(_fmt.OK, "container runtime"),
            ) as docker,
            patch(
                "tira.io_utils.verify_docker_mounts_are_read_and_writable",
                return_value=(_fmt.OK, "mounts"),
            ) as docker_mounts,
            patch("tira.io_utils.verify_tirex_tracker", return_value=(_fmt.OK, "tracker")) as tracker,
            patch("tira.io_utils.verify_images_can_be_build_and_pushed") as build_and_push,
            patch("tira.io_utils.verify_images_are_in_correct_format") as image_format,
            patch("tira.io_utils.os.system"),
        ):
            actual = verify_tira_installation(local_only=True)

        self.assertEqual(_fmt.OK, actual)
        tira_home.assert_called_once_with()
        docker.assert_called_once_with()
        docker_mounts.assert_called_once_with()
        tracker.assert_called_once_with()
        api_key.assert_not_called()
        build_and_push.assert_not_called()
        image_format.assert_not_called()

    def _verify_local_installation_with_tracker_result(self, tracker_result):
        with (
            patch("tira.io_utils.tira_home_exists", return_value=(_fmt.OK, "home")),
            patch("tira.io_utils.verify_docker_installation", return_value=(_fmt.OK, "docker")),
            patch("tira.io_utils.verify_docker_mounts_are_read_and_writable", return_value=(_fmt.OK, "mounts")),
            patch("tira.io_utils.verify_tirex_tracker", return_value=tracker_result),
            patch("tira.io_utils.os.system"),
            patch("tira.io_utils.log_message") as log_message,
            redirect_stdout(io.StringIO()),
        ):
            return verify_tira_installation(local_only=True), log_message

    def test_verify_tira_installation_stays_ok_when_tracker_is_unsupported_on_non_linux(self):
        tracker_result = (
            _fmt.OK,
            "The tirex-tracker is optional and not supported on this operating system. It will not be used.",
        )
        for platform in ["darwin", "win32"]:
            with (
                self.subTest(platform=platform),
                patch("tira.io_utils.sys.platform", platform),
                patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=None),
                patch("tira.io_utils.tira_home_exists", return_value=(_fmt.OK, "home")),
                patch("tira.io_utils.verify_docker_installation", return_value=(_fmt.OK, "docker")),
                patch("tira.io_utils.verify_docker_mounts_are_read_and_writable", return_value=(_fmt.OK, "mounts")),
                patch("tira.io_utils.os.system"),
                patch("tira.io_utils.log_message") as log_message,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(_fmt.OK, verify_tira_installation(local_only=True))
                log_message.assert_any_call(tracker_result[1], _fmt.OK)

    def test_verify_tira_installation_warns_when_tracker_is_missing_on_linux(self):
        with (
            patch("tira.io_utils.sys.platform", "linux"),
            patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=None),
            patch("tira.io_utils.tira_home_exists", return_value=(_fmt.OK, "home")),
            patch("tira.io_utils.verify_docker_installation", return_value=(_fmt.OK, "docker")),
            patch("tira.io_utils.verify_docker_mounts_are_read_and_writable", return_value=(_fmt.OK, "mounts")),
            patch("tira.io_utils.os.system"),
            patch("tira.io_utils.log_message") as log_message,
            redirect_stdout(io.StringIO()),
        ):
            actual = verify_tira_installation(local_only=True)

        self.assertEqual(_fmt.WARN, actual)
        log_message.assert_any_call(
            "The tirex-tracker is not available. Experimental metadata will not be tracked.", _fmt.WARN
        )

    def test_verify_tira_installation_warns_when_tracker_is_broken(self):
        actual, _ = self._verify_local_installation_with_tracker_result((_fmt.WARN, "broken"))
        self.assertEqual(_fmt.WARN, actual)

    def test_verify_tira_installation_stops_at_first_error_and_skips_tracker(self):
        with (
            patch("tira.io_utils.tira_home_exists", return_value=(_fmt.OK, "home")),
            patch("tira.io_utils.verify_docker_installation", return_value=(_fmt.ERROR, "no docker")),
            patch("tira.io_utils.verify_docker_mounts_are_read_and_writable") as mounts,
            patch("tira.io_utils.verify_tirex_tracker") as tracker,
            patch("tira.io_utils.os.system"),
            patch("tira.io_utils.log_message"),
        ):
            actual = verify_tira_installation(local_only=True)

        self.assertEqual(_fmt.ERROR, actual)
        mounts.assert_not_called()
        tracker.assert_not_called()

    def test_tee_string_io_writes_to_internal_io_and_buffer(self):
        sink = io.StringIO()
        tee = TeeStringIO(sink)

        written = tee.write("hello world")

        self.assertEqual(len("hello world"), written)
        self.assertEqual("hello world", sink.getvalue())
        self.assertEqual("hello world", tee.getvalue())

    def test_tee_string_io_flushes_internal_io_after_each_write(self):
        sink = Mock()
        tee = TeeStringIO(sink)

        tee.write("hello")
        tee.write(" world")

        self.assertEqual("hello world", tee.getvalue())
        self.assertEqual([("hello",), (" world",)], [call.args for call in sink.write.call_args_list])
        self.assertEqual(2, sink.flush.call_count)

    def test_tee_string_io_works_with_redirect_stdout(self):
        sink = io.StringIO()
        tee = TeeStringIO(sink)

        with redirect_stdout(tee):
            print("hello")
            print("world", end="")

        self.assertEqual("hello\nworld", sink.getvalue())
        self.assertEqual("hello\nworld", tee.getvalue())

    def test_sanitize_text_keeps_valid_utf8_text(self):
        self.assertEqual("hello äöü 😀", sanitize_text("hello äöü 😀"))

    def test_sanitize_text_removes_lone_high_surrogates(self):
        self.assertEqual("beforeafter", sanitize_text("before\ud83dafter"))

    def test_sanitize_text_removes_lone_low_surrogates(self):
        self.assertEqual("beforeafter", sanitize_text("before\udc00after"))

    def test_sanitize_text_removes_multiple_non_utf8_code_points(self):
        self.assertEqual("ab€c", sanitize_text("a\ud83db\udc00€c"))

    def test_sanitize_text_does_not_remove_umlauts(self):
        self.assertEqual("here are some umlauts äüÄüöÖ#", sanitize_text("here are some umlauts äüÄüöÖ#"))

    def test_sanitize_text_removes_wrong_minus(self):
        inp = """e l s e :
r e l s c o r e = s c o r e s [ 0 ] − 0 . 1 5

5.) Add the recalculated relevance score to the builder to calculate aggregate
scores"""
        exp = """e l s e :
r e l s c o r e = s c o r e s [ 0 ]  0 . 1 5

5.) Add the recalculated relevance score to the builder to calculate aggregate
scores"""

        self.assertEqual(exp, sanitize_text(inp))

    def test_zipping_of_directory_01(self):
        expected = [
            "metadata.yaml",
            ".ir-metadata.yml",
            "foo-1/m.yaml",
            "foo-1/foo-metadata.yml",
            "foo-1/foo-2/m.yaml",
            "foo-1/foo-2/foo-metadata.yml",
        ]
        zipped = zip_dir(IR_METADATA_MULTIPLE_VALID)
        actual = zipfile.ZipFile(zipped).namelist()
        self.assertEqual(sorted(expected), sorted(actual))

    def test_zipping_of_directory_02(self):
        expected = ["foo-metadata.yml"]
        zipped = zip_dir(IR_METADATA_MULTIPLE_VALID / "foo-1" / "foo-2" / "foo-metadata.yml")
        actual = zipfile.ZipFile(zipped).namelist()
        self.assertEqual(sorted(expected), sorted(actual))

    def test_zipping_of_directory_03(self):
        expected = ["m.yaml"]
        zipped = zip_dir(IR_METADATA_MULTIPLE_VALID / "foo-1" / "foo-2" / "m.yaml")
        actual = zipfile.ZipFile(zipped).namelist()
        self.assertEqual(sorted(expected), sorted(actual))

    def test_zipping_of_directory_04(self):
        expected = ["metadata.yaml"]
        source = IR_METADATA_MULTIPLE_VALID / "metadata.yaml"
        zipped = zip_dir(source)
        with zipfile.ZipFile(zipped) as archive:
            self.assertEqual(expected, archive.namelist())
            self.assertEqual(source.read_bytes(), archive.read("metadata.yaml"))

    def test_zipping_rejects_file_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output = Path(tmp_dir) / "output"
            output.mkdir()
            secret = Path(tmp_dir) / "secret.txt"
            secret.write_text("worker secret")
            (output / "leak.txt").symlink_to(secret)

            with self.assertRaisesRegex(ValueError, "symbolic links are not allowed"):
                zip_dir(output)

    def test_zipping_rejects_directory_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output = Path(tmp_dir) / "output"
            output.mkdir()
            secret = Path(tmp_dir) / "secret"
            secret.mkdir()
            (secret / "worker-secret.txt").write_text("worker secret")
            (output / "leak").symlink_to(secret, target_is_directory=True)

            with self.assertRaisesRegex(ValueError, "symbolic links are not allowed"):
                zip_dir(output)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs are not supported on this platform")
    def test_zipping_rejects_non_regular_files(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output = Path(tmp_dir) / "output"
            output.mkdir()
            os.mkfifo(output / "pipe")

            with self.assertRaisesRegex(ValueError, "only regular files and directories are allowed"):
                zip_dir(output)

    @patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=Path("/tmp/tracked"))
    @patch(
        "tira.io_utils.check_output",
        return_value=b"Measures runtime, energy, and many other metrics of a specifed command.\n",
    )
    def test_verify_tirex_tracker_reports_ok_for_valid_help_output(self, _check_output, _tracker_path):
        self.assertEqual(
            (_fmt.OK, "The tirex-tracker works and will track experimental metadata."),
            verify_tirex_tracker(),
        )

    @patch("tira.io_utils.sys.platform", "linux")
    @patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=None)
    def test_verify_tirex_tracker_warns_when_tracker_is_missing(self, _tracker_path):
        self.assertEqual(
            (_fmt.WARN, "The tirex-tracker is not available. Experimental metadata will not be tracked."),
            verify_tirex_tracker(),
        )

    @patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=None)
    def test_verify_tirex_tracker_is_ok_when_unsupported_on_non_linux(self, _tracker_path):
        expected = (
            _fmt.OK,
            "The tirex-tracker is optional and not supported on this operating system. It will not be used.",
        )
        for platform in ["darwin", "win32"]:
            with self.subTest(platform=platform), patch("tira.io_utils.sys.platform", platform):
                self.assertEqual(expected, verify_tirex_tracker())

    @patch("tira.io_utils.sys.platform", "darwin")
    @patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=Path("/tmp/tracked"))
    @patch(
        "tira.io_utils.check_output",
        return_value=b"Measures runtime, energy, and many other metrics of a specifed command.\n",
    )
    def test_verify_tirex_tracker_probes_available_tracker_on_non_linux(self, check_output, _tracker_path):
        self.assertEqual(
            (_fmt.OK, "The tirex-tracker works and will track experimental metadata."),
            verify_tirex_tracker(),
        )
        check_output.assert_called_once_with(["/tmp/tracked", "--help"])

    @patch("tira.io_utils.find_tirex_tracker_executable_or_none", return_value=Path("/tmp/tracked"))
    @patch("tira.io_utils.check_output", side_effect=CalledProcessError(1, ["/tmp/tracked", "--help"]))
    def test_verify_tirex_tracker_warns_when_tracker_execution_fails(self, _check_output, _tracker_path):
        self.assertEqual(
            (_fmt.WARN, "The tirex-tracker is not working. Experimental metadata will not be tracked."),
            verify_tirex_tracker(),
        )

    def test_resolve_mirrored_resources_skips_download_for_matching_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            resource_dir = self._copy_resource_directory(tmp_dir)
            original_example_file = (resource_dir / "example-file").read_bytes()
            (resource_dir / "truths.zip").write_text("already present", encoding="utf-8")

            with (
                patch("tira.io_utils._md5_of_file", return_value=TRUTHS_ZIP_MD5),
                patch("tira.io_utils._download_file_with_md5") as download_file,
            ):
                actual = resolve_mirrored_resources(resource_dir)

            self.assertEqual(resource_dir, actual)
            download_file.assert_not_called()
            self.assertEqual(original_example_file, (resource_dir / "example-file").read_bytes())

    def test_resolve_mirrored_resources_downloads_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            resource_dir = self._copy_resource_directory(tmp_dir)
            original_example_file = (resource_dir / "example-file").read_bytes()
            target_file = resource_dir / "truths.zip"

            with patch(
                "tira.io_utils._download_file_with_md5", side_effect=self._download_to(target_file)
            ) as download_file:
                resolve_mirrored_resources(resource_dir)

            download_file.assert_called_once_with(TRUTHS_ZIP_URL, target_file, TRUTHS_ZIP_MD5)
            self.assertEqual(b"downloaded truths.zip", target_file.read_bytes())
            self.assertEqual(original_example_file, (resource_dir / "example-file").read_bytes())

    def test_resolve_mirrored_resources_downloads_when_md5_does_not_match(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            resource_dir = self._copy_resource_directory(tmp_dir)
            original_example_file = (resource_dir / "example-file").read_bytes()
            target_file = resource_dir / "truths.zip"
            target_file.write_text("corrupted", encoding="utf-8")

            with (
                patch("tira.io_utils._md5_of_file", return_value="does-not-match"),
                patch(
                    "tira.io_utils._download_file_with_md5", side_effect=self._download_to(target_file)
                ) as download_file,
            ):
                resolve_mirrored_resources(resource_dir)

            download_file.assert_called_once_with(TRUTHS_ZIP_URL, target_file, TRUTHS_ZIP_MD5)
            self.assertEqual(b"downloaded truths.zip", target_file.read_bytes())
            self.assertEqual(original_example_file, (resource_dir / "example-file").read_bytes())

    def test_resolve_mirrored_resources_raises_for_unexpected_download_md5(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            resource_dir = self._copy_resource_directory(tmp_dir)
            original_example_file = (resource_dir / "example-file").read_bytes()

            with patch("tira.io_utils._download_file_with_md5", side_effect=ValueError("MD5 is unexpected")):
                with self.assertRaises(ValueError) as exc:
                    resolve_mirrored_resources(resource_dir)

            self.assertIn("MD5 is unexpected", str(exc.exception))
            self.assertFalse((resource_dir / "truths.zip").exists())
            self.assertEqual(original_example_file, (resource_dir / "example-file").read_bytes())

    def test_resolve_mirrored_resources_example_01(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            resource_dir = self._copy_resource_directory(tmp_dir)
            md5_example_file = "34c96b1fdd79dc2c69a396f4c9935f9c"
            md5_truth_file = "f28e36759760c9520e7831aba86c4d23"

            self.assertFalse((resource_dir / "truths.zip").exists())
            resolve_mirrored_resources(resource_dir)
            self.assertTrue((resource_dir / "truths.zip").exists())
            self.assertEqual(md5_truth_file, _md5_of_file(resource_dir / "truths.zip"))
            self.assertEqual(md5_example_file, _md5_of_file(resource_dir / "example-file"))

    def test_resolve_mirrored_resources_example_02(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            resource_dir = self._copy_resource_directory(tmp_dir)
            md5_example_file = "34c96b1fdd79dc2c69a396f4c9935f9c"
            md5_truth_file = "f28e36759760c9520e7831aba86c4d23"

            self.assertFalse((resource_dir / "truths.zip").exists())
            resolve_mirrored_resources(resource_dir)
            self.assertTrue((resource_dir / "truths.zip").exists())
            self.assertEqual(md5_truth_file, _md5_of_file(resource_dir / "truths.zip"))
            self.assertEqual(md5_example_file, _md5_of_file(resource_dir / "example-file"))

            with patch(
                "tira.io_utils._download_file_with_md5", side_effect=ValueError("MD5 is unexpected")
            ) as download_file:
                resolve_mirrored_resources(resource_dir)
                self.assertTrue((resource_dir / "truths.zip").exists())
                self.assertEqual(md5_truth_file, _md5_of_file(resource_dir / "truths.zip"))
                self.assertEqual(md5_example_file, _md5_of_file(resource_dir / "example-file"))

            download_file.assert_not_called()

    def test_resolve_cache_dir_returns_target_dir_when_directory_is_target(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            cache_dir = Path(tmp_dir) / "CACHE_DIR"
            cache_dir.mkdir()

            self.assertEqual(cache_dir.resolve().absolute(), resolve_cache_dir(cache_dir))

    def test_resolve_cache_dir_prefers_target_dir_in_output(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            run_dir = Path(tmp_dir) / "run"
            cache_dir = run_dir / "output" / "CACHE_DIR"
            cache_dir.mkdir(parents=True)

            self.assertEqual(cache_dir.resolve().absolute(), resolve_cache_dir(run_dir))

    def test_resolve_cache_dir_returns_output_when_only_output_exists(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            run_dir = Path(tmp_dir) / "run"
            output_dir = run_dir / "output"
            output_dir.mkdir(parents=True)

            self.assertEqual(output_dir.resolve().absolute(), resolve_cache_dir(run_dir))

    def test_resolve_cache_dir_returns_input_directory_when_no_output_exists(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            run_dir = Path(tmp_dir) / "run"
            run_dir.mkdir()

            self.assertEqual(run_dir.resolve().absolute(), resolve_cache_dir(run_dir))

    def _copy_resource_directory(self, tmp_dir: str) -> Path:
        target_dir = Path(tmp_dir) / "resource-loading-from-webis"
        shutil.copytree(RESOURCE_LOADING_FROM_WEBIS, target_dir)
        self.assertEqual(
            ast.literal_eval((target_dir / ".mirrored-resources.json").read_text(encoding="utf-8"))["truths.zip"][
                "url"
            ],
            TRUTHS_ZIP_URL,
        )
        return target_dir

    def _download_to(self, target_file: Path):
        def side_effect(_url: str, _target_file: Path, _expected_md5: str):
            target_file.write_bytes(b"downloaded truths.zip")

        return side_effect


class MonitoredExecutionTest(unittest.TestCase):
    def test_output_directory_is_writable_for_dropped_capabilities(self):
        from tira.io_utils import MonitoredExecution

        seen = []
        ret = MonitoredExecution().run(lambda output_dir: seen.append(output_dir.stat().st_mode & 0o777))
        shutil.rmtree(ret)
        self.assertEqual([0o777], seen)
