from django.contrib.auth.models import User
from django.test import TestCase

from core.models import (
    Broker,
    Exposure,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
    exposures_for,
    profiles_for,
    requests_for,
)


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


class ProfileTransplantTests(TestCase):
    def test_ciphertext_transplanted_to_other_user_is_rejected(self):
        user_a = User.objects.create_user("owner-a", password="x")
        user_b = User.objects.create_user("owner-b", password="x")
        profile_a = IdentityProfile.objects.create(owner=user_a, label="A")
        profile_a.set_payload({"legal_name": "Synthetic A"})
        profile_a.save()
        profile_b = IdentityProfile.objects.create(owner=user_b, label="B")
        profile_b.payload_encrypted = profile_a.payload_encrypted
        profile_b.save()
        with self.assertRaises(Exception):
            profile_b.get_payload()


class OwnerScopedManagerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("scoped-user", password="x")
        self.other = User.objects.create_user("scoped-other", password="x")
        self.broker = Broker.objects.create(
            slug="example-people-search", name="Example (fictional)"
        )
        self.jurisdiction = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30
        )
        self.mine = IdentityProfile.objects.create(owner=self.user, label="Mine")
        self.theirs = IdentityProfile.objects.create(owner=self.other, label="Theirs")

    def test_requests_and_exposures_for_isolate_users(self):
        RemovalRequest.objects.create(
            profile=self.mine, broker=self.broker, jurisdiction=self.jurisdiction
        )
        RemovalRequest.objects.create(
            profile=self.theirs, broker=self.broker, jurisdiction=self.jurisdiction
        )
        Exposure.objects.create(profile=self.mine, broker=self.broker)
        Exposure.objects.create(profile=self.theirs, broker=self.broker)
        self.assertEqual(requests_for(self.user).count(), 1)
        self.assertEqual(exposures_for(self.user).count(), 1)

    def test_request_exposure_must_belong_to_same_profile(self):
        from django.core.exceptions import ValidationError

        foreign_exposure = Exposure.objects.create(
            profile=self.theirs, broker=self.broker
        )
        req = RemovalRequest(
            profile=self.mine,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            exposure=foreign_exposure,
        )
        with self.assertRaises(ValidationError):
            req.clean()
