"""Discovery engine (M4a, extended M5).

Runs broker/source adapters in parallel, deduplicates findings, and
persists DiscoveryScan + DiscoveryFinding rows. All adapter logic is
pure (input -> list[FindingDraft]); the engine handles persistence,
deduplication, and status transitions.

Privacy: identifier values are never stored plaintext — the encrypted
value is bound to the owning user via AAD on DiscoveryScan, the dedup
hash is a keyed HMAC (M9 V-2, not the old unsalted SHA-256), findings
carry no copy of the identifier (the column was removed in M9 V-1), and
plaintext exists only in memory during execution.
"""

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from django.conf import settings
from django.utils import timezone

from core.crypto import identifier_hash
from core.discovery.adapters import FindingDraft
from core.models import DiscoveryFinding, DiscoveryScan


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
            identifier_value_hash=identifier_hash(identifier_value),
        )
        scan.set_identifier_value(identifier_value)
        scan.status = "running"
        scan.save()

        return self._execute_into(scan, identifier_value)

    def _execute_into(self, scan, identifier_value):
        """Run all adapters into an existing scan and update its status.

        Used by the scheduler's discovery_run job handler and by any
        inline drain path. Never creates a new scan.
        """

        adapter_results = []
        drafts = []

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            future_to_adapter = {
                pool.submit(self._run_one_adapter, adapter, identifier_value): adapter
                for adapter in self.adapters
            }
            for future in as_completed(future_to_adapter):
                adapter = future_to_adapter[future]
                ok, error_class, message, duration_ms, adapter_drafts = future.result()
                adapter_results.append(
                    {
                        "adapter": adapter.name,
                        "ok": ok,
                        "error_class": error_class,
                        "message": message,
                        "duration_ms": duration_ms,
                    }
                )
                drafts.extend(adapter_drafts)

        findings = self._persist_findings(scan, drafts)

        all_failed = all(not r["ok"] for r in adapter_results) and adapter_results
        some_failed = any(not r["ok"] for r in adapter_results)

        scan.source_count = len(self.adapters)
        scan.finding_count = findings.count()
        scan.adapter_results = adapter_results
        if all_failed:
            scan.status = "failed"
        else:
            scan.status = "completed"
        scan.save()

        # Schedule a re-check for original scans (not re-checks themselves),
        # so the chain doesn't recurse indefinitely.
        if scan.status == "completed" and scan.recheck_of is None:
            self._enqueue_recheck(scan)

        return scan

    def _enqueue_recheck(self, scan):
        from django.conf import settings
        from django.utils import timezone as tz
        from datetime import timedelta

        from core.models import ScheduledJob

        recheck_at = tz.now() + timedelta(
            days=getattr(settings, "UNVEIL_RECHECK_DAYS", 30)
        )
        ScheduledJob.objects.create_dedupe(
            job_type="discovery_recheck",
            payload={"scan_id": scan.pk},
            dedupe_key=f"recheck:{scan.pk}",
            run_at=recheck_at,
        )

    def _run_one_adapter(self, adapter, identifier_value):
        """Run a single adapter, capturing timing and errors.

        Returns (ok, error_class, message, duration_ms, drafts).
        Adapter failures are classified but never raised here.
        """

        start = time.monotonic()
        try:
            drafts = adapter.run(identifier_value)
            duration_ms = int((time.monotonic() - start) * 1000)
            return True, None, "", duration_ms, drafts or []
        except Exception as exc:  # one adapter must not kill the whole scan
            duration_ms = int((time.monotonic() - start) * 1000)
            # M9 V-3: adapter exception text can carry server data; stored
            # scan state keeps only the exception class name (adapter_results
            # is served in the owner-only JSON API). Full tracebacks go to
            # the server log only.
            message = type(exc).__name__[:100]
            error_class = "transient"
            return False, error_class, message, duration_ms, []

    def _persist_findings(self, scan, drafts):
        seen = set()
        created = []
        # Cross-scan dedup: findings already seen for this identifier keep
        # their original first_seen_at; genuinely new ones are stamped now.
        earlier = DiscoveryFinding.objects.filter(
            scan__identifier_value_hash=scan.identifier_value_hash,
        ).exclude(scan=scan)
        first_seen_map = {}
        for f in earlier:
            key = (f.source, f.match_value)
            if key not in first_seen_map or f.found_at < first_seen_map[key]:
                first_seen_map[key] = f.found_at
        now = timezone.now()
        for draft in drafts:
            key = (draft.source, draft.match_value)
            if key in seen:
                continue
            seen.add(key)
            # M9 V-1: identifier_matched is NOT persisted — the column was
            # removed (it always duplicated the scan's encrypted identifier,
            # readable via scan.get_identifier_value()). The draft field
            # remains in FindingDraft for adapter-contract stability.
            created.append(
                DiscoveryFinding(
                    scan=scan,
                    source=draft.source,
                    source_type=draft.source_type,
                    match_value=draft.match_value,
                    confidence=draft.confidence,
                    evidence=draft.evidence,
                    source_url=draft.source_url,
                    first_seen_at=first_seen_map.get(key, now),
                )
            )
        DiscoveryFinding.objects.bulk_create(created)
        return DiscoveryFinding.objects.filter(scan=scan)
