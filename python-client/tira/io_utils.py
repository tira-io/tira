from __future__ import annotations

import gzip
import hashlib
import io
import json
import logging
import os
import platform
import stat
import sys
import tempfile
import unicodedata
import uuid
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime as dt
from glob import glob
from pathlib import Path
from subprocess import CalledProcessError, check_output
from typing import (
    Any,
    Callable,
    Dict,
    Generator,
    Iterable,
    List,
    Mapping,
    Optional,
    Tuple,
    Union,
)

import pandas as pd
import requests
from tqdm import tqdm

from tira.check_format import FormatMsgType, _fmt, clean_logger, log_message
from tira.tira_client import TiraClient
from tira.tirex_tracker import find_tirex_tracker_executable_or_none


def dataset_as_dataframe(
    dataset_id_or_path: "Union[str, Path]",
    dataset_format: str,
    tira_client: "Optional[TiraClient]" = None,
):
    """Load all entries in a dataset (either a local directory passed as Path or the TIRA ID of a dataset) in the specified format.

    Args:
        dataset_id_or_path (Union[str, Path]): the dataset that should be iterated, either as a path to a local dataset directory or the ID of a TIRA dataset.
        dataset_format (str): The format of the dataset.
        tira_client (TiraClient, optional): The rest API client to load the dataset in case the dataset is provided as ID. Defaults to None to use the default REST API.

    Returns:
        pd.DataFrame: The entries in the dataset parsed into a pandas DataFrame.
    """
    import pandas as pd

    ret = [i for i in dataset_as_iterator(dataset_id_or_path, dataset_format, tira_client)]
    return pd.DataFrame(ret)


def dataset_as_iterator(
    dataset_id_or_path: "Union[str, Path]",
    dataset_format: str,
    tira_client: "Optional[TiraClient]" = None,
):
    """Load all entries in a dataset (either a local directory passed as Path or the TIRA ID of a dataset) in the specified format.

    Args:
        dataset_id_or_path (Union[str, Path]): the dataset that should be iterated, either as a path to a local dataset directory or the ID of a TIRA dataset.
        dataset_format (str): The format of the dataset.
        tira_client (TiraClient, optional): The rest API client to load the dataset in case the dataset is provided as ID. Defaults to None to use the default REST API.

    Yields:
        ANY: the entries in the dataset parsed in the specified format.
    """
    if Path(dataset_id_or_path).exists():
        dataset = Path(dataset_id_or_path)
    else:
        if tira_client is None:
            from tira.rest_api_client import Client

            tira_client = Client()

        dataset = Path(tira_client.download_dataset(dataset=dataset_id_or_path, task=None, allow_local_dataset=True))
    from tira.check_format import lines_if_valid

    for i in lines_if_valid(dataset, dataset_format):
        yield i


def verify_docker_installation() -> Tuple[FormatMsgType, str]:
    try:
        from tira.local_execution_integration import LocalExecutionIntegration

        local_execution: LocalExecutionIntegration = LocalExecutionIntegration()
        assert local_execution.docker_is_installed_failsave()
        container_cli = local_execution.get_container_cli().capitalize()
        docker_socket = local_execution.get_valid_docker_socket()
        details = [] if docker_socket is None else [f"socket: {docker_socket}"]
        try:
            oci_runtime = local_execution.oci_runtime()
        except ValueError as e:
            return _fmt.ERROR, str(e)
        if oci_runtime:
            details.append(f"OCI runtime: {oci_runtime}")
        details_text = f" ({', '.join(details)})" if details else ""
        return _fmt.OK, f"{container_cli} is installed{details_text}."
    except:
        return (
            _fmt.ERROR,
            "Docker/Podman is not installed. You can not run dockerized TIRA submissions.",
        )


def verify_docker_mounts_are_read_and_writable() -> Tuple[FormatMsgType, str]:
    try:
        from tira.local_execution_integration import LocalExecutionIntegration

        local_execution: LocalExecutionIntegration = LocalExecutionIntegration()
        assert local_execution.docker_is_installed_failsave()
        container_cli = local_execution.get_container_cli().capitalize()
    except:
        return (
            _fmt.ERROR,
            "Docker/Podman mounts can not be verified, since Docker/Podman is not installed.",
        )

    try:
        local_execution.verify_tmp_directory_is_usable_by_docker()
    except Exception as e:
        return (
            _fmt.ERROR,
            f"{container_cli} mounts are not read- and writable: the temporary directory"
            f" '{tempfile.gettempdir()}' can not be used to exchange data with {container_cli}. TMPDIR is"
            f" maybe configured wrong. Reason: {e}",
        )

    return _fmt.OK, f"{container_cli} mounts are read- and writable."


def tira_home_exists():
    try:
        from tira.rest_api_client import Client

        assert Path(Client().tira_cache_dir).exists()
        return _fmt.OK, "TIRA home is writable."
    except:
        return (
            _fmt.ERROR,
            "TIRA can not write data to disk, ensure that TIRA_CACHE_DIR is writable.",
        )


def api_key_is_valid():
    try:
        from tira.rest_api_client import Client

        client = Client()
    except Exception:
        return _fmt.ERROR, "Your TIRA client could not be set up. Please run 'tira-cli login'."

    if client.api_key_is_valid():
        return _fmt.OK, f"You are authenticated against {client.base_url}."
    return _fmt.ERROR, client.api_key_problem_message()


