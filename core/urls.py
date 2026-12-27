from django.urls import path

from . import views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("", views.dashboard, name="dashboard"),
    path("brokers/", views.broker_list, name="broker-list"),
    path("brokers/<slug:slug>/", views.broker_detail, name="broker-detail"),
    path("discovery/scan/", views.scan_list, name="discovery-scan-list"),
    path(
        "discovery/scan/<int:pk>/",
        views.scan_detail,
        name="discovery-scan-detail",
    ),
    path(
        "discovery/finding/<int:pk>/dismiss/",
        views.finding_dismiss,
        name="discovery-finding-dismiss",
    ),
]
