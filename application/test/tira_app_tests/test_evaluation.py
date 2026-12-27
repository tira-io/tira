from unittest.mock import Mock, patch

from django.test import TestCase

from tira_app.evaluation import enqueue_evaluation
from tira_app.model import Dataset, Evaluator, Organizer, Run, RunningProcesses, Task, Upload, VirtualMachine


class TestEnqueueEvaluation(TestCase):
    def setUp(self):
        self.worker = Mock()
        self.enterContext(patch.dict("sys.modules", tira_worker=self.worker))
        task = Task.objects.create(task_id="touche", organizer=Organizer.objects.create(organizer_id="webis"))
        evaluator = Evaluator.objects.create(evaluator_id="eval")
        self.dataset = Dataset.objects.create(dataset_id="args", default_task=task, evaluator=evaluator)
        upload = Upload.objects.create(vm=VirtualMachine.objects.create(vm_id="ours"), task=task)
        self.submitted = Run.objects.create(run_id="my-run", upload=upload, input_dataset=self.dataset, task=task)

    def test_sends_a_job_to_a_worker(self):
        enqueue_evaluation(self.submitted)

        job = RunningProcesses.objects.get()
        self.assertEqual(("touche", "ours", "args"), (job.task, job.vm_id, job.dataset_id))
        self.assertEqual(job.uuid, job.celery_id)  # used to stop the job
        self.worker.evaluate.apply_async.assert_called_once_with(
            args=["my-run", "args", "eval", "touche", "ours", job.uuid], task_id=job.uuid, queue="evaluator"
        )

    def test_a_dataset_can_have_its_own_queue(self):
        self.dataset.queue = "gpu"
        enqueue_evaluation(self.submitted)
        self.assertEqual("gpu", self.worker.evaluate.apply_async.call_args.kwargs["queue"])

    def test_no_job_remains_if_no_worker_can_be_reached(self):
        self.worker.evaluate.apply_async.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            enqueue_evaluation(self.submitted)
        self.assertFalse(RunningProcesses.objects.exists())

    def test_not_every_dataset_has_an_evaluator(self):
        self.dataset.evaluator = None
        enqueue_evaluation(self.submitted)
        self.worker.evaluate.apply_async.assert_not_called()
