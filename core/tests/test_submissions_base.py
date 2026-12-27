"""Tests for the submission adapter abstraction (M5)."""

from django.test import TestCase

from core.submissions.base import DisclosurePlan, ErrorClass, SubmissionAdapter
from core.submissions.registry import adapter_for, register


class ErrorClassTests(TestCase):
    def test_error_class_enum_values(self):
        self.assertEqual(ErrorClass.TRANSIENT, "transient")
        self.assertEqual(ErrorClass.PERMANENT, "permanent")
        self.assertEqual(ErrorClass.NEEDS_USER, "needs_user")
        self.assertEqual(ErrorClass.AMBIGUOUS, "ambiguous")
        self.assertEqual(ErrorClass.NOT_IMPLEMENTED, "not_implemented")


class SubmissionAdapterTests(TestCase):
    def setUp(self):
        self.plan = DisclosurePlan(fields=["legal_name", "emails"], letter="body")

    def test_validate_requires_approved_state(self):
        from core.models import RemovalRequest

        class DummyAdapter(SubmissionAdapter):
            channel = "email"
            implemented = True

        adapter = DummyAdapter()
        req = RemovalRequest(state="DRAFT", approved_at=None, approved_by_id=None)
        errors = adapter.validate(req, self.plan)
        self.assertTrue(any("not APPROVED" in e for e in errors))
        self.assertTrue(any("approval stamps" in e for e in errors))

    def test_validate_passes_when_approved_with_plan(self):
        from core.models import RemovalRequest

        class DummyAdapter(SubmissionAdapter):
            channel = "email"
            implemented = True

        adapter = DummyAdapter()
        req = RemovalRequest(
            state="APPROVED",
            approved_at=None,
            approved_by_id=1,
        )
        # simulate approved_at set
        req.approved_at = None  # force error path first, then set
        errors = adapter.validate(req, self.plan)
        self.assertTrue(any("approval stamps" in e for e in errors))
        from django.utils import timezone

        req.approved_at = timezone.now()
        errors = adapter.validate(req, self.plan)
        self.assertEqual(errors, [])

    def test_submit_is_abstract(self):
        class DummyAdapter(SubmissionAdapter):
            channel = "manual"
            implemented = True

        adapter = DummyAdapter()
        with self.assertRaises(NotImplementedError):
            adapter.submit(None, self.plan, approval=None)


class RegistryTests(TestCase):
    def test_adapter_for_unknown_channel_raises_keyerror(self):
        with self.assertRaises(KeyError):
            adapter_for("api")

    def test_register_and_adapter_for(self):
        from core.submissions.base import SubmissionAdapter

        class ExampleAdapter(SubmissionAdapter):
            channel = "api"
            implemented = True

        adapter = ExampleAdapter()
        register(adapter)
        self.assertIs(adapter_for("api"), adapter)
        from core.submissions.registry import registered_channels

        channels = registered_channels()
        self.assertIn("api", channels)
        self.assertIn("email", channels)
