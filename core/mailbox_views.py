"""Mailbox connection views (M8, spec §10).

User-facing connection management for per-user mailbox polling:
the connection page, app-password connect with synchronous trial login
(bounded ~10s), and disconnect with the provider-revocation distinction
of spec §4.6 — local credential deletion is always the guarantee;
provider-side revocation is attempted for Google only (Microsoft exposes
no app-callable revocation endpoint for personal accounts) and the UI
says exactly that.

OAuth consent routes live in Task 10 (``mailbox-oauth-start`` /
``mailbox-oauth-callback``); this module renders their entry points only
when the deployment has provider client credentials configured.

No real mailbox or provider is ever contacted from tests: trial logins
go through the ``_trial_client`` seam and revocation through
``core.mail.oauth.revoke_google``.
"""

import hmac
import json
import logging
import secrets as pysecrets
from datetime import timedelta

import imaplib
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.mail import oauth
from core.mail.oauth import build_consent_url, exchange_code, generate_pkce
from core.mail.providers import (
    PROVIDERS,
    OAuthNotConfigured,
    get_provider,
    oauth_configured,
    oauth_settings,
)
from core.models import MailboxConnection, ScheduledJob
from core.rate_limit import get_mailbox_connect_limit, rate_limit_view

logger = logging.getLogger(__name__)

# Trial-login timeout: bounded so a dead provider host cannot pin a web
# worker (spec §5.7 ruling 3, owner-confirmed).
TRIAL_LOGIN_TIMEOUT = 10


def _provider_options():
    """Template context for the connect form: per-provider metadata."""
    return [
        {
            "slug": p.slug,
            "display_name": p.display_name,
            "auth_methods": list(p.auth_methods),
            "oauth_available": oauth_configured(p),
            "instructions": p.instructions,
        }
        for p in PROVIDERS.values()
    ]


def _page_context(request, **extra):
    context = {
        "connections": request.user.mailbox_connections.all(),
        "providers": _provider_options(),
        "disconnected": request.GET.get("disconnected") == "1",
        "oauth": request.GET.get("oauth", ""),
        "oauth_error": request.GET.get("oauth_error", ""),
    }
    context.update(extra)
    return context


def _trial_client(provider_slug, host, port, email, secret, timeout):
    """Build the trial-login IMAP client (test seam)."""
    from core.mail.client import RealImapClient

    return RealImapClient(host, port, email, secret, timeout=timeout)


@login_required
def mailbox(request):
    """Connection list + connect form + permission explanation."""
    return render(request, "core/mailbox.html", _page_context(request))


@login_required
@rate_limit_view(get_mailbox_connect_limit)
def mailbox_connect(request):
    """App-password connect with synchronous trial login (spec §10).

    Outcomes (owner ruling, spec §5.7(3)):
    - auth failure  => inline error, nothing saved;
    - success       => saved ``active``, cursor initialized from
                       UIDNEXT, first poll enqueued;
    - timeout / network uncertainty / unreadable status => saved
                       ``unverified`` ("first poll will retry"), first
                       poll enqueued.
    """
    if request.method != "POST":
        return redirect("mailbox")

    provider_slug = (request.POST.get("provider") or "").strip()
    email_address = (request.POST.get("email") or "").strip()
    app_password = request.POST.get("app_password") or ""

    error = None
    try:
        provider = get_provider(provider_slug)
    except ValueError:
        provider = None
        error = "Unknown provider."

    if provider and not email_address:
        error = "Email address is required."
    if provider and email_address:
        try:
            validate_email(email_address)
        except ValidationError:
            error = "Enter a valid email address."
    if (
        provider
        and not error
        and MailboxConnection.objects.filter(
            user=request.user, email_address=email_address
        ).exists()
    ):
        error = "This mailbox address is already connected."

    host = None
    port = None
    if provider and not error and provider.slug == MailboxConnection.Provider.GENERIC:
        host = (request.POST.get("imap_host") or "").strip()
        port_raw = (request.POST.get("imap_port") or "").strip()
        port = provider.imap_port
        if not host:
            error = "Generic IMAP requires a server hostname (TLS is always used)."
        elif "://" in host or "/" in host:
            error = "Enter a hostname only — schemes and paths are not accepted."
        elif port_raw:
            try:
                port = int(port_raw)
            except ValueError:
                error = "Port must be a number."
            else:
                if not 1 <= port <= 65535:
                    error = "Port must be between 1 and 65535."

    if provider and not error and MailboxConnection.AuthMethod.APP_PASSWORD not in provider.auth_methods:
        error = (
            f"{provider.display_name} connects via OAuth — use the "
            f"Connect with {provider.display_name} button."
        )

    if provider and not error and not app_password:
        error = "An app password is required."

    if error:
        return render(
            request,
            "core/mailbox.html",
            _page_context(request, connect_error=error),
        )

    # -- trial login (bounded) -------------------------------------------
    status = MailboxConnection.Status.ACTIVE
    last_error = ""
    uid_validity = ""
    last_uid = 0
    try:
        client = _trial_client(
            provider.slug,
            host or provider.imap_host,
            port or provider.imap_port,
            email_address,
            app_password,
            TRIAL_LOGIN_TIMEOUT,
        )
        try:
            client.connect()
            validity, uid_next = client.mailbox_status()
            if validity:
                uid_validity = validity
                last_uid = max(1, int(uid_next))
            else:
                # Status unreadable: never guess a sweep point (spec
                # §5.7(1)); save unverified and let the first poll adopt
                # the epoch forward-only.
                status = MailboxConnection.Status.UNVERIFIED
                last_error = "could not read mailbox status; first poll will retry"
        finally:
            try:
                client.close()
            except Exception:
                pass
    except imaplib.IMAP4.error:
        # BAD/NO from the server: authentication failed. Nothing is
        # saved — no row, no job.
        return render(
            request,
            "core/mailbox.html",
            _page_context(
                request,
                connect_error="Authentication failed. Check the app password and try again.",
            ),
        )
    except (TimeoutError, OSError, imaplib.IMAP4.abort):
        # Network uncertainty: save unverified; the first poll retries.
        status = MailboxConnection.Status.UNVERIFIED
        last_error = "could not verify at connect time; first poll will retry"

    conn = MailboxConnection.objects.create(
        user=request.user,
        provider=provider.slug,
        email_address=email_address,
        auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
        imap_host=host if provider.slug == MailboxConnection.Provider.GENERIC else None,
        imap_port=port if provider.slug == MailboxConnection.Provider.GENERIC else None,
        status=status,
        uid_validity=uid_validity,
        last_uid=last_uid,
        last_error=last_error,
    )
    conn.set_secret(app_password)
    conn.save(update_fields=["secret"])

    from core.mail.pipeline import enqueue_mailbox_poll

    enqueue_mailbox_poll(conn)
    logger.info(
        "mailbox connected: user=%s provider=%s status=%s",
        request.user.pk, provider.slug, status,
    )
    return redirect("mailbox")


