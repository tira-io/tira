from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from tira.check_format import SUPPORTED_FORMATS
from tira.evaluators import MEASURE_TO_EVALUATORS

logger = logging.getLogger("tira")
# Transition is powering_on (3), powering_off (4), sandboxing (5), unsandboxing (6), executing (7)
transition_states = {3, 4, 5, 6, 7}
# Stable is undefined (0), running (1), powered_off (2), or archived (8)
stable_state = {0, 1, 2, 8}
SUPPORTED_SUBMISSION_TABS = {
    "code-submission",
    "docker-submission",
    "upload-submission",
    "upload-submission-simplified",
    "upload-models",
}
# The set of export functions implemented server-side (see endpoints/task_exports.py). An admin can only
# configure export_buttons whose "value" is one of these, so that every configured button is backed by an
# actually implemented export function.
# IMPORTANT: Keep this in sync with AVAILABLE_TASK_EXPORT_FUNCTIONS in the
# tira-io/tira-frontend repository, which independently validates export button values client-side.
SUPPORTED_TASK_EXPORT_FUNCTIONS = {
    "example-zip-export",
    "trec-auto-judge",
}


def _validate_transition_state(value):
    if value not in transition_states:
        raise ValidationError("%(value)s is not a transition state", params={"value": value})


def normalize_upload_form_fields(upload_form_fields: Any) -> "Optional[List[Dict[str, Any]]]":  # noqa: C901
    if upload_form_fields in (None, ""):
        return None

    if isinstance(upload_form_fields, str):
        try:
            upload_form_fields = json.loads(upload_form_fields)
        except json.JSONDecodeError:
            return None

    if not isinstance(upload_form_fields, list):
        return None

    normalized_fields = []
    for field in upload_form_fields:
        if not isinstance(field, dict):
            return None

        name = str(field.get("name", "")).strip()
        display_name = str(field.get("display_name", "")).strip()
        field_type = str(field.get("type", "")).strip().lower()

        if not name or not display_name or not field_type:
            return None

        normalized_field: Dict[str, Any] = {
            "name": name,
            "display_name": display_name,
            "type": field_type,
        }

        if field_type == "select":
            options = field.get("options")
            if not isinstance(options, list) or len(options) == 0:
                return None

            normalized_options = []
            for option in options:
                if not isinstance(option, dict):
                    return None

                option_id = str(option.get("id", "")).strip()
                option_display_value = str(option.get("display_value", "")).strip()
                if not option_id or not option_display_value:
                    return None

                normalized_options.append(
                    {
                        "id": option_id,
                        "display_value": option_display_value,
                    }
                )

            normalized_field["options"] = normalized_options

        if "required" in field:
            normalized_field["required"] = bool(field["required"])

        normalized_fields.append(normalized_field)

    return normalized_fields or None


def normalize_submission_tabs(submission_tabs: Any) -> "Optional[List[str]]":
    if submission_tabs in (None, ""):
        return None

    if isinstance(submission_tabs, str):
        try:
            submission_tabs = json.loads(submission_tabs)
        except json.JSONDecodeError:
            return None

    if not isinstance(submission_tabs, list):
        return None

    normalized_tabs = []
    for tab in submission_tabs:
        if not isinstance(tab, str):
            return None

        normalized_tab = tab.strip()
        if not normalized_tab or normalized_tab not in SUPPORTED_SUBMISSION_TABS:
            return None

        normalized_tabs.append(normalized_tab)

    return normalized_tabs or None


def normalize_allowed_hostnames(allowed_hostnames: Any) -> "Optional[List[str]]":
    if allowed_hostnames in (None, ""):
        return None

    if isinstance(allowed_hostnames, str):
        try:
            allowed_hostnames = json.loads(allowed_hostnames)
        except json.JSONDecodeError:
            return None

    if not isinstance(allowed_hostnames, list):
        return None

    normalized_hostnames = []
    for hostname in allowed_hostnames:
        if not isinstance(hostname, str):
            return None

        normalized_hostname = hostname.strip()
        if not normalized_hostname:
            return None

        normalized_hostnames.append(normalized_hostname)

    return normalized_hostnames or None


