from django.urls import include, path

urlpatterns = [
    path("", include("tira_api.serverinfo")),
    path("api/v1/", include("tira_api.v1")),
]