def verify_tirex_tracker():
    tracker = find_tirex_tracker_executable_or_none()
    if tracker is None and sys.platform != "linux":
        return (
            _fmt.OK,
            "The tirex-tracker is optional and not supported on this operating system. It will not be used.",
        )

    if tracker is None:
        return (
            _fmt.WARN,
            "The tirex-tracker is not available. Experimental metadata will not be tracked.",
        )

    try:
        help_response = check_output([str(tracker), "--help"]).decode("UTF-8")
    except (CalledProcessError, OSError):
        return (
            _fmt.WARN,
            "The tirex-tracker is not working. Experimental metadata will not be tracked.",
        )

    if "Measures runtime, energy, and many other" in help_response:
        return _fmt.OK, "The tirex-tracker works and will track experimental metadata."

    return (
        _fmt.WARN,
        "The tirex-tracker is not working. Experimental metadata will not be tracked.",
    )


NO_CODE_SUBMISSION = "Code submissions are not enabled for the task"


def verify_images_can_be_build_and_pushed(
    task: "Optional[str]" = None, team: "Optional[str]" = None
) -> tuple[FormatMsgType, str]:
    if task is None or team is None:
        return (
            _fmt.ERROR,
            "I can not verify if images can be uploaded.\n\tPlease pass --task TASK and --team TEAM to verify if you can upload correct images.",
        )

    if api_key_is_valid()[0] != _fmt.OK or verify_docker_installation()[0] != _fmt.OK:
        return _fmt.ERROR, "Images can not be uploaded (no api key or no docker)"

    from tira.rest_api_client import Client
    from tira.third_party_integrations import temporary_directory

    print("I verify that I can build and push images.")
    tira = Client()

    metadata = tira.metadata_for_task(task, team)
    if not metadata or "status" not in metadata or metadata["status"] != 0:
        msg = f"The passed task {task} or the passed team {team} do not exist."
        if metadata and "message" in metadata:
            msg += "\n  " + str(metadata["message"])

        return _fmt.ERROR, msg

    # Only tasks with a git pipeline (featured tasks) give out credentials for the docker registry.
    if not isinstance(metadata.get("context", {}).get("docker"), dict):
        return _fmt.ERROR, f"{NO_CODE_SUBMISSION} {task}. Please ask the organizers of the task to enable them."

    docker_file = Path(temporary_directory()) / "Dockerfile"
    (docker_file.parent / "example-file").write_text(str(uuid.uuid4()))
    docker_file.write_text("FROM docker.io/bash:alpine3.16\n\nADD example-file /e")
    image = "tira-mini"
    tira.local_execution.build_docker_image(docker_file.parent, image, docker_file)

    registry_prefix = tira.docker_registry() + "/code-research/tira/tira-user-" + team + "/"
    pushed_image = tira.local_execution.push_image(
        image, required_prefix=registry_prefix, task_name=task, team_name=team
    )
    try:
        tira.local_execution.verify_image(pushed_image, "linux/amd64")
    except Exception as e:
        return _fmt.ERROR, f"The image is not in a format supported by TIRA: {repr(e)}"

    return _fmt.OK, f"Images can be uploaded for team {team}."


def verify_images_are_in_correct_format(
    task: "Optional[str]" = None, team: "Optional[str]" = None
) -> tuple[FormatMsgType, str]:
    from tira.rest_api_client import Client

    print("I verify that pushed images are in the correct format.")
    tira = Client()
    registry_prefix = tira.docker_registry() + "/code-research/tira/tira-user-" + team + "/"
    json_payload = {"image": "latest", "repository_name": registry_prefix + "tira-mini"}

    image_details = tira.execute_post_return_json("/v1/admin/validate-docker-image", json_payload=json_payload)

    if (
        image_details
        and "context" in image_details
        and "architecture" in image_details["context"]
        and "Loading" not in image_details["context"]["architecture"]
        and "amd64" == image_details["context"]["architecture"]
    ):
        return _fmt.OK, "The uploaded image is compatible with the cluster."
    else:
        return _fmt.ERROR, "The uploaded image is incompatible with the cluster."


def verify_tira_installation(
    task: "Optional[str]" = None,
    team: "Optional[str]" = None,
    local_only: bool = False,
) -> FormatMsgType:
    ret = _fmt.OK

    checks: list[Callable] = [
        tira_home_exists,
        verify_docker_installation,
        verify_docker_mounts_are_read_and_writable,
        verify_tirex_tracker,
    ]
    if not local_only:
        checks = [
            api_key_is_valid,
            *checks,
            lambda: verify_images_can_be_build_and_pushed(task, team),
            lambda: verify_images_are_in_correct_format(task, team),
        ]

    msgs = []
    for i in checks:
        status, msg = i()
        log_message(msg, status)
        if status == _fmt.ERROR:
            ret = _fmt.ERROR
        if status == _fmt.WARN and ret != _fmt.ERROR:
            ret = _fmt.WARN

        msgs.append((msg, status))
        if ret == _fmt.ERROR:
            break

    if ret == _fmt.OK or ret == _fmt.WARN:
        os.system("cls" if os.name == "nt" else "clear")
        print("tira-cli verify-installation")
        for m in msgs:
            log_message(m[0], m[1])

    return ret


