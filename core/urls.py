from django.urls import path

from . import mailbox_views
from . import views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("", views.landing_page, name="landing"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("profiles/", views.profile_list, name="profile-list"),
    path("profiles/create/", views.profile_create, name="profile-create"),
    path("profiles/<int:pk>/", views.profile_detail, name="profile-detail"),
    path("profiles/<int:pk>/edit/", views.profile_update, name="profile-update"),
    path("profiles/<int:pk>/delete/", views.profile_delete, name="profile-delete"),
    path("brokers/", views.broker_list, name="broker-list"),
    path("brokers/<slug:slug>/", views.broker_detail, name="broker-detail"),
    path("discovery/scan/new/", views.scan_form, name="discovery-scan-form"),
    path("discovery/scan/create/", views.scan_create, name="discovery-scan-create"),
    path(
        "discovery/scan/",
        views.scan_list,
        name="discovery-scan-list",
    ),
    path(
        "discovery/scan/<int:pk>/",
        views.scan_detail,
        name="discovery-scan-detail",
    ),
    path(
        "discovery/scan/<int:pk>/view/",
        views.scan_detail_html,
        name="discovery-scan-detail-html",
    ),
    path(
        "discovery/finding/<int:pk>/dismiss/",
        views.finding_dismiss,
        name="discovery-finding-dismiss",
    ),
    path("removal-requests/", views.removal_request_list, name="removal-request-list"),
    path(
        "removal-requests/create/",
        views.removal_request_create,
        name="removal-request-create",
    ),
    path(
        "removal-requests/<int:pk>/",
        views.removal_request_detail,
        name="removal-request-detail",
    ),
    path(
        "removal-requests/<int:pk>/authorize/",
        views.removal_request_authorize,
        name="removal-request-authorize",
    ),
    path("settings/", views.settings, name="settings"),
    # Mailbox connections (M8). OAuth consent routes are appended in
    # Task 10; the template only links them when the deployment has
    # provider client credentials configured.
    path("mailbox/", mailbox_views.mailbox, name="mailbox"),
    path("mailbox/connect/", mailbox_views.mailbox_connect, name="mailbox-connect"),
    path(
        "mailbox/<int:pk>/disconnect/",
        mailbox_views.mailbox_disconnect,
        name="mailbox-disconnect",
    ),
    # OAuth consent flow (M8 Task 10). Start is POST-only on purpose: the
    # mailbox address must never ride in a URL.
    path(
        "mailbox/oauth/<slug:slug>/start/",
        mailbox_views.mailbox_oauth_start,
        name="mailbox-oauth-start",
    ),
    path(
        "mailbox/oauth/<slug:slug>/callback/",
        mailbox_views.mailbox_oauth_callback,
        name="mailbox-oauth-callback",
    ),
]
