from __future__ import annotations

import html
import json
import logging
import shutil
import threading
import uuid
import zipfile
from http import HTTPStatus
from pathlib import Path
from typing import Any, List, Mapping, Optional
from urllib.parse import quote
from uuid import uuid4

from discourse_client_in_disraptor.discourse_api_client import get_disraptor_user
from django.conf import settings
from django.core.cache import cache
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    HttpResponseServerError,
    JsonResponse,
)
from django.views.decorators.csrf import csrf_exempt
from markdown import markdown
from rest_framework.decorators import authentication_classes, permission_classes
from tira.check_format import _fmt, check_format
from tira.io_utils import hostnames_required_for_network_access, requires_mount_workflow, sanitize_text
from tira.third_party_integrations import temporary_directory

from .. import model as modeldb
from .. import tira_model as model
from ..authentication import auth
from ..checks import (
    check_conditional_permissions,
    check_permissions,
    check_resources_exist,
)
from ..model import EvaluationLog, normalize_upload_metadata
from ..util import link_to_discourse_team
from ..views import add_context

include_navigation = False

logger = logging.getLogger("tira")
logger.info("ajax_routes: Logger active")


def _load_request_payload(request: HttpRequest) -> dict[str, Any]:
    if request.content_type and "multipart/form-data" in request.content_type:
        ret = {}

        for field_name in ("forward_environment_variable", "mount_config", "allow_network_access"):
            raw_value = request.POST.get(field_name)
            if raw_value:
                ret[field_name] = json.loads(raw_value)

        return ret

    if not request.body:
        return {}

    return json.loads(request.body)


def _dataset_is_usable_by_requester(request: "HttpRequest", dataset_id: str) -> bool:
    """Datasets hidden from participants may only be used (uploads, executions) by admins."""
    dataset = model.get_dataset(dataset_id)
    if not dataset or dataset.get("is_visible_to_participants", True):
        return True

    role = auth.get_role(request, user_id=auth.get_user_id(request))
    return role in {auth.ROLE_ADMIN, auth.ROLE_TIRA}


def _dataset_not_available_response(dataset_id: str) -> JsonResponse:
    return JsonResponse(
        {"status": 1, "message": f"The dataset {html.escape(dataset_id)} is not available."},
        status=HTTPStatus.FORBIDDEN,
    )


def _mount_config_upload_field_name(mount_name: str) -> str:
    return f"mount_config_upload_{quote(mount_name, safe='')}"


def _available_workers() -> set[str]:
    from tira_worker import all_workers

    return all_workers()


def _sanitize_build_environment(build_environment: Any) -> "Optional[dict[str, str]]":
    if not isinstance(build_environment, dict):
        return {}

    allowed_keys = {
        "GITHUB_REPOSITORY",
        "GITHUB_WORKFLOW",
        "GITHUB_SHA",
        "TIRA_DOCKER_PATH",
        "TIRA_JUPYTER_NOTEBOOK",
    }
    sanitized = {
        key: value
        for key, value in build_environment.items()
        if key in allowed_keys and isinstance(value, str) and value
    }
    return sanitized


def _disallowed_hostnames(
    required_hostnames: "Optional[List[str]]", allowed_hostnames: "Optional[List[str]]"
) -> "List[str]":
    """Return the required hostnames that are not present in the task's allow-list.

    If no hostnames are required, the check always passes (empty list is returned). If hostnames are required but
    no allow-list is configured for the task (None or empty), all required hostnames are considered disallowed.
    """
    if not required_hostnames:
        return []

    allowed = set(allowed_hostnames or [])
    return [hostname for hostname in required_hostnames if hostname not in allowed]


def _sanitize_upload_metadata(upload_metadata: Any) -> "Optional[dict[str, str]]":
    normalized_upload_metadata = normalize_upload_metadata(upload_metadata)
    if normalized_upload_metadata is None:
        return None

    return {key: sanitize_text(value) for key, value in normalized_upload_metadata.items()}


def _upload_display_name_from_metadata(upload_metadata: "Optional[dict[str, str]]") -> str:
    if not upload_metadata:
        return ""

    for field_name in ("display_name", "run_id", "name"):
        value = upload_metadata.get(field_name)
        if value:
            return value

    for value in upload_metadata.values():
        if value:
            return value

    return ""


# ---------------------------------------------------------------------
#   VM actions
# ---------------------------------------------------------------------
@add_context
@check_permissions
def docker_software_details(request: "HttpRequest", context, vm_id: str, docker_software_id: str) -> HttpResponse:
    role = auth.get_role(request, user_id=auth.get_user_id(request))
    is_admin = role in (auth.ROLE_ADMIN, auth.ROLE_TIRA)
    context["docker_software_details"] = model.get_docker_software(
        int(docker_software_id), include_try_run_metadata=is_admin
    )

    if "mount_hf_model" in context["docker_software_details"] and context["docker_software_details"]["mount_hf_model"]:
        mount_hf_model = []
        for i in context["docker_software_details"]["mount_hf_model"].split():
            mount_hf_model += [{"href": f"https://huggingface.co/{i}", "display_name": i}]

        context["docker_software_details"]["mount_hf_model_display"] = mount_hf_model

    return JsonResponse({"status": 0, "context": context})


@check_permissions
def huggingface_model_mounts(request: "HttpRequest", vm_id: str, hf_model: str) -> HttpResponse:
    from ..huggingface_hub_integration import (
        huggingface_model_mounts,
        snapshot_download_hf_model,
    )

    context = {"hf_model_available": False, "hf_model_for_vm": vm_id}

    try:
        context["hf_model_available"] = huggingface_model_mounts([hf_model.replace("--", "/")]) is not None
    except Exception:
        pass

    if not context["hf_model_available"]:
        try:
            snapshot_download_hf_model(hf_model)
            context["hf_model_available"] = True
        except Exception as e:
            logger.warning(e)
            return JsonResponse({"status": "1", "message": str(e)})

    return JsonResponse({"status": 0, "context": context})


@add_context
@check_permissions
def upload_group_details(request: "HttpRequest", context, task_id: str, vm_id: str, upload_id: str) -> HttpResponse:
    try:
        context["upload_group_details"] = model.get_upload(task_id, vm_id, upload_id)
    except Exception as e:
        return JsonResponse({"status": "1", "message": f"An unexpected exception occurred: {e}"})

    return JsonResponse({"status": 0, "context": context})