def normalize_task_export_metadata(task_export_metadata: Any) -> "Any":
    """Normalize task_export_metadata. The only requirement is that it is valid JSON (any JSON type is
    accepted, e.g. object, array, string, number, boolean). Everything else about its structure is flexible.
    Returns the parsed value, or None if the input is empty or not valid JSON."""
    if task_export_metadata in (None, ""):
        return None

    if isinstance(task_export_metadata, str):
        try:
            return json.loads(task_export_metadata)
        except json.JSONDecodeError:
            return None

    try:
        json.dumps(task_export_metadata)
    except (TypeError, ValueError):
        return None

    return task_export_metadata


def normalize_export_buttons(export_buttons: Any) -> "Optional[List[Dict[str, str]]]":
    """Normalize the task's export_buttons configuration: a list of {"display_name": ..., "value": ...}. The
    "value" must be one of SUPPORTED_TASK_EXPORT_FUNCTIONS, since it selects the server-side export function
    (see endpoints/task_exports.py) that is called when the button is used."""
    if export_buttons in (None, ""):
        return None

    if isinstance(export_buttons, str):
        try:
            export_buttons = json.loads(export_buttons)
        except json.JSONDecodeError:
            return None

    if not isinstance(export_buttons, list):
        return None

    normalized_buttons = []
    for button in export_buttons:
        if not isinstance(button, dict):
            return None

        display_name = str(button.get("display_name", "")).strip()
        value = str(button.get("value", "")).strip()

        if not display_name or not value or value not in SUPPORTED_TASK_EXPORT_FUNCTIONS:
            return None

        normalized_buttons.append({"display_name": display_name, "value": value})

    return normalized_buttons or None


def normalize_upload_metadata(upload_metadata: Any) -> "Optional[Dict[str, str]]":
    if upload_metadata in (None, ""):
        return None

    if isinstance(upload_metadata, str):
        try:
            upload_metadata = json.loads(upload_metadata)
        except json.JSONDecodeError:
            return None

    if not isinstance(upload_metadata, dict):
        return None

    normalized_metadata = {}
    for key, value in upload_metadata.items():
        normalized_key = str(key).strip()
        if not normalized_key:
            continue

        normalized_metadata[normalized_key] = "" if value is None else str(value)

    return normalized_metadata or None


class TransactionLog(models.Model):
    transaction_id = models.CharField(max_length=280, primary_key=True)
    completed = models.BooleanField()
    last_update = models.DateTimeField(auto_now=True)
    last_status = models.CharField(max_length=50)
    last_message = models.CharField(max_length=500)


class TransitionLog(models.Model):
    vm_id = models.CharField(max_length=280, primary_key=True)
    # tracks the state of vms that are not in a stable state.
    vm_state = models.IntegerField(validators=[_validate_transition_state])
    transaction = models.ForeignKey(TransactionLog, on_delete=models.SET_NULL, null=True)
    last_update = models.DateTimeField(auto_now=True)


class EvaluationLog(models.Model):
    vm_id = models.CharField(max_length=280)
    run_id = models.CharField(max_length=280)
    running_on = models.CharField(max_length=280)  # the vm_id of the master vm for the dataset that is evaluated on
    transaction = models.ForeignKey(TransactionLog, on_delete=models.CASCADE, null=True)
    last_update = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (("vm_id", "run_id"),)


class GitIntegration(models.Model):
    namespace_url = models.CharField(max_length=280, primary_key=True)
    host = models.CharField(max_length=100, default="")
    private_token = models.CharField(max_length=100, default="")
    user_name = models.CharField(max_length=100, default="")
    user_password = models.CharField(max_length=100, default="")
    gitlab_repository_namespace_id = models.IntegerField(default=None, null=True)
    image_registry_prefix = models.CharField(max_length=150, default="")
    user_repository_branch = models.CharField(max_length=100, default="main")


class Organizer(models.Model):
    organizer_id = models.CharField(max_length=280, primary_key=True)
    name = models.CharField(max_length=100, default="tira")
    years = models.CharField(max_length=30, default="2022")
    web = models.CharField(max_length=300, default="https://www.tira.io")
    git_integrations = models.ManyToManyField(GitIntegration, default=None)


