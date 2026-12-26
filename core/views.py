from urllib.parse import urlparse

from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.generic import CreateView

from .audit import record_event
from .lifecycle import STATES
from .models import Broker, Exposure, RemovalRequest, profiles_for


def healthz(request):
    return HttpResponse("ok")


def _safe_url(url):
    """Render-link guard: only http/https URLs with a host become hrefs."""
    parsed = urlparse(url or "")
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return url
    return ""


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
    context = {
        "broker": broker,
        "opt_out_url_safe": _safe_url(broker.opt_out_url),
        "source_url_safe": _safe_url(broker.source_url),
    }
    return render(request, "core/broker_detail.html", context)


class SignupForm(UserCreationForm):
    def clean_username(self):
        # Accounts are stored lowercase so login casing cannot create
        # look-alike duplicate accounts ("Alice" vs "alice").
        return self.cleaned_data["username"].strip().lower()


class SignupView(UserPassesTestMixin, CreateView):
    form_class = SignupForm
    template_name = "registration/signup.html"
    success_url = reverse_lazy("dashboard")
    login_url = "/"

    def test_func(self):
        return not self.request.user.is_authenticated

    def form_valid(self, form):
        response = super().form_valid(form)
        login(self.request, self.object)
        return response


@login_required
def delete_account(request):
    if request.method == "POST":
        if request.user.check_password(request.POST.get("password", "")):
            user = request.user
            record_event(user, "account.delete", "User", user.pk, {})
            user.delete()
            logout(request)
            return redirect("signup")
    return render(request, "core/account_delete.html")
