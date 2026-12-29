"""OAuth2 core for mailbox connections (M8, spec §4.2/§7.2).

Authorization-code flow with PKCE (S256) for Gmail and Microsoft, using
only stdlib ``urllib``. Error handling is machine-coded and redacted:
``OAuthError`` carries a code, never provider free text, so tokens and
response bodies can never leak into logs or stored errors.

Provider-side revocation exists ONLY for Google (``revoke_google``,
best-effort). Microsoft exposes no app-callable revocation endpoint for
personal accounts (verified 2026-12-28, spec §4.6) — there is
deliberately no ``revoke_microsoft``; disconnecting Outlook is local
credential deletion plus static user guidance.

Tests run against ``core/tests/oauth_test_server.py`` (loopback fake);
real provider endpoints are never contacted from tests.
"""

import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

# Official Google revocation endpoint (published in Google's OAuth server
# discovery metadata; developers.google.com). Best-effort only.
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

# Responses larger than this are treated as invalid (spec: size-capped).
_MAX_RESPONSE_BYTES = 65536

# Token endpoint timeout (seconds). Parameterized on the public functions
# with this default so tests can exercise the timeout path deterministically.
_DEFAULT_TOKEN_TIMEOUT = 15.0


class OAuthError(Exception):
    """Machine-coded OAuth failure.

    ``code`` is one of: ``timeout``, ``http_error``, ``invalid_response``,
    ``invalid_grant``, ``provider_error``. The message is the code — never
    provider response free text (which may contain sensitive material).
    """

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class TokenBundle:
    access_token: str
    refresh_token: str | None
    expires_in: int
    scope: str = ""


def generate_pkce() -> tuple:
    """Return (verifier, S256 challenge) for the authorization-code flow."""
    verifier = secrets.token_urlsafe(32)[:43]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def build_consent_url(provider, *, client_id, redirect_uri, state, code_challenge) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": provider.scopes,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    # Provider-specific extras (e.g. Google's access_type=offline —
    # without it Google issues no refresh token and Gmail OAuth
    # connections die at first access-token expiry).
    for name, value in getattr(provider, "extra_auth_params", ()):
        params[name] = value
    query = urllib.parse.urlencode(params)
    return f"{provider.authorize_url}?{query}"


def _token_post(url, data, timeout):
    """POST a form-encoded token request; return the parsed JSON dict.

    Raises OAuthError with a machine code on every failure mode; never
    includes response free text in the error.
    """
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "Unveil-mailbox/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(_MAX_RESPONSE_BYTES + 1)
        except Exception:
            raw = b""
        status = exc.code
    except TimeoutError:
        raise OAuthError("timeout") from None
    except OSError:
        # URLError (DNS, connection refused/reset), etc.
        raise OAuthError("http_error") from None

    if len(raw) > _MAX_RESPONSE_BYTES:
        raise OAuthError("invalid_response")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = None
    if not isinstance(payload, dict):
        raise OAuthError("http_error" if status >= 400 else "invalid_response")
    if status >= 400:
        if payload.get("error") == "invalid_grant":
            raise OAuthError("invalid_grant")
        raise OAuthError("provider_error")
    return payload


def _bundle(payload) -> TokenBundle:
    access = payload.get("access_token")
    if not isinstance(access, str) or not access:
        raise OAuthError("invalid_response")
    try:
        expires_in = int(payload.get("expires_in", 3600))
    except (TypeError, ValueError):
        raise OAuthError("invalid_response") from None
    refresh_token = payload.get("refresh_token")
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise OAuthError("invalid_response")
    scope = payload.get("scope")
    return TokenBundle(
        access_token=access,
        refresh_token=refresh_token,
        expires_in=expires_in,
        scope=scope if isinstance(scope, str) else "",
    )


def exchange_code(provider, *, client_id, client_secret, code, redirect_uri,
                  code_verifier, timeout=_DEFAULT_TOKEN_TIMEOUT) -> TokenBundle:
    """Exchange an authorization code for tokens (confidential client)."""
    payload = _token_post(
        provider.token_url,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": code_verifier,
        },
        timeout,
    )
    return _bundle(payload)


def refresh(provider, *, client_id, client_secret, refresh_token,
            timeout=_DEFAULT_TOKEN_TIMEOUT) -> TokenBundle:
    """Refresh an access token; the bundle may carry a rotated refresh token."""
    payload = _token_post(
        provider.token_url,
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout,
    )
    return _bundle(payload)


def revoke_google(token, *, url=GOOGLE_REVOKE_URL, timeout=10) -> bool:
    """Best-effort Google-side token revocation (spec §4.6).

    Returns True iff the endpoint answered HTTP 200. Never raises, never
    logs content; callers treat local credential deletion as the
    guarantee and this as an extra step.
    """
    try:
        body = urllib.parse.urlencode({"token": token}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False