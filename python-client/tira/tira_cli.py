#!/usr/bin/env python
import argparse
import collections
import itertools
import json
import logging
import shutil
import sys
import time
from pathlib import Path
from platform import python_version
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Tuple, Union

from tira import __version__
from tira.admin_rag_export import export_rag_responses
from tira.check_format import fmt_message
from tira.io_utils import (
    _fmt,
    clean_logger,
    environment_variables_to_forward,
    load_output_of_directory,
    log_message,
    read_mount_metadata,
    requires_mount_workflow,
    verify_tira_installation,
)
from tira.rest_api_client import Client as RestClient
from tira.rest_api_client import RunSoftwareError
from tira.tira_client import InvalidApiKeyError, ServerNotReachableError
from tira.tira_run import guess_dataset, guess_system_details, guess_vm_id_of_user
from tira.token_info import token_as_json, token_as_text

if TYPE_CHECKING:
    from datetime import datetime

    from .tira_client import TiraClient


def download_run(client, approach, dataset):
    help()


"""
Utility functions to setup arguments that are common across multiple commands (e.g., logging).
"""


def setup_logging_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-v",
        "--verbose",
        default=0,
        action="count",
        help="Increases the output verbosity. Default is INFO. Can be repeated for more verbose output.",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="Disables logging.")


def positive_int(value: str) -> int:
    ret = int(value)
    if ret < 1:
        raise argparse.ArgumentTypeError("Value must be at least 1.")

    return ret


def non_negative_int(value: str) -> int:
    ret = int(value)
    if ret < 0:
        raise argparse.ArgumentTypeError("Value must not be negative.")

    return ret


def positive_float(value: str) -> float:
    ret = float(value)
    if ret <= 0:
        raise argparse.ArgumentTypeError("Value must be greater than 0.")

    return ret


def build_mount_config(
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
) -> "Optional[dict]":
    mount_config = None if not mount_directory and not mount_cache else {}

    if mount_directory:
        mount_config.update(
            {k.split("=")[0].replace("$", ""): {"source": k.split("=")[1], "mode": "ro"} for k in mount_directory}
        )
    if mount_cache:
        mount_config.update(
            {k.split("=")[0].replace("$", ""): {"source": k.split("=")[1], "mode": "rw"} for k in mount_cache}
        )

    return mount_config


def build_remote_mount_config(
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
) -> "Optional[dict]":
    mount_config = None if not mount_directory and not mount_cache else {}

    if mount_directory:
        mount_config.update(
            {k.split("=")[0].replace("$", ""): _remote_mount_source(k.split("=")[1]) for k in mount_directory}
        )
    if mount_cache:
        mount_config.update(
            {k.split("=")[0].replace("$", ""): _remote_mount_source(k.split("=")[1]) for k in mount_cache}
        )

    return mount_config


def _remote_mount_source(value: str) -> "Union[str, dict]":
    """Build the mount source for a remote execution from the raw '$variable=VALUE' value.

    'EMPTY_DIR' is passed through as-is (an empty, writable directory). Any other value is interpreted
    as the run_id of a previously executed run whose output should be mounted remotely, since a remote
    worker has no access to local directories.
    """
    if value == "EMPTY_DIR":
        return value

    return {"source": "OUTPUT_OF_OTHER_EXECUTION", "run_id": value}


def parse_run_on(run_on: "Optional[list[str]]") -> "dict[str, list[str]]":
    """Parse '--run-on' values of the form '$variable=approach_id' into a mapping of variable name to the list
    of approaches whose runs should be considered as candidates to be dynamically mounted under that variable.

    Multiple approaches may be specified for the same variable (e.g., 'NUGGETS=task/team/a NUGGETS=task/team/b'),
    in which case runs of all of them are considered as candidates.
    """
    run_on_by_variable: "dict[str, list[str]]" = {}
    for entry in run_on or []:
        if "=" not in entry:
            raise ValueError(f'Invalid --run-on value "{entry}". Expected format: <variable>=<approach_id>.')

        variable, approach_id = entry.split("=", 1)
        variable = variable.replace("$", "")
        run_on_by_variable.setdefault(variable, []).append(approach_id)

    return run_on_by_variable


def resolve_run_on_candidates(
    client: "TiraClient", run_on_by_variable: "dict[str, list[str]]", dataset_id: str
) -> "dict[str, list[str]]":
    """Resolve, for every variable specified via '--run-on', the run_ids of all runs of the configured approaches
    on the given dataset. These run_ids are the candidates that may be dynamically mounted under that variable.
    """
    candidates_by_variable: "dict[str, list[str]]" = {}
    for variable, approaches in run_on_by_variable.items():
        run_ids: "list[str]" = []
        for approach_id in approaches:
            task, team, software = split_approach_identifier(approach_id)
            for run in client.submissions_with_evaluation_or_none(task, dataset_id, team, software):
                if run["run_id"] not in run_ids:
                    run_ids.append(run["run_id"])

        candidates_by_variable[variable] = run_ids

    return candidates_by_variable


def build_mount_combos(candidates_by_variable: "dict[str, list[str]]") -> "list[dict[str, str]]":
    """Build the Cartesian product of the run_id candidates of all '--run-on' variables.

    Returns a list of dictionaries mapping variable name to a single candidate run_id. If no '--run-on' variables
    are configured, a single empty combo is returned so that callers can treat this the same as any other combo.
    Returns an empty list if any configured variable has no candidates at all (i.e., no combo can be built).
    """
    if not candidates_by_variable:
        return [{}]

    variables = sorted(candidates_by_variable.keys())
    if any(not candidates_by_variable[v] for v in variables):
        return []

    return [dict(zip(variables, combo)) for combo in itertools.product(*(candidates_by_variable[v] for v in variables))]


def validate_required_forwarding(
    system_details: dict,
    system_pretty: str,
    forward_environment_variable: "Optional[list[str]]",
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
    allow_network_access: bool = False,
) -> bool:
    miss_environment_variable, miss_mount, miss_network = False, False, False
    mount_config = build_mount_config(mount_directory, mount_cache)

    if "forward_environment_variable" in system_details and system_details["forward_environment_variable"]:
        for f in system_details["forward_environment_variable"]:
            if not forward_environment_variable or f not in forward_environment_variable:
                miss_environment_variable = True

        msg = f"The following environment variables must be forwarded explicitly to run the software {system_pretty}:\n  - "
        msg += "\n  - ".join(system_details["forward_environment_variable"])
        msg += f".\n\nPlease forward potentially sensible environment variables only when you trust the software {system_pretty}."
        msg += "E.g., the software could potentially leak your credentials as network access is allowed when access to remote LLMs is allowed."
        msg += "Please read https://docs.tira.io/participants/llms-via-rest-api.html for more details. "
        msg += "If you trust the software, you can use the --forward-environment-variable flag in tira-cli to forward the environment variable(s), e.g., via: \n\n  --forward-environment-variable "
        msg += " ".join(system_details["forward_environment_variable"])

        if miss_environment_variable:
            log_message(msg, _fmt.ERROR)

    if "mount_config" in system_details and system_details["mount_config"]:
        for f in system_details["mount_config"]:
            if not mount_config or f not in mount_config:
                miss_mount = True

        msg = f"The following mounts must be forwarded explicitly to run the software {system_pretty}:\n  - "
        msg += "\n  - ".join(system_details["mount_config"])
        msg += "\n\nPlease use:\n  --mount-cache to mount caches (the container can write to a copy)\n  --mount-directory (the container has only read access)."

        if miss_mount:
            log_message(msg, _fmt.ERROR)

    if system_details.get("allow_network_access_on_request") and not allow_network_access:
        miss_network = True
        msg = f"The software {system_pretty} can request full network access, but it is not allowed by default.\n\n"
        msg += f"Please allow full network access only when you trust the software {system_pretty}, as it could leak your credentials. "
        msg += "If you trust the software, use the --allow-network-access flag in tira-cli."
        log_message(msg, _fmt.ERROR)

    return not miss_environment_variable and not miss_mount and not miss_network


def _value_for_requirement_path(data: dict, path: str):
    ret = data
    for part in path.split("."):
        if not isinstance(ret, dict) or part not in ret:
            return None
        ret = ret[part]

    return ret


def get_run_mount_metadata(
    client: "TiraClient", run: dict, metadata_cache: "Optional[dict]" = None
) -> "dict[str, str]":
    """Return the mapping of environment variable name to run_id that was dynamically mounted for the given run,
    as recorded in its persisted ir-metadata (see :func:`tira.io_utils.persist_mount_metadata`).

    Downloads (or uses the cached download of) the run to read this metadata. ``metadata_cache`` may be passed to
    avoid repeatedly downloading/parsing the metadata of the same run within a single command invocation.
    """
    cache = metadata_cache if metadata_cache is not None else {}
    if run["run_id"] in cache:
        return cache[run["run_id"]]

    output_dir = client.download_zip_to_cache_directory(run["task"], run["dataset"], run["team"], run["run_id"])
    metadata = read_mount_metadata(Path(output_dir).parent)
    cache[run["run_id"]] = metadata

    return metadata


def matches_requirements(
    line: dict,
    requirements: "Optional[list[str]]",
    mount_combo: "Optional[dict[str, str]]" = None,
    client: "Optional[TiraClient]" = None,
    metadata_cache: "Optional[dict]" = None,
) -> bool:
    if not requirements:
        return True

    for requirement in requirements:
        if "==" in requirement:
            requirement_path, expected_value = requirement.split("==", 1)
            if _value_for_requirement_path(line, requirement_path) != expected_value:
                return False
            continue

        if not requirement.startswith("output."):
            raise ValueError(
                f'Invalid requirement "{requirement}". Expected format: <path>==<value>, or "output.<variable>" '
                "to check the run_id of a --run-on mounted directory."
            )

        variable = requirement.split("output.", 1)[1]
        if not mount_combo or variable not in mount_combo:
            raise ValueError(
                f'The requirement "{requirement}" needs a matching "--run-on {variable}=<approach>" configuration.'
            )

        if client is None:
            raise ValueError(f'The requirement "{requirement}" needs a client to look up the mounted run_id.')

        actual_mounts = get_run_mount_metadata(client, line, metadata_cache)
        if actual_mounts.get(variable) != mount_combo[variable]:
            return False

    return True


def setup_forwarding_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--allow-network-access",
        action="store_true",
        default=False,
        help="Allow full network access for software that requests it. Only use this for software you trust, as it could leak forwarded credentials.",
    )
    parser.add_argument(
        "--forward-environment-variable",
        nargs="+",
        default=[],
        help=(
            "Some software requires environment variables (e.g., OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL, etc.). The environment variables are forwarded (not stored) to the container."
        ),
    )
    parser.add_argument(
        "--mount-directory",
        nargs="+",
        default=[],
        help=(
            "Mount a local directory (or the output of a software) into the container via the form --mount-directory '$variable=DIRECTORY/RUN'. The location of the mount is available via the environment as $variable. "
            "For 'tira-cli run local', DIRECTORY/RUN must be a local directory. For 'tira-cli run remote', RUN must be the run_id of a previously executed run (or 'EMPTY_DIR' for an empty, writable directory), since a remote worker has no access to local directories."
        ),
    )
    parser.add_argument(
        "--mount-cache",
        nargs="+",
        default=[],
        help=(
            "Mount a local directory (or the output of a software) into the container via the form --mount-cache '$variable=DIRECTORY/RUN'. The location of the cache is available via the environment as $variable. A cache is writable but on a copy. "
            "For 'tira-cli run local', DIRECTORY/RUN must be a local directory. For 'tira-cli run remote', RUN must be the run_id of a previously executed run (or 'EMPTY_DIR' for an empty, writable directory), since a remote worker has no access to local directories."
        ),
    )


def split_approach_identifier(approach_id: str) -> tuple[str, str, str]:
    split_approach = approach_id.split("/")
    if len(split_approach) != 3:
        raise ValueError(f'Approach "{approach_id}" is invalid. Expected format: <task-id>/<team-id>/<software-id>.')

    return split_approach[0], split_approach[1], split_approach[2]