@login_required
def mailbox_disconnect(request, pk):
    """Disconnect: cancel jobs, best-effort Google revoke, delete row.

    Sequence matters (spec §10): queued jobs are cancelled first, then
    Google-side revocation is attempted (Google only — Microsoft exposes
    no app-callable revocation endpoint, so disconnecting Outlook is
    local-only and the UI points at account.live.com/consent/Manage),
    then the row is deleted. Local ciphertext deletion is the guarantee;
    a failed provider-side revoke never blocks it.
    """
    conn = get_object_or_404(MailboxConnection, pk=pk, user=request.user)
    if request.method != "POST" or request.POST.get("confirm") != "yes":
        return redirect("mailbox")

    # 1. Cancel queued poll jobs; a job already running re-checks the
    #    connection and completes as a no-op (handler, spec §9).
    ScheduledJob.objects.filter(
        job_type="email_poll",
        status=ScheduledJob.Status.PENDING,
        payload__connection_id=conn.pk,
    ).update(status=ScheduledJob.Status.CANCELLED)

    # 2. Provider-side revocation: Google only, best-effort (spec §4.6).
    if conn.is_oauth2():
        revoke_url = ""
        token = ""
        try:
            revoke_url = get_provider(conn.provider).revoke_url
            bundle = json.loads(conn.get_secret())
            if isinstance(bundle, dict):
                token = bundle.get("refresh_token") or bundle.get("access_token") or ""
        except Exception:
            # Unknown provider, unreadable/undecryptable secret: local
            # deletion proceeds regardless — it is the guarantee.
            revoke_url = ""
            token = ""
        if revoke_url and token:
            revoked = oauth.revoke_google(token, url=revoke_url)
            logger.info(
                "mailbox disconnect: provider-side revocation %s (connection %s)",
                "succeeded" if revoked else "failed",
                conn.pk,
            )

    # 3. Delete the row: ciphertext is unrecoverable.
    conn_pk = conn.pk
    conn.delete()
    logger.info("mailbox disconnected: connection %s", conn_pk)
    return redirect(reverse("mailbox") + "?disconnected=1")


# ---------------------------------------------------------------------------
# OAuth consent flow (spec §7.2/§10, Review Focus #3)
# ---------------------------------------------------------------------------


