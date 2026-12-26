from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse_lazy
from django.views.generic import CreateView

from .lifecycle import STATES
from .models import Broker, Exposure, RemovalRequest, profiles_for


def healthz(request):
    return HttpResponse("ok")


@login_required
def dashboard(request):
    state_counts = {state: 0 for state in STATES}
    rows = (
        RemovalRequest.objects.filter(profile__owner=request.user)
        .values("state")
        .annotate(n=Count("id"))
    )
    for row in rows:
        state_counts[row["state"]] = row["n"]
    context = {
        "state_counts": state_counts,
        "profiles_count": profiles_for(request.user).count(),
        "exposures_count": Exposure.objects.filter(
            profile__owner=request.user
        ).count(),
        "requests_total": sum(state_counts.values()),
    }
    return render(request, "core/dashboard.html", context)


@login_required
def broker_list(request):
    brokers = Broker.objects.order_by("name")
    query = request.GET.get("q", "").strip()
    if query:
        brokers = brokers.filter(
            Q(name__icontains=query) | Q(slug__icontains=query)
        )
    category = request.GET.get("category", "").strip()
    if category:
        brokers = brokers.filter(category=category)
    return render(
        request,
        "core/broker_list.html",
        {"brokers": brokers, "query": query, "category": category},
    )


@login_required
def broker_detail(request, slug):
    broker = get_object_or_404(Broker, slug=slug)
    return render(request, "core/broker_detail.html", {"broker": broker})


class SignupView(CreateView):
    form_class = UserCreationForm
    template_name = "registration/signup.html"
    success_url = reverse_lazy("dashboard")

    def form_valid(self, form):
        response = super().form_valid(form)
        login(self.request, self.object)
        return response