def discover_approaches_with_evaluation(client: "TiraClient", datasets: "list[str]") -> "list[str]":
    """Return all approaches (<task>/<team>/<software>) that have at least one run with a valid evaluation on one of
    the datasets. The task of a dataset is its default task.
    """
    discovered: "list[str]" = []

    for dataset_id in datasets:
        task = client.get_dataset(dataset_id)["default_task"]
        submissions = client.submissions(task, dataset_id)
        if submissions is None or len(submissions) < 1:
            continue

        for _, row in submissions[["team", "software"]].drop_duplicates().iterrows():
            approach_id = f"{task}/{row['team']}/{row['software']}"
            if approach_id in discovered:
                continue

            runs = client.submissions_with_evaluation_or_none(task, dataset_id, row["team"], row["software"])
            if any(run["evaluation"] for run in runs):
                discovered.append(approach_id)

    return discovered


def filter_approaches_by_forwarded_environment_variables(
    client: "TiraClient", approaches: "list[str]", forward_environment_variable: "Optional[list[str]]"
) -> "list[str]":
    """Keep only approaches that require exactly the forwarded environment variables. Approaches without private
    system details (e.g., uploaded runs that are not docker software) are skipped.
    """
    expected = set(forward_environment_variable or [])
    candidates: "list[str]" = []

    for approach_id in approaches:
        try:
            system_details = client.private_system_details(approach_id)
        except Exception:
            continue

        if set(system_details.get("forward_environment_variable") or []) == expected:
            candidates.append(approach_id)

    return candidates


def runs_matching_requirements(
    client: "TiraClient",
    approach_id: str,
    dataset_id: str,
    require: "Optional[list[str]]",
    mount_combo: "Optional[dict[str, str]]" = None,
    metadata_cache: "Optional[dict]" = None,
):
    task, team, software = split_approach_identifier(approach_id)
    runs = client.submissions_with_evaluation_or_none(task, dataset_id, team, software)
    matching_runs = [run for run in runs if matches_requirements(run, require, mount_combo, client, metadata_cache)]

    return runs, matching_runs


def build_remote_execution_payload(
    forward_environment_variable: "Optional[list[str]]",
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
    mount_combo: "Optional[dict[str, str]]" = None,
    allow_network_access: bool = False,
) -> dict:
    payload: dict = {}
    if allow_network_access:
        payload["allow_network_access"] = True

    forwarded_environment = environment_variables_to_forward(forward_environment_variable)
    if forwarded_environment:
        payload["forward_environment_variable"] = forwarded_environment

    mount_config = build_remote_mount_config(mount_directory, mount_cache) or {}
    if mount_combo:
        mount_config.update({variable: _remote_mount_source(run_id) for variable, run_id in mount_combo.items()})

    if mount_config:
        payload["mount_config"] = mount_config

    return payload


"""
Setup commands for each supported subcommand.
"""


def setup_download_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--approach",
        required=False,
        default=None,
        help="Download the outputs of the specified approach. Usage: --approach <task-id>/<user-id>/<approach-name>",
    )
    parser.add_argument("--dataset", required=True, help="The dataset.")
    parser.add_argument("--output", required=False, help="The output directory.")
    parser.add_argument("--truths", action="store_true", help="Download truths.")
    parser.add_argument(
        "--all-submissions",
        action="store_true",
        help="Download all submissions to a task.",
    )
    parser.add_argument(
        "--all-runs",
        action="store_true",
        help="Download all runs of the specified approach.",
    )
    parser.add_argument(
        "--all-evaluations",
        action="store_true",
        help="Download all evaluations for the downloaded submissions.",
    )
    parser.add_argument("--repackage", action="store_true", help="Repackage everything.")
    parser.set_defaults(executable=download_command)


def setup_login_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--token",
        required=False,
        default=None,
        help="The api key to login to the server. Without it, the stored key is checked and described.",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print what is known about the key as json, for scripts.",
    )
    parser.add_argument(
        "--print-docker-auth",
        required=False,
        default=False,
        action="store_true",
        help="Print the docker credentials as TIRA_DOCKER_REGISTRY_USER and TIRA_DOCKER_REGISTRY_TOKEN to stdout.",
    )
    parser.set_defaults(executable=login_command)


def setup_evaluation_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--predictions",
        required=True,
        default=None,
        help="The directory with the predictions to evaluate.",
    )
    parser.add_argument(
        "--truths",
        required=False,
        default=None,
        help="The optional truths (use truths from the config if available).",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="The dataset for which the predictions are made.",
    )
    parser.set_defaults(executable=evaluate_command)


def evaluate_command(predictions: Path, truths: Path, dataset: str, **kwargs) -> int:
    client: "TiraClient" = RestClient()
    print(client.evaluate(predictions, truths, dataset))

    return 0


def setup_dataset_submission_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--path",
        required=True,
        default=None,
        help="The path used to build the task (directory will be used as name).",
    )
    parser.add_argument(
        "--dry-run",
        required=False,
        default=False,
        action="store_true",
        help="Make a dry-run, i.e., to develop your task, i.e., not uploading to TIRA.",
    )
    parser.add_argument("--task", required=True, default=None, help="The name of the task in TIRA.")
    parser.add_argument("--split", required=True, default=None, help="The name of the dataset split.")
    parser.add_argument(
        "--skip-baseline",
        required=False,
        default=False,
        action="store_true",
        help="Skip the execution of the baseline. (e.g., for executions that take long.)",
    )
    parser.add_argument(
        "--forward-environment-variable",
        nargs="+",
        default=[],
        help=(
            "Some baselines require environment variables (e.g., OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL,"
            " etc.). The environment variables are forwarded (not stored) to the container running the baseline."
        ),
    )

    parser.set_defaults(executable=dataset_submission_command)


def admin_verify_tokens(task: list[str], **kwargs) -> int:
    client: "TiraClient" = RestClient()
    _ = client._admin_verify_tokens(task, skip_without_token=False)
    return 0


def admin_export_registrations(task: list[str], **kwargs) -> int:
    client: "TiraClient" = RestClient()
    ret = set()
    for i in task:
        regs = 0
        for m in client.export_registrations(i):
            ret.add(m)
            regs += 1
        print(i, regs)
    print(", ".join(ret))
    return 0


def admin_export_submissions(task: str, vm: list[str], value: str, output: str, **kwargs) -> int:
    client: "TiraClient" = RestClient()
    for team in vm:
        try:
            target_file = client.export_task_submissions(task, team, value, output)
            print(fmt_message(f"Exported submissions of team '{team}' to {target_file}.", _fmt.OK))
        except ValueError as e:
            print(fmt_message(str(e), _fmt.ERROR))
            return 1
    return 0


def admin_run_statistics(start: Optional[str] = None, end: Optional[str] = None, **kwargs) -> int:
    from datetime import datetime, timedelta

    from_now = start is None and end is None
    # The defaults cover the 10 days before now + 2 days (a buffer for clock/timezone differences).
    if end is None:
        end = (datetime.now() + timedelta(days=2)).isoformat(timespec="seconds")
    if start is None:
        start = (datetime.fromisoformat(end) - timedelta(days=10)).isoformat(timespec="seconds")

    client: "TiraClient" = RestClient()
    try:
        statistics = client.run_statistics(start, end)
    except Exception as e:
        print(fmt_message(f"Could not fetch run statistics: {e}", _fmt.ERROR))
        return 1

    print(f"Run statistics from now to {start}" if from_now else f"Run statistics from {start} to {end}")
    header = ("task", "executed_code_submissions", "run_uploads", "unreviewed")
    rows = [header] + [tuple(str(row[k]) for k in header) for row in statistics]
    widths = [max(len(r[i]) for r in rows) for i in range(len(header))]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip())
    return 0


def admin_batch_execution(task: str, resources: str, **kwargs) -> int:
    import time

    from tqdm import tqdm

    client: "TiraClient" = RestClient()
    datasets = client.datasets(task, True)
    running_jobs = client.running_jobs(task)
    running_vms = set([i["vm_id"] for i in running_jobs])

    print(running_vms)
    docker_id_to_execution = {}
    valid_softwares = {}
    for dataset in datasets:
        print(dataset)
        submissions = client.submissions(task, dataset)
        for _, i in submissions.iterrows():
            if i["is_evaluation"] or not i["is_docker"] or not i["docker_software_id"]:
                continue
            if i["vm"] in running_vms:
                continue
            docker_software_id = int(i["docker_software_id"])
            if docker_software_id not in docker_id_to_execution:
                docker_id_to_execution[docker_software_id] = set()
            docker_id_to_execution[docker_software_id].add(i["dataset"])
            if i["review_hasNoErrors"] and i["review_noErrors"]:
                valid_softwares[docker_software_id] = i["team"]

    for i, team in tqdm(valid_softwares.items()):
        for ds in datasets:
            if ds in docker_id_to_execution[i]:
                continue

            client.run_software(f"{task}/{team}/ignore", ds, resources, software_id=str(i))
            time.sleep(3)

    return 0


def admin_batch_unblind(task: str, **kwargs) -> int:
    import time

    from tqdm import tqdm

    client: "TiraClient" = RestClient()
    datasets = client.datasets(task, True)

    for dataset in datasets:
        submissions = [i for _, i in client.submissions(task, dataset).iterrows()]

        for i in tqdm(submissions, f"unblind {dataset}"):
            if not i["review_blinded"]:
                continue

            client.unblind_run(i["run_id"], dataset, i["team"])
            time.sleep(0.5)

    return 0


def _parse_tira_id_timestamp(value: str) -> "Optional[datetime]":
    """Parse a TIRA-style timestamp (as produced by ``tira.io_utils.get_tira_id``,
    i.e., ``%Y-%m-%d-%H-%M-%S`` optionally followed by a ``-<uuid-prefix>`` suffix) and return ``None`` if it can
    not be parsed."""
    from datetime import datetime

    try:
        # A timestamp has 19 characters; ignore the random suffix of newer ids.
        return datetime.strptime(value[:19], "%Y-%m-%d-%H-%M-%S")
    except ValueError:
        return None


def _evaluation_timestamp(evaluation_run_id: str) -> "Optional[datetime]":
    """Extract the datetime at which an evaluation run was created from its run_id.

    Evaluation run_ids have the form ``<evaluation-timestamp>-evaluates-<evaluated-run-id>``
    (e.g., ``2026-10-02-21-09-11-1a2b3c4d-evaluates-2026-10-02-23-08-58-5e6f7a8b``), so the timestamp is the
    prefix before ``-evaluates-``.
    """
    if "-evaluates-" not in evaluation_run_id:
        return None

    return _parse_tira_id_timestamp(evaluation_run_id.split("-evaluates-")[0])


def _is_reviewed_as_erroneous(run) -> bool:
    """True if the run's review marks it as having errors (so evaluating it would be pointless)."""
    for key in ("review_hasErrors", "review_hasErrorOutput"):
        value = run.get(key, False)
        if value is True or (isinstance(value, (int, float)) and value == value and bool(value)):
            return True
    return False


def _runs_without_recent_evaluation(submissions, evaluations, after_datetime: "datetime") -> list:
    """Return submissions (as dicts with run_id/team/latest_evaluation) that have no evaluation after
    ``after_datetime``, excluding evaluation runs themselves, deleted runs, and runs whose software/code
    submission (i.e., the software, docker-software, or upload that produced the run) has been deleted."""
    latest_evaluation_of_run: "dict[str, datetime]" = {}
    for _, evaluation in evaluations.iterrows():
        timestamp = _evaluation_timestamp(evaluation["evaluation_run_id"])
        if timestamp is None:
            continue

        run_id = evaluation["run_id"]
        if run_id not in latest_evaluation_of_run or timestamp > latest_evaluation_of_run[run_id]:
            latest_evaluation_of_run[run_id] = timestamp

    ret = []
    for _, run in submissions.iterrows():
        if run.get("is_evaluation", False) or run.get("deleted", False) or run.get("software_deleted", False):
            continue

        run_id = run["run_id"]
        latest_evaluation = latest_evaluation_of_run.get(run_id)
        if latest_evaluation is None or latest_evaluation <= after_datetime:
            software = run.get("software")
            ret.append(
                {
                    "run_id": run_id,
                    "team": run["team"],
                    "software": software if isinstance(software, str) and software else "unknown",
                    "latest_evaluation": latest_evaluation,
                    "reviewed_as_erroneous": _is_reviewed_as_erroneous(run),
                }
            )

    return ret


