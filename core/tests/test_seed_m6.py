"""M6 Task 7 — evidence-based broker seed-record updates.

Pins the broker-record changes backed by ``docs/research/m6-broker-procedures.md``
(2026-12-29):

- ``whitepages`` gains its documented ``privacyrequest@whitepages.com`` email
  channel and ``privacy_email`` is corrected to that rights-request address.
- ``192-com`` gains its documented ``feedback@192.com`` email channel.
- ``truecaller`` records the nuance that its unlisting form is reCAPTCHA-gated
  (manual-assist) and ``support@truecaller.com`` is an *assistance* contact,
  not a documented unlisting submission channel.
- ``beenverified`` / ``truthfinder`` carry dated provenance facts from the
  2026-12-29 official reads.

These are broker records (public directory facts), not user identities.
"""

from pathlib import Path

from django.test import TestCase

from core.models import Broker, BrokerFact
from core.registry import import_brokers

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RESEARCHED = DATA_DIR / "brokers.researched.json"
GLOBAL = DATA_DIR / "brokers.researched-global.json"

ALLOWED_BASES = {"verified", "sourced", "tested", "inferred", "unknown"}
M6_DATE = "2026-12-29"


class SeedM6RecordTests(TestCase):
    def _import_all(self):
        import_brokers(str(RESEARCHED))
        import_brokers(str(GLOBAL))

    # ---- whitepages --------------------------------------------------------

    def test_whitepages_email_channel_and_privacy_email(self):
        self._import_all()
        wp = Broker.objects.get(slug="whitepages")
        self.assertEqual(wp.privacy_email, "privacyrequest@whitepages.com")
        email_channels = [
            c for c in wp.submission_channels if c["channel"] == "email"
        ]
        self.assertTrue(
            any(
                c["value"] == "privacyrequest@whitepages.com"
                for c in email_channels
            ),
            "whitepages must document the privacyrequest@ email channel",
        )

    # ---- 192-com -----------------------------------------------------------

    def test_192com_email_channel(self):
        self._import_all()
        n192 = Broker.objects.get(slug="192-com")
        self.assertTrue(
            any(
                c["channel"] == "email" and c["value"] == "feedback@192.com"
                for c in n192.submission_channels
            ),
            "192-com must document the feedback@192.com email channel",
        )

    # ---- validator invariants ----------------------------------------------

    def test_all_channel_bases_allowed(self):
        # import_brokers validates, so a successful import already proves
        # this; assert explicitly as a pin.
        self._import_all()
        for broker in Broker.objects.all():
            for entry in broker.submission_channels or []:
                self.assertIn(entry["basis"], ALLOWED_BASES)

    def test_m6_facts_carry_provenance(self):
        self._import_all()
        m6_facts = BrokerFact.objects.filter(checked_at=M6_DATE)
        self.assertTrue(
            m6_facts.exists(), "expected M6-dated (2026-12-29) facts"
        )
        for fact in m6_facts:
            self.assertTrue(
                fact.source_url.strip(),
                f"M6 fact {fact.broker.slug}/{fact.field_name} missing source_url",
            )
            self.assertIn(fact.basis, ALLOWED_BASES)

    # ---- truecaller nuance ---------------------------------------------------

    def test_truecaller_email_nuance_recorded(self):
        self._import_all()
        tc = Broker.objects.get(slug="truecaller")
        nuance = tc.facts.filter(field_name="email_channel")
        self.assertTrue(
            nuance.exists(),
            "truecaller must record the email-channel nuance as a fact",
        )
        blob = " ".join(f.summary.lower() for f in nuance)
        self.assertIn("assistance", blob)
        self.assertIn("manual", blob)

    # ---- idempotency ---------------------------------------------------------

    def test_import_idempotent(self):
        import_brokers(str(RESEARCHED))
        import_brokers(str(GLOBAL))
        c2, _ = import_brokers(str(RESEARCHED))
        g2, _ = import_brokers(str(GLOBAL))
        self.assertEqual(c2, 0)
        self.assertEqual(g2, 0)