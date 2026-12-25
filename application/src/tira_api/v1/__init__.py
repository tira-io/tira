from django.urls import path
from rest_framework.routers import SimpleRouter

from .organizations import OrganizationView
from .user import UserView

router = SimpleRouter(trailing_slash=False)
router.register("organizations", OrganizationView)

urlpatterns = [
    *router.urls,
    path("user", UserView.as_view({"get": "retrieve"})),
]
