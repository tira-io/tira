from django.urls import include, path

urlpatterns = [
    path("v1/", include("tira_api.v1")),
]
