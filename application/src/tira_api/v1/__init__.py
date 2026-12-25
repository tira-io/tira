from rest_framework.routers import SimpleRouter

from .organizations import OrganizationView

router = SimpleRouter(trailing_slash=False)
router.register("organizations", OrganizationView)

urlpatterns = router.urls