# ---------------------------------------------------------------------
#   Software actions
# ---------------------------------------------------------------------
def run_unsandboxed_eval(vm_id: str, dataset_id: str, run_id: str) -> None:
    from tira.evaluators import evaluate
    from tira.io_utils import run_prototext

    dataset = model.get_dataset(dataset_id)
    task_id = dataset["task"]

    if dataset_id.endswith("-test"):
        dataset_prefix = "test-"
    elif dataset_id.endswith("-training"):
        dataset_prefix = "training-"
    else:
        raise ValueError("Unknown dataset_id.")

    storage_task_id = modeldb.Dataset.objects.get(dataset_id=dataset_id).local_storage_task_id
    truth_directory = model.model.data_path / (dataset_prefix + "datasets-truth") / storage_task_id / dataset_id
    run_directory = model.model.runs_dir_path / dataset_id / vm_id / run_id / "output"

    class EvalInBackground(threading.Thread):
        def run(self, *args, **kwargs):
            eval_result = evaluate(run_directory, truth_directory, dataset, monitored=True)
            print(eval_result)
            eval_run_id = str(uuid4()) + "-evaluates-" + run_id

            (eval_result / "run.prototext").write_text(
                run_prototext(eval_run_id, run_id, dataset["evaluator_id"], dataset_id, task_id)
            )

            shutil.move(
                src=eval_result,
                dst=model.model.runs_dir_path / dataset_id / vm_id / eval_run_id,
            )
            print(model.model.runs_dir_path / dataset_id / vm_id / eval_run_id)

            model.add_run(dataset_id, vm_id, eval_run_id)

    EvalInBackground().start()


def run_sandboxed_eval(run_id: str, dataset: str, task: str, team: str) -> None:
    from tira_worker import evaluate

    dataset_configuration = model.get_dataset(dataset)
    evaluator_id = dataset_configuration["evaluator_id"]
    evaluator = model.get_evaluator(dataset, task)
    job_id = add_job("evaluator", task, team, dataset, evaluator)
    queue = dataset_configuration.get("queue", "evaluator")
    if not queue:
        queue = "evaluator"

    result = evaluate.apply_async(args=[run_id, dataset, evaluator_id, task, team, job_id], queue=queue)
    try:
        add_celery_id_to_job(job_id, result.id)
    except Exception as e:
        logger.exception("Could not add celery id to evaluation job", exc_info=e)


def _run_evaluation(vm_id: str, task_id: str, run_id: str, dataset_id: str):
    from tira.evaluators import unsandboxed_evaluation_is_allowed

    ds = model.get_dataset(dataset_id)
    if unsandboxed_evaluation_is_allowed(ds):
        run_unsandboxed_eval(vm_id=vm_id, dataset_id=dataset_id, run_id=run_id)
    else:
        run_sandboxed_eval(run_id=run_id, dataset=dataset_id, task=task_id, team=vm_id)


def run_sandboxed_software(
    task_id: str,
    dataset_id: str,
    vm_id: str,
    docker_image: str,
    command: str,
    software_id: str,
    docker_resources: str,
    input_runs: str,
    mount_hf_model: Optional[list[str]],
    job_id: str,
    env_to_forward: Optional[dict] = None,
    use_cache: Optional[bool] = False,
    dynamic_mounts: Optional[dict] = None,
    allow_network_access: bool = False,
) -> str:
    from tira_worker import run

    from .. import model as modeldb

    dataset_config = modeldb.Dataset.objects.get(dataset_id=dataset_id)
    workflow = dataset_config.get_workflow_configuration()
    software_workflow = None

    if workflow is not None:
        docker_software_id = int(software_id.split("-software-")[1])
        software_config = modeldb.DockerSoftware.objects.get(docker_software_id=docker_software_id)
        software_workflow = software_config.get_workflow_configuration()

    if use_cache:
        software_workflow = {"image": docker_image, "command": command}
        workflow = {"name": "cached-execution"}

    if isinstance(mount_hf_model, str):
        mount_hf_model = mount_hf_model.split()

    result = run.apply_async(
        args=[
            dataset_id,
            task_id,
            docker_image,
            command,
            software_id,
            vm_id,
            job_id,
            mount_hf_model,
            workflow,
            software_workflow,
            env_to_forward,
            dynamic_mounts,
            allow_network_access,
        ],
        queue=docker_resources,
    )

    add_celery_id_to_job(job_id, result.id, dynamic_mounts)

    return result.id


def add_celery_id_to_job(job_id: str, celery_id: str, dynamic_mounts: Optional[dict] = None) -> None:
    from ..model import RunningProcesses

    job = RunningProcesses.objects.get(uuid=job_id)
    if dynamic_mounts is not None:
        details = json.loads(job.details)
        details.setdefault("job_config", {})["dynamic_mounts"] = dynamic_mounts
        job.details = json.dumps(details)
    job.celery_id = celery_id
    job.save()


@check_conditional_permissions(private_run_ok=True)
@check_resources_exist("json")
def run_eval(request, vm_id, dataset_id, run_id):
    """Get the evaluator for dataset_id from the model.
    Then, enqueue the evaluation job with the run data into the worker queue.
    Then, log vm_id and run_id to the evaluation log as ongoing.
    """
    # check if evaluation already exists
    existing_evaluations = EvaluationLog.objects.filter(run_id=run_id)
    if existing_evaluations and len(existing_evaluations) > 5:
        return JsonResponse(
            {"status": "1", "message": "An evaluation is already in progress."},
            status=HTTPStatus.PRECONDITION_FAILED,
        )

    ds = model.get_dataset(dataset_id)
    _run_evaluation(vm_id, ds["task"], run_id, dataset_id)

    return JsonResponse({"status": 0, "message": "ok", "new_run": run_id, "started_evaluation": True})


@check_conditional_permissions(private_run_ok=True)
def run_delete(request, dataset_id, vm_id, run_id):
    delete_ok = model.delete_run(dataset_id, vm_id, run_id)
    if delete_ok:
        return JsonResponse({"status": 0}, status=HTTPStatus.ACCEPTED)
    return JsonResponse(
        {
            "status": 1,
            "message": f"Can not delete run {run_id} since it is used as an input run.",
        },
        status=HTTPStatus.ACCEPTED,
    )


@csrf_exempt
@check_permissions
@check_resources_exist("json")
def upload(request: "HttpRequest", task_id: str, vm_id: str, dataset_id: str, upload_id: str) -> "HttpResponse":
    if request.method == "POST":
        if not dataset_id or dataset_id is None or dataset_id == "None":
            return JsonResponse({"status": 1, "message": "Please specify the associated dataset."})

        if not _dataset_is_usable_by_requester(request, dataset_id):
            return _dataset_not_available_response(dataset_id)

        if not request.FILES or "file" not in request.FILES.keys():
            return JsonResponse({"status": 1, "message": "Please pass a payload. No file in the post"})

        uploaded_file = request.FILES["file"]

        from shutil import rmtree

        from ..model import Dataset, Run, Task
        from .v1._anonymous import check_format_for_dataset

        dataset = Dataset.objects.get(dataset_id=dataset_id)
        task = Task.objects.get(task_id=task_id)
        upload_metadata = _sanitize_upload_metadata(request.POST.get("upload_metadata"))
        display_name = sanitize_text(request.POST.get("display_name", ""))
        description = sanitize_text(request.POST.get("description", ""))

        if task.get_upload_form_fields():
            display_name = _upload_display_name_from_metadata(upload_metadata)
            description = "" if upload_metadata is None else upload_metadata.get("description", "")
        elif upload_metadata is None:
            upload_metadata = _sanitize_upload_metadata({"run_id": display_name, "description": description})

        if upload_id == "new-submission":
            upload_id = model.add_upload(task_id, vm_id, None)["id"]
            model.update_upload_metadata(task_id, vm_id, upload_id, display_name, description, "", upload_metadata)

        new_run = model.add_uploaded_run(task_id, vm_id, dataset_id, upload_id, uploaded_file)

        run_dir = Path(new_run["run_dir"])
        del new_run["run_dir"]
        status_code, message = check_format_for_dataset(run_dir / "output", dataset)
        if upload_metadata is not None and upload_metadata:
            (run_dir / "metadata.json").write_text(json.dumps(upload_metadata))

        if status_code != _fmt.OK:
            rmtree(run_dir)
            Run.objects.get(run_id=new_run["run"]["run_id"]).delete()
            return JsonResponse({"status": 1, "message": message})

        _run_evaluation(vm_id, task_id, new_run["run"]["run_id"], dataset_id)

        return JsonResponse(
            {
                "status": 0,
                "message": "ok",
                "new_run": new_run,
                "started_evaluation": False,
            }
        )
    else:
        return JsonResponse({"status": 1, "message": "GET is not allowed here."})


