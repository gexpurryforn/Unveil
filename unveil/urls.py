from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from core.auth_views import RateLimitedLoginView, RateLimitedPasswordResetView
from core.views import SignupView, delete_account

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "favicon.ico",
        RedirectView.as_view(url="/static/core/favicon.svg", permanent=False),
    ),
    path("accounts/signup/", SignupView.as_view(), name="signup"),
    path("accounts/delete/", delete_account, name="account-delete"),
    # Rate-limited auth views. Listed before the django.contrib.auth.urls
    # include so they take precedence by URL; the remaining stock views
    # (logout, password change, reset confirm/done, ...) come from the
    # include and keep their default behavior and names.
    path("accounts/login/", RateLimitedLoginView.as_view(), name="login"),
    path(
        "accounts/password_reset/",
        RateLimitedPasswordResetView.as_view(),
        name="password_reset",
    ),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("core.urls")),
]