@login_required
@rate_limit_view(get_mailbox_connect_limit)
def mailbox_oauth_start(request, slug):
    """Begin the provider consent flow. POST-only.

    POST-only is deliberate: the mailbox address must never ride in a URL
    (query strings leak into access logs). The connect form's per-provider
    "Continue with …" buttons POST the shared form data here via
    ``formaction``.

    Builds the authorize URL with PKCE (S256) + a random state, and stashes
    the one-time bundle (verifier, state, email, user id, redirect URI) in
    the user's session. The route 404s when the provider has no OAuth or
    the deployment lacks client credentials — the UI hides the button in
    that case.
    """
    if request.method != "POST":
        return redirect("mailbox")
    try:
        provider = get_provider(slug)
    except ValueError:
        raise Http404("Unknown provider")
    if not oauth_configured(provider):
        raise Http404("Provider OAuth is not configured for this deployment")

    email_address = (request.POST.get("email") or "").strip()
    if not email_address:
        return redirect(reverse("mailbox") + "?oauth_error=email_required")
    try:
        validate_email(email_address)
    except ValidationError:
        return redirect(reverse("mailbox") + "?oauth_error=email_required")

    try:
        client_id, _client_secret = oauth_settings(provider)
    except OAuthNotConfigured:
        raise Http404("Provider OAuth is not configured for this deployment")

    verifier, challenge = generate_pkce()
    state = pysecrets.token_urlsafe(16)
    redirect_uri = request.build_absolute_uri(
        reverse("mailbox-oauth-callback", args=[slug])
    )
    request.session["mailbox_oauth"] = {
        "provider": slug,
        "state": state,
        "verifier": verifier,
        "email": email_address,
        "user_id": request.user.pk,
        "redirect_uri": redirect_uri,
    }
    consent_url = build_consent_url(
        provider,
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
    )
    return redirect(consent_url)


@login_required
@rate_limit_view(get_mailbox_connect_limit, methods=("GET",))
def mailbox_oauth_callback(request, slug):
    """Complete the consent flow: validate single-use state, exchange code.

    The session blob is POPPED before any validation outcome (single use —
    replays, state mismatches, and provider-mismatched callbacks all die
    here without an exchange). Failures redirect with a generic copy and
    log only machine reasons/codes: provider response content never
    reaches the page, the logs, or the database.
    """
    blob = request.session.pop("mailbox_oauth", None)

    def _fail(reason: str):
        # Machine reasons only — never provider response content.
        logger.info("mailbox oauth callback rejected: %s", reason)
        return redirect(reverse("mailbox") + "?oauth=error")

    if blob is None:
        return _fail("no-session-state")
    if request.GET.get("error"):
        return _fail("provider-error-param")
    if blob.get("provider") != slug:
        return _fail("provider-mismatch")
    if blob.get("user_id") != request.user.pk:
        return _fail("user-mismatch")
    state = request.GET.get("state") or ""
    # M9 A-6: constant-time comparison (the state is a 128-bit random
    # value, so plain != is not practically exploitable, but the
    # comparison costs nothing to make uniform).
    if not state or not hmac.compare_digest(state, blob.get("state") or ""):
        return _fail("state-mismatch")

    try:
        provider = get_provider(slug)
        client_id, client_secret = oauth_settings(provider)
        bundle = exchange_code(
            provider,
            client_id=client_id,
            client_secret=client_secret,
            code=request.GET.get("code") or "",
            redirect_uri=blob["redirect_uri"],
            code_verifier=blob["verifier"],
        )
    except (ValueError, OAuthNotConfigured):
        return _fail("provider-unavailable")
    except oauth.OAuthError as exc:
        # exc.code is a machine code; the exception never carries body text.
        logger.info("mailbox oauth exchange failed: %s", exc.code)
        return _fail("exchange-failed")

    # Create/refresh the connection as active. The consent redirect plus a
    # successful exchange IS the validation (spec §5.7 ruling 3); the sync
    # cursor is left uninitialized — the first poll adopts the server epoch
    # forward-only (spec §7.2).
    conn, _created = MailboxConnection.objects.get_or_create(
        user=request.user,
        email_address=blob["email"],
        defaults={
            "provider": slug,
            "auth_method": MailboxConnection.AuthMethod.OAUTH2,
            "status": MailboxConnection.Status.ACTIVE,
        },
    )
    conn.provider = slug
    conn.auth_method = MailboxConnection.AuthMethod.OAUTH2
    conn.status = MailboxConnection.Status.ACTIVE
    conn.last_error = ""
    conn.save()
    secret = {
        "access_token": bundle.access_token,
        "refresh_token": bundle.refresh_token or "",
        "expires_at": (
            timezone.now() + timedelta(seconds=bundle.expires_in)
        ).isoformat(),
        "scope": bundle.scope,
    }
    conn.set_secret(json.dumps(secret))
    conn.save(update_fields=["secret"])

    from core.mail.pipeline import enqueue_mailbox_poll

    enqueue_mailbox_poll(conn)
    logger.info(
        "mailbox oauth connected: user=%s provider=%s", request.user.pk, slug
    )
    return redirect(reverse("mailbox") + "?oauth=connected")