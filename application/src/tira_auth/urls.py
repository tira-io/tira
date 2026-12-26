from django.urls import path

from . import views

app_name = "tira_auth"

urlpatterns = [
    path("token", views.TokenView.as_view(), name="token"),
    path("<slug:provider_name>/login", views.login, name="login"),
    path("<slug:provider_name>/callback", views.callback, name="callback"),
    path("<slug:provider_name>/webhook", views.webhook, name="webhook"),
]