def _is_reviewed_as_no_error(run) -> bool:
    # missing values in the submissions data frame are NaN, which must not count as true
    return all(
        run.get(key, False) is True or run.get(key, False) == 1 for key in ("review_hasNoErrors", "review_noErrors")
    )


def _evaluations_to_mark_as_no_error(submissions, evaluations) -> list:
    """Return evaluation runs (dicts with run_id, evaluation_run_id, team) that produced scores (i.e., are listed in
    ``evaluations``) and are not yet reviewed as "no errors", although the evaluated run is reviewed as "no errors"."""
    reviewed_as_no_error: "dict[tuple, bool]" = {}
    for _, run in submissions.iterrows():
        reviewed_as_no_error[(run["team"], run["run_id"])] = _is_reviewed_as_no_error(run)

    ret = []
    for _, evaluation in evaluations.iterrows():
        team, run_id, evaluation_run_id = evaluation["team"], evaluation["run_id"], evaluation["evaluation_run_id"]
        if not reviewed_as_no_error.get((team, run_id), False):
            continue
        if reviewed_as_no_error.get((team, evaluation_run_id), False):
            continue
        ret.append({"run_id": run_id, "evaluation_run_id": evaluation_run_id, "team": team})

    return ret


def _mark_evaluations_as_no_error(client: "TiraClient", dataset: str, evaluations_to_mark: list) -> None:
    for i in evaluations_to_mark:
        try:
            client.review_run(i["evaluation_run_id"], dataset, i["team"], True, False, False, "")
            print(fmt_message(f"Marked evaluation {i['evaluation_run_id']} of run {i['run_id']} as no error.", _fmt.OK))
        except Exception as e:
            log_message(f"Could not mark evaluation {i['evaluation_run_id']} as no error: {e}", _fmt.WARN)


def _evaluate_run_with_retries(client: "TiraClient", dataset: str, run: dict, max_attempts: int = 3) -> None:
    """Try to (re-)start the evaluation of ``run`` up to ``max_attempts`` times, sleeping 10s between attempts.
    Prints a warning for each failed attempt and an error if all attempts failed."""
    import time

    last_error: "Optional[Exception]" = None
    for attempt in range(1, max_attempts + 1):
        try:
            client.evaluate_run(run["team"], dataset, run["run_id"])
            return
        except Exception as e:
            last_error = e
            log_message(f"Attempt {attempt}/{max_attempts} to evaluate run {run['run_id']} failed: {e}", _fmt.WARN)
        time.sleep(10)

    print(
        fmt_message(
            f"Failed to start evaluation for run {run['run_id']} (team {run['team']}) after {max_attempts}"
            f" attempts: {last_error}",
            _fmt.ERROR,
        )
    )


def _recently_attempted_evaluation(
    client: "TiraClient", team: str, run_id: str, after_datetime: "datetime"
) -> "Optional[str]":
    """Return the (most recent) evaluation_run_id of an evaluation attempt of ``run_id`` (submitted by ``team``)
    that was started after ``after_datetime``, or ``None`` if no such attempt exists.

    Unlike ``client.evaluations()`` (which only lists evaluations that produced measures, i.e., succeeded),
    this uses the ``evaluations_of_run`` endpoint, which lists ALL evaluation attempts of a run, including
    failed ones. This is used to avoid endlessly re-triggering evaluation of a run whose evaluator keeps
    failing: such a run would otherwise never show up as "evaluated" via ``client.evaluations()``, even
    though a recent evaluation attempt already exists.
    """
    try:
        evaluation_run_ids = client.evaluations_of_run(team, run_id)
    except Exception as e:
        log_message(f"Could not check existing evaluation attempts for run {run_id}: {e}", _fmt.WARN)
        return None

    latest: "Optional[tuple[str, datetime]]" = None
    for evaluation_run_id in evaluation_run_ids:
        timestamp = _evaluation_timestamp(evaluation_run_id)
        if timestamp is None or timestamp <= after_datetime:
            continue
        if latest is None or timestamp > latest[1]:
            latest = (evaluation_run_id, timestamp)

    return latest[0] if latest else None


def _old_evaluations_to_delete(evaluations, after_datetime: "datetime", triggered_run_ids: set) -> list:
    """Return evaluation runs (dicts with run_id, evaluation_run_id, team) that are older than
    ``after_datetime`` and whose evaluated run is not in ``triggered_run_ids`` (i.e., no new evaluation was
    triggered for it in this invocation). These are now-stale/superseded evaluations: since the run was not
    in ``triggered_run_ids``, it already has a more recent evaluation (see ``_runs_without_recent_evaluation``),
    so deleting the old one is safe."""
    ret = []
    for _, evaluation in evaluations.iterrows():
        run_id = evaluation["run_id"]
        if run_id in triggered_run_ids:
            continue

        timestamp = _evaluation_timestamp(evaluation["evaluation_run_id"])
        if timestamp is None or timestamp > after_datetime:
            continue

        ret.append({"run_id": run_id, "evaluation_run_id": evaluation["evaluation_run_id"], "team": evaluation["team"]})

    return ret


def _delete_old_evaluation(client: "TiraClient", dataset: str, evaluation: dict) -> None:
    """Print what is about to be deleted, wait 5 seconds, and then delete the (now stale) evaluation run."""
    import time

    print(
        fmt_message(
            f"Deleting outdated evaluation {evaluation['evaluation_run_id']} of run {evaluation['run_id']} (team"
            f" {evaluation['team']}, dataset {dataset})...",
            _fmt.WARN,
        )
    )
    time.sleep(5)

    try:
        client.delete_run(evaluation["team"], dataset, evaluation["evaluation_run_id"])
    except Exception as e:
        log_message(f"Could not delete outdated evaluation {evaluation['evaluation_run_id']}: {e}", _fmt.WARN)


def _classify_runs_without_recent_evaluation(
    client: "TiraClient", runs_without_recent_evaluation: list, after_datetime: "datetime"
) -> "tuple[list, list]":
    """Split ``runs_without_recent_evaluation`` into runs that still need a new evaluation to be triggered, and
    runs that already have a recent (but failed, i.e., not visible via ``client.evaluations()``) evaluation
    attempt and should therefore not be re-triggered. See ``_recently_attempted_evaluation``."""
    runs_to_evaluate = []
    recently_attempted = []
    for i in runs_without_recent_evaluation:
        if i["latest_evaluation"] is not None:
            # has an (old) evaluation: no need to look for failed attempts or reviews
            runs_to_evaluate.append(i)
            continue

        if i.get("reviewed_as_erroneous", False):
            continue

        # only runs without any evaluation need the (expensive) per-run lookup of evaluation attempts
        attempt_run_id = _recently_attempted_evaluation(client, i["team"], i["run_id"], after_datetime)
        if attempt_run_id is not None:
            recently_attempted.append({**i, "evaluation_run_id": attempt_run_id})
        else:
            runs_to_evaluate.append(i)

    return runs_to_evaluate, recently_attempted


def _report_runs_without_recent_evaluation(
    dataset: str, after: str, runs_to_evaluate: list, recently_attempted: list
) -> None:
    print(
        fmt_message(
            f"Found {len(runs_to_evaluate) + len(recently_attempted)} run(s) of dataset {dataset} without a"
            f" successful evaluation after {after}:",
            _fmt.WARN,
        )
    )
    for i in runs_to_evaluate:
        reason = "no evaluation" if i["latest_evaluation"] is None else f"last evaluated at {i['latest_evaluation']}"
        print(f"  - run {i['run_id']} (team {i['team']}, software {i.get('software', 'unknown')}): {reason}")
    for i in recently_attempted:
        print(
            f"  - run {i['run_id']} (team {i['team']}, software {i.get('software', 'unknown')}): recently attempted"
            f" (evaluation"
            f" {i['evaluation_run_id']}), still no successful evaluation -- skipping re-trigger"
        )


def admin_re_run_evaluations(dataset: str, after: str, **kwargs) -> int:
    import time

    from tqdm import tqdm

    client: "TiraClient" = RestClient()

    after_datetime = _parse_tira_id_timestamp(after)
    if after_datetime is None:
        print(fmt_message(f'Could not parse "{after}" as a datetime of the form "YYYY-MM-DD-HH-MM-SS".', _fmt.ERROR))
        return 1

    dataset_details = client.get_dataset(dataset)
    task = dataset_details["default_task"]

    submissions = client.submissions(task, dataset)
    evaluations = client.evaluations(task, dataset, join_submissions=False)
    _mark_evaluations_as_no_error(client, dataset, _evaluations_to_mark_as_no_error(submissions, evaluations))
    runs_without_recent_evaluation = _runs_without_recent_evaluation(submissions, evaluations, after_datetime)

    # client.evaluations() only lists evaluations that succeeded (have measures). A run whose evaluator keeps
    # failing would therefore always show up here, causing it to be re-triggered forever. To avoid that, check
    # per-run (via evaluations_of_run) whether a recent evaluation attempt already exists, even if it failed.
    runs_to_evaluate, recently_attempted = _classify_runs_without_recent_evaluation(
        client, runs_without_recent_evaluation, after_datetime
    )

    if not runs_to_evaluate and not recently_attempted:
        print(fmt_message(f"All runs of dataset {dataset} have an evaluation after {after}.", _fmt.OK))
    else:
        _report_runs_without_recent_evaluation(dataset, after, runs_to_evaluate, recently_attempted)

        if runs_to_evaluate:
            print(fmt_message("Starting evaluation for the affected runs...", _fmt.OK))
            for i in tqdm(runs_to_evaluate, "Starting evaluations"):
                _evaluate_run_with_retries(client, dataset, i)
                time.sleep(10)

    # Only delete outdated evaluations for runs for which no new evaluation was triggered above: those runs
    # already have a more recent evaluation (successful or, per recently_attempted, at least attempted), so
    # any older evaluation of them is a safe-to-remove duplicate.
    triggered_run_ids = {i["run_id"] for i in runs_to_evaluate}
    old_evaluations = _old_evaluations_to_delete(evaluations, after_datetime, triggered_run_ids)
    if old_evaluations:
        print(fmt_message(f"Deleting {len(old_evaluations)} outdated evaluation(s)...", _fmt.OK))
        for i in old_evaluations:
            _delete_old_evaluation(client, dataset, i)

    return 0


def admin_copy_submissions(source_dataset: str, target_dataset: str, dry_run: bool = False, **kwargs) -> int:
    client = RestClient()
    try:
        copied = client.copy_upload_runs(source_dataset, target_dataset, dry_run)
    except ValueError as e:
        print(fmt_message(str(e), _fmt.ERROR))
        return 1

    verb = "Would copy" if dry_run else "Copied"
    print(fmt_message(f"{verb} {len(copied)} runs from {source_dataset} to {target_dataset}.", _fmt.OK))
    return 0


def admin_export_rag_responses(runs: str, evals: str, output: str, **kwargs) -> int:
    output_file = export_rag_responses(Path(runs), Path(evals), Path(output))
    print(fmt_message(f"Wrote {output_file}.", _fmt.OK))
    return 0