def _parse_notebook_to_html(notebook_content: str) -> "Optional[str]":
    import nbformat
    from nbconvert import HTMLExporter

    try:
        notebook = nbformat.reads(notebook_content, as_version=4)  # type: ignore [no-untyped-call]
        html_exporter: HTMLExporter = HTMLExporter(template_name="classic")  # type: ignore [no-untyped-call]
        body, _ = html_exporter.from_notebook_node(notebook)
        return body
    except Exception:
        pass
    return None


def load_notebook(upload_dir: Path) -> "Optional[dict[str, Optional[str]]]":
    if not (upload_dir / ".tirex-tracker" / "code.zip").exists():
        return {}

    try:
        archive = zipfile.ZipFile(upload_dir / ".tirex-tracker" / "code.zip", "r")
        files = [i.filename for i in archive.filelist]
        if "notebook.ipynb" not in files or "script.py" not in files:
            return {}

        with archive.open("notebook.ipynb") as file:
            notebook_content = file.read().decode("utf-8")

        with archive.open("script.py") as file:
            script_content = file.read().decode("utf-8")

        return {
            "notebook_html": _parse_notebook_to_html(json.dumps(json.loads(notebook_content))),
            "notebook": notebook_content,
            "script": script_content,
        }
    except Exception:
        pass
    return None


def _parse_metadata_from_upload(upload_dir: Path) -> "dict[str, Any]":  # noqa: C901
    has_metadata = False
    metadata_git_repo = None
    metadata_has_notebook = False
    from tira.check_format import lines_if_valid, report_valid_formats

    try:
        lines = lines_if_valid(upload_dir, "ir_metadata")
        has_metadata = len(lines) > 0
        metadata_git_repo = None

        for line in lines:
            try:
                content = line["content"]

                if (
                    "implementation" in content
                    and "source" in content["implementation"]
                    and "repository" in content["implementation"]["source"]
                    and "commit" in content["implementation"]["source"]
                    and "branch" in content["implementation"]["source"]
                ):
                    repo = content["implementation"]["source"]["repository"]
                    commit = content["implementation"]["source"]["commit"]
                    repo = repo.replace(".git", "")
                    if repo.startswith("git@"):
                        repo = repo.replace(":", "/")
                        repo = repo.replace("git@", "https://")

                    if commit:
                        repo = f"{repo}/tree/{commit}"

                    if (
                        "script" in content["implementation"]
                        and "path" in content["implementation"]["script"]
                        and not content["implementation"]["script"]["path"].startswith("/")
                    ):
                        repo += "/" + content["implementation"]["script"]["path"]

                    if not metadata_git_repo:
                        metadata_git_repo = repo
            except Exception:
                pass

    except Exception:
        pass

    notebook = load_notebook(Path(upload_dir))
    metadata_has_notebook = notebook is not None and ("notebook_html" in notebook)
    valid_formats: Optional[str] = json.dumps(report_valid_formats(Path(upload_dir)))
    if not valid_formats or len(valid_formats) <= 4:
        valid_formats = None
    return {
        "has_metadata": has_metadata,
        "metadata_git_repo": metadata_git_repo,
        "metadata_has_notebook": metadata_has_notebook,
        "valid_formats": valid_formats,
    }


@csrf_exempt
@permission_classes([])
@authentication_classes([])
def anonymous_upload(request: "HttpRequest", dataset_id: str) -> HttpResponse:  # noqa: C901
    if request.method == "POST":
        try:
            if not dataset_id or dataset_id is None or dataset_id == "None":
                return HttpResponseServerError(
                    json.dumps(
                        {
                            "status": 1,
                            "message": "Please specify the associated dataset.",
                        }
                    )
                )

            dataset = model.get_dataset(dataset_id)
            if (
                not dataset
                or "format" not in dataset
                or not dataset["format"]
                or "task" not in dataset
                or not dataset["task"]
            ):
                return HttpResponseServerError(
                    json.dumps(
                        {
                            "status": 1,
                            "message": f"Uploads are not allowed for the dataset {html.escape(dataset_id)}.",
                        }
                    )
                )

            if not _dataset_is_usable_by_requester(request, dataset_id):
                return _dataset_not_available_response(dataset_id)

            if dataset["is_deprecated"]:
                return HttpResponseServerError(
                    json.dumps(
                        {
                            "status": 1,
                            "message": f"The dataset {html.escape(dataset_id)} is deprecated and therefore allows no uploads.",  # noqa: E501
                        }
                    )
                )

            task = model.get_task(dataset["task"], False)
            if not task or not task["featured"]:
                return HttpResponseServerError(
                    json.dumps(
                        {
                            "status": 1,
                            "message": f"The dataset {html.escape(dataset_id)} is deprecated and therefore allows no uploads.",  # noqa: E501
                        }
                    )
                )

            uploaded_file = request.FILES["file"]
            upload_id = str(uuid.uuid4())

            result_dir = temporary_directory()

            with open(result_dir / "upload.zip", "wb+") as destination:
                for chunk in uploaded_file.chunks():
                    destination.write(chunk)

            with zipfile.ZipFile(result_dir / "upload.zip", "r") as zip_ref:
                zip_ref.extractall(result_dir / "extracted")

            formats = dataset["format"]
            if len(formats) == 1:
                formats = formats[0]

            status_code, message = check_format(result_dir / "extracted", formats, dataset.get("format_configuration"))

            if status_code != _fmt.OK:
                return HttpResponseServerError(json.dumps({"status": 1, "message": message}))

            from .. import model as modeldb

            anon_uploads_dir = Path(settings.TIRA_ROOT) / "data" / "anonymous-uploads"
            (anon_uploads_dir).mkdir(exist_ok=True, parents=True)
            upload_dir = anon_uploads_dir / upload_id
            shutil.move(result_dir / "extracted", upload_dir)

            dataset = modeldb.Dataset.objects.get(dataset_id=dataset_id)
            metadata_from_upload = _parse_metadata_from_upload(upload_dir)
            modeldb.AnonymousUploads.objects.create(
                uuid=upload_id,
                dataset=dataset,
                has_metadata=metadata_from_upload["has_metadata"],
                metadata_git_repo=metadata_from_upload["metadata_git_repo"],
                metadata_has_notebook=metadata_from_upload["metadata_has_notebook"],
                valid_formats=metadata_from_upload["valid_formats"],
            )

            return JsonResponse({"status": 0, "message": "ok", "uuid": upload_id})
        except Exception as e:
            logger.exception(e)
            logger.warning(f"Could not create upload: {e}")
            return HttpResponseServerError(json.dumps({"status": 1, "message": f"There was an error: {e}. {repr(e)}"}))
    else:
        return HttpResponseServerError(json.dumps({"status": 1, "message": "GET is not allowed here."}))


