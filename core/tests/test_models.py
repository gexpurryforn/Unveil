from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Broker, Exposure, IdentityProfile, profiles_for


class IdentityProfileTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("synthetic-user", password="x")

    def test_payload_roundtrip_through_db_without_plaintext_at_rest(self):
        profile = IdentityProfile.objects.create(
            owner=self.user, label="Main identity"
        )
        profile.set_payload(
            {
                "legal_name": "Synthetic Person",
                "emails": ["synthetic@example.invalid"],
                "phones": ["+1-555-0100"],
            }
        )
        profile.save()
        profile.refresh_from_db()
        self.assertNotIn("Synthetic Person", profile.payload_encrypted)
        self.assertNotIn("synthetic@example.invalid", profile.payload_encrypted)
        self.assertEqual(profile.get_payload()["legal_name"], "Synthetic Person")
        self.assertEqual(
            profile.get_payload()["emails"], ["synthetic@example.invalid"]
        )

    def test_profiles_for_isolates_users(self):
        other = User.objects.create_user("other-user", password="x")
        IdentityProfile.objects.create(owner=self.user, label="Mine")
        IdentityProfile.objects.create(owner=other, label="Theirs")
        self.assertEqual([p.label for p in profiles_for(self.user)], ["Mine"])


class ExposureTests(TestCase):
    def test_exposure_links_profile_and_broker(self):
        user = User.objects.create_user("exp-user", password="x")
        profile = IdentityProfile.objects.create(owner=user, label="Main")
        broker = Broker.objects.create(
            slug="example-people-search", name="Example (fictional)"
        )
        exposure = Exposure.objects.create(
            profile=profile,
            broker=broker,
            confidence="confirmed",
            source_url="https://example.invalid/listing/1",
        )
        self.assertEqual(Exposure.objects.count(), 1)
        self.assertEqual(exposure.profile.owner, user)
        self.assertEqual(exposure.confidence, "confirmed")
