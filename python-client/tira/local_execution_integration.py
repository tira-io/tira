import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

import docker
import pandas as pd
from docker.utils import parse_repository_tag

from tira.check_format import _fmt, log_message
from tira.io_utils import (
    environment_variables_require_network_access,
    environment_variables_to_forward,
    hostnames_required_for_network_access,
)
from tira.network_proxy import start_network_proxy
from tira.tirex_tracker import tirex_tracker_mounts_or_none

if TYPE_CHECKING:
    from .tira_client import TiraClient


def translate_tmp_dir_for_docker_mount(path: "str | Path") -> str:
    """Translate a path below the local temporary directory into the path that should be used as the
    *source* of a Docker/Podman bind mount.

    Background: tira-run creates temporary input/output directories (below tempfile.gettempdir(), i.e.,
    normally '/tmp', unless TMPDIR is configured differently) and mounts them into containers via
    something like 'docker run -v <host-path>:<container-path>'. The Docker/Podman daemon resolves
    <host-path> on the machine *it* runs on. Usually, this is the same machine that runs tira-run, so no
    translation is needed. However, if tira-run itself runs inside a container (e.g., when the host's
    Docker socket is bind-mounted into the tira-run container, a.k.a. "Docker outside of Docker"), the
    Docker/Podman daemon runs on the outer host and does not see tira-run's own filesystem. In that
    case, <host-path> has to be rewritten to the path under which the outer host's equivalent of
    tira-run's temporary directory is reachable.

    This translation is controlled via the TIRA_DOCKER_TMPDIR environment variable: if it is set, any
    path below the local temporary directory (tempfile.gettempdir(), which honors TMPDIR/TEMP/TMP, i.e.,
    usually '/tmp') is rewritten so that this prefix is replaced with the value of TIRA_DOCKER_TMPDIR.
    Paths outside of the local temporary directory are returned unchanged, and so is every path if
    TIRA_DOCKER_TMPDIR is not set.

    Both environment variables (TMPDIR and TIRA_DOCKER_TMPDIR) are read directly from the environment on
    every call, so changing them (e.g., via os.environ) takes effect immediately.

    Args:
        path: the path on the local filesystem (as seen by this Python process) that is about to be
            used as the source of a Docker/Podman bind mount.

    Returns:
        str: the (possibly translated) path to use as the source of the bind mount.

    Examples:
        Without TIRA_DOCKER_TMPDIR configured, paths are passed through unchanged::

            >>> import os
            >>> os.environ.pop("TIRA_DOCKER_TMPDIR", None) is None or True
            True
            >>> translate_tmp_dir_for_docker_mount("/tmp/tira-abc123")
            '/tmp/tira-abc123'

        With TIRA_DOCKER_TMPDIR configured, the local temporary directory prefix (e.g. '/tmp') is
        replaced::

            >>> os.environ["TIRA_DOCKER_TMPDIR"] = "/host-tmp"
            >>> translate_tmp_dir_for_docker_mount("/tmp/tira-abc123")
            '/host-tmp/tira-abc123'

        Paths outside of the local temporary directory are left untouched::

            >>> translate_tmp_dir_for_docker_mount("/srv/other-dir")
            '/srv/other-dir'
    """
    docker_tmp_dir = os.environ.get("TIRA_DOCKER_TMPDIR")

    if not docker_tmp_dir:
        return str(path)

    path = str(path)
    host_tmp_dir = tempfile.gettempdir().rstrip("/") or "/"

    if path != host_tmp_dir and not path.startswith(host_tmp_dir + "/"):
        return path

    return docker_tmp_dir.rstrip("/") + path[len(host_tmp_dir) :]


def _gpu_environment_and_device_requests() -> "Tuple[Dict[str, str], list]":
    """The environment variables and docker device requests that pass the GPUs of NVIDIA_VISIBLE_DEVICES on."""
    if "NVIDIA_VISIBLE_DEVICES" not in os.environ:
        return {}, []

    devices = os.environ["NVIDIA_VISIBLE_DEVICES"]
    environment = {"NVIDIA_VISIBLE_DEVICES": devices, "CUDA_VISIBLE_DEVICES": devices}
    return environment, [docker.types.DeviceRequest(device_ids=[str(devices)], capabilities=[["gpu"]])]


def ensure_accessible_for_container(directory: "Union[str, Path]", writable: bool) -> None:
    """Containers run with all capabilities dropped, so root in them has no DAC_OVERRIDE/DAC_READ_SEARCH and is treated
    like any other user. Directories that are bind-mounted must therefore be readable (and writable) for others."""
    if not sys.platform.startswith("linux") or str(directory).startswith("$PWD"):
        return
    directory = Path(directory)
    if writable and not directory.exists():
        directory.mkdir(parents=True)
        directory.chmod(0o777)
    needed = 0o7 if writable else 0o5
    if directory.stat().st_mode & needed != needed:
        raise PermissionError(
            f"The directory '{directory}' is not accessible in the container (which runs without capabilities). Make it"
            f" {'readable, writable and searchable' if writable else 'readable and searchable'} for all users, e.g.,"
            f" with: chmod o+{'rwx' if writable else 'rx'} '{directory}'"
        )