class VirtualMachine(models.Model):
    """This is the equivalent of a 'user' object  (for legacy reasons).
    Typically, only the vm_id is set. The vm_id is the equivalent of the user name and ends
        in '-default' if there is no virtual machine assigned to this user.
    """

    vm_id = models.CharField(max_length=280, primary_key=True)
    user_password = models.CharField(max_length=280, default="tira")
    roles = models.CharField(max_length=100, default="guest")
    host = models.CharField(max_length=100, default=None, null=True)
    admin_name = models.CharField(max_length=100, default=None, null=True)
    admin_pw = models.CharField(max_length=280, default=None, null=True)
    ip = models.CharField(max_length=30, default=None, null=True)
    ssh = models.IntegerField(default=None, null=True)
    rdp = models.IntegerField(default=None, null=True)
    archived = models.BooleanField(default=False)


class Task(models.Model):
    task_id = models.CharField(max_length=150, primary_key=True)
    task_name = models.CharField(max_length=150, default="")
    task_description = models.TextField(default="")
    vm = models.ForeignKey(VirtualMachine, on_delete=models.SET_NULL, null=True, default=None)
    organizer = models.ForeignKey(Organizer, on_delete=models.SET_NULL, null=True)
    web = models.CharField(max_length=150, default="")
    featured = models.BooleanField(default=False)
    require_registration = models.BooleanField(default=False)
    #    Set to true = users can not submit without a group
    require_groups = models.BooleanField(default=False)
    #    True = users can not create their own groups, they must join the given set
    restrict_groups = models.BooleanField(default=False)
    max_std_out_chars_on_test_data = models.IntegerField(default=0)
    max_std_err_chars_on_test_data = models.IntegerField(default=0)
    max_file_list_chars_on_test_data = models.IntegerField(default=0)
    command_placeholder = models.TextField(default="mySoftware -c $inputDataset -r $inputRun -o $outputDir")
    command_description = models.TextField(
        default=(
            "Available variables: <code>$inputDataset</code>, <code>$inputRun</code>, <code>$outputDir</code>,"
            " <code>$dataServer</code>, and <code>$token</code>."
        )
    )
    allowed_task_teams = models.TextField(default="")
    dataset_label = models.CharField(max_length=280, default="Input dataset")
    max_std_out_chars_on_test_data_eval = models.IntegerField(default=0)
    max_std_err_chars_on_test_data_eval = models.IntegerField(default=0)
    max_file_list_chars_on_test_data_eval = models.IntegerField(default=0)
    is_ir_task = models.BooleanField(default=False)
    irds_re_ranking_image = models.CharField(max_length=150, default="")
    irds_re_ranking_command = models.CharField(max_length=150, default="")
    irds_re_ranking_resource = models.CharField(max_length=150, default="")
    aggregated_results = models.TextField(default=None, null=True)
    submission_tabs = models.TextField(default=None, null=True)
    upload_form_fields = models.TextField(default=None, null=True)
    hide_upload_via_cli = models.BooleanField(default=False)
    allowed_hostnames = models.TextField(default=None, null=True)
    allow_network_access_on_request = models.BooleanField(default=False)
    task_export_metadata = models.TextField(default=None, null=True)
    export_buttons = models.TextField(default=None, null=True)
    is_deprecated = models.BooleanField(default=False)

    def get_submission_tabs(self) -> "Optional[List[str]]":
        return normalize_submission_tabs(self.submission_tabs)

    def get_upload_form_fields(self) -> "Optional[List[Dict[str, Any]]]":
        return normalize_upload_form_fields(self.upload_form_fields)

    def get_allowed_hostnames(self) -> "Optional[List[str]]":
        return normalize_allowed_hostnames(self.allowed_hostnames)

    def get_task_export_metadata(self) -> "Any":
        return normalize_task_export_metadata(self.task_export_metadata)

    def get_export_buttons(self) -> "Optional[List[Dict[str, str]]]":
        return normalize_export_buttons(self.export_buttons)


class AllowedServer(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE)
    server_address = models.CharField(max_length=280)

    class Meta:
        unique_together = (("task", "server_address"),)


_TRUSTED_EVALUATORS_BY_TYPE = {
    "Retrieval": {"TrecTools", "RunFileEvaluator", "WowsEvalEvaluator"},
    "Classification": {"HuggingFaceEvaluator"},
    "TextGeneration": {"TextGenerationEvaluator"},
}