def resolve_mount_directory(
    mount_directory: list[str], tira_client: "TiraClient", dataset_id: str, empty_dir: bool = False
) -> Optional[dict]:
    if mount_directory is None or not mount_directory:
        return None

    ret = {}
    for d in mount_directory:
        k, v = d.split("=")
        k = k.replace("$", "")

        if not v or not Path(v).exists() or not Path(v).is_dir():
            if empty_dir:
                from tira.third_party_integrations import temporary_directory

                v = temporary_directory()
            else:
                v = tira_client.get_run_output(v, dataset_id)

        ret[k] = str(Path(v).absolute())
    return ret


def resolve_cache_dir(directory: Union[str, Path], target_dir_name: str = "CACHE_DIR") -> Path:
    directory = Path(directory).resolve().absolute()

    if directory.name == target_dir_name:
        return directory

    if (directory / "output" / target_dir_name).is_dir():
        return (directory / "output" / target_dir_name).resolve().absolute()

    if (directory / "output").is_dir():
        return (directory / "output").resolve().absolute()

    return directory


def _md5_of_file(file_path: Path) -> str:
    digest = hashlib.md5()

    with open(file_path, "rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def _download_file_with_md5(url: str, target_file: Path, expected_md5: str) -> None:
    response = requests.get(url, stream=True)
    status_code = response.status_code

    if status_code < 200 or status_code >= 300:
        raise ValueError(f"Got non 200 status code {status_code} for {url}.")

    target_file.parent.mkdir(parents=True, exist_ok=True)
    actual_md5 = hashlib.md5()

    with tempfile.NamedTemporaryFile(delete=False, dir=target_file.parent) as tmp_file:
        tmp_path = Path(tmp_file.name)

        for chunk in response.iter_content(chunk_size=1024 * 1024):
            if not chunk:
                continue

            tmp_file.write(chunk)
            actual_md5.update(chunk)

    actual_md5 = actual_md5.hexdigest()

    if actual_md5 != expected_md5:
        if tmp_path.exists():
            tmp_path.unlink()
        raise ValueError(f'MD5 is unexpected: I expected "{expected_md5}" but got "{actual_md5}" for URL "{url}".')

    tmp_path.replace(target_file)


def resolve_mirrored_resources(directory: Union[str, Path]) -> Path:
    directory = Path(directory)
    mirrored_resources = directory / ".mirrored-resources.json"

    if not mirrored_resources.exists():
        return directory

    parsed_mirrored_resources = json.loads(mirrored_resources.read_text(encoding="utf-8"))
    for relative_path, resource in parsed_mirrored_resources.items():
        if not isinstance(resource, dict):
            raise ValueError(f'Expected mirrored resource "{relative_path}" to be a dictionary.')

        if "url" not in resource or "md5" not in resource:
            raise ValueError(f'Mirrored resource "{relative_path}" must define "url" and "md5".')

        target_file = directory / relative_path
        expected_md5 = resource["md5"]

        if not target_file.exists() or _md5_of_file(target_file) != expected_md5:
            _download_file_with_md5(resource["url"], target_file, expected_md5)

    return directory


def parse_jsonl_line(input: Union[str, bytearray, bytes], load_default_text: bool) -> Dict:
    """
    Deseralizes the line using JSON deserialization. Optionally strips the 'original_query' and 'original_document'
    fields from the resulting object and converts the qid and docno fields to strings.

    :param str | bytearray | bytes input: A json-serialized string.
    :param bool load_default_text: If true, the original_query and original_document fields are removed and the qid and
        docno values are converted to strings.
    :return: The deserialized and (optionally) processed object.
    :rtype: dict

    :Example:
        >>> parse_jsonl_line('{}', False)
        {}
        >>> parse_jsonl_line('{"original_query": "xxxx"}', False)
        {'original_query': 'xxxx'}
        >>> parse_jsonl_line('{"original_query": "xxxx"}', True)
        {}
        >>> parse_jsonl_line('{"original_query": "xxxx", "qid": 42, "pi": 3.14}', False)
        {'original_query': 'xxxx', 'qid': 42, 'pi': 3.14}
        >>> parse_jsonl_line('{"original_query": "xxxx", "qid": 42, "pi": 3.14}', True)
        {'qid': '42', 'pi': 3.14}
    """
    obj = json.loads(input)
    assert isinstance(obj, dict)
    if load_default_text:
        for field_to_del in ["original_query", "original_document"]:
            obj.pop(field_to_del, None)

        for field_to_str in ["qid", "docno"]:
            if field_to_str in obj:
                obj[field_to_str] = str(obj[field_to_str])

    return obj


def flush_stdout_and_stderr(closable=None):
    sys.stderr.flush()
    sys.stdout.flush()
    if closable:
        closable.close()
        print("\n")


def _write_open_file_to_zip(
    archive: zipfile.ZipFile, file_descriptor: int, archive_path: Path, file_status: os.stat_result
) -> None:
    if not stat.S_ISREG(file_status.st_mode):
        raise ValueError(f'Cannot archive "{archive_path}": only regular files and directories are allowed.')

    archive_info = zipfile.ZipInfo(
        archive_path.as_posix(),
        dt.fromtimestamp(file_status.st_mtime).timetuple()[:6],
    )
    archive_info.external_attr = (file_status.st_mode & 0xFFFF) << 16
    archive_info.file_size = file_status.st_size
    archive_info.compress_type = archive.compression

    with archive.open(archive_info, "w") as destination:
        while True:
            chunk = os.read(file_descriptor, 1024 * 1024)
            if not chunk:
                break
            destination.write(chunk)


def _archive_directory(
    archive: zipfile.ZipFile,
    directory_descriptor: int,
    archive_path: Path,
    allow_list: "Optional[set]",
) -> None:
    for name in os.listdir(directory_descriptor):
        entry_path = archive_path / name
        entry_status = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)

        if stat.S_ISDIR(entry_status.st_mode):
            child_descriptor = os.open(
                name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=directory_descriptor,
            )
            try:
                child_status = os.fstat(child_descriptor)
                if not stat.S_ISDIR(child_status.st_mode):
                    raise ValueError(f'Cannot archive "{entry_path}": expected a directory.')
                _archive_directory(archive, child_descriptor, entry_path, allow_list)
            finally:
                os.close(child_descriptor)
            continue

        if allow_list is not None and name not in allow_list:
            continue
        if stat.S_ISLNK(entry_status.st_mode):
            raise ValueError(f'Cannot archive "{entry_path}": symbolic links are not allowed.')
        if not stat.S_ISREG(entry_status.st_mode):
            raise ValueError(f'Cannot archive "{entry_path}": only regular files and directories are allowed.')

        file_descriptor = os.open(
            name,
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
            dir_fd=directory_descriptor,
        )
        try:
            _write_open_file_to_zip(archive, file_descriptor, entry_path, os.fstat(file_descriptor))
        finally:
            os.close(file_descriptor)