def admin_review_runs(
    task: str,
    dataset: Optional[str] = None,
    output: Optional[str] = None,
    max: Optional[int] = None,
    agent_output: Optional[str] = None,
    agent_timeout: int = 3600,
    no_upload: bool = False,
    docker_software_id: Optional[int] = None,
    **kwargs,
) -> int:
    import os

    from tira.admin_review_agent import (
        REQUIRED_ENVIRONMENT_VARIABLES,
        format_summary,
        load_reviews,
        run_review_agent,
        upload_reviews,
    )
    from tira.admin_review_runs import prepare_review_directory

    missing = [i for i in REQUIRED_ENVIRONMENT_VARIABLES if not os.environ.get(i)]
    if missing:
        print(
            fmt_message(
                "The following environment variables must be set to review runs: " + ", ".join(missing) + ".",
                _fmt.ERROR,
            )
        )
        return 1

    client: "TiraClient" = RestClient()
    try:
        directory, runs = prepare_review_directory(
            client, task, [dataset] if dataset else None, Path(output) if output else None, max
        )
    except ValueError as e:
        print(fmt_message(str(e), _fmt.ERROR))
        return 1
    if not runs:
        print(fmt_message(f"No unreviewed runs found for task {task}.", _fmt.OK))
        return 0

    print(fmt_message(f"Downloaded {len(runs)} unreviewed run(s) to {directory}.", _fmt.OK))
    results: list = []
    uploaded_count = 0
    processing_failed = False

    def process_batch(batch_directory, agent_output_directory):
        nonlocal uploaded_count, processing_failed
        try:
            batch_results = load_reviews(directory, agent_output_directory, batch_directory)
            results.extend(batch_results)
            if not no_upload:
                uploaded = upload_reviews(client, batch_results)
                uploaded_count += len(uploaded)
                print(fmt_message(f"Uploaded {len(uploaded)} of {len(batch_results)} review(s) of the batch.", _fmt.OK))
        except Exception:
            processing_failed = True  # run_review_agent logs the error and continues with the next batch
            raise

    agent_output_directory = run_review_agent(
        directory,
        agent_timeout,
        output_directory=Path(agent_output) if agent_output else None,
        on_batch_done=process_batch,
    )
    print("\n" + format_summary(results))
    if not no_upload:
        print(fmt_message(f"Uploaded {uploaded_count} of {len(results)} review(s) to TIRA.", _fmt.OK))
    print(f"Reviews: {agent_output_directory / 'reviews'}\nAgent log: {agent_output_directory / 'agent-log.txt'}")
    return 1 if processing_failed or any(r["problems"] for r in results) else 0


def admin_review_software(
    task: str,
    team: Optional[str] = None,
    software: Optional[str] = None,
    output: Optional[str] = None,
    agent_output: Optional[str] = None,
    delay: int = 10,
    skip_reviewed: bool = False,
    **kwargs,
) -> int:
    """Reviews one software (--team and --software) or, without both, all softwares of all teams of the task."""
    if bool(team) != bool(software):
        print("Please specify both --team and --software, or none of them to review all softwares of the task.")
        return 1
    if team and software:
        return _review_software(task, team, software, output, agent_output, **kwargs)

    try:
        softwares = RestClient().docker_softwares_of_task(task)
    except Exception as e:
        print(f"Could not list the softwares of the task {task}: {e}")
        return 1

    total = len(softwares)
    already_reviewed = sum(1 for i in softwares if i["automatic_review_count"])
    if skip_reviewed and not kwargs.get("force"):
        softwares = [i for i in softwares if not i["automatic_review_count"]]
    print(
        f"\nTask {task} has {total} submissions: {already_reviewed} already reviewed, "
        f"{len(softwares)} to be reviewed now"
        f"{'' if skip_reviewed else ' (use --skip-reviewed to skip the already reviewed ones)'}.",
        flush=True,
    )
    if not softwares:
        return 0
    print(f"Starting in {delay} seconds ...", flush=True)
    time.sleep(delay)

    names = collections.Counter((i["team"], i["display_name"]) for i in softwares)
    exit_code = 0
    for number, i in enumerate(softwares, start=1):
        if number > 1:
            print(
                f"\nNext, software {number} of {len(softwares)} ({i['team']}/{i['display_name']}) will be reviewed"
                f" in {delay} seconds ...",
                flush=True,
            )
            time.sleep(delay)
        # Display names are not unique, so the softwares are identified by their ids.
        name = (
            i["display_name"]
            if names[i["team"], i["display_name"]] == 1
            else f"{i['display_name']}-{i['docker_software_id']}"
        )

        def nested(directory: Optional[str], i: dict = i, name: str = name) -> Optional[str]:
            return str(Path(directory) / i["team"] / name) if directory else None

        code = _review_software(
            task,
            i["team"],
            i["display_name"],
            nested(output),
            nested(agent_output),
            docker_software_id=i["docker_software_id"],
            cleanup=True,
            **kwargs,
        )
        exit_code = max(exit_code, code)
    return exit_code


def _review_software(*args, cleanup: bool = False, **kwargs) -> int:
    """Reviews one software. With cleanup, the temporary directories that were created for it (i.e., the ones for
    which no output directory was passed) are deleted afterwards, unless the review is not uploaded (no_upload) or
    failed."""
    created: "list[Path]" = []
    code = 1
    try:
        code = _review_software_in_directories(*args, **{**kwargs, "created_directories": created})
        return code
    finally:
        # failed attempts are kept as they contain the only findings, logs, and evidence of the agent
        if cleanup and code == 0 and not kwargs.get("no_upload"):
            for directory in created:
                shutil.rmtree(directory, ignore_errors=True)


def _show_existing_software_review(
    client: RestClient,
    log: "Callable[[str, Any], None]",
    existing: "list[dict]",
    docker_software_id: int,
    task: str,
    team: str,
    software: str,
    output: Optional[str],
    created_directories: "list[Path]",
) -> int:
    import tempfile
    import zipfile

    from tira.admin_review_software import extraction_summary, format_software_result, load_software_review
    from tira.check_format import _fmt

    log(
        f"The software already has {len(existing)} review(s), use --force to add a new one (showing the newest)",
        _fmt.OK,
    )
    base = Path(output) if output else Path(tempfile.mkdtemp(prefix=f"tira-review-{software}-"))
    if not output:
        created_directories.append(base)
    for existing_review in existing[:1]:
        review_id = existing_review["id"]
        target = Path(client.tira_cache_dir) / "software-reviews" / f"{review_id}.zip"
        extracted = base
        try:
            if not target.is_file():
                client.download_software_review(docker_software_id, review_id, target)
            with zipfile.ZipFile(target) as z:
                z.extractall(extracted)
        except Exception as e:
            log(f"Could not load review {review_id}: {e}", _fmt.ERROR)
            continue
        result = load_software_review(extracted, task, team, software, renamed_software=True)
        if not result["review"]:
            log(f"Could not load review {review_id}: {'; '.join(result['problems'])}", _fmt.ERROR)
            return 1
        llm = (existing_review.get("details") or {}).get("llm", "unknown LLM")
        when = existing_review["review_date"][:16].replace("T", " ")
        log(f"Review {review_id} from {when} by {llm} is loaded from the cache", _fmt.OK)
        if result["review"]:
            log(f"Agent extracted {extraction_summary(result['review'])}", _fmt.OK)
        review_file = next(iter(sorted((extracted / "reviews" / team).glob("*.json"))))
        print("\n".join(format_software_result(result, review_file, extracted / "agent-log.txt")))
    return 0


def _upload_valid_software_review(
    log: "Callable[[str, Any], None]",
    client: RestClient,
    docker_software_id: int,
    directory: Path,
    agent_output_directory: Path,
    result: dict,
    manifest: dict,
) -> bool:
    from tira.admin_review_software import upload_software_review
    from tira.check_format import _fmt

    try:
        uploaded = upload_software_review(
            client, docker_software_id, directory, agent_output_directory, result, manifest
        )
        log(f"Review is uploaded to TIRA (id {uploaded['id']})", _fmt.OK)
        if result["review"].get("verdict") != "no_concerns":
            log("The review needs human attention; see the verdict in the TIRA database", _fmt.WARN)
        return True
    except Exception as e:
        log(f"Could not upload the review: {e}", _fmt.ERROR)
        return False


def _run_software_review_agent(
    log: Callable, directory: Path, agent_output: Optional[str], agent_timeout: int, task: str, team: str, software: str
) -> "Tuple[Path, Any, bool]":
    from tira.admin_review_agent import run_review_agent
    from tira.admin_review_software import extraction_summary, load_software_review

    print("\nThe agent reviews the software in the TIRA sandbox (this can take a while) ...", flush=True)
    agent_output_directory = run_review_agent(
        directory, agent_timeout, output_directory=Path(agent_output) if agent_output else None
    )
    result = load_software_review(agent_output_directory, task, team, software)
    review = result["review"] or {}
    log("Agent reviewed the software in the TIRA sandbox", _fmt.OK if review else _fmt.ERROR)
    if review:
        log(f"Agent extracted {extraction_summary(review)}", _fmt.OK if not result["problems"] else _fmt.WARN)
    return agent_output_directory, result, not result["problems"] and bool(review)


def _lookup_software_reviews(client: Any, task: str, team: str, software: str, docker_software_id: Optional[int]):
    from tira.admin_review_software import docker_software_id_of

    if docker_software_id is None:
        docker_software_id = docker_software_id_of(client, task, team, software)
    return docker_software_id, client.software_reviews(docker_software_id)


def _review_software_in_directories(
    task: str,
    team: str,
    software: str,
    output: Optional[str] = None,
    agent_output: Optional[str] = None,
    agent_timeout: int = 3600,
    force: bool = False,
    no_upload: bool = False,
    docker_software_id: Optional[int] = None,
    created_directories: "Optional[list[Path]]" = None,
    **kwargs,
) -> int:
    created_directories = created_directories if created_directories is not None else []
    import os
    import tempfile

    from tira.admin_review_agent import REQUIRED_ENVIRONMENT_VARIABLES
    from tira.admin_review_software import (
        format_software_result,
        prepare_software_review_directory,
    )

    id_hint = f" (docker software id {docker_software_id})" if docker_software_id is not None else ""
    log = clean_logger(f"tira-cli admin review-software --task {task} --team {team} --software {software}{id_hint}")
    missing = [i for i in REQUIRED_ENVIRONMENT_VARIABLES if not os.environ.get(i)]
    if missing:
        log("The following environment variables must be set to review software: " + ", ".join(missing), _fmt.ERROR)
        return 1

    client = RestClient()
    try:
        docker_software_id, existing = _lookup_software_reviews(client, task, team, software, docker_software_id)
    except Exception as e:
        log(f"Could not look up the existing reviews: {e}", _fmt.ERROR)
        return 1

    if existing and not force:
        return _show_existing_software_review(
            client, log, existing, docker_software_id, task, team, software, output, created_directories
        )

    if not output:
        output = tempfile.mkdtemp(prefix=f"tira-review-software-{task}-")
        created_directories.append(Path(output))

    try:
        directory, manifest = prepare_software_review_directory(
            client,
            task,
            team,
            software,
            Path(output),
            log=lambda message: log(message, _fmt.OK),
            docker_software_id=docker_software_id,
        )
    except Exception as e:
        log(f"Could not prepare the review: {e}", _fmt.ERROR)
        return 1

    agent_output_directory, result, ok = _run_software_review_agent(
        log, directory, agent_output, agent_timeout, task, team, software
    )
    if ok and not no_upload:
        ok = _upload_valid_software_review(
            log, client, docker_software_id, directory, agent_output_directory, result, manifest
        )
    elif not ok:
        log("Review is not uploaded because the agent did not produce a valid review", _fmt.WARN)

    review_file = agent_output_directory / "reviews" / team / f"{software}.json"
    print("\n".join(format_software_result(result, review_file, agent_output_directory / "agent-log.txt")))
    return 0 if ok else 1