# The measures that TIRA can calculate itself for each type of task, i.e., without a custom evaluator
TRUSTED_EVALUATORS: dict[str, list[str]] = {
    task_type: [measure for measure, evaluator in MEASURE_TO_EVALUATORS.items() if evaluator in evaluators]
    for task_type, evaluators in _TRUSTED_EVALUATORS_BY_TYPE.items()
}


class Evaluator(models.Model):
    evaluator_id = models.CharField(max_length=150, primary_key=True)
    command = models.CharField(max_length=280, default="")
    working_directory = models.CharField(max_length=150, default="")
    measures = models.CharField(max_length=150, default="")
    is_deprecated = models.BooleanField(default=False)
    is_git_runner = models.BooleanField(default=False)
    git_runner_image = models.CharField(max_length=500, null=True, default=None)
    git_runner_command = models.CharField(max_length=500, null=True, default=None)
    git_repository_id = models.CharField(max_length=200, null=True, default=None)
    trusted_evaluation = models.TextField(default=None, null=True)
    output_format = models.CharField(max_length=100, default="prototext")
    forward_environment_variable = models.TextField(default=None, null=True)

    def get_forward_environment_variable(self) -> "Optional[List[str]]":
        if not self.forward_environment_variable:
            return None
        try:
            return json.loads(self.forward_environment_variable)
        except json.JSONDecodeError:
            return None


class VirtualMachineHasEvaluator(models.Model):
    evaluator = models.ForeignKey(Evaluator, on_delete=models.CASCADE)
    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE)


class Dataset(models.Model):
    dataset_id = models.CharField(max_length=150, primary_key=True)
    default_task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True, default=None)
    storage_task_id = models.CharField(max_length=150, null=True, default=None)
    display_name = models.CharField(max_length=150, default="")
    evaluator = models.ForeignKey(Evaluator, on_delete=models.CASCADE, null=True, default=None)
    is_confidential = models.BooleanField(default=True)
    is_visible_to_participants = models.BooleanField(default=True)
    leaderboard_is_public = models.BooleanField(default=True)
    auto_unblind_runs = models.BooleanField(default=False)
    auto_unblind_evaluation = models.BooleanField(default=False)
    is_deprecated = models.BooleanField(default=False)
    data_server = models.CharField(max_length=150, null=True, default=None)
    released = models.CharField(max_length=30, default="")
    default_upload_name = models.CharField(max_length=50, default="predictions.ndjson")
    created = models.DateField(auto_now_add=True)
    last_modified = models.DateField(auto_now=True)
    irds_docker_image = models.CharField(max_length=150, null=True, default=None)
    irds_import_command = models.CharField(max_length=150, null=True, default=None)
    irds_import_truth_command = models.CharField(max_length=150, null=True, default=None)
    meta_dataset_of = models.TextField(default=None, null=True)
    format = models.CharField(max_length=150, null=True, default=None)
    truth_format = models.CharField(max_length=150, null=True, default=None)
    chatnoir_id = models.CharField(max_length=100, null=True, default=None)
    ir_datasets_id = models.CharField(max_length=100, null=True, default=None)
    ir_datasets_id_2 = models.CharField(max_length=100, null=True, default=None)
    description = models.TextField(default="", null=True)
    file_listing = models.TextField(default=None, null=True)
    format_configuration = models.CharField(max_length=300, null=True, default=None)
    truth_format_configuration = models.CharField(max_length=300, null=True, default=None)
    workflow_configuration = models.TextField(default=None, null=True)
    queue = models.CharField(max_length=50, null=True, default=None)

    @property
    def local_storage_task_id(self):
        return self.storage_task_id or self.default_task_id

    def get_format(self) -> "Optional[List[str]]":
        if self and self.format:
            try:
                dataset_format = json.loads(self.format)
                return [i for i in dataset_format if i in SUPPORTED_FORMATS]
            except json.JSONDecodeError:
                pass
        return None

    def get_truth_format(self) -> "Optional[List[str]]":
        if self and self.truth_format:
            try:
                truth_format = json.loads(self.truth_format)
                return [i for i in truth_format if i in SUPPORTED_FORMATS]
            except json.JSONDecodeError:
                pass
        return None

    def get_file_listing(self) -> "Optional[List[str]]":
        if self and self.file_listing:
            try:
                return json.loads(self.file_listing)
            except json.JSONDecodeError:
                pass
        return None

    def get_trusted_evaluation(self) -> "Optional[Dict[str, Any]]":
        if self and self.evaluator and self.evaluator.trusted_evaluation:
            try:
                return json.loads(self.evaluator.trusted_evaluation)
            except json.JSONDecodeError:
                pass
        return None

    def get_format_configuration(self) -> "Optional[Dict[str, Any]]":
        if self and self.format_configuration:
            try:
                return json.loads(self.format_configuration)
            except json.JSONDecodeError:
                pass
        return None

    def get_truth_format_configuration(self) -> "Optional[Dict[str, Any]]":
        if self and self.truth_format_configuration:
            try:
                return json.loads(self.truth_format_configuration)
            except json.JSONDecodeError:
                pass
        return None

    def get_workflow_configuration(self) -> "Optional[Dict[str, Any]]":
        if self and self.workflow_configuration:
            try:
                return json.loads(self.workflow_configuration)
            except json.JSONDecodeError:
                pass
        return None


