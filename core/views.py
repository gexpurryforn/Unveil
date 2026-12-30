import json

from urllib.parse import urlparse

from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.generic import CreateView

from .audit import record_event
from .discovery.engine import DiscoveryEngine
from .letters import DEFAULT_DISCLOSURE_FIELDS
from .lifecycle import STATES, transition
from .models import (
    Broker,
    DiscoveryFinding,
    DiscoveryScan,
    Exposure,
    IdentityProfile,
    InboundMessage,
    Jurisdiction,
    RemovalRequest,
    ScheduledJob,
    profiles_for,
    requests_for,
)
from .rate_limit import (
    _limited_response,
    check_job_limits,
    check_rate_limit,
    get_account_delete_limit,
    get_removal_request_limit,
    get_scan_limit,
    get_signup_limit,
    get_submission_limit,
    rate_limit_view,
)
from .session_security import delete_user_sessions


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
    labels = dict(RemovalRequest.STATE_CHOICES)
    state_rows = [
        (labels.get(state, state), count)
        for state, count in state_counts.items()
        if count
    ]
    context = {
        "state_counts": state_counts,
        "state_rows": state_rows,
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
    page_obj = Paginator(brokers, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "core/broker_list.html",
        {
            "brokers": page_obj,
            "page_obj": page_obj,
            "query": query,
            "category": category,
        },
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

    def post(self, request, *args, **kwargs):
        # Per-IP limit on account-creation attempts (anonymous abuse).
        # Applied before form validation so bot floods are rejected before
        # any database write. The 429 response is identical regardless of
        # submission content, leaking nothing about account state.
        config = get_signup_limit()
        result = check_rate_limit(request, config)
        if not result.allowed:
            return _limited_response(config, result)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        login(self.request, self.object)
        return response


@login_required
@rate_limit_view(get_account_delete_limit)
def delete_account(request):
    if request.method == "POST":
        if request.user.check_password(request.POST.get("password", "")):
            user = request.user
            record_event(user, "account.delete", "User", user.pk, {})
            # M9 (V-4): remove the user's inbound messages BEFORE the
            # cascade — both FKs are SET_NULL, so without this the
            # classification/snippet rows would survive forever as orphans
            # (snippets can carry PII beyond the email/phone redaction).
            # User-scoped: other users' and legacy operator-path messages
            # (both FKs NULL) are never matched.
            InboundMessage.objects.filter(
                Q(mailbox_connection__user=user)
                | Q(removal_request__profile__owner=user)
            ).delete()
            # M9 (V-8): actively remove the user's session rows BEFORE the
            # cascade — no residual session data referencing a deleted user
            # may survive (anonymous sessions are never matched). The
            # subsequent logout() flush is then a no-op on the removed row.
            delete_user_sessions(user)
            user.delete()
            logout(request)
            return redirect("signup")
    return render(request, "core/account_delete.html")


@login_required
@rate_limit_view(get_scan_limit)
def scan_list(request):
    if request.method == "GET":
        return render(request, "core/scan_form.html")
    # Support both JSON API and HTML form submission
    if request.content_type == "application/json":
        try:
            body = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        is_json = True
    else:
        body = request.POST
        is_json = False
    identifier_type = body.get("identifier_type", "").strip()
    identifier_value = body.get("identifier_value", "").strip()
    if not identifier_type or not identifier_value:
        if is_json:
            return JsonResponse(
                {"error": "identifier_type and identifier_value required"},
                status=400,
            )
        return render(
            request,
            "core/scan_form.html",
            {"error": "Identifier type and value are required"},
        )
    scan = DiscoveryEngine.run(request.user, identifier_type, identifier_value)
    if is_json:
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
    return redirect("discovery-scan-detail-html", pk=scan.pk)


@login_required
@require_http_methods(["GET"])
def scan_detail(request, pk):
    scan = get_object_or_404(DiscoveryScan, pk=pk, user=request.user)
    # M9 V-1: findings no longer carry the plaintext identifier (the
    # column was removed); the API keeps the `identifier_matched` key,
    # sourced once from the scan's encrypted value. Pre-M5 hash-only
    # scans have no recoverable value — reported as "" honestly.
    try:
        scan_identifier = scan.get_identifier_value()
    except Exception:
        scan_identifier = ""
    findings = [
        {
            "id": f.pk,
            "source": f.source,
            "source_type": f.source_type,
            "identifier_matched": scan_identifier,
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
    if request.content_type == "application/json":
        try:
            body = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        reason = (body.get("reason") or "").strip()
    else:
        reason = (request.POST.get("reason") or "").strip()
    finding = get_object_or_404(DiscoveryFinding, pk=pk, scan__user=request.user)
    finding.dismissed = True
    finding.dismissed_reason = reason
    finding.save()
    if request.content_type == "application/json":
        return JsonResponse({"id": finding.pk, "dismissed": finding.dismissed})
    return redirect("discovery-scan-detail-html", pk=finding.scan.pk)


# ---------------------------------------------------------------------------
# Public landing page
# ---------------------------------------------------------------------------


def landing_page(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "core/landing.html")


# ---------------------------------------------------------------------------
# Identity profiles
# ---------------------------------------------------------------------------


@login_required
def profile_list(request):
    profiles = profiles_for(request.user)
    return render(request, "core/profile_list.html", {"profiles": profiles})


@login_required
def profile_create(request):
    if request.method == "POST":
        payload = {}
        label = request.POST.get("label", "").strip()
        for field in ("legal_name", "emails", "phones", "addresses", "date_of_birth"):
            value = request.POST.get(field, "").strip()
            if value:
                if field in ("emails", "phones", "addresses"):
                    payload[field] = [v.strip() for v in value.split(",") if v.strip()]
                else:
                    payload[field] = value
        profile = IdentityProfile.objects.create(
            owner=request.user, label=label or "Identity profile"
        )
        profile.set_payload(payload)
        profile.save()
        return redirect("profile-detail", pk=profile.pk)
    return render(request, "core/profile_form.html")


@login_required
def profile_detail(request, pk):
    profile = get_object_or_404(IdentityProfile, pk=pk, owner=request.user)
    payload = profile.get_payload()
    return render(
        request, "core/profile_detail.html", {"profile": profile, "payload": payload}
    )


@login_required
def profile_update(request, pk):
    profile = get_object_or_404(IdentityProfile, pk=pk, owner=request.user)
    if request.method == "POST":
        payload = {}
        label = request.POST.get("label", "").strip()
        for field in ("legal_name", "emails", "phones", "addresses", "date_of_birth"):
            value = request.POST.get(field, "").strip()
            if value:
                if field in ("emails", "phones", "addresses"):
                    payload[field] = [v.strip() for v in value.split(",") if v.strip()]
                else:
                    payload[field] = value
        profile.set_payload(payload)
        profile.label = label or profile.label
        profile.save()
        return redirect("profile-detail", pk=profile.pk)
    payload = profile.get_payload()
    return render(
        request, "core/profile_form.html", {"profile": profile, "payload": payload}
    )


@login_required
def profile_delete(request, pk):
    profile = get_object_or_404(IdentityProfile, pk=pk, owner=request.user)
    if request.method == "POST":
        profile.delete()
        return redirect("profile-list")
    return render(request, "core/profile_delete.html", {"profile": profile})


# ---------------------------------------------------------------------------
# Discovery scan views (HTML)
# ---------------------------------------------------------------------------


@login_required
def scan_form(request):
    return render(request, "core/scan_form.html")


@login_required
@rate_limit_view(get_scan_limit)
def scan_create(request):
    if request.method != "POST":
        return redirect("discovery-scan-form")
    identifier_type = request.POST.get("identifier_type", "").strip()
    identifier_value = request.POST.get("identifier_value", "").strip()
    if not identifier_type or not identifier_value:
        return render(
            request,
            "core/scan_form.html",
            {"error": "Identifier type and value are required"},
        )
    scan = DiscoveryEngine.run(request.user, identifier_type, identifier_value)
    return redirect("discovery-scan-detail-html", pk=scan.pk)


@login_required
def scan_detail_html(request, pk):
    scan = get_object_or_404(DiscoveryScan, pk=pk, user=request.user)
    findings = scan.findings.all().order_by("-found_at")
    return render(
        request,
        "core/scan_detail.html",
        {"scan": scan, "findings": findings},
    )


# ---------------------------------------------------------------------------
# Removal requests
# ---------------------------------------------------------------------------


@login_required
def removal_request_list(request):
    requests = (
        requests_for(request.user)
        .select_related("profile", "broker", "jurisdiction")
        .order_by("-created_at")
    )
    return render(request, "core/removal_request_list.html", {"requests": requests})


def _broker_has_channel(broker, channel_type):
    """True if the broker record documents the given submission channel."""
    return any(
        c.get("channel") == channel_type
        for c in (broker.submission_channels or [])
    )


def _broker_has_email(broker):
    """True if the broker documents an email submission channel.

    M6: mirrors the email adapter's recipient resolution — a documented
    email channel only. ``privacy_email`` may be a support/general contact
    and is display-only (docs/research/m6-broker-procedures.md forbids
    promoting one to a removal channel), so it is NOT treated as an email
    route here or in the adapter.
    """
    return any(
        c.get("channel") == "email" and (c.get("value") or "").strip()
        for c in (broker.submission_channels or [])
    )


@login_required
@rate_limit_view(get_removal_request_limit)
def removal_request_create(request):
    if request.method == "POST":
        profile = get_object_or_404(
            IdentityProfile, pk=request.POST.get("profile"), owner=request.user
        )
        broker = get_object_or_404(Broker, pk=request.POST.get("broker"))
        jurisdiction = get_object_or_404(
            Jurisdiction, pk=request.POST.get("jurisdiction")
        )
        channel = request.POST.get("channel", "email")
        # M6: "Guided manual" maps to the broker's documented web_form
        # channel when it has one, else stays manual.
        if channel == "manual" and _broker_has_channel(broker, "web_form"):
            channel = "web_form"
        # M6: validate the channel + email readiness before storing anything
        # (Review Focus #3: an arbitrary channel string must be rejected, not
        # stored). The runtime adapter check remains the backstop.
        error = None
        if channel not in {"email", "web_form", "manual"}:
            error = "Choose a valid submission channel."
        elif channel == "email" and not _broker_has_email(broker):
            error = (
                "This broker has no documented email channel; choose "
                "guided manual instead."
            )
        if error:
            return render(
                request,
                "core/removal_request_form.html",
                {
                    "profiles": profiles_for(request.user),
                    "brokers": Broker.objects.filter(
                        status="active"
                    ).order_by("name"),
                    "jurisdictions": Jurisdiction.objects.all().order_by("code"),
                    "error": error,
                },
            )
        req = RemovalRequest.objects.create(
            profile=profile,
            broker=broker,
            jurisdiction=jurisdiction,
            channel=channel,
        )
        return redirect("removal-request-detail", pk=req.pk)
    profiles = profiles_for(request.user)
    brokers = Broker.objects.filter(status="active").order_by("name")
    jurisdictions = Jurisdiction.objects.all().order_by("code")
    return render(
        request,
        "core/removal_request_form.html",
        {
            "profiles": profiles,
            "brokers": brokers,
            "jurisdictions": jurisdictions,
        },
    )


@login_required
@rate_limit_view(get_submission_limit)
def removal_request_detail(request, pk):
    removal_request = get_object_or_404(
        RemovalRequest, pk=pk, profile__owner=request.user
    )
    if request.method == "POST":
        if (
            request.POST.get("confirm") == "yes"
            and removal_request.state == "APPROVED"
            and removal_request.channel in ("manual", "web_form")
        ):
            # Confirm a prepared manual/web_form submission and transition to
            # SENT, starting the response deadline from the confirmation
            # timestamp. M6: the web_form channel degrades to a real
            # prepared-manual package, so it confirms through this same path.
            attempt = (
                removal_request.submission_attempts.filter(state="prepared")
                .order_by("-created_at")
                .first()
            )
            if attempt:
                from core.submissions.adapters.manual import ManualAdapter

                ManualAdapter().confirm(attempt.pk, request.user)
                transition(
                    removal_request,
                    "SENT",
                    actor=request.user,
                    now=timezone.now(),
                )
            return redirect("removal-request-detail", pk=removal_request.pk)
    # M6: the confirm gate covers both prepared-manual channels (manual and
    # the web_form degradation); the template keys off this.
    can_confirm = removal_request.state == "APPROVED" and (
        removal_request.channel in ("manual", "web_form")
    )
    return render(
        request,
        "core/removal_request_detail.html",
        {
            "req": removal_request,
            "can_confirm": can_confirm,
            # Read-only inbound-response review (M8, spec §5.7 ruling 2):
            # owner-scoped by construction (the request itself is), newest
            # first, capped at 20. No controls: inbound mail is never
            # actionable beyond the pipeline's fixed whitelist.
            "inbound_messages": removal_request.inbound_messages.select_related(
                "mailbox_connection"
            ).order_by("-received_at")[:20],
        },
    )


@login_required
@rate_limit_view(get_submission_limit)
def removal_request_authorize(request, pk):
    removal_request = get_object_or_404(
        RemovalRequest, pk=pk, profile__owner=request.user
    )
    if request.method == "POST":
        if request.POST.get("confirm") == "yes":
            # Per-user cap on pending jobs: one account cannot monopolize
            # the scheduler queue (resource protection). Checked before the
            # state transition so a rejected approval changes nothing.
            allowed, error = check_job_limits(request.user.pk)
            if not allowed:
                return JsonResponse({"error": error}, status=429)
            transition(removal_request, "APPROVED", actor=request.user, now=timezone.now())
            # Enqueue a submission job; the request stays APPROVED until the
            # scheduler (or send_removal --confirm) actually sends it.
            # owner=request.user makes the job count against the per-user
            # pending-job cap and cascade on account deletion.
            # M9 S-1: the disclosure plan is derived HERE, at authorization
            # time — the populated payload field NAMES only (no identity
            # data rides in the job payload). The handler consumes this
            # stamp; legacy jobs without it fall back to the historical
            # default.
            payload = removal_request.profile.get_payload()
            disclosure_fields = [
                field
                for field in DEFAULT_DISCLOSURE_FIELDS
                if payload.get(field)
            ]
            ScheduledJob.objects.create_dedupe(
                job_type="submission_send",
                payload={
                    "request_id": removal_request.pk,
                    "disclosure_fields": disclosure_fields,
                },
                dedupe_key=f"submit:{removal_request.pk}:{int(removal_request.approved_at.timestamp())}",
                run_at=timezone.now(),
                owner=request.user,
            )
            return redirect("removal-request-detail", pk=removal_request.pk)
        return redirect("removal-request-detail", pk=removal_request.pk)
    return render(
        request, "core/removal_request_authorize.html", {"req": removal_request}
    )


# ---------------------------------------------------------------------------
# Account settings
# ---------------------------------------------------------------------------


@login_required
def settings(request):
    return render(request, "core/settings.html", {"user": request.user})