def setup_admin_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    subparsers = parser.add_subparsers(dest="sub-command", required=True)

    review_runs = subparsers.add_parser(
        "review-runs",
        help=(
            "Download all unreviewed runs of a task, let a sandboxed Copilot CLI agent review them, and print a"
            " summary of its reviews. Requires COPILOT_PROVIDER_TYPE, COPILOT_PROVIDER_BASE_URL, COPILOT_MODEL, and"
            " COPILOT_PROVIDER_API_KEY."
        ),
    )
    review_runs.add_argument("--task", required=True, help="The task whose unreviewed runs should be downloaded.")
    review_runs.add_argument("--dataset", help="Restrict to this dataset. Defaults to all datasets of the task.")
    review_runs.add_argument(
        "--output", help="Directory to write the runs and README.md to. Defaults to a new temporary directory."
    )
    review_runs.add_argument(
        "--max", type=positive_int, help="Package at most this many unreviewed runs. Defaults to all of them."
    )
    review_runs.add_argument(
        "--agent-output",
        help=(
            "Directory to write the agent's reviews and logs to. Defaults to agent-output in the --output directory. "
            "Each run uses a fresh subdirectory."
        ),
    )
    review_runs.add_argument(
        "--agent-timeout",
        type=positive_int,
        default=3600,
        help="Stop the review agent after this many seconds. Defaults to 3600.",
    )
    review_runs.add_argument(
        "--no-upload",
        action="store_true",
        help="Do not upload the reviews to TIRA. By default, reviews that do not need a human review are uploaded.",
    )
    review_runs.set_defaults(executable=admin_review_runs)

    review_software = subparsers.add_parser(
        "review-software",
        help=(
            "Download the metadata and the docker image of a code submission, let a sandboxed Copilot CLI agent review"
            " what it does (and whether it tries to hack or leak data), and print its review. Requires"
            " COPILOT_PROVIDER_TYPE, COPILOT_PROVIDER_BASE_URL, COPILOT_MODEL, and COPILOT_PROVIDER_API_KEY."
        ),
    )
    review_software.add_argument("--task", required=True, help="The task of the software.")
    review_software.add_argument(
        "--team",
        help="The team that submitted the software. Without --team and --software, all softwares are reviewed.",
    )
    review_software.add_argument("--software", help="The (display) name of the software to review.")
    review_software.add_argument(
        "--output",
        help="Directory to write the metadata, the docker image (image.tar), and README.md to. Defaults to a new"
        " temporary directory.",
    )
    review_software.add_argument(
        "--agent-output",
        help=(
            "Directory to write the agent's review and logs to. Defaults to agent-output in the --output directory. "
            "Each run uses a fresh subdirectory."
        ),
    )
    review_software.add_argument(
        "--agent-timeout",
        type=positive_int,
        default=3600,
        help="Stop the review agent after this many seconds. Defaults to 3600.",
    )
    review_software.add_argument(
        "--delay",
        type=non_negative_int,
        default=10,
        help="Seconds to wait between two softwares when reviewing all softwares of a task (avoids rate limits)."
        " Defaults to 10.",
    )
    review_software.add_argument(
        "--force",
        action="store_true",
        help="Review the software even if it already has a review in TIRA (adds a new review). Without --force, the"
        " existing reviews are printed.",
    )
    review_software.add_argument(
        "--skip-reviewed",
        action="store_true",
        help="When reviewing all softwares of a task, skip (without printing the review) the softwares that already"
        " have a review in TIRA.",
    )
    review_software.add_argument(
        "--no-upload",
        action="store_true",
        help="Do not upload the review to TIRA (reviews that need a human review are uploaded too, with that verdict).",
    )
    review_software.set_defaults(executable=admin_review_software)

    v_parser = subparsers.add_parser("verify-tokens", help="Batch-verify authentication tokens for a task")
    v_parser.add_argument(
        "--task",
        required=True,
        nargs="+",
        default=[],
        help="The task(s) on which all authentications should be verified.",
    )
    v_parser.set_defaults(executable=admin_verify_tokens)

    export_registrations = subparsers.add_parser("export-registrations", help="export all registrations")
    export_registrations.add_argument(
        "--task",
        required=True,
        nargs="+",
        default=[],
        help="The task(s) for which all registrations should be exported.",
    )
    export_registrations.set_defaults(executable=admin_export_registrations)

    export_submissions = subparsers.add_parser(
        "export-submissions", help="Export all submissions of one or more teams for a task as zip files."
    )
    export_submissions.add_argument("--task", required=True, help="The task to export submissions for.")
    export_submissions.add_argument(
        "--vm",
        required=True,
        nargs="+",
        default=[],
        help="The team(s)/vm(s) whose submissions should be exported.",
    )
    export_submissions.add_argument(
        "--value",
        required=True,
        help="The export button's value to use (must be configured for the task, see the task's settings).",
    )
    export_submissions.add_argument(
        "--output", default=".", help="Directory the exported zip file(s) are written to. Defaults to '.'."
    )
    export_submissions.set_defaults(executable=admin_export_submissions)

    run_statistics = subparsers.add_parser(
        "run-statistics",
        help="Per task: executed code submissions, run uploads, and how many of them are not yet reviewed.",
    )
    run_statistics.add_argument(
        "--start", help="Start of the range (ISO, e.g., 2024-01-31T12:00:00). Defaults to --end minus 10 days."
    )
    run_statistics.add_argument(
        "--end", help="End of the range (ISO, e.g., 2024-02-29T12:00:00). Defaults to now plus 2 days."
    )
    run_statistics.set_defaults(executable=admin_run_statistics)

    irds_parser = subparsers.add_parser("ir-datasets-loader-cli", help="Run the ir-datasets-loader cli")
    irds_parser.add_argument("--ir-datasets-id", required=True)
    irds_parser.add_argument("--output-dataset-path", required=True, type=Path)
    irds_parser.set_defaults(executable=ir_datasets_loader_cli)

    batch_exec = subparsers.add_parser("batch-execution", help="Run approaches via a batch execution for a task.")
    batch_exec.add_argument("--task", required=True)
    batch_exec.add_argument("--resources", default="a100-resources-gpu")
    batch_exec.set_defaults(executable=admin_batch_execution)

    batch_unblind = subparsers.add_parser("batch-unblind", help="Unblind all executions for a task.")
    batch_unblind.add_argument("--task", required=True)
    batch_unblind.set_defaults(executable=admin_batch_unblind)

    export_parser = subparsers.add_parser(
        "export-rag-responses",
        help="Export RAG runs and ALL evaluation scores as aggregated-results.json.",
    )
    export_parser.add_argument("--runs", required=True, help="Directory containing trec-rag-runs.")
    export_parser.add_argument(
        "--evals",
        required=True,
        help="Directory containing trec-eval leaderboard files.",
    )
    export_parser.add_argument(
        "--output",
        required=True,
        help="Directory that receives aggregated-results.json.",
    )
    export_parser.set_defaults(executable=admin_export_rag_responses)

    re_run_evaluations_parser = subparsers.add_parser(
        "re-run-evaluations",
        help=(
            "Identify runs of a dataset that have no successful evaluation after a given datetime (e.g., after an"
            " evaluator update), start a new evaluation for each of them (skipping runs for which a recent, even"
            " if failed, evaluation attempt already exists), and delete now-outdated evaluations of runs for"
            " which no new evaluation needed to be triggered."
        ),
    )
    re_run_evaluations_parser.add_argument("--dataset", required=True, help="The dataset to check.")
    re_run_evaluations_parser.add_argument(
        "--after",
        required=True,
        help=(
            "Only evaluations created after this datetime (format: YYYY-MM-DD-HH-MM-SS, like the TIRA run-id"
            " timestamps) count as up to date."
        ),
    )
    re_run_evaluations_parser.set_defaults(executable=admin_re_run_evaluations)

    copy_submissions_parser = subparsers.add_parser(
        "copy-submissions",
        help=(
            "Copy all run uploads of a source dataset to a target dataset of the same task: downloads each run and"
            " uploads it again into the same upload group (preserving display name, description, and metadata)."
            " Fails if the source dataset contains runs that are no uploads."
        ),
    )
    copy_submissions_parser.add_argument("--source-dataset", required=True, help="The dataset to copy runs from.")
    copy_submissions_parser.add_argument("--target-dataset", required=True, help="The dataset to copy runs to.")
    copy_submissions_parser.add_argument(
        "--dry-run", action="store_true", help="Only report which runs would be copied."
    )
    copy_submissions_parser.set_defaults(executable=admin_copy_submissions)


def run_local(
    input: str,
    approach: str,
    cpus: Optional[int],
    memory: Optional[str],
    out: Optional[str],
    forward_environment_variable: Optional[list[str]],
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
    compile_from_code: bool = False,
    allow_network_access: bool = False,
    print_docker: bool = False,
    **kwargs,
) -> int:
    from glob import glob
    from shutil import move

    from tira.check_format import check_format
    from tira.io_utils import MonitoredExecution, get_tira_id

    client = RestClient()
    log_message_clean = clean_logger(f"TIRA executes {approach} on {input}")
    import json

    print("Load system details...")

    if compile_from_code:
        # Compiling the image from the source code requires the try-run metadata, which is only
        # returned to admins via the private (docker-softwares-details) endpoint.
        role = client.json_response("/api/role")["context"]
        if "role" not in role or "admin" != role["role"]:
            raise ValueError(
                "--compile-from-code requires admin access, since it needs the try-run metadata that"
                " is only returned to admins."
            )
        system_details = client.private_system_details(approach)
    else:
        try:
            system_details = client.public_system_details(approach.split("/")[1], approach.split("/")[2])
        except Exception as e:
            # Not public: if an API key is configured, try to load the private system (works for admins and
            # for members of the team that owns the system).
            if not client.api_key_is_valid():
                raise e
            try:
                system_details = client.private_system_details(approach)
            except Exception:
                raise e

    if "public_image_name" in system_details and system_details["public_image_name"]:
        system_details["tira_image_name"] = system_details["public_image_name"]

    system_pretty = "/".join(approach.split("/")[1:])
    if compile_from_code:
        log_message_clean(f"System {system_pretty} exists.", level=_fmt.OK)
    else:
        log_message_clean(f"System {system_pretty} exists and is public.", level=_fmt.OK)

    if out:
        for i in glob(f"{out}/*/execution-details.json"):
            j = json.loads(Path(i).read_text())
            if j["input"] == input and j["system"]["docker_software_id"] == system_details["docker_software_id"]:
                log_message_clean(f"Execution already finished: {Path(i).parent}", level=_fmt.OK)
                return

    mount_config = build_mount_config(mount_directory, mount_cache)

    if not validate_required_forwarding(
        system_details,
        system_pretty,
        forward_environment_variable,
        mount_directory,
        mount_cache,
        allow_network_access,
    ):
        return 1

    if Path(input).is_dir():
        system_inputs = Path(input).absolute()
    else:
        print("Download dataset.")
        system_inputs = client.download_dataset(None, input)
        log_message_clean(f"Dataset {input} available locally.", level=_fmt.OK)

    hf_models = system_details.get("mount_hf_model")
    hf_volumes = None
    if hf_models:
        from tira.io_utils import huggingface_model_mounts

        hf_models = hf_models.split() if isinstance(hf_models, str) else hf_models
        hf_volumes = [
            f'{k}:{v["bind"]}:{v["mode"]}' for k, v in huggingface_model_mounts(hf_models, lazy=print_docker).items()
        ]
        log_message_clean(f"Mount Hugging Face models: {hf_models}", level=_fmt.OK)

    if print_docker:
        import shlex

        from tira.io_utils import (
            environment_variables_require_network_access,
            environment_variables_to_forward,
            hostnames_required_for_network_access,
        )

        if requires_mount_workflow(system_details) or mount_config:
            raise ValueError("--print-docker is not supported for approaches that require a mount workflow.")
        if compile_from_code:
            raise ValueError("--print-docker is not supported together with --compile-from-code.")
        forwarded = environment_variables_to_forward(system_details.get("forward_environment_variable"))
        if hostnames_required_for_network_access(forwarded):
            raise ValueError("--print-docker cannot represent the restricted network proxy required by this approach.")
        allow_network = bool(allow_network_access and system_details.get("allow_network_access_on_request"))
        allow_network = allow_network or environment_variables_require_network_access(forwarded)
        options = ["--privileged", "--platform linux/amd64"]
        if not allow_network:
            options.append("--network none")
        if cpus is not None:
            options.append(f"--cpus {shlex.quote(str(cpus))}")
        if memory is not None:
            options.append(f"--memory {shlex.quote(str(memory))}")
        options.extend(f"-e {shlex.quote(name)}" for name in forwarded)
        options.extend(
            f"-e {name}={value}"
            for name, value in {
                "outputDir": "/tira-data/output",
                "inputDataset": "/tira-data/input",
                "TIRA_DATASET_ID": "id",
                "TIRA_OUTPUT_DIR": "/tira-data/output",
                "TIRA_INPUT_DATASET": "/tira-data/input",
            }.items()
        )
        output_dir = str(Path(out).absolute()) if out else str(Path("tira-output").absolute())
        docker_command = client.local_execution.run(
            image=system_details["tira_image_name"],
            command=system_details["command"],
            input_dir=system_inputs,
            output_dir=output_dir,
            additional_volumes=hf_volumes,
            dry_run=True,
        )["docker"]
        print(docker_command.replace(" --entrypoint sh ", " " + " ".join(options) + " --entrypoint sh ", 1))
        return 0

    if compile_from_code:
        system_details["tira_image_name"] = client.build_docker_image_from_try_run_metadata(
            system_details, log_message_clean
        )

    monitored_execution = MonitoredExecution()

    print("Run software")

    if requires_mount_workflow(system_details):
        workflow_configuration = {"name": "cached-execution"}
        software_workflow_configuration = {}
    else:
        workflow_configuration = None
        software_workflow_configuration = None

    results = monitored_execution.run(
        lambda i: client.local_execution.run(
            image=system_details["tira_image_name"],
            command=system_details["command"],
            input_dir=system_inputs,
            output_dir=i,
            allow_network=bool(allow_network_access and system_details.get("allow_network_access_on_request")),
            additional_volumes=hf_volumes,
            gpu_device_ids=None,
            forward_environment_variables=system_details["forward_environment_variable"],
            cpu_count=cpus,
            mem_limit=memory,
            dynamic_mounts=mount_config,
            task_workflow_configuration=workflow_configuration,
            software_workflow_configuration=software_workflow_configuration,
        )
    )

    log_message_clean(f"Execution of the software finished.", level=_fmt.OK)
    print(results)
    datasets = client.datasets(approach.split("/")[0])[input]

    code, msg = check_format(results / "output", datasets["run_format"], datasets["format_configuration"])

    if code != _fmt.OK:
        log_message("The software did not produce results in the expected format.", level=_fmt.ERROR)
        try:
            print(f"Output of the software (from {results / 'stdout.txt'}):\n\n")
            print(Path(results / "stdout.txt").read_text())
        except:
            pass
        log_message(f"Please inspect the output at {results} for more details.", level=_fmt.ERROR)
        return 1

    log_message_clean(f"The format of the results is correct.", level=_fmt.OK)

    eval_dir = client.evaluate(results / "output", None, input)
    if isinstance(eval_dir, dict):
        eval_results = eval_dir
        eval_dir = None
    else:
        move(eval_dir, results / "evaluation")
        eval_dir = results / "evaluation"
        eval_results = "  ".join(
            f"{k}: {v}\n" for k, v in load_output_of_directory(Path(eval_dir), evaluation=True).items()
        )

    details = {"system": system_details, "input": input}
    (results / "execution-details.json").write_text(json.dumps(details))

    if not out:
        out = results
    else:
        out = Path(out) / get_tira_id()
        move(results, out)

    log_message_clean(f"Evaluation:\n  {eval_results}", level=_fmt.OK)
    if eval_dir:
        log_message_clean(f"Full evaluation results: {eval_dir}", level=_fmt.OK)
    log_message_clean(f"Outputs are at: {out}", level=_fmt.OK)

    return 0