class TaskHasDataset(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE)
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE)
    is_test = models.BooleanField(default=True)

    class Meta:
        unique_together = (("task_id", "dataset_id"),)


class MirroredResource(models.Model):
    md5_sum = models.CharField(max_length=150, primary_key=True)
    md5_first_kilobyte = models.CharField(max_length=150)
    size = models.BigIntegerField()
    mirrors = models.CharField(max_length=500, null=True, default=None)

    def get_path_in_file_system(self):
        return Path(settings.TIRA_ROOT) / "data" / "mirrored-resources" / self.md5_sum


class DatasetHasMirroredResource(models.Model):
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE)
    mirrored_resource = models.ForeignKey(MirroredResource, on_delete=models.CASCADE)
    resource_type = models.CharField(max_length=15)
    subdirectory = models.TextField(default=None, null=True)
    rename_to = models.TextField(default=None, null=True)


class Software(models.Model):
    software_id = models.CharField(max_length=150)
    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE)
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True)
    count = models.CharField(max_length=150)
    command = models.TextField(default="")
    working_directory = models.TextField(default="")
    dataset = models.ForeignKey(Dataset, on_delete=models.SET_NULL, null=True)
    creation_date = models.CharField(max_length=150)
    last_edit_date = models.CharField(max_length=150)
    deleted = models.BooleanField(default=False)

    class Meta:
        unique_together = (("software_id", "vm", "task"),)


class Upload(models.Model):
    """
    - The dataset is only associated for compatibility with Software. It's probably always none.
    """

    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE)
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True)
    dataset = models.ForeignKey(Dataset, on_delete=models.SET_NULL, null=True)
    last_edit_date = models.CharField(max_length=150)
    display_name = models.TextField(default="default upload")
    description = models.TextField(default="description missing")
    paper_link = models.TextField(default="")
    deleted = models.BooleanField(default=False)
    rename_to = models.TextField(default=None, null=True)
    upload_metadata = models.TextField(default=None, null=True)

    def get_upload_metadata(self) -> "Optional[Dict[str, str]]":
        return normalize_upload_metadata(self.upload_metadata)


class AnonymousUploads(models.Model):
    uuid = models.CharField(max_length=150, primary_key=True)
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE)
    created = models.DateField(auto_now_add=True)
    has_metadata = models.BooleanField(default=False)
    metadata_git_repo = models.CharField(max_length=500, default=None, null=True)
    metadata_has_notebook = models.BooleanField(default=False)
    valid_formats = models.TextField(default=None, null=True)
    mirrored_resource = models.ForeignKey(MirroredResource, on_delete=models.RESTRICT, null=True, default=None)

    def get_path_in_file_system(self):
        return Path(settings.TIRA_ROOT) / "data" / "anonymous-uploads" / self.uuid

    def ir_metadata_record(self, metadata_record):
        from tira.check_format import lines_if_valid

        try:
            return {
                i["name"]: i["content"]
                for i in lines_if_valid(self.get_path_in_file_system() / metadata_record, "ir_metadata")
            }
        except Exception:
            return {}


