from django.urls import path
from rest_framework.routers import SimpleRouter

from .datasets import DatasetView
from .organizations import OrganizationView
from .tasks import TaskView
from .user import UserView

router = SimpleRouter(trailing_slash=False)
router.register("datasets", DatasetView)
router.register("organizations", OrganizationView)
router.register("tasks", TaskView)

urlpatterns = [
    *router.urls,
    path("user", UserView.as_view({"get": "retrieve"})),
]