def run_remote(
    approach: list[str],
    dataset: list[str],
    resources: str,
    parallelism: int,
    runs_per_approach: int = 1,
    poll_interval_seconds: int = 500,
    require: "Optional[list[str]]" = None,
    forward_environment_variable: "Optional[list[str]]" = None,
    mount_directory: "Optional[list[str]]" = None,
    mount_cache: "Optional[list[str]]" = None,
    run_on: "Optional[list[str]]" = None,
    allow_network_access: bool = False,
    force_continue: "Optional[float]" = None,
    **kwargs,
) -> int:
    client: "TiraClient" = RestClient()
    runs_with_evaluations = {}
    execution_queue = []
    finished_executions = 0
    metadata_cache: "dict" = {}
    run_on_by_variable = parse_run_on(run_on)

    if not approach:
        approach = filter_approaches_by_forwarded_environment_variables(
            client, discover_approaches_with_evaluation(client, dataset), forward_environment_variable
        )
        print(f"Discovered {len(approach)} candidate approaches with a valid evaluation on {dataset}:")
        for approach_id in approach:
            print(f"- {approach_id}")

    for dataset_id in dataset:
        runs_with_evaluations[dataset_id] = []
        candidates_by_variable = resolve_run_on_candidates(client, run_on_by_variable, dataset_id)
        mount_combos = build_mount_combos(candidates_by_variable)

        if run_on_by_variable and not mount_combos:
            print(f"No --run-on candidates were found for dataset {dataset_id}. Skipping this dataset.")
            continue

        for approach_id in approach:
            for mount_combo in mount_combos:
                runs, matching_runs = runs_matching_requirements(
                    client, approach_id, dataset_id, require, mount_combo, metadata_cache
                )
                runs_with_evaluations[dataset_id] += runs
                finished_executions += min(len(matching_runs), runs_per_approach)
                for required_matching_runs in range(len(matching_runs) + 1, runs_per_approach + 1):
                    execution_queue.append(
                        {
                            "approach": approach_id,
                            "dataset": dataset_id,
                            "resources": resources,
                            "required_matching_runs": required_matching_runs,
                            "mount_combo": mount_combo,
                        }
                    )

    software_details = {}
    for execution in execution_queue:
        if execution["approach"] not in software_details:
            software_details[execution["approach"]] = client.private_system_details(execution["approach"])

    for approach_id, system_details in software_details.items():
        if not validate_required_forwarding(
            system_details,
            "/".join(approach_id.split("/")[1:]),
            forward_environment_variable,
            mount_directory,
            mount_cache,
            allow_network_access,
        ):
            return 1

    print(
        f"{finished_executions} executions have already been finished, "
        + f"{len(execution_queue)} executions are about to be started."
    )

    if not execution_queue:
        print("No executions are waiting to be started.")
        return 0

    print("The following executions are about to be started:")
    for execution in execution_queue:
        combo_suffix = f" (run-on: {execution['mount_combo']})" if execution["mount_combo"] else ""
        print(f'- {execution["approach"]} on {execution["dataset"]} with {execution["resources"]}{combo_suffix}')
    print("Waiting 15 seconds before starting executions...")
    time.sleep(15)

    running_executions = []
    while execution_queue or running_executions:
        if execution_queue and len(running_executions) < parallelism:
            execution = execution_queue.pop(0)
            remote_execution_payload = build_remote_execution_payload(
                forward_environment_variable,
                mount_directory,
                mount_cache,
                execution["mount_combo"],
                allow_network_access
                and bool(software_details[execution["approach"]].get("allow_network_access_on_request")),
            )
            for attempt in range(1, 6):
                try:
                    client.run_software(
                        execution["approach"],
                        execution["dataset"],
                        execution["resources"],
                        software_id=software_details[execution["approach"]]["docker_software_id"],
                        json_payload=remote_execution_payload,
                    )
                    break
                except RunSoftwareError as error:
                    if attempt == 5:
                        raise

                    print(
                        f"Could not start execution (attempt {attempt}/5): {error.response}. "
                        + "Retrying in 60 seconds."
                    )
                    time.sleep(60)

            execution["started_at"] = time.monotonic()
            running_executions.append(execution)
            print(
                f'Started {execution["approach"]} on {execution["dataset"]}. '
                + f"{len(execution_queue)} executions are still waiting to be started."
            )
            continue

        if hasattr(client, "clear_json_response_cache"):
            client.clear_json_response_cache()

        finished_running_executions = []
        timed_out_executions = []
        for execution in running_executions:
            _, matching_runs = runs_matching_requirements(
                client, execution["approach"], execution["dataset"], require, execution["mount_combo"], metadata_cache
            )
            if len(matching_runs) >= execution["required_matching_runs"]:
                finished_running_executions.append(execution)
            elif force_continue is not None and time.monotonic() - execution["started_at"] >= force_continue * 60:
                timed_out_executions.append(execution)

        if finished_running_executions or timed_out_executions:
            for execution in finished_running_executions:
                running_executions.remove(execution)
                finished_executions += 1
                print(f'Finished {execution["approach"]} on {execution["dataset"]}.')
            for execution in timed_out_executions:
                running_executions.remove(execution)
                finished_executions += 1
                print(
                    f'Forcing continue: {execution["approach"]} on {execution["dataset"]} did not finish within '
                    + f"{force_continue:g} minutes, assuming it is finished."
                )
        elif running_executions:
            running_count = len(running_executions)
            pending_count = len(execution_queue)
            print(
                "Wait until execution finishes... "
                + f"{running_count} execution{'s are' if running_count != 1 else ' is'} still running, "
                + f"{pending_count} execution{'s are' if pending_count != 1 else ' is'} pending."
            )
            time.sleep(poll_interval_seconds)

    print("No executions are waiting to be started.")
    return 0


def setup_run_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    subparsers = parser.add_subparsers(dest="sub-command", required=True)

    local = subparsers.add_parser("local", help="Run a registered TIRA approach locally.")
    setup_forwarding_args(local)
    local.add_argument(
        "--input",
        required=True,
        default=None,
        help="The dataset on which the approach should be executed.",
    )
    local.add_argument(
        "--approach",
        required=True,
        default=None,
        help="The approach that should be executed.",
    )
    local.add_argument(
        "--cpus",
        required=False,
        default=None,
        type=int,
        help="The number of CPUs used for execution.",
    )
    local.add_argument(
        "--memory",
        required=False,
        default=None,
        type=str,
        help="The memory limit.",
    )
    local.add_argument(
        "--out",
        required=False,
        default=None,
        type=str,
        help="The output directory.",
    )
    local.add_argument(
        "--compile-from-code",
        action="store_true",
        help=(
            "Instead of using the pre-built image of the approach, compile a fresh Docker image locally"
            " from the source code that was captured during the code submission of the approach"
            " (requires admin access and that the approach was submitted with 'tira-cli code-submission')."
        ),
    )

    local.add_argument(
        "--print-docker",
        action="store_true",
        help="Print the docker command that would be executed instead of running the approach.",
    )

    local.set_defaults(executable=run_local)

    remote = subparsers.add_parser("remote", help="Start one or more remote execution requests on TIRA.")
    setup_forwarding_args(remote)
    remote.add_argument(
        "--approach",
        nargs="+",
        required=False,
        default=None,
        help=(
            "One or more approaches to execute. All provided values are combined as a Cartesian product. "
            "If omitted, all approaches that have a valid evaluation on one of the datasets and that require exactly "
            "the forwarded environment variables are used."
        ),
    )
    remote.add_argument(
        "--dataset",
        nargs="+",
        required=True,
        help="One or more datasets on which the approaches should be executed.",
    )
    remote.add_argument(
        "--resources",
        default="large-resources",
        help="The resources on which the software should run.",
    )
    remote.add_argument(
        "--parallelism",
        required=False,
        default=4,
        type=positive_int,
        help="How many remote execution requests may be started in parallel.",
    )
    remote.add_argument(
        "--runs-per-approach",
        required=False,
        default=1,
        type=positive_int,
        help="How many matching runs must exist for every approach and dataset combination.",
    )
    remote.add_argument(
        "--poll-interval-seconds",
        required=False,
        default=500,
        type=positive_int,
        help="How many seconds to wait between checks for completed remote executions.",
    )
    remote.add_argument(
        "--force-continue",
        required=False,
        default=None,
        type=positive_float,
        metavar="MINUTES",
        help=(
            "If an execution did not finish (i.e., no matching run exists) this many minutes after it was started, "
            "assume it is finished, count it as finished, and continue with the pending executions."
        ),
    )
    remote.add_argument(
        "--require",
        action="append",
        default=None,
        help=(
            "Filter printed lines via <path>==<value>, e.g. --require 'evaluation.Model==Qwen/Qwen2.5-7B-Instruct'. "
            "Alternatively, 'output.<variable>' (used together with --run-on) requires that the run's recorded "
            "--run-on mount for <variable> already matches the run_id targeted by the current --run-on combination, "
            "i.e., an execution is skipped if that exact combination was already run."
        ),
    )
    remote.add_argument(
        "--run-on",
        nargs="+",
        default=None,
        help=(
            "Dynamically mount the output of other approaches' runs via the form '$variable=approach_id'. For every "
            "dataset, all runs of the given approach(es) on that dataset are used as candidates that are mounted "
            "under $variable; if multiple approaches (or multiple --run-on entries) share the same $variable, or "
            "multiple $variables are used, the Cartesian product of all candidates is executed. "
            "E.g., --run-on NUGGETS=task/team/approach-a NUGGETS=task/team/approach-b runs against every run of "
            "approach-a and approach-b, mounted as $NUGGETS."
        ),
    )
    remote.set_defaults(executable=run_remote)


