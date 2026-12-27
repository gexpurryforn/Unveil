from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from core.views import SignupView, delete_account

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "favicon.ico",
        RedirectView.as_view(url="/static/core/favicon.svg", permanent=False),
    ),
    path("accounts/signup/", SignupView.as_view(), name="signup"),
    path("accounts/delete/", delete_account, name="account-delete"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("core.urls")),
]