@check_permissions
@check_resources_exist("json")
def delete_upload(request: "HttpRequest", task_id: str, vm_id: str, upload_id: str) -> HttpResponse:
    try:
        model.delete_upload(task_id, vm_id, upload_id)
        return JsonResponse({"status": 0, "message": "ok"})
    except Exception as e:
        logger.warning("Failed to delete upload: " + str(e))
        logger.exception(e)
        return JsonResponse({"status": 0, "message": "Failed" + str(e)})


@check_permissions
@check_resources_exist("json")
def add_upload(request: "HttpRequest", task_id: str, vm_id: str) -> HttpResponse:
    if request.method == "GET":
        if not task_id or task_id is None or task_id == "None":
            return JsonResponse({"status": 1, "message": "Please specify the associated task_id."})
        rename_to = request.GET.get("rename_to", None)
        rename_to = None if not rename_to or not rename_to.strip() else rename_to

        upload = model.add_upload(task_id, vm_id, rename_to)
        if not upload:
            return JsonResponse(
                {"status": 1, "message": "Failed to create a new Upload."},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )

        context = {"task": task_id, "vm_id": vm_id, "upload": upload}
        return JsonResponse({"status": 0, "message": "ok", "context": context})
    else:
        return JsonResponse({"status": 1, "message": "POST is not allowed here."})


@csrf_exempt
@check_permissions
@check_resources_exist("json")
def docker_software_add(request: "HttpRequest", task_id: str, vm_id: str) -> HttpResponse:  # noqa: C901
    if request.method == "POST":
        if not task_id or task_id is None or task_id == "None":
            return JsonResponse({"status": 1, "message": "Please specify the associated task_id."})

        data = json.loads(request.body)
        if not data.get("image"):
            return JsonResponse({"status": 1, "message": "Please specify the associated docker image."})

        if not data.get("command"):
            return JsonResponse(
                {
                    "status": 1,
                    "message": "Please specify the associated docker command.",
                }
            )

        source_code_remotes = data.get("source_code_remotes")
        commit = data.get("source_code_commit")
        active_branch = data.get("source_code_active_branch")

        if (source_code_remotes or commit or active_branch) and (
            not source_code_remotes or not commit or not active_branch
        ):
            return JsonResponse(
                {
                    "status": 1,
                    "message": "You must either specify always all three of source_code_remotes, "
                    + "commit, and active_branch or none of them. Got source_code_remotes="
                    + f"'{source_code_remotes}', commit='{commit}', active_branch='{active_branch}'.",
                }
            )

        if source_code_remotes:
            source_code_remotes = json.dumps(json.loads(source_code_remotes))

        submission_git_repo = None
        build_environment_json = None
        if data.get("code_repository_id"):
            submission_git_repo = model.model.get_submission_git_repo_or_none(
                data.get("code_repository_id"), vm_id, True
            )

            if not submission_git_repo:
                return JsonResponse(
                    {
                        "status": 1,
                        "message": f"The code repository '{data.get('code_repository_id'):}' does not exist.",
                    }
                )

            build_environment = _sanitize_build_environment(data.get("build_environment"))
            build_environment_json = json.dumps(build_environment)

        allow_network_access = bool(data.get("allow_network_access", False))
        if allow_network_access:
            task_for_network = model.get_task(task_id)
            if not task_for_network or not task_for_network.get("allow_network_access_on_request"):
                return JsonResponse(
                    {
                        "status": 1,
                        "message": "This task does not allow software to request network access."
                        + " Please contact the task organizers.",
                    }
                )

        new_docker_software = model.add_docker_software(
            task_id,
            vm_id,
            data.get("image"),
            data.get("command"),
            data.get("inputJob", None),
            submission_git_repo,
            build_environment_json,
            source_code_remotes,
            commit,
            active_branch,
            data.get("try_run_metadata_uuid", None),
            data.get("tira_image_workdir", None),
            data.get("workflow_configuration", None),
            data.get("external_docker_registry", False),
            data.get("forward_environment_variable", None),
            data.get("cache_behaviour", None),
            data.get("mount_config", None),
            allow_network_access,
        )

        if data.get("mount_hf_model"):
            try:
                from ..huggingface_hub_integration import huggingface_model_mounts

                mounts = huggingface_model_mounts(data.get("mount_hf_model"))
                model.add_docker_software_mounts(new_docker_software, mounts)

            except Exception as e:
                return JsonResponse({"status": 1, "message": str(e)})

        return JsonResponse({"status": 0, "message": "ok", "context": new_docker_software})
    else:
        return JsonResponse({"status": 1, "message": "GET is not allowed here."})


@check_permissions
@check_resources_exist("json")
def docker_software_save(request: "HttpRequest", task_id: str, vm_id: str, docker_software_id: str) -> HttpResponse:
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            model.update_docker_software_metadata(
                docker_software_id,
                sanitize_text(data.get("display_name")),
                sanitize_text(data.get("description")),
                data.get("paper_link"),
                data.get("ir_re_ranker", False),
                data.get("ir_re_ranking_input", False),
                _sanitize_upload_metadata(data.get("metadata")),
            )
            return JsonResponse({"status": 0, "message": "Software edited successfully"})
        except Exception as e:
            return JsonResponse({"status": 1, "message": f"Error while editing software: {e}"})
    return JsonResponse({"status": 1, "message": "GET is not implemented for edit software"})


@check_permissions
def add_software_submission_git_repository(request: "HttpRequest", task_id: str, vm_id: str) -> HttpResponse:
    if request.method != "POST":
        return JsonResponse({"status": 1, "message": "GET is not implemented for edit upload"})

    try:
        data = json.loads(request.body)
        external_owner = data["external_owner"]
        private = not data.get("allow_public_repo", False)
        disraptor_user = get_disraptor_user(request, allow_unauthenticated_user=False)

        if not disraptor_user or not isinstance(disraptor_user, str):
            return JsonResponse({"status": 1, "message": "Please authenticate."})

        if not model.github_user_exists(external_owner):
            return JsonResponse(
                {
                    "status": 1,
                    "message": f"The user '{external_owner}' does not exist on Github, maybe a typo?",
                }
            )

        software_submission_git_repo = model.get_submission_git_repo(
            vm_id, task_id, disraptor_user, external_owner, private
        )

        return JsonResponse({"status": 0, "context": software_submission_git_repo})
    except Exception as e:
        logger.exception(e)
        logger.warning("Error while adding your git repository: " + str(e))
        return JsonResponse({"status": 1, "message": f"Error while adding your git repository: {e}"})


