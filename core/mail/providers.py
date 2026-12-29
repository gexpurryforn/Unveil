"""Provider adapter registry (M8, spec §7.1).

Declarative metadata for the mailbox providers Unveil supports. No plugin
system, no fetched content: instructions are static copy. Provider facts
verified 2026-12-28 (see docs/research/m8-imap-research.md):

- Gmail (personal): app passwords work (2-Step Verification required);
  OAuth2 recommended. IMAP always on since Jan 2025.
- Outlook.com / Hotmail / Live / MSN: basic auth AND app passwords are
  rejected over IMAP since 2024-09-16 — OAuth2 is the only way in.
  Microsoft exposes NO app-callable token revocation endpoint for
  personal accounts, so ``revoke_url`` is empty and disconnect is
  local deletion only (spec §4.6).
- Generic IMAP (self-hosted, Fastmail, ...): app password / password;
  TLS-only by Unveil policy; user supplies host/port.

OAuth client credentials are per-deployment (env vars). When unset, the
website hides that provider's OAuth option with an operator note.
"""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class ProviderAdapter:
    slug: str
    display_name: str
    imap_host: str  # "" for generic (user-supplied)
    imap_port: int
    auth_methods: tuple  # e.g. ("app_password", "oauth2")
    oauth_client_id_env: str  # "" when the provider has no OAuth
    oauth_client_secret_env: str
    authorize_url: str
    token_url: str
    revoke_url: str  # "" = no app-callable provider-side revocation
    scopes: str
    instructions: str
    # Extra (name, value) pairs appended to the consent URL. Google
    # issues NO refresh token unless access_type=offline is present
    # (its mechanism is a parameter, not a scope like Microsoft's
    # offline_access); prompt=consent forces re-consent so a refresh
    # token is (re)issued instead of silently reusing a prior grant.
    extra_auth_params: tuple = ()


PROVIDERS = {
    "gmail": ProviderAdapter(
        slug="gmail",
        display_name="Gmail",
        imap_host="imap.gmail.com",
        imap_port=993,
        auth_methods=("app_password", "oauth2"),
        oauth_client_id_env="UNVEIL_OAUTH_GOOGLE_CLIENT_ID",
        oauth_client_secret_env="UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        revoke_url="https://oauth2.googleapis.com/revoke",
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        extra_auth_params=(("access_type", "offline"), ("prompt", "consent")),
        instructions=(
            "Gmail supports two safe connection methods. Preferred: "
            "Connect with Google (OAuth2) — Unveil requests read-only "
            "mail access and never sees your password. Alternative: an "
            "app password, which requires 2-Step Verification on your "
            "Google account; create one under Google Accounts > "
            "Security > App passwords. Do not use your primary Google "
            "password. IMAP access is always enabled on Gmail since "
            "January 2025."
        ),
    ),
    "outlook": ProviderAdapter(
        slug="outlook",
        display_name="Outlook",
        imap_host="outlook.office365.com",
        imap_port=993,
        auth_methods=("oauth2",),
        oauth_client_id_env="UNVEIL_OAUTH_MICROSOFT_CLIENT_ID",
        oauth_client_secret_env="UNVEIL_OAUTH_MICROSOFT_CLIENT_SECRET",
        authorize_url="https://login.microsoftonline.com/common/oauth2/v2/authorize",
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        # Microsoft exposes no app-callable revocation endpoint for
        # personal accounts (verified 2026-12-28, spec §4.6). Disconnect
        # deletes Unveil's stored credentials only; users who want to
        # remove the grant itself must do so at
        # account.live.com/consent/Manage (static guidance, shown in UI).
        revoke_url="",
        scopes="https://outlook.office.com/IMAP.AccessAsUser.All offline_access",
        instructions=(
            "Outlook.com, Hotmail, Live and MSN accounts require "
            "OAuth2: since September 2024 Microsoft rejects passwords "
            "and app passwords over IMAP, so Unveil never asks for "
            "either. Use Connect with Microsoft below. IMAP must be "
            "enabled in your Microsoft account settings first "
            "(Pop & IMAP is off by default). Microsoft does not offer "
            "an API for apps to revoke their own access on personal "
            "accounts: disconnecting here removes Unveil's stored "
            "credentials, and to remove the app's access grant itself "
            "visit account.live.com/consent/Manage and delete Unveil."
        ),
    ),
    "generic": ProviderAdapter(
        slug="generic",
        display_name="Generic IMAP",
        imap_host="",  # user-supplied
        imap_port=993,
        auth_methods=("app_password",),
        oauth_client_id_env="",
        oauth_client_secret_env="",
        authorize_url="",
        token_url="",
        revoke_url="",
        scopes="",
        instructions=(
            "Connect any IMAP server that offers TLS on port 993. "
            "Unveil requires encrypted connections — plaintext is "
            "never offered. Use an app password where your provider "
            "offers one; never your primary account password if an "
            "app password is available."
        ),
    ),
}


class OAuthNotConfigured(Exception):
    """Raised when OAuth is requested but client credentials are unset."""


def get_provider(slug: str) -> ProviderAdapter:
    try:
        return PROVIDERS[slug]
    except KeyError:
        raise ValueError(f"unknown provider: {slug!r}") from None


def oauth_configured(provider: ProviderAdapter) -> bool:
    """True when the deployment has both OAuth client env vars set."""
    if not provider.oauth_client_id_env or not provider.oauth_client_secret_env:
        return False
    return bool(
        os.environ.get(provider.oauth_client_id_env)
        and os.environ.get(provider.oauth_client_secret_env)
    )


def oauth_settings(provider: ProviderAdapter) -> tuple:
    """Return (client_id, client_secret); raises OAuthNotConfigured."""
    if not oauth_configured(provider):
        raise OAuthNotConfigured(
            f"OAuth client credentials are not configured for {provider.slug}"
        )
    return (
        os.environ[provider.oauth_client_id_env],
        os.environ[provider.oauth_client_secret_env],
    )