def ir_datasets_loader_cli(ir_datasets_id: str, output_dataset_path: Path, **kwargs) -> int:
    from tira.ir_datasets_loader import IrDatasetsLoader

    irds_loader = IrDatasetsLoader()
    irds_loader.load_dataset_for_fullrank(
        ir_datasets_id,
        output_dataset_path,
        output_dataset_truth_path=None,
        include_original=True,
        skip_documents=False,
        skip_qrels=False,
        skip_duplicate_ids=True,
    )
    return 0


def setup_code_submission_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--path",
        required=True,
        default=None,
        help="The path used to build the docker image, must be in a clean git repository.",
    )
    parser.add_argument(
        "--file",
        required=False,
        default=None,
        help='Name of the Dockerfile (default: "PATH/Dockerfile")',
    )
    parser.add_argument(
        "--command",
        required=False,
        default=None,
        help="The command that executes your approach in the docker image (default: the Docker Entrypoint). The command should read the data from $inputDataset to write predictions to $outputDir.",
    )
    parser.add_argument(
        "--dry-run",
        required=False,
        default=False,
        action="store_true",
        help="Make a dry-run, i.e., to develop your solution, i.e., not uploading to TIRA and not requiring that the git repo is clean.",
    )
    parser.add_argument(
        "--allow-network",
        "--allow-network-access",
        dest="allow_network",
        required=False,
        default=False,
        action="store_true",
        help="Allow network communication. Within TIRA itself, software is executed in a sandbox without internet access. When uploading the software, this marks the software as allowed to request full network access at start time (only possible if the task allows it).",
    )
    parser.add_argument(
        "--task",
        required=True,
        default=None,
        help="The task to which the code should be submitted.",
    )
    parser.add_argument(
        "--dataset",
        required=False,
        default=None,
        help="The dataset on which the code should be tested before upload.",
    )
    parser.add_argument(
        "--set",
        required=False,
        action="append",
        default=[],
        help="You can specify custom properties of your software in the form --set 'key=value'. This is needed for software submissions that need to run in a workflow and can not be captured within a single command. Only few tasks make use of this in TIRA (e.g., TREC AutoJudge and PAN Watermarking).",
    )
    parser.add_argument(
        "--build-args",
        required=False,
        default=None,
        help="You can specify additional build arguments that are forwarded to the docker build process. For instance, '--output type=docker --provenance=false' to force Docker v2 manifest format on Windows.",
    )
    parser.add_argument(
        "--external-docker-registry",
        required=False,
        default=None,
        help="In case you do not want to upload your docker image to the docker registry of TIRA, you can specify to which docker registry the image should be uploaded. The image must be publically available in this registry.",
    )
    parser.add_argument(
        "--mount-hf-model",
        nargs="+",
        default=[],
        help=(
            "Mount models from the local huggingface hub cache (i.e., $HOME/.cache/huggingface/hub) into the container"
            " during execution. This is intended to remove redundancy so that the models must not be embedded into the"
            " Docker images."
        ),
    )
    parser.add_argument(
        "--mount-directory",
        nargs="+",
        default=[],
        help=(
            "Mount a local directory (or the output of a software) into the container via the form --mount-directory '$variable=DIRECTORY/RUN'. The location of the mount is available via the environment as $variable."
        ),
    )
    parser.add_argument(
        "--mount-cache",
        nargs="+",
        default=[],
        help=(
            "Mount a local directory (or the output of a software) into the container via the form --mount-cache '$variable=DIRECTORY/RUN'. The location of the cache is available via the environment as $variable. A cache is writable but on a copy."
        ),
    )
    parser.add_argument(
        "--forward-environment-variable",
        nargs="+",
        default=[],
        help=(
            "Some software requires environment variables (e.g., OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL, etc.). The environment variables are forwarded (not stored) to the container."
        ),
    )
    parser.add_argument("--tira-vm-id", required=False, default=None, help="The team to upload to TIRA.")
    parser.add_argument(
        "--platform",
        required=False,
        default=None,
        choices=["host", "linux/amd64", "linux/arm64"],
        help="Detect the platform to build the docker image from the host. Attention, only linux/amd64 will run in tira.",
    )

    parser.add_argument(
        "--cache-behaviour",
        required=False,
        default=None,
        help="The expected cache-behaviour of the to-be-uploaded software. Proper cache handling is important for submissions that use LLMs. TBD, CACHE_DIR...",
    )
    parser.add_argument(
        "--skip-code-upload",
        required=False,
        default=False,
        action="store_true",
        help=(
            "NOT RECOMMENDED: Skip including a copy of the submitted source code in the metadata uploaded to TIRA."
            " This reduces reproducibility, since the exact submitted source code can not be inspected or"
            " rebuilt later on (e.g., via 'tira-cli run local --compile-from-code')."
        ),
    )

    parser.set_defaults(executable=code_submission_command)


def setup_verify_installation(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--task",
        required=False,
        default=None,
        help="The task for which you want to run the verification.",
    )
    parser.add_argument(
        "--team",
        required=False,
        default=None,
        help="The team for which you want to run the verification.",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Only verify local components and skip authentication and image upload checks.",
    )
    parser.set_defaults(executable=verify_installation_command)


def setup_upload_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--directory",
        required=True,
        default=None,
        help="The directory with the predictions to upload.",
    )
    parser.add_argument(
        "--dataset",
        help="The dataset for to which the predictions should be uploaded.",
        required=False,
        default=None,
    )
    parser.add_argument(
        "--dry-run",
        required=False,
        default=False,
        action="store_true",
        help="Make a dry-run, i.e., to verify that your output is valid without uploading to TIRA.",
    )
    parser.add_argument(
        "--anonymous",
        required=False,
        default=False,
        action="store_true",
        help="Upload anonymous without authentication. You get an code to later claim your submission.",
    )
    parser.add_argument(
        "--system",
        required=False,
        default=None,
        help="The system name under which the run should be uploaded.",
    )

    parser.add_argument("--tira-vm-id", required=False, default=None, help="The team to upload to TIRA.")
    parser.add_argument(
        "--metadata",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help=(
            "Custom metadata field to attach to the uploaded run, e.g. --metadata track=main. Can be passed"
            " multiple times. Available fields depend on the task's upload configuration. Only supported for"
            " authenticated uploads (not --anonymous)."
        ),
    )
    parser.set_defaults(executable=upload_command)


def setup_eval_command(parser: argparse.ArgumentParser) -> None:
    setup_logging_args(parser)
    parser.add_argument(
        "--predictions",
        required=True,
        default=None,
        help="The path that contains the predictions.",
    )

    parser.add_argument(
        "--truths",
        required=False,
        default=None,
        help="Optional: the path that contains the truths (use the dataset from the dataset otherwise).",
    )

    parser.add_argument(
        "--dataset",
        required=False,
        help="The dataset for which the predictions are made.",
    )
    parser.set_defaults(executable=evaluate_command)


"""
Implementations of each command. They don't all need to be here but if your command is short and sweet and you don't
don't know, where else to put it, this is a good place.
"""


def download_command(
    dataset: str,
    approach: "Optional[str]" = None,
    truths: bool = False,
    output: "Optional[str]" = None,
    all_submissions: bool = False,
    all_runs: bool = False,
    all_evaluations: bool = False,
    repackage: bool = False,
    **kwargs,
) -> int:
    client: "RestClient" = RestClient()
    if all_evaluations and not all_submissions:
        raise ValueError("--all-evaluations requires --all-submissions.")
    if all_runs and approach is None:
        raise ValueError("--all-runs requires --approach.")
    if all_runs and all_submissions:
        raise ValueError("--all-runs cannot be combined with --all-submissions.")

    if all_runs:
        ret = client.download_all_runs(approach, dataset, output)
    elif approach is not None:
        ret = client.get_run_output(approach, dataset)
    elif all_submissions:
        ret = client.download_all_submissions(dataset, output, repackage, all_evaluations=all_evaluations)
    else:
        ret = client.download_dataset(None, dataset, truths)

    print(ret)
    return 0


def login_command(token: "Optional[str]", print_docker_auth: bool, as_json: bool = False, **kwargs) -> int:
    client: "RestClient" = RestClient(api_key="no-api-key") if token else RestClient()
    try:
        details = client.login(token) if token else client.current_token()
    except (InvalidApiKeyError, ServerNotReachableError) as e:
        if as_json:
            print(json.dumps({"server": client.base_url, "valid": False, "reason": str(e)}))
        else:
            print(f"{e}" + (" The stored key was not changed." if token else ""), file=sys.stderr)
        return 1 if isinstance(e, InvalidApiKeyError) else 2

    print(token_as_json(client.base_url, details) if as_json else token_as_text(client.base_url, details))
    if print_docker_auth:
        print(client.local_execution.docker_client_is_authenticated())
    return 0


def dataset_submission_command(
    path: Path,
    task: str,
    dry_run: bool,
    split: str,
    skip_baseline: bool,
    forward_environment_variable: "Optional[list[str]]" = None,
    **kwargs,
) -> int:
    client: "TiraClient" = RestClient()
    ret = client.submit_dataset(
        Path(path),
        task,
        split,
        dry_run,
        skip_baseline=skip_baseline,
        forward_environment_variable=forward_environment_variable,
    )
    return 0 if ret and "inputs_zip" in ret else 1


def _reconstruct_code_submission_command(
    path: Path,
    task: str,
    dry_run: bool,
    allow_network: bool,
    command: "Optional[str]",
    dataset: "Optional[str]",
    mount_hf_model: "Optional[list[str]]",
    tira_vm_id: "Optional[str]",
    set_properties: "Optional[list[str]]",
    file: "Optional[Path]",
    external_docker_registry: "Optional[str]",
    forward_environment_variable: "Optional[list[str]]",
    build_args: "Optional[str]",
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
    platform: "Optional[str]",
    cache_behaviour: "Optional[str]",
    skip_code_upload: "Optional[bool]" = False,
) -> str:
    """Reconstruct the tira-cli code-submission command from the arguments passed to code_submission_command.

    The command is reconstructed from the parsed arguments (not from sys.argv) so that it can not
    accidentally contain unrelated/unwanted parameters that happened to be present on the command line.
    """

    def quoted(value: str) -> str:
        return f'"{value}"' if " " in value else value

    parts = ["tira-cli", "code-submission", "--path", quoted(str(path)), "--task", quoted(task)]

    if command:
        parts += ["--command", quoted(command)]
    if dataset:
        parts += ["--dataset", quoted(dataset)]
    if dry_run:
        parts.append("--dry-run")
    if allow_network:
        parts.append("--allow-network")
    for i in set_properties or []:
        parts += ["--set", quoted(i)]
    if build_args:
        parts += ["--build-args", quoted(build_args)]
    if external_docker_registry:
        parts += ["--external-docker-registry", quoted(external_docker_registry)]
    if mount_hf_model:
        parts += ["--mount-hf-model"] + [quoted(i) for i in mount_hf_model]
    if mount_directory:
        parts += ["--mount-directory"] + [quoted(i) for i in mount_directory]
    if mount_cache:
        parts += ["--mount-cache"] + [quoted(i) for i in mount_cache]
    if forward_environment_variable:
        parts += ["--forward-environment-variable"] + [quoted(i) for i in forward_environment_variable]
    if tira_vm_id:
        parts += ["--tira-vm-id", quoted(tira_vm_id)]
    if file:
        parts += ["--file", quoted(str(file))]
    if platform:
        parts += ["--platform", quoted(platform)]
    if cache_behaviour:
        parts += ["--cache-behaviour", quoted(cache_behaviour)]
    if skip_code_upload:
        parts.append("--skip-code-upload")

    return " ".join(parts)