class DockerSoftware(models.Model):
    class CacheBehaviour(models.TextChoices):
        DETERMINISTIC = "deterministic", "deterministic"
        NOT_DETERMINISTIC = "not-deterministic", "not-deterministic"

    docker_software_id = models.AutoField(primary_key=True)
    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE)
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True)
    input_docker_software = models.ForeignKey("self", on_delete=models.RESTRICT, null=True, default=None)
    input_upload = models.ForeignKey(Upload, on_delete=models.RESTRICT, null=True)
    command = models.TextField(default="")
    display_name = models.TextField(default="")
    user_image_name = models.TextField(default="")
    tira_image_name = models.TextField(default="")
    tira_image_workdir = models.TextField(default=None, null=True)
    deleted = models.BooleanField(default=False)
    description = models.TextField(default="")
    paper_link = models.TextField(default="")
    ir_re_ranker = models.BooleanField(default=False)
    ir_re_ranking_input = models.BooleanField(default=False)
    public_image_name = models.TextField(default=None, null=True)
    public_image_size = models.BigIntegerField(default=None, null=True)
    source_code_remotes = models.TextField(default=None, null=True)
    source_code_commit = models.TextField(default=None, null=True)
    source_code_active_branch = models.TextField(default=None, null=True)
    try_run_metadata = models.ForeignKey(AnonymousUploads, on_delete=models.RESTRICT, null=True, default=None)
    workflow_configuration = models.TextField(default=None, null=True)
    forward_environment_variable = models.TextField(default=None, null=True)
    allow_network_access_on_request = models.BooleanField(default=False)
    cache_behaviour = models.CharField(
        max_length=17,
        default=None,
        null=True,
        choices=CacheBehaviour.choices,
    )
    mount_config = models.TextField(default=None, null=True)
    metadata = models.TextField(default=None, null=True)

    def get_metadata(self) -> "Optional[Dict[str, str]]":
        return normalize_upload_metadata(self.metadata)

    def is_released_for_users(self) -> bool:
        """Users may run software that a human approved (code and execution review), or that has an automatic review
        without concerns. A human rejection always blocks the release."""
        approved = DockerSoftwareReview.Status.APPROVED
        rejected = DockerSoftwareReview.Status.REJECTED
        review = getattr(self, "review", None)  # uses select_related when available
        if review is not None:
            if rejected in (review.code_review, review.execution_review):
                return False
            if review.code_review == approved and review.execution_review == approved:
                return True
        no_concerns = DockerSoftwareAutomaticReview.Verdict.NO_CONCERNS
        return any(r.verdict == no_concerns for r in self.automatic_reviews.all())  # uses prefetch_related

    @classmethod
    def normalize_cache_behaviour(cls, cache_behaviour: Optional[str]) -> Optional[str]:
        if cache_behaviour in (None, ""):
            return None

        if cache_behaviour not in cls.CacheBehaviour.values:
            allowed = ", ".join(cls.CacheBehaviour.values)
            raise ValueError(f"Invalid cache_behaviour '{cache_behaviour}'. Allowed values are: {allowed}.")

        return cache_behaviour

    def save(self, *args, **kwargs):
        self.cache_behaviour = self.normalize_cache_behaviour(self.cache_behaviour)
        return super().save(*args, **kwargs)

    def get_workflow_configuration(self) -> Optional[Any]:
        if not self.workflow_configuration:
            return None
        try:
            return json.loads(self.workflow_configuration)
        except json.JSONDecodeError:
            return None

    def get_mount_config(self) -> Optional[Any]:
        if not self.mount_config:
            return None
        try:
            return json.loads(self.mount_config)
        except json.JSONDecodeError:
            return None

    def get_forward_environment_variable(self) -> Optional[Any]:
        if not self.forward_environment_variable:
            return None
        try:
            return json.loads(self.forward_environment_variable)
        except json.JSONDecodeError:
            return None


class DockerSoftwareHasAdditionalInput(models.Model):
    position = models.AutoField(primary_key=True)
    docker_software = models.ForeignKey(DockerSoftware, on_delete=models.CASCADE, related_name="+")
    input_docker_software = models.ForeignKey(
        DockerSoftware, on_delete=models.CASCADE, default=None, null=True, related_name="+"
    )
    input_upload = models.ForeignKey(Upload, on_delete=models.RESTRICT, default=None, null=True)


