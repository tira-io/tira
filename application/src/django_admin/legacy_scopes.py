"""
The scopes that an API key needs to call the legacy API (`tira_app`), which does not know scopes.

A scope is required in addition to everything the views check: it only narrows a key. Views that are not listed
here cannot be called with a key, only with a login. A `:read` scope never allows a method that may change something.
"""

from django.http import HttpRequest
from django.urls import resolve

from tira_auth.models import Token

# Any valid key, as public as for guests
PUBLIC = {
    "data_api.get_role",
    "views.well_known",
    "_datasets._DatasetView",
    "_systems.public_submissions",
    "_systems.software_details",
    "_anonymous.read_anonymous_submission",
    "_anonymous.download_anonymous_submission",
    "_anonymous.render_notebook_of_submission",
    "_anonymous.render_metadata_of_submission",
}

SCOPE_VIEWS = {
    "tasks:read": {
        "data_api.get_task_list",
        "data_api.get_task",
        "data_api.get_user",
        "data_api.get_organizer_list",
        "data_api.get_organizer",
        "data_api.public_submissions",
        "data_api.public_submission",
        "data_api.get_dataset_for_task",
        "data_api.reranking_datasets",
        "data_api.get_registration_formular",
        "data_api.tirex_components",
        "data_api.get_snippet_to_run_components",
    },
    "datasets:read": {
        "data_api.get_dataset",
        "data_api.get_configuration_of_evaluation",
        "views.download_datadir",
    },
    "software:read": {
        "data_api.submissions_for_task",
        "data_api.submissions_of_user",
        "data_api.get_running_software",
        "vm_api.upload_group_details",
        "vm_api.docker_software_details",
        "vm_api.software_details",
        "vm_api.huggingface_model_mounts",
        "vm_api.get_software_submission_git_repository",
        "views.download_repo_template",
    },
    "software:write": {
        "data_api.import_submission",
        "data_api.update_docker_images",
        "vm_api.docker_software_add",
        "vm_api.add_upload",
        "vm_api.docker_software_save",
        "vm_api.upload_save",
        "vm_api.docker_software_delete",
        "vm_api.delete_upload",
        "vm_api.add_software_submission_git_repository",
        "_admin.validate_docker_image",
    },
    "software:run": {
        "vm_api.run_execute_docker_software",
        "vm_api.stop_docker_software",
    },
    "runs:read": {
        "data_api.get_submissions_by_dataset",
        "data_api.get_evaluations_by_dataset",
        "data_api.get_evaluations_by_vm",
        "data_api.get_evaluation",
        "data_api.get_evaluations_of_run",
        "data_api.runs",
        "data_api.get_review",
        "vm_api.run_details",
        "views.download_rundir",
        "views.view_ir_metadata_of_run",
        "task_exports.task_export",
        "serp_api.serp",
        "diffir_api.diffir",
    },
    "runs:write": {
        "vm_api.upload",
        "vm_api.anonymous_upload",
        "vm_api.run_eval",
        "vm_api.run_delete",
        "organizer_api.publish",
        "organizer_api.blind",
        "_anonymous.claim_submission",
    },
    "tasks:write": {
        "admin_api.admin_create_task",
        "admin_api.admin_edit_task",
        "admin_api.admin_delete_task",
        "admin_api.admin_restore_task",
        "admin_api.admin_deleted_tasks",
        "admin_api.admin_create_group",
        "data_api.export_registrations",
    },
    "datasets:write": {
        "admin_api.admin_add_dataset",
        "admin_api.admin_upload_dataset",
        "admin_api.admin_import_ir_dataset",
        "admin_api.admin_edit_dataset",
        "admin_api.admin_delete_dataset",
    },
    "reviews:read": {
        "organizer_api.get_software_to_review",
        "organizer_api.get_count_of_team_submissions",
        "organizer_api.get_count_of_team_software",
        "organizer_api.get_count_of_team_software_executions",
        "organizer_api.get_count_of_missing_reviews",
        "_admin.run_statistics",
        "_admin.docker_software_review",
        "_admin.docker_software_automatic_reviews",
        "_admin.docker_software_automatic_review_archive",
    },
    "reviews:write": {
        "admin_api.admin_edit_review",
        "_admin.docker_software_review",
        "_admin.docker_software_automatic_reviews",
    },
    "jobs:write": {
        "_admin.active_jobs",
        "_admin.registered_workers",
        "_admin.upload_response",
        "_admin.update_running_process_output",
    },
}

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def view_name(path: str) -> str:
    """The module and name of the view behind a path, e.g. `vm_api.run_eval`."""
    func = resolve(path).func
    view = getattr(func, "view_class", func)
    return f"{view.__module__.rsplit('.', 1)[-1]}.{view.__name__}"


def may_call(token: Token, request: HttpRequest) -> bool:
    """Whether the scopes of a token allow the request. Logins (`ANY_SCOPE`) may call everything."""
    if Token.ANY_SCOPE in token.scopes:
        return True
    name = view_name(request.path_info)
    if name in PUBLIC:
        return True
    return any(
        name in views and (request.method in SAFE_METHODS or not scope.endswith(":read"))
        for scope, views in SCOPE_VIEWS.items()
        if scope in token.scopes
    )