@check_permissions
def get_token(request: "HttpRequest", vm_id: str) -> HttpResponse:
    disraptor_user = get_disraptor_user(request, allow_unauthenticated_user=False)

    if not disraptor_user or not isinstance(disraptor_user, str):
        return JsonResponse({"status": 1, "message": "Please authenticate."})

    try:
        return JsonResponse(
            {
                "status": 0,
                "context": {"token": model.get_discourse_token_for_user(vm_id, disraptor_user)},
            }
        )
    except Exception as e:
        logger.exception(f"Error while getting discourse token for vm {vm_id}", exc_info=e)
        return JsonResponse(
            {
                "status": 1,
                "message": "Could not extract the discourse/disraptor user, please authenticate.",
            }
        )


@check_permissions
def get_software_submission_git_repository(request: "HttpRequest", task_id: str, vm_id: str) -> HttpResponse:
    try:
        if task_id not in settings.CODE_SUBMISSION_REFERENCE_REPOSITORIES or not model.load_docker_data(
            task_id, vm_id, cache, force_cache_refresh=False
        ):
            return JsonResponse({"status": 0, "context": {"disabled": True}})

        return JsonResponse({"status": 0, "context": model.get_submission_git_repo(vm_id, task_id)})
    except Exception as e:
        logger.exception(e)
        logger.warning("Error while getting your git repository: " + str(e))
        return JsonResponse({"status": 1, "message": f"Error while getting your git repository: {e}"})


@check_permissions
@check_resources_exist("json")
def upload_save(request: "HttpRequest", task_id: str, vm_id: str, upload_id: str) -> HttpResponse:
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            model.update_upload_metadata(
                task_id,
                vm_id,
                upload_id,
                sanitize_text(data.get("display_name")),
                sanitize_text(data.get("description")),
                data.get("paper_link"),
                _sanitize_upload_metadata(data.get("upload_metadata")),
            )
            return JsonResponse({"status": 0, "message": "Software edited successfully"})
        except Exception as e:
            logger.exception(e)
            logger.warning("Error while editing upload: " + str(e))
            return JsonResponse({"status": 1, "message": f"Error while editing upload: {e}"})
    return JsonResponse({"status": 1, "message": "GET is not implemented for edit upload"})


@check_permissions
@check_resources_exist("json")
def docker_software_delete(request: "HttpRequest", task_id: str, vm_id: str, docker_software_id: str) -> HttpResponse:
    delete_ok = model.delete_docker_software(task_id, vm_id, docker_software_id)

    if delete_ok:
        return JsonResponse({"status": 0}, status=HTTPStatus.ACCEPTED)
    else:
        return JsonResponse(
            {
                "status": 1,
                "message": (
                    "Cannot delete docker software, because it has a valid evaluation assigned (or it does not exist.)"
                ),
            },
            status=HTTPStatus.INTERNAL_SERVER_ERROR,
        )


def __normalize_command(cmd: str, evaluator: str) -> str:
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


def __construct_verbosity_output(image: str, command: str, approach: str, task: str, dataset: str) -> dict[str, str]:
    command = __normalize_command(command, "")
    return {
        "tira_run_export": f"tira-run --export-dataset {task}/{dataset} --output-directory tira-dataset",
        "cli_command": "tira-run \\\n  --input-directory tira-dataset \\\n  --output-directory tira-output \\\n  "
        + "--approach '"
        + approach
        + "'",
        "python_command": f'tira.run("{approach}", "tira-dataset")',
        "docker_command": (
            "docker run --rm -ti \\\n  -v ${PWD}/tira-dataset:/tira-data/input:ro \\\n  -v "
            "${PWD}/tira-output:/tira-data/output:rw -\\\n  -entrypoint sh "
        )
        + f"\\\n  t{image} \\\n  -c '{command}'",
        "image": image,
        "command": command,
    }


