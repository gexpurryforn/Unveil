"""Breach discovery adapter (M4a).

Uses Have I Been Pwned k-anonymity range search: only the first 5
characters of the SHA-1 hash of the normalized email are sent to HIBP
(M9 S-11: the doc previously said 6; the code has always used 5 —
``sha1[:5]``); matching is completed locally. Without
UNVEIL_HIBP_API_KEY the adapter skips gracefully — HIBP is optional,
never mandatory.

Privacy: the full email address is never transmitted to HIBP in
k-anonymity mode. Unrelated hash suffixes returned by HIBP are discarded
immediately and never stored.
"""

import hashlib
import urllib.error
import urllib.request

from . import FindingDraft

HIBP_RANGE_URL = "https://api.pwnedpasswords.com/range/{prefix}"


class BreachAdapter:
    name = "haveibeenpwned"
    source_type = "breach"

    def __init__(self, api_key=None):
        self.api_key = api_key

    def is_available(self):
        return bool(self.api_key)

    def __call__(self, identifier_value):
        return self.run(identifier_value)

    def run(self, identifier_value):
        if not self.is_available():
            return []
        normalized = identifier_value.strip().lower()
        sha1 = hashlib.sha1(normalized.encode("utf-8")).hexdigest().upper()
        prefix = sha1[:5]
        try:
            req = urllib.request.Request(
                HIBP_RANGE_URL.format(prefix=prefix),
                headers={"User-Agent": "unveil/0.1.0a1"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8")
        except (urllib.error.URLError, urllib.error.HTTPError, OSError):
            return []
        suffix = sha1[5:]
        drafts = []
        for line in body.splitlines():
            parts = line.strip().split(":")
            if len(parts) != 2:
                continue
            suffix_found, count = parts
            if suffix_found.upper() == suffix:
                drafts.append(
                    FindingDraft(
                        source=self.name,
                        source_type=self.source_type,
                        identifier_matched=identifier_value,
                        match_value=sha1[:5] + "...",  # prefix only, never full hash
                        confidence="sourced",
                        evidence=(
                            f"HIBP k-anonymity range match for prefix {prefix}; "
                            f"{count} breach(es) share this suffix (full match "
                            f"must be confirmed locally against breach data)."
                        ),
                        source_url="https://haveibeenpwned.com/",
                    )
                )
        return drafts


breach_adapter = BreachAdapter()
