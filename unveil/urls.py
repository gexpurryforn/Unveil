from django.contrib import admin
from django.urls import include, path

from core.views import SignupView, delete_account

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/signup/", SignupView.as_view(), name="signup"),
    path("accounts/delete/", delete_account, name="account-delete"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("core.urls")),
]
