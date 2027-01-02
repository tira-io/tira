from django.urls import path
from rest_framework.routers import SimpleRouter

from .datasets import DatasetView
from .organizations import OrganizationView
from .registrations import RegistrationView
from .tasks import TaskView
from .tokens import TokenView
from .user import UserView

router = SimpleRouter(trailing_slash=False)
router.register("datasets", DatasetView)
router.register("organizations", OrganizationView)
router.register("registrations", RegistrationView)
router.register("tasks", TaskView)
router.register("tokens", TokenView)

urlpatterns = [
    *router.urls,
    path("user", UserView.as_view({"get": "retrieve"})),
]