class DiscourseTokenForUser(models.Model):
    vm_id = models.OneToOneField(VirtualMachine, on_delete=models.CASCADE, primary_key=True)
    token = models.CharField(max_length=250)


class SoftwareSubmissionGitRepository(models.Model):
    repository_url = models.CharField(max_length=500, primary_key=True)
    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE)
    reference_repository_url = models.CharField(max_length=500)
    external_owner = models.CharField(max_length=100)
    docker_registry_token = models.CharField(max_length=100)
    docker_registry_user = models.CharField(max_length=100, default=None)
    tira_client_token = models.CharField(max_length=100)
    tira_client_user = models.CharField(max_length=100, null=True, default=None)
    tira_client_description = models.CharField(max_length=100, null=True, default=None)
    confirmed = models.BooleanField(null=False, default=False)


class LinkToSoftwareSubmissionGitRepository(models.Model):
    docker_software = models.ForeignKey(DockerSoftware, on_delete=models.CASCADE)
    software_submission_git_repository = models.ForeignKey(SoftwareSubmissionGitRepository, on_delete=models.RESTRICT)
    commit_hash = models.CharField(max_length=100)
    link_to_file = models.CharField(max_length=500)
    build_environment = models.TextField(default=None, null=True)


class SoftwareClone(models.Model):
    """
    - This allows to import/export existing software to other tasks.
    """

    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE)
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True)
    docker_software = models.ForeignKey(DockerSoftware, on_delete=models.CASCADE, default=None, null=True)
    upload = models.ForeignKey(Upload, on_delete=models.CASCADE, default=None, null=True)


class HuggingFaceModelsOfSoftware(models.Model):
    """
    - The Huggingface models to mount into some software.
    """

    docker_software = models.ForeignKey(DockerSoftware, on_delete=models.CASCADE, default=None, null=True)
    hf_home = models.CharField(max_length=250, default="")
    mount_hf_model = models.TextField(default="")
    models_scan = models.TextField(default="")


class Run(models.Model):
    run_id = models.CharField(max_length=150, primary_key=True)
    software = models.ForeignKey(Software, on_delete=models.CASCADE, null=True)
    evaluator = models.ForeignKey(Evaluator, on_delete=models.SET_NULL, null=True)
    upload = models.ForeignKey(Upload, on_delete=models.CASCADE, null=True)
    docker_software = models.ForeignKey(DockerSoftware, on_delete=models.CASCADE, null=True)
    input_dataset = models.ForeignKey(Dataset, on_delete=models.SET_NULL, null=True)
    input_run = models.ForeignKey("self", on_delete=models.CASCADE, null=True)
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True)
    downloadable = models.BooleanField(default=False)
    deleted = models.BooleanField(default=False)
    access_token = models.CharField(max_length=150, default="")
    valid_formats = models.TextField(default=None, null=True)
    dynamic_mounts = models.TextField(default=None, null=True)
    from_upload = models.ForeignKey(AnonymousUploads, on_delete=models.RESTRICT, null=True, default=None)
    mirrored_resource = models.ForeignKey(MirroredResource, on_delete=models.RESTRICT, null=True, default=None)

    def get_path_in_file_system(self):
        vm_id = None
        if self.software:
            vm_id = self.software.vm.vm_id
        elif self.docker_software:
            vm_id = self.docker_software.vm.vm_id
        elif self.upload:
            vm_id = self.upload.vm.vm_id
        else:
            raise ValueError("fooo")

        return (
            Path(settings.TIRA_ROOT) / "data" / "runs" / self.input_dataset.dataset_id / vm_id / self.run_id / "output"
        )

    def ir_metadata_record(self, metadata_record):
        from tira.check_format import lines_if_valid

        try:
            return {
                i["name"]: i["content"]
                for i in lines_if_valid(self.get_path_in_file_system() / metadata_record, "ir_metadata")
            }
        except Exception:
            return {}


