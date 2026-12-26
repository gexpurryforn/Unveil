from django.urls import path

from . import views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("", views.dashboard, name="dashboard"),
    path("brokers/", views.broker_list, name="broker-list"),
    path("brokers/<slug:slug>/", views.broker_detail, name="broker-detail"),
]