def __rendered_references(task_id: str, vm_id: str, run: dict[str, str]) -> tuple[str, str]:
    task = model.get_task(task_id)
    bib_references = {
        "run": "@Comment {No bib entry specified for the run, please contact the team/organizers for clarification.}",
        "task": "@Comment {No bib entry specified for the task, please contact the organizers for clarification.}",
        "dataset": (
            "@Comment {No bib entry specified for the dataset, please contact the organizers for clarification.}"
        ),
    }
    markdown_references: dict[str, Optional[str]] = {
        "run": None,
        "task": None,
        "dataset": None,
    }

    if run["dataset"] == "antique-test-20230107-training":
        markdown_references["dataset"] = (
            "[ANTIQUE](https://ir.webis.de/anthology/2020.ecir_conference-20202.21/) "
            + "is a  non-factoid quesiton answering dataset based on the questions and "
            + "answers of Yahoo! Webscope L6."
        )
        bib_references["dataset"] = """@inproceedings{Hashemi2020Antique,
  title        = {ANTIQUE: A Non-Factoid Question Answering Benchmark},
  author       = {Helia Hashemi and Mohammad Aliannejadi and Hamed Zamani and Bruce Croft},
  booktitle    = {ECIR},
  year         = {2020}
}"""

    if task_id == "ir-benchmarks":
        markdown_references["task"] = (
            "[TIRA](https://webis.de/publications?q=TIRA#froebe_2023b) "
            + "respectively [TIREx](https://webis.de/publications#froebe_2023e) "
            + "is used to enable reprodicible and blinded experiments."
        )
        bib_references["task"] = """@InProceedings{froebe:2023b,
  address =                  {Berlin Heidelberg New York},
  author =                   {Maik Fr{\"o}be and Matti Wiegmann and Nikolay Kolyada and Bastian Grahm and Theresa Elstner and Frank Loebe and Matthias Hagen and Benno Stein and Martin Potthast},
  booktitle =                {Advances in Information Retrieval. 45th European Conference on {IR} Research ({ECIR} 2023)},
  doi =                      {10.1007/978-3-031-28241-6_20},
  editor =                   {Jaap Kamps and Lorraine Goeuriot and Fabio Crestani and Maria Maistro and Hideo Joho and Brian Davis and Cathal Gurrin and Udo Kruschwitz and Annalina Caputo},
  month =                    apr,
  pages =                    {236--241},
  publisher =                {Springer},
  series =                   {Lecture Notes in Computer Science},
  site =                     {Dublin, Irland},
  title =                    {{Continuous Integration for Reproducible Shared Tasks with TIRA.io}},
  todo =                     {pages, code},
  url =                      {https://doi.org/10.1007/978-3-031-28241-6_20},
  year =                     2023
}

@InProceedings{froebe:2023e,
  author =                   {Maik Fr{\"o}be and {Jan Heinrich} Reimer and Sean MacAvaney and Niklas Deckers and Simon Reich and Janek Bevendorff and Benno Stein and Matthias Hagen and Martin Potthast},
  booktitle =                {46th International ACM SIGIR Conference on Research and Development in Information Retrieval (SIGIR 2023)},
  month =                    jul,
  publisher =                {ACM},
  site =                     {Taipei, Taiwan},
  title =                    {{The Information Retrieval Experiment Platform}},
  todo =                     {annote, doi, editor, pages, url, videourl},
  year =                     2023
}"""  # noqa: E501

    if run["software"] == "MonoT5 3b (tira-ir-starter-gygaggle)":
        markdown_references["run"] = (
            "The implementation of [MonoT5](https://arxiv.org/abs/2101.05667) in"
            " [PyGaggle](https://ir.webis.de/anthology/2021.sigirconf_conference-2021.304/)."
        )
        bib_references["run"] = """@article{DBLP:journals/corr/abs-2101-05667,
  author       = {Ronak Pradeep and Rodrigo Frassetto Nogueira and Jimmy Lin},
  title        = {The Expando-Mono-Duo Design Pattern for Text Ranking with Pretrained Sequence-to-Sequence Models},
  journal      = {CoRR},
  volume       = {abs/2101.05667},
  year         = {2021},
  url          = {https://arxiv.org/abs/2101.05667},
  eprinttype    = {arXiv},
  eprint       = {2101.05667},
  timestamp    = {Mon, 20 Mar 2023 15:35:34 +0100},
  biburl       = {https://dblp.org/rec/journals/corr/abs-2101-05667.bib},
  bibsource    = {dblp computer science bibliography, https://dblp.org}
}

@inproceedings{lin-2021-pyserini,
  author    = {Jimmy Lin and Xueguang Ma and Sheng{-}Chieh Lin and Jheng{-}Hong Yang and Ronak Pradeep and Rodrigo Frassetto Nogueira},
  editor    = {Fernando Diaz and Chirag Shah and Torsten Suel and Pablo Castells and Rosie Jones and Tetsuya Sakai},
  title     = {Pyserini: {A} Python Toolkit for Reproducible Information Retrieval Research with Sparse and Dense Representations},
  booktitle = {{SIGIR} '21: The 44th International {ACM} {SIGIR} Conference on Research and Development in Information Retrieval, Virtual Event, Canada, July 11-15, 2021},
  pages     = {2356--2362},
  publisher = {{ACM}},
  year      = {2021},
  url       = {https://doi.org/10.1145/3404835.3463238},
  doi       = {10.1145/3404835.3463238},
  timestamp = {Mon, 20 Mar 2023 15:35:34 +0100},
  biburl    = {https://dblp.org/rec/conf/sigir/LinMLYPN21.bib},
  bibsource = {dblp computer science bibliography, https://dblp.org}
}"""  # noqa: E501

    if run["software"] == "DLH (tira-ir-starter-pyterrier)":
        markdown_references["run"] = (
            "The implementation of [DLH](https://ir.webis.de/anthology/2006.ecir_conference-2006.3/) in"
            " [PyTerrier](https://ir.webis.de/anthology/2021.cikm_conference-2021.533/)."
        )
        bib_references["run"] = """@inproceedings{amati-2006-frequentist,
  author    = {Giambattista Amati},
  editor    = {Mounia Lalmas and Andy MacFarlane and Stefan M. R{\"{u}}ger and Anastasios Tombros and Theodora Tsikrika and Alexei Yavlinsky},
  title     = {Frequentist and Bayesian Approach to Information Retrieval},
  booktitle = {Advances in Information Retrieval, 28th European Conference on {IR} Research, {ECIR} 2006, London, UK, April 10-12, 2006, Proceedings},
  series    = {Lecture Notes in Computer Science},
  volume    = {3936},
  pages     = {13--24},
  publisher = {Springer},
  year      = {2006},
  url       = {https://doi.org/10.1007/11735106\\_3},
  doi       = {10.1007/11735106\\_3},
  timestamp = {Tue, 14 May 2019 10:00:37 +0200},
  biburl    = {https://dblp.org/rec/conf/ecir/Amati06.bib},
  bibsource = {dblp computer science bibliography, https://dblp.org}
}

@inproceedings{macdonald-2021-pyterrier,
  author    = {Craig Macdonald and Nicola Tonellotto and Sean MacAvaney and Iadh Ounis},
  editor    = {Gianluca Demartini and Guido Zuccon and J. Shane Culpepper and Zi Huang and Hanghang Tong},
  title     = {PyTerrier: Declarative Experimentation in Python from {BM25} to Dense
               Retrieval},
  booktitle = {{CIKM} '21: The 30th {ACM} International Conference on Information and Knowledge Management, Virtual Event, Queensland, Australia, November 1 - 5, 2021},
  pages     = {4526--4533},
  publisher = {{ACM}},
  year      = {2021},
  url       = {https://doi.org/10.1145/3459637.3482013},
  doi       = {10.1145/3459637.3482013},
  timestamp = {Tue, 02 Nov 2021 12:01:17 +0100},
  biburl    = {https://dblp.org/rec/conf/cikm/MacdonaldTMO21.bib},
  bibsource = {dblp computer science bibliography, https://dblp.org}
}"""  # noqa: E501

    print(run)
    ret_bib = ""
    ret_markdown: list[str] = ["Please cite the approach / resources if you use them. Potential candidates are:"]
    missing_references: list[str] = []
    for t in ["run", "dataset", "task"]:
        ret_bib += bib_references[t] + "\n\n"
        if (ref := markdown_references[t]) is not None:
            ret_markdown.append(ref)
        else:
            missing_references.append(t)

    if missing_references:
        ret_markdown += [
            "There are missing references for "
            + ", ".join(missing_references)
            + ". "
            + "Please contact the organizers "
            + f'[{task["organizer"]}](https://forum.tira.io/g/tira_org_{task["organizer_id"]}) or the team '
            + f"[{vm_id}]({link_to_discourse_team(vm_id)}) for clarification."
        ]

    return ret_bib.strip(), markdown("<br>".join(ret_markdown).strip())


@check_permissions
@check_resources_exist("json")
def run_details(request: "HttpRequest", task_id: str, vm_id: str, run_id: str) -> HttpResponse:
    run = model.get_run(dataset_id=None, vm_id=vm_id, run_id=run_id)
    software: Optional[dict[str, Any]] = None
    docker_software: Optional[dict[str, Any]] = None
    run_upload = None
    vm_id_from_run = None

    repro_details: Mapping[str, Optional[str]] = {
        "tira-run-export": None,
        "tira-run-cli": None,
        "tira-run-python": None,
        "docker": None,
    }

    if "software_id" in run and run["software_id"]:
        software = model.get_software(task_id, vm_id, run["software_id"])
        vm_id_from_run = software["vm"]
    elif "docker_software_id" in run and run["docker_software_id"]:
        docker_software = model.get_docker_software(run["docker_software_id"])
        print(docker_software)
        vm_id_from_run = docker_software["vm_id"]

        if docker_software["public_image_name"]:
            repro_details = __construct_verbosity_output(
                docker_software["public_image_name"],
                docker_software["command"],
                task_id + "/" + vm_id + "/" + docker_software["display_name"],
                task_id,
                run["dataset"],
            )

    elif "upload_id" in run and run["upload_id"]:
        from .. import model as modeldb

        run_upload = modeldb.Upload.objects.filter(vm__vm_id=vm_id, id=run["upload_id"]).get()
        vm_id_from_run = run_upload.vm.vm_id

    if not vm_id_from_run or vm_id != vm_id_from_run:
        return HttpResponseNotAllowed("Access forbidden.")

    ret = {
        "description": "No description is available.",
        "previous_stage": None,
        "cli_command": None,
        "docker_command": None,
        "python_command": None,
    }

    ret["references_bibtex"], ret["references_markdown"] = __rendered_references(task_id, vm_id, run)

    for k, v in repro_details.items():
        ret[k] = v

    return JsonResponse({"status": 0, "context": ret})


