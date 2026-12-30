from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from core.auth_views import (
    RateLimitedLoginView,
    RateLimitedPasswordChangeView,
    RateLimitedPasswordResetConfirmView,
    RateLimitedPasswordResetView,
)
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
    # (logout, reset done, ...) come from the include and keep their
    # default behavior and names. The two wrapped views below reuse the
    # stock URL names so {% url %} resolution and redirects are unchanged.
    path("accounts/login/", RateLimitedLoginView.as_view(), name="login"),
    path(
        "accounts/password_reset/",
        RateLimitedPasswordResetView.as_view(),
        name="password_reset",
    ),
    path(
        "accounts/password_change/",
        RateLimitedPasswordChangeView.as_view(),
        name="password_change",
    ),
    path(
        # Stock django.contrib.auth URL (reset/<uidb64>/<token>/): the
        # wrapped confirm view must sit at the real path to intercept it.
        "accounts/reset/<uidb64>/<token>/",
        RateLimitedPasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("core.urls")),
]
