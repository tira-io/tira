from uuid import uuid4

from django.db import transaction

from .model import Run, RunningProcesses


def enqueue_evaluation(run: Run) -> None:
    """Asks a worker for the scores of a run. The worker sends them to `upload_response` when it is done."""
    from tira_worker import evaluate  # fails without the configuration of the worker, but TIRA must still start

    dataset = run.input_dataset
    if dataset.evaluator is None:
        return
    id = str(uuid4())
    with transaction.atomic():  # no job remains if the worker cannot be reached
        RunningProcesses.objects.create(
            uuid=id, celery_id=id, task=run.task_id, vm_id=run.team_id, dataset_id=dataset.pk
        )
        evaluate.apply_async(
            args=[run.pk, dataset.pk, dataset.evaluator_id, run.task_id, run.team_id, id],
            task_id=id,
            queue=dataset.queue or "evaluator",
        )