@check_permissions
@check_resources_exist("json")
def software_details(request: "HttpRequest", task_id: str, vm_id: str, software_name: str) -> HttpResponse:
    docker_software = model.get_docker_software_by_name(software_name, vm_id, task_id)

    if not docker_software:
        return JsonResponse(
            {
                "status": 0,
                "message": f'Could not find a software with name "{software_name}"',
            }
        )

    repro_details: Mapping[str, Optional[str]] = {
        "tira-run-export": None,
        "tira-run-cli": None,
        "tira-run-python": None,
        "docker": None,
        "image": None,
        "command": None,
    }
    if docker_software["public_image_name"]:
        repro_details = __construct_verbosity_output(
            docker_software["public_image_name"],
            docker_software["command"],
            task_id + "/" + vm_id + "/" + docker_software["display_name"],
            task_id,
            "<dataset>",
        )

    ret = {
        "description": "No description is available.",
        "previous_stage": None,
        "cli_command": "TBD cli.",
        "docker_command": "TBD docker.",
        "python_command": "TBD python.",
    }

    for k, v in repro_details.items():
        ret[k] = v

    return JsonResponse({"status": 0, "context": ret})


@check_permissions
@check_resources_exist("json")
def run_execute_docker_software(  # noqa: C901
    request: "HttpRequest",
    task_id: "Optional[str]",
    vm_id: "Optional[str]",
    dataset_id: str,
    docker_software_id: "Optional[str]",
    docker_resources: str,
    rerank_dataset: "Optional[str]" = None,
) -> HttpResponse:
    if not task_id or task_id is None or task_id == "None":
        return JsonResponse({"status": 1, "message": "Please specify the associated task_id."})

    if not vm_id or vm_id is None or vm_id == "None":
        return JsonResponse({"status": 1, "message": "Please specify the associated vm_id."})

    if not docker_software_id or docker_software_id is None or docker_software_id == "None":
        return JsonResponse(
            {
                "status": 1,
                "message": "Please specify the associated docker_software_id.",
            }
        )

    if not _dataset_is_usable_by_requester(request, dataset_id):
        return _dataset_not_available_response(dataset_id)

    docker_software = model.get_docker_software(int(docker_software_id))

    if not docker_software:
        return JsonResponse(
            {
                "status": 1,
                "message": f"There is no docker image with id {docker_software_id}",
            }
        )

    role = auth.get_role(request, user_id=auth.get_user_id(request))
    if role not in (auth.ROLE_ADMIN, auth.ROLE_TIRA) and not docker_software.get("released_for_users", False):
        return JsonResponse(
            {
                "status": 1,
                "message": (
                    "This software was not yet released for execution: The task organizers still have to review the"
                    " code and the outputs on a spot-check dataset."
                ),
            }
        )

    try:
        request_payload = _load_request_payload(request)
    except Exception as e:
        logger.exception("Error parsing run request payload", exc_info=e)
        return JsonResponse({"status": 1, "message": "Error parsing request payload."})

    env_to_forward = None
    if docker_software["forward_environment_variable"]:
        required_env_vars = set(docker_software["forward_environment_variable"])
        try:
            raw_env = request_payload.get("forward_environment_variable", {})
            if not isinstance(raw_env, dict):
                raise ValueError("forward_environment_variable must be a JSON object.")
            env_to_forward = {k: v for k, v in raw_env.items() if k in required_env_vars}
        except Exception as e:
            msg = f"Error forwarding environment variables. {e}"
            logger.exception("Error forwarding environment variables", exc_info=e)
            return JsonResponse({"status": 1, "message": msg})

        for k in required_env_vars:
            if k not in env_to_forward:
                return JsonResponse({"status": 1, "message": f"Environment variable is required: {k}."})

    if env_to_forward:
        required_hostnames = hostnames_required_for_network_access(env_to_forward)
        task = model.get_task(task_id)
        allowed_hostnames = task.get("allowed_hostnames") if task else None
        disallowed_hostnames = _disallowed_hostnames(required_hostnames, allowed_hostnames)
        if disallowed_hostnames:
            logger.warning(
                "Refusing to run software for task %s: network access to %s is not in the task's allow-list.",
                task_id,
                disallowed_hostnames,
            )
            return JsonResponse(
                {
                    "status": 1,
                    "message": (
                        "The forwarded environment variables require network access that is not permitted for"
                        " this task. Please contact the task organizers."
                    ),
                }
            )

    task = model.get_task(task_id)
    network_allowed = bool(
        docker_software.get("allow_network_access_on_request") and task and task.get("allow_network_access_on_request")
    )
    if request_payload.get("allow_network_access") and not network_allowed:
        return JsonResponse(
            {
                "status": 1,
                "message": "Network access was requested, but the software or the task does not allow it.",
            }
        )
    # Software that declares it needs network access automatically gets it if the task permits it.
    allow_network_access = network_allowed

    dynamic_mounts = None
    required_mount_config = docker_software["mount_config"]
    if required_mount_config:
        try:
            raw_dynamic_mounts = request_payload.get("mount_config", {})
            if not isinstance(raw_dynamic_mounts, dict):
                raise ValueError("mount_config must be a JSON object.")
            dynamic_mounts = {k: v for k, v in raw_dynamic_mounts.items() if k in required_mount_config}
        except Exception as e:
            logger.exception("Error handling the mounts", exc_info=e)
            return JsonResponse({"status": 1, "message": "Error handling the mounts."})

        for k in required_mount_config:
            if k not in dynamic_mounts:
                return JsonResponse({"status": 1, "message": f"Mounted directory is required: {k}."})

        for k in list(dynamic_mounts.keys()):
            mount_value = dynamic_mounts[k]
            mount_source = mount_value.get("source") if isinstance(mount_value, dict) else mount_value

            if mount_source == "EMPTY_DIR":
                dynamic_mounts[k] = {"source": mount_source, "mode": required_mount_config[k]}
                continue

            if mount_source == "UPLOAD_DIRECTORY":
                file_field = _mount_config_upload_field_name(k)
                if file_field not in request.FILES:
                    return JsonResponse(
                        {"status": 1, "message": f"Uploaded zip is required for mounted directory: {k}."}
                    )

                try:
                    with zipfile.ZipFile(request.FILES[file_field], "r") as zip_ref:
                        invalid_member = zip_ref.testzip()
                        if invalid_member is not None:
                            raise zipfile.BadZipFile(f"Invalid member in uploaded archive: {invalid_member}")
                except (zipfile.BadZipFile, zipfile.LargeZipFile) as e:
                    logger.warning("Invalid mounted-directory zip for %s: %s", k, e)
                    return JsonResponse(
                        {
                            "status": 1,
                            "message": f"Uploaded file for mounted directory {k} is not a valid zip archive.",
                        }
                    )

                upload_id = model.add_upload(task_id, vm_id)["id"]
                model.update_upload_metadata(task_id, vm_id, upload_id, f"Mounted directory for {k}", "", "")
                run_id = model.add_uploaded_run(task_id, vm_id, dataset_id, upload_id, request.FILES[file_field])[
                    "run"
                ]["run_id"]
                dynamic_mounts[k] = {
                    "source": "OUTPUT_OF_OTHER_EXECUTION",
                    "mode": required_mount_config[k],
                    "run_id": run_id,
                }
                continue

            if mount_source == "OUTPUT_OF_OTHER_EXECUTION":
                run_id = mount_value.get("run_id", "") if isinstance(mount_value, dict) else ""

                if not isinstance(run_id, str) or not run_id.strip():
                    return JsonResponse({"status": 1, "message": f"Run ID is required for mounted directory: {k}."})

                run_id = run_id.strip()

                try:
                    existing_run = model.get_run(run_id=run_id, vm_id=None, dataset_id=None)
                except Exception:
                    existing_run = None

                if not existing_run:
                    return JsonResponse({"status": 1, "message": f"There is no run with id {run_id}."})

                run_matches_submission = existing_run.get("vm") == vm_id and existing_run.get("dataset") == dataset_id
                if not run_matches_submission:
                    run_is_public_and_unblinded = model.run_is_public_and_unblinded(run_id)

                    if not run_is_public_and_unblinded:
                        return JsonResponse(
                            {
                                "status": 1,
                                "message": f"Run {run_id} must be from your own submission on this dataset or published by administrators.",  # noqa: E501
                            }
                        )

                dynamic_mounts[k] = {"source": mount_source, "mode": required_mount_config[k], "run_id": run_id}
                continue

            return JsonResponse(
                {"status": 1, "message": f"Unsupported mount configuration for {k}: {dynamic_mounts[k]}."}
            )

    input_run = None
    if (
        "ir_re_ranker" in docker_software
        and docker_software.get("ir_re_ranker", False)
        and rerank_dataset
        and rerank_dataset.lower() != "none"
    ):
        reranking_datasets = model.get_all_reranking_datasets()

        if rerank_dataset not in reranking_datasets:
            background_process = None
            try:
                background_process = model.create_re_rank_output_on_dataset(
                    task_id,
                    vm_id,
                    software_id=None,
                    docker_software_id=int(docker_software_id),
                    dataset_id=dataset_id,
                )
            except Exception as e:
                logger.warning(e)

            visit_job_message = "Failed to start job."

            # TODO: what is a new URL for that?
            if background_process:
                visit_job_message = (
                    f"Please visit https://tira.io/background_jobs/{task_id}/{background_process} "
                    + " to view the progress of the job that creates the rerank output."
                )

            return JsonResponse(
                {
                    "status": 1,
                    "message": (
                        f"The execution of your software depends on the reranking dataset {rerank_dataset}"
                        f", but {rerank_dataset} was never executed on the dataset {dataset_id}. "
                        "Please execute first the software on the specified dataset so that you can re-rank it. "
                        f"{visit_job_message}"
                    ),
                }
            )

        input_run = reranking_datasets[rerank_dataset]
        input_run["replace_original_dataset"] = True

        if dataset_id != input_run["dataset_id"]:
            return JsonResponse(
                {
                    "status": 1,
                    "message": "There seems to be a configuration error:"
                    + f" The reranking dataset {input_run['dataset_id']} is not"
                    + f" the specified dataset {dataset_id}.",
                }
            )

        assert dataset_id == input_run["dataset_id"]

    if not dataset_id or dataset_id is None or dataset_id == "None":
        return JsonResponse({"status": 1, "message": "Please specify the associated dataset_id."})

    input_runs, errors = model.get_ordered_input_runs_of_software(docker_software, task_id, dataset_id, vm_id)

    if errors:
        return JsonResponse({"status": 1, "message": errors[0]})

    available_workers = _available_workers()
    if docker_resources not in available_workers:
        return JsonResponse(
            {
                "status": 1,
                "message": "No worker queue is registered for the requested resources. This might be a short term hiccup.",  # noqa: E501
            }
        )

    job_id = add_job(docker_resources, task_id, vm_id, dataset_id, docker_software)

    run_sandboxed_software(
        task_id,
        dataset_id,
        vm_id,
        docker_software["tira_image_name"],
        docker_software["command"],
        "docker-software-" + docker_software_id,
        docker_resources,
        input_run if input_run else input_runs,
        docker_software.get("mount_hf_model", None),
        job_id,
        env_to_forward,
        requires_mount_workflow(docker_software),
        dynamic_mounts,
        allow_network_access,
    )

    return JsonResponse({"status": 0}, status=HTTPStatus.ACCEPTED)