class Registration(models.Model):
    team_name = models.CharField(primary_key=True, max_length=50, default=None)
    initial_owner = models.CharField(max_length=50, default=None)
    team_members = models.CharField(max_length=500, null=True, default=None)
    registered_on_task = models.ForeignKey(Task, on_delete=models.RESTRICT, null=True, default=None)
    name = models.CharField(max_length=150, null=True, default=None)
    display_name = models.CharField(max_length=150, null=True, default=None)  # changeable; team_name is the id
    email = models.CharField(max_length=150, null=True, default=None)
    affiliation = models.CharField(max_length=150, null=True, default=None)
    country = models.CharField(max_length=150, null=True, default=None)
    employment = models.CharField(max_length=150, null=True, default=None)  # student, researcher, etc.
    participates_for = models.CharField(max_length=150, null=True, default=None)  # course, thesis, research, etc.
    instructor_name = models.CharField(max_length=150, null=True, default=None)
    instructor_email = models.CharField(max_length=150, null=True, default=None)
    questions = models.CharField(max_length=500, null=True, default=None)
    created = models.DateField(auto_now_add=True)
    last_modified = models.DateField(auto_now=True)


class SoftwareHasInputRun(models.Model):
    software = models.OneToOneField(Software, on_delete=models.CASCADE)
    input_run = models.ForeignKey(Run, on_delete=models.SET_NULL, null=True)


class Evaluation(models.Model):
    measure_key = models.CharField(max_length=150)
    measure_value = models.CharField(max_length=150)
    evaluator = models.ForeignKey(Evaluator, on_delete=models.SET_NULL, null=True)
    run = models.ForeignKey(Run, on_delete=models.CASCADE)


class Review(models.Model):
    run = models.OneToOneField(Run, on_delete=models.CASCADE)
    reviewer_id = models.CharField(max_length=150)
    review_date = models.CharField(max_length=150)
    no_errors = models.BooleanField(default=True)
    missing_output = models.BooleanField(default=False)
    extraneous_output = models.BooleanField(default=False)
    invalid_output = models.BooleanField(default=False)
    has_error_output = models.BooleanField(default=False)
    other_errors = models.BooleanField(default=False)
    comment = models.TextField(default="")
    has_errors = models.BooleanField(default=False)
    has_warnings = models.BooleanField(default=False)
    has_no_errors = models.BooleanField(default=False)
    published = models.BooleanField(default=False)
    blinded = models.BooleanField(default=True)


class DockerSoftwareReview(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "pending"
        APPROVED = "approved", "approved"
        REJECTED = "rejected", "rejected"

    docker_software = models.OneToOneField(DockerSoftware, on_delete=models.CASCADE, related_name="review")
    reviewer_id = models.CharField(max_length=150)
    review_date = models.CharField(max_length=150)
    code_review = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    execution_review = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    comment = models.TextField(default="")


class DockerSoftwareAutomaticReview(models.Model):
    """An automatic (e.g., LLM-agent) review of a docker software. A software can have many of them.
    The complete review is a zip on disk (TIRA_ROOT/data/software-reviews/<software id>/<id>.zip)."""

    class Verdict(models.TextChoices):
        NO_CONCERNS = "no_concerns", "no_concerns"
        NEEDS_HUMAN_REVIEW = "needs_human_review", "needs_human_review"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    docker_software = models.ForeignKey(DockerSoftware, on_delete=models.CASCADE, related_name="automatic_reviews")
    title = models.CharField(max_length=200)
    verdict = models.CharField(max_length=20, choices=Verdict.choices)
    comment = models.TextField(default="")
    details = models.JSONField(default=dict)
    uploader_id = models.CharField(max_length=150)
    review_date = models.CharField(max_length=150)
    archive_path = models.CharField(max_length=500, default="")


class BackendProcess(models.Model):
    id = models.AutoField(primary_key=True)
    title = models.TextField(default="")
    cmd = models.TextField(default="")
    last_contact = models.TextField(default="")
    exit_code = models.IntegerField(default=None, null=True)
    task = models.ForeignKey(Task, on_delete=models.CASCADE, null=True, default=None)
    vm = models.ForeignKey(VirtualMachine, on_delete=models.CASCADE, null=True, default=None)
    stdout = models.TextField(default="")


class RunningProcesses(models.Model):
    uuid = models.CharField(max_length=150, primary_key=True)
    task = models.TextField(default="")
    vm_id = models.TextField(default="")
    dataset_id = models.TextField(default="")
    details = models.TextField(default="")
    killing = models.BooleanField(default=False)
    celery_id = models.CharField(max_length=150, null=True, default=None)
