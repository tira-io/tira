from django.urls import path
from rest_framework.routers import SimpleRouter

from .datasets import DatasetView
from .evaluations import EvaluationView
from .organizations import OrganizationView
from .runs import RunView
from .submissions import SubmissionView
from .tasks import TaskView
from .tokens import TokenView
from .user import UserView

task = "tasks/(?P<task>[^/]+)"
submission = f"{task}/submissions/(?P<submission>(?:upload|docker|software)-[0-9]+)"

router = SimpleRouter(trailing_slash=False)
router.register("datasets", DatasetView)
router.register("organizations", OrganizationView)
router.register("tasks", TaskView)
router.register(f"{task}/evaluations", EvaluationView, basename="evaluation")
router.register(f"{task}/runs", RunView)
router.register(f"{task}/submissions", SubmissionView)
router.register(f"{submission}/evaluations", EvaluationView, basename="submission-evaluation")
router.register(f"{submission}/runs", RunView, basename="submission-run")
router.register("tokens", TokenView)

urlpatterns = [
    *router.urls,
    path("user", UserView.as_view({"get": "retrieve"})),
]
