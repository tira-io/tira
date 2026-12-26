import math

from django.db.models import Q, QuerySet
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import SerializerMethodField
from typing_extensions import override

from tira_app.model import Run

from .._common.permissions import get_teams
from .datasets import DatasetSerializer
from .runs import RunSerializer, RunView


class EvaluationSerializer(RunSerializer):
    """Shows the team and system whose run was evaluated. The access is independent of the access of that run."""

    measures = SerializerMethodField()
    run = ResourceRelatedField(source="input_run", read_only=True)

    included_serializers = {"dataset": DatasetSerializer, "run": RunSerializer}

    class Meta:
        model = Run
        resource_name = "evaluations"
        fields = ["id", "team", "system", "access", "measures", "dataset", "run"]

    @override
    def get_system(self, evaluation: Run) -> str:
        return super().get_system(evaluation.input_run)

    def get_measures(self, evaluation: Run) -> dict[str, float | str]:
        return {score.measure_key: _to_number(score.measure_value) for score in evaluation.evaluation_set.all()}


def _to_number(value: str) -> float | str:
    """Scores are stored as text. Some are not a number or `nan`, which does not exist in JSON. They remain text."""
    try:
        number = float(value)
    except ValueError:
        return value
    return number if math.isfinite(number) else value


class EvaluationView(RunView):
    """The scores of runs. The public ones are the leaderboard. Evaluations are stored as runs with an `input_run`."""

    queryset = (
        Run.objects.filter(deleted=False, input_dataset__is_deprecated=False, input_run__deleted=False)
        .filter(upload=None, docker_software=None, software=None)
        .exclude(input_run__upload=None, input_run__docker_software=None, input_run__software=None)  # unknown runs
        .select_related("input_run__upload", "input_run__docker_software", "input_run__software", "input_run__review")
        .select_related("review", "input_dataset__default_task")
        .prefetch_related("evaluation_set")
        .order_by("pk")
    )
    serializer_class = EvaluationSerializer
    http_method_names = ["get", "head", "options"]
    path_to_run = "input_run__"

    @override
    def _visible_to_non_organizers(self, evaluations: QuerySet) -> QuerySet:
        # Unlike a run, an evaluation that is only for organizers is hidden from its own team: its scores are the secret
        teams = get_teams(self.request.user)
        is_own = (
            Q(input_run__upload__vm__in=teams)
            | Q(input_run__docker_software__vm__in=teams)
            | Q(input_run__software__vm__in=teams)
        )
        return evaluations.filter(
            is_own | Q(review__published=True),
            review__blinded=False,
            input_dataset__is_visible_to_participants=True,
        )
