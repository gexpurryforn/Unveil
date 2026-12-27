import json

from urllib.parse import urlparse

from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.http import require_http_methods
from django.views.generic import CreateView

from .audit import record_event
from .discovery.engine import DiscoveryEngine
from .lifecycle import STATES
from .models import Broker, DiscoveryFinding, DiscoveryScan, Exposure, RemovalRequest, profiles_for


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


@login_required
@require_http_methods(["POST"])
def scan_list(request):
    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    identifier_type = body.get("identifier_type", "").strip()
    identifier_value = body.get("identifier_value", "").strip()
    if not identifier_type or not identifier_value:
        return JsonResponse({"error": "identifier_type and identifier_value required"}, status=400)
    scan = DiscoveryEngine.run(request.user, identifier_type, identifier_value)
    return JsonResponse(
        {
            "id": scan.pk,
            "identifier_type": scan.identifier_type,
            "status": scan.status,
            "source_count": scan.source_count,
            "finding_count": scan.finding_count,
            "started_at": scan.started_at.isoformat(),
        },
        status=201,
    )


@login_required
@require_http_methods(["GET"])
def scan_detail(request, pk):
    scan = get_object_or_404(DiscoveryScan, pk=pk, user=request.user)
    findings = [
        {
            "id": f.pk,
            "source": f.source,
            "source_type": f.source_type,
            "identifier_matched": f.identifier_matched,
            "match_value": f.match_value,
            "confidence": f.confidence,
            "evidence": f.evidence,
            "source_url": f.source_url,
            "found_at": f.found_at.isoformat(),
            "dismissed": f.dismissed,
            "dismissed_reason": f.dismissed_reason,
        }
        for f in scan.findings.all()
    ]
    return JsonResponse(
        {
            "id": scan.pk,
            "identifier_type": scan.identifier_type,
            "status": scan.status,
            "source_count": scan.source_count,
            "finding_count": scan.finding_count,
            "started_at": scan.started_at.isoformat(),
            "finished_at": scan.finished_at.isoformat() if scan.finished_at else None,
            "findings": findings,
        }
    )


@login_required
@require_http_methods(["POST"])
def finding_dismiss(request, pk):
    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    finding = get_object_or_404(DiscoveryFinding, pk=pk, scan__user=request.user)
    finding.dismissed = True
    finding.dismissed_reason = (body.get("reason") or "").strip()
    finding.save()
    return JsonResponse({"id": finding.pk, "dismissed": finding.dismissed})