class LocalExecutionIntegration:
    def __init__(self, tira_client: "Any" = None) -> None:
        self.tira_client = tira_client
        self.running_docker_images: "Dict[Any, Any]" = {}
        self.docker_socket: Optional[str] = None
        self.__container_cli: Optional[str] = None

    def __docker_run_cpu_limits(self, cpu_count, platform):
        if cpu_count is None:
            return {}

        if str(platform).lower().startswith("linux/"):
            return {"nano_cpus": int(round(float(cpu_count) * 1_000_000_000))}

        return {"cpu_count": cpu_count}

    def oci_runtime(self) -> Optional[str]:
        """The OCI runtime (e.g., runsc) for containers, from the `tira_oci_runtime` key in the tira settings and/or
        the TIRA_OCI_RUNTIME environment variable. If both are configured, they must be identical."""
        from_env = os.environ.get("TIRA_OCI_RUNTIME") or None
        load_settings = getattr(self.tira_client, "load_settings", None)
        from_settings = (load_settings() if load_settings else {}).get("tira_oci_runtime") or None
        if from_env and from_settings and from_env != from_settings:
            raise ValueError(
                f"The OCI runtime is configured inconsistently: TIRA_OCI_RUNTIME={from_env!r} but tira_oci_runtime in "
                f"the tira settings is {from_settings!r}. Configure only one, or use the same value for both."
            )
        return from_env or from_settings

    def __oci_runtime_options(self) -> "Dict[str, Any]":
        runtime = self.oci_runtime()
        return {"runtime": runtime} if runtime else {}

    def __docker_run_security_options(self, platform) -> "Dict[str, Any]":
        options: "Dict[str, Any]" = {"privileged": False}
        if str(platform).lower().startswith("linux/"):
            options["cap_drop"] = ["ALL"]
            options["security_opt"] = ["no-new-privileges:true"]
        return options

    def __normalize_command(self, cmd, evaluator):
        to_normalize = {
            "inputRun": "/tira-data/input-run",
            "outputDir": "/tira-data/output",
            "inputDataset": "/tira-data/input",
        }

        if "inputRun" in cmd and evaluator:
            to_normalize["outputDir"] = "/tira-data/eval_output"
            to_normalize["inputDataset"] = "/tira-data/input_truth"

        for k, v in to_normalize.items():
            cmd = cmd.replace("$" + k, v).replace("${" + k + "}", v)

        return cmd

    def __normalize_path(self, path):
        beheaded_path = path if not str(path).startswith("$PWD") else str(path)[4:]
        beheaded_path = (
            os.path.abspath(".")
            if len(beheaded_path) == 0 or beheaded_path in ["/", "."]
            else beheaded_path[0].replace("/", "") + beheaded_path[1:]
        )
        return beheaded_path

    def construct_verbosity_output(self, input_dir, output_dir, image, command, original_args, additional_volumes=None):
        beheaded_input_dir = self.__normalize_path(input_dir)
        beheaded_output_dir = self.__normalize_path(output_dir)
        tira_run_input_dir = beheaded_input_dir if not str(beheaded_input_dir) == str(os.path.abspath(".")) else None
        tira_run_output_dir = (
            beheaded_output_dir if not str(beheaded_output_dir) == str(os.path.abspath("tira-output")) else None
        )
        tira_run_python_args = {k: v for k, v in original_args.items()}
        if type(tira_run_python_args["input_dir"]) is str and tira_run_python_args["input_dir"].startswith("$PWD"):
            tira_run_python_args["input_dir"] = self.__normalize_path(tira_run_python_args["input_dir"])
        if type(tira_run_python_args["output_dir"]) is str and tira_run_python_args["output_dir"].startswith("$PWD"):
            tira_run_python_args["output_dir"] = self.__normalize_path(tira_run_python_args["output_dir"])
        tira_run_args = [(k, v if type(v) is not str else f'"{v}"') for k, v in tira_run_python_args.items()]
        tira_run_args = [
            i.strip() for i in ["" if not tira_run_python_args[k] else f"{k}={v}" for k, v in tira_run_args] if i
        ]

        return {
            "tira-run-cli": "tira-run "
            + ("" if not tira_run_input_dir else f"--input-directory {tira_run_input_dir} ")
            + ("" if not tira_run_output_dir else f"--output-directory {tira_run_output_dir} ")
            + (
                f'--approach {original_args["identifier"]} '
                if "identifier" in original_args and original_args["identifier"] is not None
                else f'--image {image} --command \'{original_args["command"]}\''
            ),
            "tira-run-python": "tira.run(" + ", ".join(tira_run_args) + ")",
            "docker": (
                f"docker run --rm -ti -v {input_dir}:/tira-data/input:ro -v {output_dir}:/tira-data/output:rw"
                + "".join(f" -v {v}" for v in additional_volumes or [])
                + f" --entrypoint sh {image} -c '{command}'"
            ),
        }

    def build_docker_image(
        self,
        path,
        tag,
        dockerfile,
        build_args: "Optional[str]" = None,
        platform="linux/amd64",
    ):
        container_cli = self.get_container_cli()
        cmd = [
            container_cli,
            "build",
            "--platform",
            platform,
            "-f",
            str(dockerfile),
            "-t",
            str(tag),
        ]
        if build_args is not None and len(build_args) > 0:
            cmd += build_args.split()
        if container_cli == "podman":
            cmd += ["--format", "docker"]
        cmd += [str(path)]
        image_build_code = subprocess.call(cmd)

        if image_build_code != 0:
            raise ValueError(
                f"Building the docker image failed with error code {image_build_code}. See above for details.\n\tThe command was {' '.join(cmd)}"
            )

        self.verify_image(tag, platform)
        print("\n\n Image build successfully.\n\n")

    def verify_image(self, image, platform):
        client = self.__docker_client()
        inspect_result = client.api.inspect_image(image)
        allowed = set([platform])
        architecture = "unknown"
        image_os = "unknown"

        if inspect_result and "Architecture" in inspect_result:
            architecture = inspect_result["Architecture"]
        if inspect_result and "Os" in inspect_result:
            image_os = inspect_result["Os"]

        if f"{image_os}/{architecture}" not in allowed:
            raise ValueError(
                f"The platform {image_os}/{architecture} of the Docker image is not supported in the cluster for the task. Allowed platforms are {allowed}."
            )

    def ensure_image_available_locally(self, image: "Any", client: "Any" = None) -> "Any":
        container_cli = self.get_container_cli()
        try:
            output = subprocess.check_output([container_cli, "images", "-q", image])
            if len(output) > 0:
                return
        except Exception:
            pass

        if client:
            try:
                if any(image in str(i) for i in client.images.list()):
                    return
            except Exception:
                pass

        print("# Pull Image\n\n")
        image_pull_code = subprocess.call([container_cli, "pull", image])

        if image_pull_code != 0 and "GITHUB_ACTION" in os.environ:
            print("Skip pulling of image because everything is executed within github.")
            return

        if image_pull_code != 0:
            if client is None:
                client = self.__docker_client()
            try:
                client.images.pull(image)
                image_pull_code = 0
            except Exception:
                image_pull_code = 1

        if image_pull_code != 0:
            raise ValueError(
                f"Image could not be successfully pulled. Got return code {image_pull_code}. (expected 0.)"
            )

        print("\n\n Image pulled successfully.\n\nI will now run the software.\n\n")

    def extract_entrypoint(self, image):
        image_name = image
        docker_client = self.__docker_client()
        self.ensure_image_available_locally(image_name, docker_client)
        image = docker_client.images.get(image_name)
        ret = image.attrs["Config"]["Entrypoint"]
        if not ret:
            return None

        for i in deepcopy(ret):
            if i.startswith("[") and i.endswith("]"):
                print(i)
                ret = json.loads(i)
                break

        return self.make_command_absolute(image_name, " ".join(ret))

    def make_command_absolute(self, image_name, command):
        from tira.third_party_integrations import (
            extract_to_be_executed_notebook_from_command_or_none,
        )

        executable = extract_to_be_executed_notebook_from_command_or_none(command)

        if not executable or executable.startswith("/") or executable.startswith("'/") or executable.startswith('"/'):
            return command
        else:
            return command.replace(
                executable,
                (self.docker_image_work_dir(image_name) + "/" + executable).replace("//", "/").replace("/./", "/"),
            )

    def get_container_cli(self) -> str:
        if self.__container_cli is not None:
            return self.__container_cli

        docker_socket = self.get_valid_docker_socket()
        if docker_socket is not None and "podman" in docker_socket.lower():
            commands = ("podman",)
        elif docker_socket is not None and "docker" in docker_socket.lower():
            commands = ("docker",)
        else:
            commands = ("docker", "podman")

        for command in commands:
            if shutil.which(command):
                self.__container_cli = command
                return self.__container_cli

        raise ValueError("Neither Docker nor Podman is installed.")

    def __docker_linux_sockets(self) -> list[str]:
        ret = ["/var/run/docker.sock"]
        ret += [
            os.path.expanduser("~/.docker/desktop/docker.sock"),
        ]

        try:
            ret += ["/run/user/" + str(os.getuid()) + "/podman/podman.sock"]
        except Exception:
            pass

        return ret + ["/run/podman/podman.sock"]

    def docker_is_installed_failsave(self) -> bool:
        return self.__docker_client() is not None

    def verify_tmp_directory_is_usable_by_docker(self, image: str = "docker.io/bash:alpine3.16") -> None:
        """Verify that the configured temporary directory (i.e., the directory returned by
        tempfile.gettempdir(), which honors the TMPDIR/TEMP/TMP environment variables) can be used to
        exchange data with Docker/Podman containers via bind mounts.

        This creates one temporary input directory and one temporary output directory, writes a marker
        file into the input directory, and runs them through the same code path (run()) used to execute
        real software submissions, which mounts the directories into a minimal container that reads the
        marker file and appends to it in the output directory. This implicitly also exercises
        translate_tmp_dir_for_docker_mount(), i.e., a misconfigured TIRA_DOCKER_TMPDIR is caught here as
        well. Afterwards, this verifies that the expected content was produced on the host.

        Raises a ValueError with a human-readable explanation (hinting at a possibly misconfigured
        TMPDIR) if the check fails.
        """
        marker = str(uuid.uuid4())
        appended = "-appended"
        expected = marker + appended

        with tempfile.TemporaryDirectory() as input_dir, tempfile.TemporaryDirectory() as output_dir:
            (Path(input_dir) / "input.txt").write_text(marker)
            Path(input_dir).chmod(0o755)
            Path(output_dir).chmod(0o777)

            try:
                self.run(
                    image=image,
                    command=(
                        "cat /tira-data/input/input.txt > /tira-data/output/output.txt && "
                        f"printf '%s' '{appended}' >> /tira-data/output/output.txt"
                    ),
                    input_dir=input_dir,
                    output_dir=output_dir,
                )
            except Exception as e:
                raise ValueError(
                    f"Could not use the temporary directory '{tempfile.gettempdir()}' to exchange data with"
                    f" {self.get_container_cli().capitalize()}: {e!r}\n\tThis might indicate that TMPDIR is"
                    " configured incorrectly, e.g., pointing to a location that is not shared with/accessible"
                    " by the Docker/Podman daemon."
                ) from e

            output_file = Path(output_dir) / "output.txt"
            actual = output_file.read_text() if output_file.exists() else None

            if actual != expected:
                raise ValueError(
                    f"Reading from and writing to the temporary directory '{tempfile.gettempdir()}' via"
                    f" {self.get_container_cli().capitalize()} did not produce the expected result (expected"
                    f" '{expected}', got '{actual}').\n\tThis might indicate that TMPDIR is configured"
                    " incorrectly, e.g., pointing to a location that is not shared with/accessible by the"
                    " Docker/Podman daemon."
                )

    def __docker_client_for_environment(self, environ: dict[str, str]) -> docker.DockerClient:
        client = docker.from_env(environment=environ)
        try:
            assert len(client.images.list()) >= 0
            assert len(client.containers.list()) >= 0
            return client
        except Exception:
            client.close()
            raise

    def get_valid_docker_socket(self) -> Optional[str]:
        if self.docker_socket is not None:
            return self.docker_socket

        configured_socket = os.environ.get("DOCKER_HOST")
        if configured_socket is not None:
            client = self.__docker_client_for_environment(os.environ.copy())
            client.close()
            self.docker_socket = configured_socket
            return self.docker_socket

        if sys.platform != "linux":
            return None

        last_error = None
        for docker_socket_file in self.__docker_linux_sockets():
            if not os.path.exists(docker_socket_file) or not stat.S_ISSOCK(os.stat(docker_socket_file).st_mode):
                continue

            docker_socket = "unix://" + docker_socket_file
            environ = os.environ.copy()
            environ["DOCKER_HOST"] = docker_socket
            try:
                client = self.__docker_client_for_environment(environ)
                client.close()
                self.docker_socket = docker_socket
                logging.warning(
                    "Set DOCKER_HOST to '%s'. Prevent this by explicitly setting the DOCKER_HOST environment variable.",
                    docker_socket,
                )
                return self.docker_socket
            except Exception as error:
                last_error = error

        if last_error is not None:
            raise last_error
        return None

    def __docker_client(self) -> docker.DockerClient:
        try:
            environ = os.environ.copy()
            docker_socket = self.get_valid_docker_socket()
            if docker_socket is not None:
                environ["DOCKER_HOST"] = docker_socket

            return self.__docker_client_for_environment(environ)
        except Exception as e:
            raise ValueError("It seems like docker is not installed?", e)

    def docker_client_is_authenticated(self, client: "Optional[TiraClient]" = None) -> bool:
        if not client:
            client = self.__docker_client()

        auth_config = client.api._auth_configs
        if (
            not self.tira_client.docker_registry()
            or "auths" not in auth_config
            or self.tira_client.docker_registry() not in auth_config["auths"]
        ):
            return False

        auth_config = auth_config["auths"][self.tira_client.docker_registry()]

        if not auth_config or "username" not in auth_config or "password" not in auth_config:
            return False

        login_response = client.login(
            username=auth_config["username"],
            password=auth_config["password"],
            registry=self.tira_client.docker_registry(),
        )

        return (
            "username" in login_response
            and "password" in login_response
            and auth_config["username"] == login_response["username"]
            and auth_config["password"] == login_response["password"]
        ) or ("Status" in login_response and "login succeeded" == login_response["Status"].lower())

    def login_docker_client(self, task_name: "Any", team_name: "Any", client: "Any" = None) -> "Any":
        if not client:
            client = self.__docker_client()

        if self.docker_client_is_authenticated(client):
            return True

        docker_user, docker_password, docker_registry = self.tira_client.docker_credentials(task_name, team_name)

        if not docker_user or not docker_password or not docker_registry:
            print('Please login. Run "tira-cli login --token YOUR-TOKEN-HERE"')
            raise ValueError('Please login. Run "tira-cli login --token YOUR-TOKEN-HERE"')

        # print('Login: ', docker_user, docker_password, docker_registry)
        login_response = client.login(username=docker_user, password=docker_password, registry=docker_registry)

        if "Status" not in login_response or "login succeeded" != login_response["Status"].lower():
            print('Credentials are not valid, please run "tira-cli login --token YOUR-TOKEN-HERE"')
            raise ValueError(f"Login was not successfull, got: {login_response}")

        return True

    def run_and_return_tira_execution(self, task, dataset_directory, team, system_details):
        image = system_details["public_image_name"]
        command = system_details["command"]
        input_docker_software = system_details["input_docker_software"]
        docker_software_id_to_output = {}

        dataset_name = dataset_directory.split("/")[-1]
        log_file = Path(f"{self.tira_client.tira_cache_dir}/.archived/local-executions.jsonl")

        if not log_file.exists():
            with open(log_file, "w") as f:
                f.write("")

        with open(log_file, "r") as f:
            for l in f:
                try:
                    l = json.loads(l)
                    if (
                        l["dataset_directory"] == dataset_directory
                        and l["team"] == team
                        and l["task"] == task
                        and l["image"] == image
                        and l["command"] == command
                    ):
                        return l
                except:
                    pass

        if input_docker_software:
            for i in input_docker_software:
                if i["docker_software_id"] not in docker_software_id_to_output:
                    docker_software_id_to_output[i["docker_software_id"]] = self.run_and_return_tira_execution(
                        task, dataset_directory, team, i
                    )

        run_id = str(uuid.uuid4())
        output_dir = (
            Path(self.tira_client.tira_cache_dir) / "extracted_runs" / task / dataset_name / team / run_id / "output"
        )

        ret = {
            "task": task,
            "dataset": dataset_name,
            "dataset_directory": dataset_directory,
            "team": team,
            "run_id": run_id,
            "image": image,
            "command": command,
            "docker_software_id_to_output": docker_software_id_to_output,
            "output_dir": str(output_dir),
        }

        output_dir.mkdir(parents=True)
        output_dir.chmod(0o777)
        self.run(
            image=image,
            command=command,
            input_dir=dataset_directory,
            output_dir=output_dir,
            input_run=(
                None
                if len(docker_software_id_to_output) != 1
                else list(docker_software_id_to_output.values())[0]["output_dir"]
            ),
            docker_software_id_to_output={k: v["output_dir"] for k, v in docker_software_id_to_output.items()},
        )

        if (output_dir / ".tracking-results.yml").exists():
            shutil.move(
                output_dir / ".tracking-results.yml",
                output_dir.parent / ".tracking-results.yml",
            )

        with open(log_file, "a") as f:
            f.write(json.dumps(ret) + "\n")

        return ret

    def tirex_tracker_available_in_docker_image(self, image: str, client: "Optional[DockerClient]" = None) -> bool:
        if client is None:
            client = self.__docker_client()

        volumes = tirex_tracker_mounts_or_none()
        if not volumes:
            return False

        try:
            help_response = client.containers.run(
                image,
                entrypoint="sh",
                command="-c '/tracked --help'",
                volumes=volumes,
                detach=False,
                **self.__oci_runtime_options(),
                remove=True,
                network_disabled=True,
            ).decode("UTF-8")
        except docker.errors.ContainerError:
            return False

        return "Measures runtime, energy, and many other" in help_response

    def __start_network_proxy_if_needed(
        self,
        client,
        allow_network: bool,
        network_allowlist,
        output_dir=None,
        access_log_name: str = "network-access.log",
    ):
        """Returns a tuple (network_proxy, network_kwargs) where network_kwargs are the docker
        'containers.run' kwargs to (fully, restrictedly, or not at all) connect the sandboxed execution
        container to the network, depending on 'allow_network' and 'network_allowlist'. If 'output_dir'
        is set, the number of requests per hostname the proxy granted or refused access to are written
        to '{output_dir}/../{access_log_name}' once the proxy is stopped."""
        if not network_allowlist:
            return None, {"network_disabled": not allow_network}

        allowed_hostnames = sorted(set(network_allowlist))
        log_message(
            "Network access during execution is restricted to: " + ", ".join(allowed_hostnames),
            _fmt.OK,
        )

        access_log_file = None
        if output_dir:
            access_log_file = Path(output_dir).parent / access_log_name

        network_proxy = start_network_proxy(client, allowed_hostnames, access_log_file=access_log_file)
        return network_proxy, {"network": network_proxy.network.name}

    def evaluate(
        self,
        eval_dir: Path,
        output_dir: Path,
        allow_network: bool,
        evaluate: dict,
        client=None,
        network_allowlist: "Optional[List[str]]" = None,
    ):
        if not client:
            client = self.__docker_client()

        ensure_accessible_for_container(eval_dir, writable=True)
        evaluation_volumes = {str(eval_dir): {"bind": "/tira-data/eval_output", "mode": "rw"}}
        evaluate_config = evaluate

        if type(evaluate) is dict and evaluate["evaluator_id"]:
            allow_network = bool(evaluate.get("allow_network", allow_network))
            network_allowlist = evaluate.get("network_allowlist", network_allowlist)
            ensure_accessible_for_container(evaluate["truth_directory"], writable=False)
            ensure_accessible_for_container(output_dir, writable=False)
            evaluation_volumes[str(evaluate["truth_directory"])] = {
                "bind": "/tira-data/input_truth",
                "mode": "ro",
            }
            evaluation_volumes[str(output_dir)] = {
                "bind": "/tira-data/input-run",
                "mode": "ro",
            }

            evaluate, image, command = (
                None,
                evaluate["evaluator_git_runner_image"],
                evaluate["evaluator_git_runner_command"],
            )
        elif type(evaluate) is not str:
            raise ValueError("ToDo Implement this case. I.e., set evaluate variable")

        if image is None or command is None:
            evaluate, image, command = self.__extract_image_and_command(evaluate, evaluator=True)

        command = self.__normalize_command(command, True)
        logging.debug(
            f"Evaluate software with: docker run --rm -ti -v {output_dir}:/tira-data/input -v"
            f" {output_dir}/:/tira-data/output --entrypoint sh {image} -c '{command}'"
        )

        environment, device_requests = _gpu_environment_and_device_requests()

        if isinstance(evaluate_config, dict):
            environment.update(environment_variables_to_forward(evaluate_config.get("forward_environment_variable")))

        derived_hostnames = hostnames_required_for_network_access(environment)
        if derived_hostnames:
            network_allowlist = list({*(network_allowlist or []), *derived_hostnames})

        network_proxy, network_kwargs = self.__start_network_proxy_if_needed(
            client, allow_network, network_allowlist, output_dir, access_log_name="network-access-evaluator.log"
        )
        if network_proxy:
            environment.update(network_proxy.environment_variables)

        # Translate temporary-directory mount sources (e.g., when tira-run itself runs inside a
        # container, see translate_tmp_dir_for_docker_mount() for details).
        evaluation_volumes = {translate_tmp_dir_for_docker_mount(k): v for k, v in evaluation_volumes.items()}

        container = client.containers.run(
            image,
            entrypoint="sh",
            command=f'-c "{command}; sleep .1"',
            volumes=evaluation_volumes,
            detach=True,
            remove=True,
            environment=environment,
            device_requests=device_requests,
            **self.__oci_runtime_options(),
            **network_kwargs,
        )

        try:
            for line in container.attach(stdout=True, stream=True, logs=True):
                print(line.decode("utf-8"), flush=True)
        finally:
            if network_proxy:
                network_proxy.stop()

    def run_workflow(
        self,
        identifier=None,
        image=None,
        command=None,
        input_dir=None,
        output_dir=None,
        evaluate=False,
        dry_run=False,
        docker_software_id_to_output=None,
        software_id=None,
        allow_network=False,
        input_run=None,
        additional_volumes=None,
        eval_dir="tira-evaluation",
        gpu_count=0,
        cpu_count=None,
        mem_limit=None,
        gpu_device_ids=None,
        forward_environment_variables=None,
        mount_directory=None,
        platform="linux/amd64",
        task_workflow_configuration=None,
        software_workflow_configuration=None,
        dynamic_mounts=None,
    ):
        from tira.workflows import run_workflow

        mount_directory = {}
        cache_directory = {}
        from shutil import copy2, copytree

        if dynamic_mounts:
            from tira.third_party_integrations import temporary_directory

            for k, v in dynamic_mounts.items():

                if v["source"] == "EMPTY_DIR" and v["mode"] == "rw":
                    cache_directory[k] = temporary_directory()
                elif Path(v["source"]).is_dir() and v["mode"] == "rw":
                    cache_directory[k] = temporary_directory() / "cache"
                    copytree(v["source"], cache_directory[k])
                elif Path(v["source"]).is_dir() and v["mode"] == "ro":
                    cache_directory[k] = v["source"]
                else:
                    mount_directory[k] = temporary_directory()

            print("cache_directory", cache_directory)
            print("mount_directory", mount_directory)

        if not software_workflow_configuration:
            software_workflow_configuration = {}

        software_workflow_configuration["image"] = image
        if "command" not in software_workflow_configuration:
            software_workflow_configuration["command"] = command

        def run_tmp(i):
            run_results = run_workflow(
                input_dir,
                task_workflow_configuration["name"],
                task_workflow_configuration,
                software_workflow_configuration,
                allow_network=allow_network,
                additional_volumes=additional_volumes,
                gpu_device_ids=gpu_device_ids,
                tira=self.tira_client,
                forward_environment_variables=forward_environment_variables,
                cache_directory=cache_directory,
                mount_directory=mount_directory,
                platform=platform,
                gpu_count=gpu_count,
                cpu_count=cpu_count,
                mem_limit=mem_limit,
            )
            os.rmdir(i)
            print(run_results.message)
            copytree(run_results.run / "output", i)

            # The network proxy (if used) writes the per-hostname access counts next to the execution's
            # own output directory (i.e., into 'run_results.run', see
            # 'LocalExecutionIntegration.__start_network_proxy_if_needed'). Since only the 'output'
            # directory is copied out of 'run_results.run' above, we also copy this log file (if
            # present) next to the final output directory so that it is not silently dropped.
            access_log_file = run_results.run / "network-access.log"
            if access_log_file.is_file():
                try:
                    copy2(access_log_file, i.parent / "network-access.log")
                except Exception:
                    print(f"Could not copy the network access log {access_log_file}.")

            try:
                print((run_results.run / "stdout.txt").read_text())
            except Exception:
                pass

            try:
                print((run_results.run / "stderr.txt").read_text(), file=sys.stderr)
            except Exception:
                pass

            for k in cache_directory.keys():
                try:
                    copytree(run_results.run / k, i.parent / k)
                except Exception:
                    print("something failed ....")
                    pass

        run_tmp(output_dir)

    def run(
        self,
        identifier=None,
        image=None,
        command=None,
        input_dir=None,
        output_dir=None,
        evaluate=False,
        dry_run=False,
        docker_software_id_to_output=None,
        software_id=None,
        allow_network=False,
        input_run=None,
        additional_volumes=None,
        eval_dir="tira-evaluation",
        gpu_count=0,
        cpu_count=None,
        mem_limit=None,
        gpu_device_ids=None,
        forward_environment_variables=None,
        mount_directory=None,
        platform="linux/amd64",
        task_workflow_configuration=None,
        software_workflow_configuration=None,
        dynamic_mounts=None,
        network_allowlist: "Optional[List[str]]" = None,
    ):
        if task_workflow_configuration is not None or software_workflow_configuration is not None:
            self.run_workflow(
                identifier,
                image,
                command,
                input_dir,
                output_dir,
                evaluate,
                dry_run,
                docker_software_id_to_output,
                software_id,
                allow_network,
                input_run,
                additional_volumes,
                eval_dir,
                gpu_count,
                cpu_count,
                mem_limit,
                gpu_device_ids,
                forward_environment_variables,
                mount_directory,
                platform,
                task_workflow_configuration,
                software_workflow_configuration,
                dynamic_mounts,
            )
            return

        previous_stages = []
        original_args = {
            "identifier": identifier,
            "image": image,
            "command": command,
            "input_dir": input_dir,
            "output_dir": output_dir,
            "evaluate": evaluate,
            "dry_run": dry_run,
            "docker_software_id_to_output": docker_software_id_to_output,
            "software_id": software_id,
        }
        s_id = "unknown-software-id"
        if image is None or command is None:
            ds = self.tira_client.docker_software(approach=identifier, software_id=software_id)
            image, command, s_id, previous_stages = (
                ds["tira_image_name"],
                ds["command"],
                ds["id"],
                ds["ids_of_previous_stages"],
            )
        if not dry_run:
            client = self.__docker_client()

        command = self.__normalize_command(command, False)

        if not input_dir or not output_dir:
            raise ValueError("please pass input_dir and output_dir")

        input_dir = os.path.abspath(input_dir) if not str(input_dir).startswith("$PWD") else input_dir
        output_dir = os.path.abspath(output_dir) if not str(output_dir).startswith("$PWD") else output_dir

        docker_software_id_to_output = (
            {} if not docker_software_id_to_output else deepcopy(docker_software_id_to_output)
        )

        for previous_stage in previous_stages:
            if previous_stage in docker_software_id_to_output.keys():
                continue

            tmp_prev_stages = self.run(
                software_id=previous_stage,
                identifier=None,
                image=None,
                command=None,
                input_dir=input_dir,
                evaluate=False,
                dry_run=dry_run,
                output_dir=tempfile.TemporaryDirectory("-staged-execution-" + previous_stage).name + "/output",
                docker_software_id_to_output=docker_software_id_to_output,
            )
            for k, v in tmp_prev_stages.items():
                docker_software_id_to_output[k] = v

        verbose_data = self.construct_verbosity_output(
            input_dir, output_dir, image, command, original_args, additional_volumes
        )
        logging.debug(
            f'Docker:\n\t{verbose_data["docker"]}\n\ntira-run'
            f' (python):\n\t{verbose_data["tira-run-python"]}\n\ntira-run (CLI):\n\t{verbose_data["tira-run-cli"]}\n\n'
        )

        if dry_run:
            return verbose_data

        ensure_accessible_for_container(input_dir, writable=False)
        ensure_accessible_for_container(output_dir, writable=True)
        volumes = {
            str(input_dir): {"bind": "/tira-data/input", "mode": "ro"},
            str(output_dir): {"bind": "/tira-data/output", "mode": "rw"},
        }

        if input_run:
            volumes[str(input_run)] = {"bind": "/tira-data/input-run", "mode": "ro"}

        for k, v in docker_software_id_to_output.items():
            volumes[str(os.path.abspath(v))] = {
                "bind": "/tira-data/input-run",
                "mode": "ro",
            }

        if additional_volumes:
            for v in additional_volumes:
                from tira.io_utils import extract_volume_mounts

                volume_dir, volume_bind, volume_mode = extract_volume_mounts(v)
                volume_dir = str(os.path.abspath(volume_dir))
                if volume_dir in volumes and volumes[volume_dir]["bind"] != volume_bind:
                    raise ValueError(f"Volume to mount is multiple times defined: {volume_dir}")
                volumes[volume_dir] = {"bind": volume_bind, "mode": volume_mode}

        self.ensure_image_available_locally(image, client)
        environment = {
            "outputDir": "/tira-data/output",
            "inputDataset": "/tira-data/input",
            "TIRA_DATASET_ID": "id",
            "TIRA_OUTPUT_DIR": "/tira-data/output",
            "TIRA_INPUT_DATASET": "/tira-data/input",
        }

        if mount_directory:
            for i, (k, v) in enumerate(mount_directory.items()):
                target_dir = f"/tira-data/mounted/{i}"
                volume_dir = v["path"] if isinstance(v, dict) else v
                volume_mode = v.get("mode", "ro") if isinstance(v, dict) else "ro"
                volumes[volume_dir] = {"bind": target_dir, "mode": volume_mode}
                environment[k] = target_dir

        if input_run:
            environment["inputRun"] = "/tira-data/input-run"

        device_requests = []
        if gpu_count != 0:
            device_requests = [docker.types.DeviceRequest(count=gpu_count, capabilities=[["gpu"]])]
        elif gpu_device_ids:
            device_requests = [
                docker.types.DeviceRequest(device_ids=[str(i)], capabilities=[["gpu"]]) for i in gpu_device_ids
            ]
            environment["NVIDIA_VISIBLE_DEVICES"] = gpu_device_ids[0]
            environment["CUDA_VISIBLE_DEVICES"] = gpu_device_ids[0]

        openai_env = environment_variables_to_forward(forward_environment_variables)
        if openai_env is not None and len(openai_env) > 0:
            environment.update(openai_env)

        derived_hostnames = hostnames_required_for_network_access(environment)
        if derived_hostnames:
            network_allowlist = list({*(network_allowlist or []), *derived_hostnames})
        elif network_allowlist is None and environment_variables_require_network_access(environment):
            # A group required network access but we could not derive its hostname(s), fall back to
            # unrestricted network access for backwards compatibility.
            allow_network = True

        entrypoint = "sh"
        entrypoint_flags = "-c"
        if self.tirex_tracker_available_in_docker_image(image, client):
            volumes.update(tirex_tracker_mounts_or_none())
            entrypoint = "/tracked"
            entrypoint_flags = "-o /tira-data/output/.tracking-results.yml -f irmetadata"

        network_proxy, network_kwargs = self.__start_network_proxy_if_needed(
            client, allow_network, network_allowlist, output_dir
        )
        if network_proxy:
            environment.update(network_proxy.environment_variables)

        # Translate temporary-directory mount sources (e.g., when tira-run itself runs inside a
        # container, see translate_tmp_dir_for_docker_mount() for details).
        volumes = {translate_tmp_dir_for_docker_mount(k): v for k, v in volumes.items()}

        container = client.containers.run(
            image,
            entrypoint=entrypoint,
            command=f'{entrypoint_flags} "sleep .1; {command}"',
            environment=environment,
            volumes=volumes,
            detach=True,
            remove=True,
            device_requests=device_requests,
            mem_limit=mem_limit,
            **self.__docker_run_cpu_limits(cpu_count, platform),
            **self.__docker_run_security_options(platform),
            **self.__oci_runtime_options(),
            platform=platform,
            **network_kwargs,
        )

        self.running_docker_images[container.id] = container
        try:
            for line in container.attach(stdout=True, stream=True, logs=True):
                print(line.decode("utf-8"))

            return_code = container.wait()
            # TODO: add flag to fail if the return_code["StatusCode"]) is not 0, to have this, we first need to fix the bug in the tirex tracker to properly forward return codes
        finally:
            self.running_docker_images.pop(container.id, None)
            if network_proxy:
                network_proxy.stop()

        if evaluate:
            self.evaluate(eval_dir, output_dir, allow_network, client, network_allowlist=network_allowlist)

        if evaluate:
            approach_name = identifier if identifier else f'"{command}"@{image}'
            eval_results = {"approach": approach_name, "evaluate": evaluate}
            eval_results.update(self.load_output_of_directory(Path(eval_dir), evaluation=True))
            return self.load_output_of_directory(Path(eval_dir)), pd.DataFrame([eval_results])
        else:
            docker_software_id_to_output[s_id] = output_dir
            return docker_software_id_to_output

    def stop_run(self, id):
        if id not in self.running_docker_images:
            raise ValueError(f"Could not find a running docker image with id {id}.")

        self.running_docker_images[id].kill()

    def kill_all_running_containers(self):
        for id in list(self.running_docker_images.keys()):
            try:
                self.stop_run(id)
            except Exception as e:
                msg = f"Could not stop running docker image with id {id}. Got: {e!r}"
                print(msg)
                logging.exception(msg)

    def docker_image_work_dir(self, image):
        image = self.__docker_client().images.get(image).attrs["Config"]
        return "/" + image.get("WorkingDir", "")

    def export_file_from_software(self, container_path, host_path, identifier=None, image=None, software_id=None):
        """
        Export a file specified by container_path' from a software to the host_path at the host.
        """
        if image is None:
            ds = self.tira_client.docker_software(approach=identifier, software_id=software_id)
            image = ds["tira_image_name"]

        client = self.__docker_client()
        self.ensure_image_available_locally(image, client)
        docker_container = client.containers.create(image)
        strm, stat = docker_container.get_archive(container_path, None)

        with open(host_path, "wb") as f:
            for i in strm:
                f.write(i)

        tf = tarfile.open(host_path, mode="r")
        tf = tf.extractfile(stat["name"]).read()

        with open(host_path, "wb") as f:
            f.write(tf)

        docker_container.remove()

    def export_submission_from_jupyter_notebook(self, notebook):
        if not os.path.isfile(notebook):
            print(
                f"The notebook {notebook} does not exist. I can not continue.",
                file=sys.stderr,
            )

            if "/" in notebook:
                try:
                    notebook = "/".join(notebook.split("/")[:-1])
                    print(
                        f"The directory {notebook} contains the files {os.listdir(notebook)}. Maybe you did mean one of"
                        " those?",
                        file=sys.stderr,
                    )
                except Exception:
                    pass

            return None

        ret = []

        ret += [
            "TIRA_COMMAND=/workspace/run-pyterrier-notebook.py --input ${TIRA_INPUT_DIRECTORY} --output"
            " ${TIRA_OUTPUT_DIRECTORY} --notebook /workspace/" + notebook.split("/")[-1]
        ]
        notebook_content = json.load(open(notebook, "r"))
        print(f"TODO: process content {notebook_content}.")

        return "\n".join(ret)

    def normalize_image_name(self, image, required_prefix):
        if required_prefix and not image.startswith(required_prefix):
            ret = (
                (required_prefix + "/" + (image + ":").split(":")[0][:10]).replace("//", "/")
                + ":"
                + (image.split(":")[-1] if ":" in image else "latest")
            )
            return ret.replace("-:", ":").replace("::", ":").replace("/:", ":")
        else:
            return image

    def show_docker_progress(self, line, tasks):
        from tqdm import tqdm

        if "status" not in line or (
            line["status"] != "Downloading" and line["status"] != "Extracting" and line["status"] != "Pushing"
        ):
            # skip other statuses
            return

        id = f'{line["id"]}--{line["status"]}'

        if id not in tasks:
            tasks[id] = tqdm(position=len(tasks) + 1, desc=f'{line["status"]} ({line["id"]}):')

        try:
            tasks[id].update(line["progressDetail"]["total"])
        except Exception:
            pass

    def push_image(self, image, required_prefix=None, task_name=None, team_name=None):
        client = self.__docker_client()
        if not self.docker_client_is_authenticated(client):
            self.login_docker_client(task_name, team_name, client)
        new_image = image
        if required_prefix and not image.startswith(required_prefix):
            new_image = self.normalize_image_name(image, required_prefix)
            print(f'I tag the image "{image}" as "{new_image}" for upload to TIRA (only internal).')
            repository, tag = parse_repository_tag(new_image)
            client.images.get(image).tag(repository, tag=tag)
            image = new_image

        tasks = {}
        push_response = ""
        for line in client.images.push(image, stream=True, decode=True):
            push_response += str(line)
            self.show_docker_progress(line, tasks)

        if "error" in push_response:
            print(push_response)
            raise ValueError("Could not push image")
        return new_image

    def push_image_third_party_registry(self, image, remote_tag):
        client = docker.from_env()
        client.images.get(image).tag(remote_tag)

        tasks = {}
        push_response = ""
        for line in client.images.push(remote_tag, stream=True, decode=True):
            push_response += str(line)
            self.show_docker_progress(line, tasks)

        if "error" in push_response:
            print(push_response)
            raise ValueError("Could not push image")
        return remote_tag
