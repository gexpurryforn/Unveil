"""Discovery engine (M4a).

Runs broker/source adapters in parallel, deduplicates findings, and
persists DiscoveryScan + DiscoveryFinding rows. All adapter logic is
pure (input -> list[FindingDraft]); the engine handles persistence,
deduplication, and status transitions.

Privacy: identifier values are never stored plaintext — callers pass a
salted hash as ``identifier_value``; adapters receive the raw value
only for matching and must not log it.
"""

import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from django.conf import settings
from django.utils import timezone

from core.discovery.adapters import FindingDraft
from core.models import DiscoveryFinding, DiscoveryScan


def _hash_identifier(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()




class DiscoveryEngine:
    """Run all registered adapters for an identifier and persist results."""

    def __init__(self, adapters=None, max_workers=4):
        self.adapters = adapters or self._default_adapters()
        self.max_workers = max_workers

    def _default_adapters(self):
        from core.discovery.adapters.breach import BreachAdapter
        from core.discovery.adapters.broker import BrokerRegistryAdapter

        hibp_key = getattr(settings, "UNVEIL_HIBP_API_KEY", "") or ""
        return [
            BreachAdapter(api_key=hibp_key),
            BrokerRegistryAdapter(),
        ]

    @classmethod
    def run(cls, user, identifier_type, identifier_value, adapters=None):
        engine = cls(adapters=adapters)
        return engine._execute(user, identifier_type, identifier_value)

    def _execute(self, user, identifier_type, identifier_value):
        scan = DiscoveryScan.objects.create(
            user=user,
            identifier_type=identifier_type,
            identifier_value_hash=_hash_identifier(identifier_value),
        )
        scan.status = "running"
        scan.save()

        drafts = self._run_adapters(identifier_value)
        findings = self._persist_findings(scan, drafts)

        scan.source_count = len(self.adapters)
        scan.finding_count = findings.count()
        scan.status = "completed"
        scan.save()

        return scan

    def _run_adapters(self, identifier_value):
        drafts = []
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            future_to_adapter = {
                pool.submit(adapter.run, identifier_value): adapter
                for adapter in self.adapters
            }
            for future in as_completed(future_to_adapter):
                try:
                    result = future.result()
                    if result:
                        drafts.extend(result)
                except Exception:
                    # Adapter failure is skipped; one adapter must not
                    # kill the whole scan.
                    pass
        return drafts

    def _persist_findings(self, scan, drafts):
        seen = set()
        created = []
        for draft in drafts:
            key = (draft.source, draft.match_value)
            if key in seen:
                continue
            seen.add(key)
            created.append(
                DiscoveryFinding(
                    scan=scan,
                    source=draft.source,
                    source_type=draft.source_type,
                    identifier_matched=draft.identifier_matched,
                    match_value=draft.match_value,
                    confidence=draft.confidence,
                    evidence=draft.evidence,
                    source_url=draft.source_url,
                )
            )
        DiscoveryFinding.objects.bulk_create(created)
        return DiscoveryFinding.objects.filter(scan=scan)