def zip_dir(file_path: Path, allow_list: "Optional[set]" = None) -> Path:
    if not (
        hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and os.listdir in os.supports_fd
        and os.open in os.supports_dir_fd
        and os.stat in os.supports_dir_fd
        and os.stat in os.supports_follow_symlinks
    ):
        raise RuntimeError("Secure directory archiving is not supported on this platform.")

    file_path = Path(file_path)
    file_status = os.stat(file_path, follow_symlinks=False)
    if stat.S_ISLNK(file_status.st_mode):
        raise ValueError(f'Cannot archive "{file_path}": symbolic links are not allowed.')
    if stat.S_ISREG(file_status.st_mode):
        allow_list = {file_path.name}
        file_path = file_path.parent
    elif not stat.S_ISDIR(file_status.st_mode):
        raise ValueError(f'Cannot archive "{file_path}": only regular files and directories are allowed.')

    from tira.third_party_integrations import temporary_directory

    zip_file = temporary_directory()
    zip_file = zip_file / "tira-upload.zip"

    directory_descriptor = os.open(file_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with zipfile.ZipFile(zip_file, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            _archive_directory(archive, directory_descriptor, Path(), allow_list)
    finally:
        os.close(directory_descriptor)
    return zip_file


def stream_all_lines(
    input_file: Union[str, Iterable[bytes], Path], load_default_text: bool
) -> Generator[Dict, Any, Any]:
    """
    .. todo:: add documentation
    .. todo:: this function has two semantics: handling a file and handling file-contents
    """
    if isinstance(input_file, Path):
        yield from stream_all_lines(str(input_file), load_default_text)
        return

    if type(input_file) is str:
        if not os.path.isfile(input_file):
            return

        if input_file.endswith(".gz"):
            with gzip.open(input_file, "rt", encoding="utf-8") as f:
                yield from stream_all_lines(f, load_default_text)
        else:
            with open(input_file, "r") as f:
                yield from stream_all_lines(f, load_default_text)

        return

    for line in input_file:
        yield parse_jsonl_line(line, load_default_text)


def hf_cache_dir() -> Path:
    ret = Path(os.path.expanduser("~/.cache/huggingface/hub"))
    if "HF_HUB_CACHE" in os.environ:
        ret = Path(os.environ["HF_HUB_CACHE"])
    elif "HF_HOME" in os.environ:
        ret = Path(os.environ["HF_HOME"]) / "hub"
    return ret


def huggingface_model_mounts(models: "Iterable[str]", lazy: bool = False) -> dict:
    """Determine the mounts to make the described huggingface models available in the container. The models must
    already exist in the local huggingface cache of the host unless lazy mode is enabled for publicly available
    models.

    Args:
        models (Iterable[str]): A list of huggingface models that you want to mount, e.g., ["openai-community/gpt2"].
        lazy (bool): If True, also accept publicly available models that are not yet present in the local cache.

    Returns:
        dict: The mounts required to make the specified models available in the container.
    """

    ret = {}
    if not models:
        return ret

    hf_cache = hf_cache_dir().absolute()
    for model in models:
        model_in_fs = ("models/" + str(model)).replace("/", "--")
        model_path = hf_cache / model_in_fs
        bind_path = f"/root/.cache/huggingface/hub/{model_in_fs}"
        if not model_path.exists():
            if lazy:
                from tira.third_party_integrations import is_public_huggingface_model

                if is_public_huggingface_model(model):
                    ret[str(model_path)] = {"bind": bind_path, "mode": "ro"}
                    continue
            msg = (
                f"Model {model} does not in HF_HUB_CACHE = '{hf_cache}'. Expected a directory '{model_path}' to exist."
                " Please ensure that the model is available via your preferred way to download it."
            )
            print(msg)
            raise ValueError(msg)
        else:
            ret[str(model_path)] = {"bind": bind_path, "mode": "ro"}

    return ret


def change_workdir_cmd(workdir: str):
    """
    Returns a shell command that changes the working directory to the specified directory to be executed in the TIRA
    sandbox before the real command.
    """

    if not workdir:
        return 'echo "did not change the working directory"'

    workdir = workdir.strip()

    if not workdir or not workdir.startswith("/"):
        return 'echo "did not change the working directory"'

    return f'cd {workdir}; echo "changed workdir to {workdir}"'


def _ln_huggingface_model_mounts(models: str) -> str:
    """Create a set of ln statements for symbolic links to huggingface models within a running container. Fails if the
    models do not exist in the local huggingface cache of the host.

    Args:
        models (str): A space seperated list of huggingface models that you want to mount, e.g.,
            "openai-community/gpt2 openai-community/gpt2-large".

    Returns:
        str: the ln command for usage with eval.
    """
    if not models:
        return ""
    models = sorted(list(set([i for i in models.split(" ") if i])))

    if not models:
        return ""

    ret = ["mkdir -p /root/.cache/huggingface/hub/"]
    for model in models:
        i = huggingface_model_mounts([model])
        k = list(i.keys())
        if not k or not len(k) == 1:
            raise ValueError(f"Expected exactly one model to be mounted, got: {i}")
        target_dir = i[k[0]]["bind"]
        src_dir = k[0]

        ret += [f"rm -Rf {target_dir}", f"ln -s {src_dir} {target_dir}"]

    return "; ".join(ret + [f'echo "mounted {len(models)} models"'])


def all_lines_to_pandas(input_file: Union[str, Iterable[str], Path], load_default_text: bool) -> pd.DataFrame:
    """
    .. todo:: add documentation
    .. todo:: this function has two semantics: handling a file and handling file-contents
    """
    if isinstance(input_file, Path):
        return all_lines_to_pandas(str(input_file), load_default_text)
    if type(input_file) is str:
        if input_file.endswith(".gz"):
            with gzip.open(input_file, "rt", encoding="utf-8") as f:
                return all_lines_to_pandas(f, load_default_text)
        else:
            with open(input_file, "r") as f:
                return all_lines_to_pandas(f, load_default_text)

    import pandas as pd

    ret = []

    for line in input_file:
        ret += [parse_jsonl_line(line, load_default_text)]

    return pd.DataFrame(ret)


def __num(input: str) -> "Union[str, int, float]":
    """
    Converts the input to an int or float if possible. Returns the inputted string otherwise.

    :param str input: The string that should be converted to a float or int if possible.
    :return: The intrepteted input.
    :rtype: str | int | float

    :Example:
        >>> __num("hello world")
        "hello world"
        >>> __num("-42")
        -42
        >>> __num("3.5")
        3.5
        >>> __num("2e-6")
        2e-6
        >>> __num(" -42")
        " -42"
    """
    try:
        return int(input)
    except ValueError:
        try:
            return float(input)
        except ValueError:
            return input


def run_cmd(cmd: "List[Optional[str]]", ignore_failure=False):
    import subprocess

    exit_code = subprocess.call(cmd)

    if not ignore_failure and exit_code != 0:
        raise ValueError(f"Command {cmd} did exit with return code {exit_code}.")


def get_tira_id() -> str:
    # The random suffix (first section of a UUID) avoids collisions of runs that finish within the same second.
    return dt.now().strftime("%Y-%m-%d-%H-%M-%S") + "-" + str(uuid.uuid4()).split("-")[0]


def persist_tira_metadata_for_job(run_dir, run_id, input_run_id, software_id, dataset_id, task_id):
    with open(os.path.join(run_dir, "run.prototext"), "w") as f:
        f.write(run_prototext(run_id, input_run_id, software_id, dataset_id, task_id))

    with open(os.path.join(run_dir, "file-list.txt"), "wb") as f:
        file_list = check_output(["tree", "-ahv", os.path.join(run_dir, "output")])
        f.write(file_list)

    size_txt = create_tira_size_txt(run_dir)
    with open(os.path.join(run_dir, "size.txt"), "wb") as f:
        f.write(size_txt)


def create_tira_size_txt(run_dir):
    ret = check_output(
        [
            "bash",
            "-c",
            '(du -sb "' + str(run_dir.parent) + '" && du -hs "' + str(run_dir.parent) + '") | cut -f1',
        ]
    )
    ret += check_output(["bash", "-c", 'find "' + str(run_dir) + '" -type f -exec cat {} + | wc -l'])
    ret += check_output(["bash", "-c", 'find "' + str(run_dir) + '" -type f | wc -l'])
    ret += check_output(["bash", "-c", 'find "' + str(run_dir) + '" -type d | wc -l'])
    return ret


MOUNTED_DIRECTORIES_METADATA_FILE_NAME = "mounted-directories-metadata.yml"

# The subset of fields of a dynamic mount configuration that are relevant to reproduce a run.
_MOUNT_METADATA_FIELDS = ("source", "mode", "run_id")


def persist_mount_metadata(
    run_dir: "Union[str, Path]",
    dynamic_mounts: "Optional[Dict[str, Any]]",
    software_id: "Optional[str]" = None,
) -> "Optional[Path]":
    """Persist metadata about dynamically mounted directories in the ir_metadata format (https://www.ir-metadata.org).

    This allows to later reproduce a run by knowing which software was executed and which directories were mounted
    under which environment variable (and how, e.g., via which run_id) during its execution. Analogous to the
    ``.tracking-results.yml`` produced by the tirex-tracker, the metadata is written next to the output directory
    (i.e., into ``run_dir``, not into ``run_dir / "output"``), so that it is persisted alongside a run without
    becoming part of the run's (evaluated) output.

    Returns the path of the written file, or None if there were no dynamic mounts to persist.
    """
    import yaml

    if not dynamic_mounts:
        return None

    mounted_directories = []
    for environment_variable, mount in dynamic_mounts.items():
        entry: Dict[str, Any] = {"environment variable": environment_variable}

        if isinstance(mount, dict):
            entry.update({k: v for k, v in mount.items() if k in _MOUNT_METADATA_FIELDS})
        else:
            entry["source"] = mount

        mounted_directories.append(entry)

    metadata = {
        "schema-version": "0.1",
        "resources": {"software": software_id, "mounted directories": mounted_directories},
    }

    target_file = Path(run_dir) / MOUNTED_DIRECTORIES_METADATA_FILE_NAME
    with open(target_file, "w") as f:
        yaml.safe_dump(metadata, f, sort_keys=False)

    return target_file


def read_mount_metadata(run_dir: "Union[str, Path]") -> Dict[str, str]:
    """Read back the run_id of dynamically mounted directories persisted via :func:`persist_mount_metadata`.

    Returns a mapping of environment variable name to the run_id that was mounted under it. Mounts that were
    not mounted from another execution (e.g., ``EMPTY_DIR``, ``UPLOAD_DIRECTORY``, or a local directory) have no
    run_id and are therefore not part of the returned mapping. Returns an empty dict if no metadata is available.
    """
    import yaml

    target_file = Path(run_dir) / MOUNTED_DIRECTORIES_METADATA_FILE_NAME
    if not target_file.exists():
        return {}

    try:
        metadata = yaml.safe_load(target_file.read_text()) or {}
    except Exception:
        return {}

    mounted_directories = metadata.get("resources", {}).get("mounted directories", [])
    return {
        entry["environment variable"]: entry["run_id"]
        for entry in mounted_directories
        if isinstance(entry, dict) and entry.get("environment variable") is not None and entry.get("run_id") is not None
    }


def patch_ir_metadata(run_dir: str, src_pattern: Dict, target_pattern: Dict) -> None:
    import yaml

    from tira.check_format import IrMetadataFormat

    fmt = IrMetadataFormat()
    fmt.apply_configuration_and_throw_if_invalid({})
    for i in fmt.all_lines(run_dir):
        name = i["name"]
        cnt = i["content"]

        if (
            "data" in cnt
            and "test collection" in cnt["data"]
            and "name" in cnt["data"]["test collection"]
            and cnt["data"]["test collection"]["name"] == src_pattern["data"]["test collection"]["name"]
        ):
            cnt["data"]["test collection"]["name"] = target_pattern["data"]["test collection"]["name"]
            with open(Path(run_dir) / name, "w") as f:
                yaml.safe_dump(cnt, f)


class TqdmUploadFile:
    def __init__(self, file_path: Path, desc: str) -> None:
        self.file = open(file_path, "rb")
        self.file_size = os.path.getsize(file_path)
        self.tqdm = tqdm(total=self.file_size, desc=desc, unit="B", unit_scale=True)

    def read(self, size: int = -1) -> bytes:
        chunk = self.file.read(size)
        self.tqdm.update(len(chunk))
        return chunk

    def __getattr__(self, attr: str) -> Any:
        return getattr(self.file, attr)

    def close(self):
        self.file.close()
        self.tqdm.close()


class TeeStringIO(io.StringIO):
    def __init__(self, internal_io):
        super().__init__()
        self.internal_io = internal_io

    def write(self, s):
        self.internal_io.write(s)
        self.internal_io.flush()
        return super().write(s)


class MonitoredExecution:
    def __init__(self, stdout=None, stderr=None):
        self.stdout = io.StringIO() if stdout is None else stdout
        self.stderr = io.StringIO() if stderr is None else stderr

    def run(self, method: Callable):
        from tira.third_party_integrations import temporary_directory

        ret = temporary_directory()
        output_dir = ret / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        # the container drops all capabilities (incl. DAC_OVERRIDE), so root in it needs a world-writable mount
        output_dir.chmod(0o777)

        exception_text = ""
        with redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            try:
                method(output_dir)
            except Exception as e:
                print(str(repr(e)))
                print(e)
                exception_text = "\n\n" + str(repr(e)) + "\n\n" + str(e)
                (ret / "exception.txt").write_text(exception_text)

        (ret / "stdout.txt").write_text(self.stdout.getvalue() + exception_text)
        (ret / "stderr.txt").write_text(self.stderr.getvalue() + exception_text)

        return ret


def run_prototext(run_id: str, input_run_id: str, software_id: str, dataset_id: str, task_id: str) -> str:
    return (
        '''softwareId: "'''
        + str(software_id)
        + '''"
runId: "'''
        + run_id
        + '''"
inputDataset: "'''
        + dataset_id
        + '''"
inputRun: "'''
        + input_run_id
        + '''"
downloadable: false
deleted: false
taskId: "'''
        + task_id
        + '''"
accessToken: "'''
        + str(uuid.uuid4())
        + '''"'''
    )


def parse_prototext_key_values(file_name):
    lines = open(file_name, "r").read()
    lines = lines.replace("measure{", "measure {")
    for i in [i for i in lines.split("measure {")]:
        ret = {}
        for line in i.split("\n"):
            if len(line.split(":")) < 2:
                continue
            elif len(line.split(":")) > 2:
                raise ValueError(f'Could not parse "{line}".')
            key = line.split(":")[0]
            value = line.split(":")[1].split('"')[1]
            ret[key.strip()] = __num(value.strip())
        if len(ret) > 0:
            yield ret


def flatten_measures(m: List[Dict[str, Any]], upper_k: str = "") -> "List[Tuple[str, Any]]":
    """Flatten (nested) dicts of measures to a list of (measure name, value) with the normalized measure names that
    are also used in the prototext of evaluations."""
    ret = []

    def _flatten(d: Dict[str, Any], upper_k: str = "") -> None:
        for k, v in d.items():
            new_k = upper_k
            if not new_k:
                new_k = k
            elif not new_k.endswith(k):
                new_k = upper_k + "_" + k
            if isinstance(v, dict):
                _flatten(v, upper_k=new_k)
            else:
                ret.append((str(new_k.replace("_", " ").title()), v))

    for d in m:
        _flatten(d, upper_k=upper_k)

    return ret


def to_prototext(m: List[Dict[str, Any]], upper_k: str = "") -> str:
    return "".join(
        'measure{\n  key: "' + k + '"\n  value: "' + str(v) + '"\n}\n' for k, v in flatten_measures(m, upper_k)
    )


def all_environment_variables_for_github_action_or_fail(params):
    ret = {}

    for i in params:
        if len(i.split("=")) != 2:
            raise ValueError(f"Expect that exactly one '=' occurs in each passed parameter, got: '{i}'")

        key, value = i.split("=")

        if key in ret:
            raise ValueError(f"Got duplicated key: '{key}'")

        ret[key] = value

    expected_keys = [
        "GITHUB_SHA",
        "TIRA_VM_ID",
        "TIRA_TASK_ID",
        "TIRA_DOCKER_REGISTRY_TOKEN",
        "TIRA_DOCKER_REGISTRY_USER",
        "TIRA_CLIENT_TOKEN",
        "TIRA_CLIENT_USER",
        "TIRA_CODE_REPOSITORY_ID",
    ]

    for k in expected_keys:
        if k not in ret or not ret[k]:
            raise ValueError(
                f"I need the parameter {k} to continue, but could not find one or it is empty. This likely is a"
                " configuration error, e.g., due to missing secrets."
            )

    if "TIRA_JUPYTER_NOTEBOOK" in ret:
        for to_del in ["TIRA_DOCKER_FILE", "TIRA_DOCKER_PATH", "TIRA_COMMAND"]:
            if to_del in ret:
                del ret[to_del]
        ret["IMAGE_TAG"] = (
            f'registry.webis.de/code-research/tira/tira-user-{ret["TIRA_VM_ID"]}/submission:{ret["GITHUB_SHA"]}'
        )
    else:
        for expected_key in ["TIRA_DOCKER_FILE", "TIRA_DOCKER_PATH", "TIRA_COMMAND"]:
            if k not in ret or not ret[k]:
                raise ValueError(
                    f"I need the parameter {k} to continue, but could not find one or it is empty. This likely is a"
                    " configuration error, e.g., due to missing secrets."
                )

            submission_id = f'{ret["TIRA_DOCKER_PATH"].replace("/", "-").replace(" ", "-")}:{ret["GITHUB_SHA"]}'
            ret["IMAGE_TAG"] = (
                f'registry.webis.de/code-research/tira/tira-user-{ret["TIRA_VM_ID"]}/submission-{submission_id}'
            )

    return [k + "=" + v for k, v in ret.items()]


# Groups of environment variables that, when all present, indicate that the software/evaluator
# needs network access to reach an external service (e.g., an LLM API). To allow network access
# for another external service, add a new group of the environment variables that are required to
# access that service, and, if the service's hostname/URL can be read from one of the variables of the
# group, add an entry to NETWORK_ACCESS_HOSTNAME_VARIABLE_BY_GROUP so that network access can be
# restricted to only that hostname (instead of granting unrestricted network access).
NETWORK_ACCESS_ENVIRONMENT_VARIABLE_GROUPS = [
    {"OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL"},
    {"ORBIT_API_BASE"},
]

# Maps a group of environment variables (as a frozenset, so it can be used as a dict key) to the
# environment variable of that group that holds the hostname or URL of the external service that must
# be reachable for the group to work.
NETWORK_ACCESS_HOSTNAME_VARIABLE_BY_GROUP = {
    frozenset({"OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL"}): "OPENAI_BASE_URL",
    frozenset({"ORBIT_API_BASE"}): "ORBIT_API_BASE",
}


def environment_variables_require_network_access(environment: "Any") -> bool:
    """Returns True if the passed environment (a dict or any other object supporting 'in') contains
    all environment variables of at least one of the NETWORK_ACCESS_ENVIRONMENT_VARIABLE_GROUPS,
    i.e., if network access is required to use the passed environment variables."""
    for required_variables in NETWORK_ACCESS_ENVIRONMENT_VARIABLE_GROUPS:
        if all(k in environment for k in required_variables):
            return True

    return False


def hostnames_required_for_network_access(environment) -> "List[str]":
    """Returns the hostnames that must be reachable so that the external services configured via the
    passed environment (a dict) can be used, e.g., to grant network access to only those hostnames
    instead of unrestricted network access. Groups without a known hostname-holding variable (i.e.,
    without an entry in NETWORK_ACCESS_HOSTNAME_VARIABLE_BY_GROUP) are ignored."""
    from urllib.parse import urlparse

    hostnames = []
    for required_variables in NETWORK_ACCESS_ENVIRONMENT_VARIABLE_GROUPS:
        if not all(k in environment for k in required_variables):
            continue

        hostname_variable = NETWORK_ACCESS_HOSTNAME_VARIABLE_BY_GROUP.get(frozenset(required_variables))
        if not hostname_variable:
            continue

        value = environment[hostname_variable]
        hostname = urlparse(value).hostname or value
        if hostname and hostname not in hostnames:
            hostnames.append(hostname)

    return hostnames


def environment_variables_to_forward(
    required_variables: "Optional[Union[List[str], Mapping[str, str]]]" = None,
) -> "Dict[str, str]":
    """Resolve local names or copy explicit values without changing the process environment."""
    ret: "Dict[str, str]" = {}
    if not required_variables or len(required_variables) == 0:
        return ret

    if isinstance(required_variables, Mapping):
        return dict(required_variables)

    for k, v in os.environ.items():
        if k in required_variables:
            ret[k] = v

    errors = []

    for k in required_variables:
        if k not in os.environ:
            errors.append(f"\n\t- Please pass the environment variable {k}  E.g., run export {k}=YOUR-VALUE")

    if len(errors) > 0:
        msg = "Some environment variables are missing and can not be forwarded. " + ("".join(errors))
        log_message(msg, _fmt.ERROR)
        raise ValueError(msg)

    return ret


def extract_volume_mounts(v):
    v_modified = v.replace(":\\", "XYZ__________XYZ")
    volume_dir, volume_bind, volume_mode = v_modified.split(":")
    return volume_dir.replace("XYZ__________XYZ", ":\\"), volume_bind, volume_mode


def requires_mount_workflow(system_details: dict) -> bool:
    return bool(system_details.get("cache_behaviour") or system_details.get("mount_config"))


def sanitize_text(text: str) -> str:
    return _remove_unicode_categories(text.encode("utf-8", errors="ignore").decode("utf-8"), {"Sm"})


def _remove_unicode_categories(text: str, categories: set[str]) -> str:
    return "".join(i for i in text if not (ord(i) > 127 and unicodedata.category(i) in categories))


def load_output_of_directory(
    directory: Path, evaluation: bool = False, output_format: "Optional[str]" = None
) -> "Union[Dict, pd.DataFrame]":
    if evaluation:
        from tira.evaluation_output import parse_evaluation_output

        return parse_evaluation_output(Path(directory), output_format)

    files = glob(str(directory) + "/*")

    if len(files) != 1:
        raise ValueError("Expected exactly one output file. Got: ", files)

    files = files[0]

    logging.debug(f"Read file from {files}")

    return pd.read_json(files, lines=True, orient="records")


def docker_supported_target_platform() -> str:
    architecture = platform.machine()
    if "arm64" in architecture or "aarch64" in architecture:
        return "linux/arm64"
    else:
        return "linux/amd64"


def get_manifest_of_ghcr_docker_image(image: str) -> Optional[dict]:
    repo, tag = image.replace("ghcr.io/", "").split(":")

    try:
        token = requests.get(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{repo}:pull").json()["token"]
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.docker.distribution.manifest.v2+json",
        }
        ret = requests.get(f"https://ghcr.io/v2/{repo}/manifests/{tag}", headers=headers).json()

        if "config" not in ret or "layers" not in ret:
            return None
        else:
            return ret
    except Exception:
        return None


def dockerfile_for_architecture(base_dir: Path) -> str:
    supported_platform = docker_supported_target_platform()

    if supported_platform == "linux/amd64" and os.path.exists(base_dir / "Dockerfile.amd64"):
        return str(base_dir / "Dockerfile.amd64")
    elif supported_platform == "linux/arm64" and os.path.exists(base_dir / "Dockerfile.arm64"):
        return str(base_dir / "Dockerfile.arm64")
    else:
        return str(base_dir / "Dockerfile")