def add_job(
    docker_resources: str,
    task_id: str,
    vm_id: str,
    dataset_id: str,
    docker_software: Optional[dict[str, Any]] = None,
) -> str:
    job_id = str(uuid.uuid4())
    from ..model import RunningProcesses

    if docker_resources in settings.ALL_POSSIBLE_RESOURCES:
        r = settings.ALL_POSSIBLE_RESOURCES[docker_resources]
    else:
        r = {"ram": "10", "cores": "1", "gpu": "0"}

    if docker_software:
        image = docker_software.get("user_image_name", "")
        command = docker_software.get("command", "")
    else:
        image = ""
        command = ""

    details = {
        "run_id": job_id,
        "execution": {
            "scheduling": "running",
            "execution": "pending",
            "evaluation": "pending",
        },
        "stdOutput": "",
        "started_at": "pending",
        "job_config": {
            "software_name": "software...",
            "image": image,
            "command": command,
            "cores": str(r["cores"]) + " CPU Cores",
            "ram": str(r["ram"]) + " GB of RAM",
            "gpu": str(r["gpu"]) + " GPUs",
            "data": dataset_id,
            "dataset_type": "train" if dataset_id and "train" in dataset_id else "test",
            "dataset": dataset_id,
            "software_id": "loading software id",
            "task_id": task_id,
        },
    }
    RunningProcesses.objects.create(
        uuid=job_id,
        task=task_id,
        vm_id=vm_id,
        dataset_id=dataset_id,
        details=json.dumps(details),
    )

    return job_id


@check_permissions
def stop_docker_software(request: "HttpRequest", task_id: str, user_id: str, run_id: str) -> HttpResponse:
    from ..model import RunningProcesses

    if not request.method == "GET":
        return JsonResponse({"status": 1, "message": "Only GET is allowed here"})

    try:
        job = RunningProcesses.objects.get(uuid=run_id)
    except Exception:
        return JsonResponse(
            {
                "status": 1,
                "message": "I could not find the corresponding job. Maybe it is already about to be terminated",
            }
        )

    job.killing = True
    job.save(update_fields=["killing"])

    if job.celery_id:
        from tira_worker import app

        app.control.revoke(job.celery_id, terminate=True)

        job.delete()
    return JsonResponse(
        {
            "status": 0,
            "message": "The run is getting stopped. It might take 5 minutes until the proces terminated",
        }
    )