def code_submission_command(
    path: Path,
    task: str,
    dry_run: bool,
    allow_network: bool,
    command: "Optional[str]",
    dataset: "Optional[str]",
    mount_hf_model: "Optional[list[str]]",
    tira_vm_id: "Optional[str]",
    set: "Optional[list[str]]",
    file: "Optional[Path]",
    external_docker_registry: "Optional[str]",
    forward_environment_variable: "Optional[list[str]]",
    build_args: "Optional[str]",
    mount_directory: "Optional[list[str]]",
    mount_cache: "Optional[list[str]]",
    platform: "Optional[str]",
    cache_behaviour: "Optional[str]",
    skip_code_upload: "Optional[bool]" = False,
    **kwargs,
) -> int:
    client: "TiraClient" = RestClient()
    tira_cli_command = _reconstruct_code_submission_command(
        path,
        task,
        dry_run,
        allow_network,
        command,
        dataset,
        mount_hf_model,
        tira_vm_id,
        set,
        file,
        external_docker_registry,
        forward_environment_variable,
        build_args,
        mount_directory,
        mount_cache,
        platform,
        cache_behaviour,
        skip_code_upload,
    )
    set = dict(x.split("=", 1) for x in set if "=" in x) if set else None

    client.submit_code(
        Path(path),
        task,
        command,
        dry_run=dry_run,
        allow_network=allow_network,
        dataset_id=dataset,
        mount_hf_model=mount_hf_model,
        user_id=tira_vm_id,
        workflow_software_configuration=set,
        docker_file=file,
        external_docker_registry=external_docker_registry,
        forward_environment_variable=forward_environment_variable,
        build_args=build_args,
        mount_directory=mount_directory,
        mount_cache=mount_cache,
        platform=platform,
        cache_behaviour=cache_behaviour,
        tira_cli_command=tira_cli_command,
        skip_code_upload=skip_code_upload,
    )

    return 0


def verify_installation_command(task, team, local_only=False, **kwargs) -> int:
    status = verify_tira_installation(task, team, local_only=local_only)

    print("\nResult:")
    msg = "Your TIRA installation is valid."
    if status == _fmt.WARN:
        msg = "There are some warnings, you might not use all features."

    if status == _fmt.ERROR:
        msg = "Your installation is not valid, you might not use all features."

    log_message(msg, status)
    return 0 if status == _fmt.OK else 1


def parse_metadata_args(metadata_args: "Optional[List[str]]") -> "Optional[dict]":
    """Parse repeated --metadata KEY=VALUE CLI arguments into a dict."""
    if not metadata_args:
        return None

    parsed = {}
    for entry in metadata_args:
        if "=" not in entry:
            raise ValueError(
                f'Invalid --metadata entry "{entry}". Please use the form --metadata KEY=VALUE, e.g. --metadata'
                " track=main."
            )
        key, value = entry.split("=", 1)
        parsed[key.strip()] = value

    return parsed


def upload_command(
    dataset: "Optional[str]",
    directory: Path,
    dry_run: bool,
    system: str,
    default_task: "Optional[str]" = None,
    tira_vm_id: "Optional[str]" = None,
    anonymous: "Optional[bool]" = False,
    metadata: "Optional[List[str]]" = None,
    **kwargs,
) -> int:
    if not directory or not Path(directory).is_dir():
        msg = f"The directory passed via --directory does not exist. Got {directory}"
        print(fmt_message(msg, _fmt.ERROR))
        return 1

    try:
        upload_metadata = parse_metadata_args(metadata)
    except ValueError as e:
        print(fmt_message(str(e), _fmt.ERROR))
        return 1

    client: "RestClient" = RestClient()
    api_key_is_valid = client.api_key_is_valid()

    if dataset is None:
        dataset = guess_dataset(directory)
        if dataset and "ENTER_VALUE_HERE" in dataset:
            msg = f"The value for (data: test collection: name) in the metadata of the directory {directory} is still set to the default value ENTER_VALUE_HERE. Please replace this."
            print(fmt_message(msg, _fmt.ERROR))
            return 1
    else:
        potential_inconsistent_dataset = guess_dataset(directory)
        if potential_inconsistent_dataset and dataset != potential_inconsistent_dataset:
            msg = f"The dataset for the submission is inconsistent. I got {dataset} from the --dataset command line but the metadata of the directory {directory} contains {potential_inconsistent_dataset}. Please fix this."
            print(fmt_message(msg, _fmt.ERROR))
            return 1

    if dataset is None:
        msg = (
            "The dataset is not defined. Please either define a it in a ir-metadata.yml"
            + " (data: test collection: name: ...) or pass --dataset."
        )
        print(fmt_message(msg, _fmt.ERROR))
        return 1

    if tira_vm_id:
        system_details = guess_system_details(directory, None)
        if system_details and "tag" in system_details and tira_vm_id != system_details["tag"]:
            msg = f"The team for which the submission is to be uploaded is inconsistent. I got {tira_vm_id} from the --tira-vm-id command line but the metadata of the directory {directory} contains {system_details['tag']}. Please fix this."
            print(fmt_message(msg, _fmt.ERROR))
            return 1

    if not dry_run and not anonymous and not api_key_is_valid:
        msg = client.api_key_problem_message()
        if "could not be checked" not in msg:
            msg = "You are not authenticated. Please either pass --anonymous to upload without authentication or run tira-cli login to authenticate."
        print(fmt_message(msg, _fmt.ERROR))
        return 1

    if api_key_is_valid:
        system_details = guess_system_details(directory, system)
        dataset_info = client.get_dataset(dataset=dataset)
        default_task = dataset_info["default_task"]
        if upload_metadata and default_task:
            upload_metadata = client.validate_upload_metadata(default_task, upload_metadata)
        if system_details and "team" in system_details and not system:
            tira_vm_id = str(system_details["team"])
            system = tira_vm_id

        if tira_vm_id:
            vm_id = tira_vm_id
        else:
            vm_id = guess_vm_id_of_user(default_task, client)

        if not system_details:
            print(
                fmt_message(
                    "Please specify the name of your system. Either:"
                    + "\n\n\tIncorporate the tag into your ir-metadata (see https://ir-metadata.org),"
                    + "\n\n\tor, pass --system to tira-cli upload",
                    _fmt.ERROR,
                )
            )
            return 1

    if not dry_run and (not system or not vm_id):
        print(
            fmt_message(
                f"You are not authenticated and no anonymous submissions are allowed for {dataset}",
                _fmt.ERROR,
            )
        )
        return 1

    if dry_run and not system:
        system = "vm_id"

    if upload_metadata and (not system or not vm_id) and not dry_run:
        print(
            fmt_message(
                "Custom --metadata fields are only supported for authenticated uploads. The run will be"
                " uploaded without the custom metadata fields.",
                _fmt.WARN,
            )
        )

    resp = client.upload_run_anonymous(directory, dataset, dry_run, verbose=not system and not vm_id)

    if dry_run:
        return 0 if resp else 1

    if not resp or "uuid" not in resp or not resp["uuid"]:
        return 1

    if default_task is None:
        print(fmt_message(f"Could not identify the task for dataset {dataset}", _fmt.ERROR))
        return 1

    if not system or not vm_id:
        print("Claim your run at https://127.0.0.1:8082/claim-submission/" + resp["uuid"])
        # only anonymous submissions
        return 0
    else:
        print("\nI upload the metadata for the submission...")
        resp = client.claim_ownership(
            resp["uuid"],
            vm_id,
            system_details["tag"],
            system_details.get("description", "todo: Add a description"),
            default_task,
        )
        if "status" not in resp or "0" != resp["status"]:
            print(
                fmt_message(
                    f"There was an error with the upload: {resp}.\n\nPlease try again...",
                    _fmt.ERROR,
                )
            )
            return 1

        if upload_metadata:
            description = upload_metadata.get("description") or system_details.get(
                "description", "todo: Add a description"
            )
            client.update_upload_metadata(
                default_task,
                vm_id,
                resp["upload_group"],
                system_details["tag"],
                description,
                upload_metadata,
            )

        msg = (
            f"Done. Your run is available as {system_details['tag']} "
            + f"at:\n\thttps://www.tira.io/submit/{default_task}/user/{vm_id}/upload-submission"
        )
        print("\t" + fmt_message(msg, _fmt.OK))
        return 0


"""
Finally, parsing the arguments and running the chose command.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tira-cli")
    version_str = f"TIRA v{__version__} using Python v{python_version()}"
    parser.add_argument("-v", "--version", action="version", version=version_str)

    # Register all subcommands here:
    subparsers = parser.add_subparsers(dest="command", required=True)
    setup_download_command(subparsers.add_parser("download", help="Download runs or datasets from TIRA.io"))
    setup_upload_command(subparsers.add_parser("upload", help="Upload runs or datasets to TIRA.io"))
    setup_eval_command(subparsers.add_parser("evaluate", help="Evaluate runs locally."))
    setup_login_command(subparsers.add_parser("login", help="Login your TIRA client to the TIRA server."))
    setup_verify_installation(
        subparsers.add_parser(
            "verify-installation",
            help="Verify that your local TIRA client is correctly installed.",
        )
    )
    setup_code_submission_command(
        subparsers.add_parser(
            "code-submission",
            help="Make a code submission from a Git repository.",
        )
    )
    setup_dataset_submission_command(
        subparsers.add_parser("dataset-submission", help="Submit a new task/dataset to TIRA.")
    )
    setup_admin_command(
        subparsers.add_parser(
            "admin",
            help="Control admin endpoints to tira, e.g., batch refreshing of tokens etc.",
        )
    )
    setup_run_command(
        subparsers.add_parser(
            "run",
            help="Run approaches in tira or locally.",
        )
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not hasattr(args, "executable") or args.executable is None:
        logging.critical("No subcommand was found or it was not set up correctly.")
        logging.critical(
            f"Command: {vars(args).get('command', None)}; Executable: {vars(args).get('executable', None)}"
        )
        return -1

    # Potential bug: a user could supply his own "quiet" argument without using setup_logging_args and we would handle
    # it as if it was a logging argument, which it may not be. Probably the best solution right now would be to create a
    # custom argparse.Action for setup_logging_args to handle the --quiet and --verbose options... but that would be a
    # bit more effort and we can tackle that when this actually clashes (i.e., if we need --quiet or --verbose handled
    # differently in another command.
    if hasattr(args, "quiet") and args.quiet:
        logging.disable()
    else:
        if not hasattr(args, "verbose"):
            args.verbose = 0
        verbosity_levels = [
            logging.CRITICAL,
            logging.ERROR,
            logging.WARN,
            logging.INFO,
            logging.DEBUG,
        ]
        default_verbosity = verbosity_levels.index(logging.INFO)
        verbosity = verbosity_levels[min(default_verbosity + args.verbose, len(verbosity_levels) - 1)]
        logging.basicConfig(level=verbosity)

    # Subcommands store their executable into args.executable which takes the parsed arguments and returns an integer.
    # We just dump all the arguments into the function and let it sort it out itself.
    return args.executable(**vars(args))
