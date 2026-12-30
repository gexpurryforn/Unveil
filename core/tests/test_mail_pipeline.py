"""Tests for the shared inbound pipeline (M8, spec §5.4-§5.7).

Covers linking (token/threading/owner-scope/RFC2047), redacted persistence,
dedupe, confidence gating, oversized markers, and the guarded poll enqueue.
Synthetic mail only; no network.
"""

import base64
import email

from django.contrib.auth.models import User
from django.test import TestCase

from core.mail.pipeline import (
    OVERSIZED_SNIPPET,
    TRANSITION_MAP,
    PollStats,
    enqueue_mailbox_poll,
    gate_transition,
    link_message,
    persist_inbound,
    persist_oversized,
)
from core.models import (
    Broker,
    IdentityProfile,
    InboundMessage,
    Jurisdiction,
    MailboxConnection,
    RemovalRequest,
    SubmissionAttempt,
)


def msg_bytes(
    subject=None,
    frm="privacy@broker.invalid",
    message_id=None,
    in_reply_to=None,
    references=None,
    body="Hello.",
):
    lines = [f"From: {frm}", "To: user@example.invalid"]
    if subject is not None:
        lines.append(f"Subject: {subject}")
    if message_id:
        lines.append(f"Message-ID: {message_id}")
    if in_reply_to:
        lines.append(f"In-Reply-To: {in_reply_to}")
    if references:
        lines.append(f"References: {references}")
    headers = "\r\n".join(lines)
    return f"{headers}\r\n\r\n{body}\r\n".encode("utf-8")


def parse(raw):
    # Legacy parser — the same representation fetch_since() produces.
    return email.message_from_bytes(raw)


class PipelineFixtureMixin:
    def make_fixtures(self):
        self.owner = User.objects.create_user("pipe-owner", password="x")
        self.other = User.objects.create_user("pipe-other", password="x")
        self.jurisdiction = Jurisdiction.objects.create(
            code="US", name="United States", law_name="CCPA", deadline_days=45
        )
        self.broker = Broker.objects.create(slug="pipe-broker", name="Pipe Broker (fictional)")
        self.profile = IdentityProfile.objects.create(owner=self.owner, label="Mine")
        self.other_profile = IdentityProfile.objects.create(owner=self.other, label="Theirs")

    def make_request(self, owner_profile=None, state="SENT", reply_token=None):
        # reply_token is UNIQUE-nullable: production default is NULL (the
        # email adapter mints a token on first send). Passing "" for two
        # rows would violate uniqueness.
        return RemovalRequest.objects.create(
            profile=owner_profile or self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state=state,
            reply_token=reply_token,
        )

    def make_connection(self, user=None, email_address="pipe@mail.invalid"):
        return MailboxConnection.objects.create(
            user=user or self.owner,
            provider=MailboxConnection.Provider.GENERIC,
            email_address=email_address,
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
        )


class HostileBytesTests(PipelineFixtureMixin, TestCase):
    """M9 B-4: invalid-UTF8 header/body bytes must degrade, never crash.

    A hostile or buggy IMAP server (only realistic vector: the
    user-supplied generic host) can deliver header/body bytes that are
    not valid UTF-8. The pipeline's contract: no exception, no raw
    invalid bytes persisted, classification degrades honestly.
    """

    def setUp(self):
        self.make_fixtures()
        self.req = self.make_request(reply_token="abc123")

    def _hostile_message(self):
        raw = (
            b"From: privacy@broker.invalid\r\n"
            b"To: user@example.invalid\r\n"
            b"Subject: Re: [UVR-abc123] R\xe9moval \xff\xfe\r\n"
            b"In-Reply-To: <mid-u8@unveil.invalid>\r\n"
            b"\r\n"
            b"Hello.\r\n"
            b"R\xe9moval \xff\xfe bytes in the body\r\n"
        )
        return email.message_from_bytes(raw)

    def test_non_utf8_headers_and_body_do_not_crash_pipeline(self):
        from core.mail.classify import classify

        m = self._hostile_message()
        SubmissionAttempt.objects.create(
            removal_request=self.req,
            channel="email",
            idempotency_key="k-u8",
            state="sent",
            delivery_ref="<mid-u8@unveil.invalid>",
        )
        # Linking must not raise (subject token + threading paths).
        linked = link_message(m, owner=self.owner)
        self.assertEqual(linked, self.req)
        # Classification must not raise and stays within the choices.
        classification, confidence, snippet = classify(m)
        self.assertIn(
            classification,
            ["delivery_failure", "auto_ack", "identity_verification_required",
             "info_requested", "processing", "rejected", "removal_confirmed",
             "ambiguous"],
        )
        self.assertLessEqual(len(snippet), 500)
        # Persistence must not raise; the snippet stays bounded and
        # carries no raw invalid bytes (body decoding uses errors=replace;
        # no surrogate escapes may leak into stored text).
        row = persist_inbound(m, request=self.req, connection=None, uid="1")
        self.assertIsNotNone(row)
        self.assertLessEqual(len(row.snippet), 500)
        for surrogate in ("\udcff", "\udcfe"):
            self.assertNotIn(surrogate, row.snippet)


class LinkTests(PipelineFixtureMixin, TestCase):
    def setUp(self):
        self.make_fixtures()
        self.req = self.make_request(reply_token="abc123")

    def test_link_by_subject_token(self):
        m = parse(msg_bytes(subject="[UVR-abc123] Re: your removal request"))
        self.assertEqual(link_message(m, owner=self.owner), self.req)
        self.assertEqual(link_message(m), self.req)  # owner=None links too

    def test_link_by_message_id_threading(self):
        SubmissionAttempt.objects.create(
            removal_request=self.req,
            channel="email",
            idempotency_key="k-thread-1",
            state="sent",
            delivery_ref="<mid-1@unveil.invalid>",
        )
        m = parse(msg_bytes(in_reply_to="<mid-1@unveil.invalid>"))
        self.assertEqual(link_message(m, owner=self.owner), self.req)
        m2 = parse(
            msg_bytes(references="<other@x.invalid> <mid-1@unveil.invalid>")
        )
        self.assertEqual(link_message(m2, owner=self.owner), self.req)

    def test_link_owner_scope_rejects_cross_user(self):
        # A token belonging to the owner's request must not link for
        # another user.
        m = parse(msg_bytes(subject="[UVR-abc123]"))
        self.assertIsNone(link_message(m, owner=self.other))
        # Threading cross-user: an attempt on the owner's request does not
        # link for another user.
        SubmissionAttempt.objects.create(
            removal_request=self.req,
            channel="email",
            idempotency_key="k-thread-2",
            state="sent",
            delivery_ref="<mid-2@unveil.invalid>",
        )
        m2 = parse(msg_bytes(in_reply_to="<mid-2@unveil.invalid>"))
        self.assertIsNone(link_message(m2, owner=self.other))

    def test_sender_or_subject_alone_never_links(self):
        m = parse(
            msg_bytes(
                subject="We removed your data!",
                frm="privacy@spokeo.invalid",
                body="You are no longer listed. Reference 4482.",
            )
        )
        self.assertIsNone(link_message(m, owner=self.owner))
        self.assertIsNone(link_message(m))

    def test_encoded_subject_token_links(self):
        # Review Focus #2: RFC2047 encoded-word subject still carries the token.
        raw_subject = "Re: [UVR-abc123] your request"
        encoded = "=?utf-8?B?" + base64.b64encode(raw_subject.encode()).decode() + "?="
        m = parse(msg_bytes(subject=encoded))
        self.assertEqual(link_message(m, owner=self.owner), self.req)

    def test_near_miss_token_does_not_link(self):
        m = parse(msg_bytes(subject="[UVR-abc124]"))
        self.assertIsNone(link_message(m, owner=self.owner))

    def test_unknown_token_falls_through_to_threading(self):
        SubmissionAttempt.objects.create(
            removal_request=self.req,
            channel="email",
            idempotency_key="k-thread-3",
            state="sent",
            delivery_ref="<mid-3@unveil.invalid>",
        )
        m = parse(
            msg_bytes(
                subject="[UVR-nomatch] Re:",
                in_reply_to="<mid-3@unveil.invalid>",
            )
        )
        self.assertEqual(link_message(m, owner=self.owner), self.req)

    def test_threading_owner_prefers_own_attempt_when_refs_collide(self):
        # M9 B-3: delivery_ref is NOT unique — an unordered .first() on
        # the global query could pick another user's attempt and silently
        # fail to link the legitimate reply (integrity, not exposure: the
        # post-filter prevents leaks). The lookup must be owner-scoped
        # and deterministic.
        other_req = self.make_request(owner_profile=self.other_profile)
        # The other user's attempt has the LOWER id and the SAME ref.
        SubmissionAttempt.objects.create(
            removal_request=other_req,
            channel="email",
            idempotency_key="k-collide-other",
            state="sent",
            delivery_ref="<mid-collide@unveil.invalid>",
        )
        self._attempt("<mid-collide@unveil.invalid>", "k-collide-mine")
        m = parse(msg_bytes(in_reply_to="<mid-collide@unveil.invalid>"))
        self.assertEqual(link_message(m, owner=self.owner), self.req)
        self.assertEqual(link_message(m, owner=self.other), other_req)

    # -- adversarial-review fix #2: bounded thread inspection ----------------

    def _attempt(self, delivery_ref, key):
        SubmissionAttempt.objects.create(
            removal_request=self.req,
            channel="email",
            idempotency_key=key,
            state="sent",
            delivery_ref=delivery_ref,
        )

    def test_pathological_references_header_is_bounded(self):
        # A hostile/buggy mail with a 5000-token References header must
        # not produce 5000 DB lookups: the tail window (direct parent is
        # the LAST token) is inspected, bounded.
        self._attempt("<parent@b.invalid>", "k-big-1")
        junk = " ".join(f"<junk{i}@x.invalid>" for i in range(5000))
        m = parse(msg_bytes(references=f"{junk} <parent@b.invalid>"))
        # 10 token lookups (MAX_THREAD_TOKENS_PER_HEADER) + 2 FK fetches
        # on the hit (removal_request, then profile for the owner check).
        with self.assertNumQueries(12):
            linked = link_message(m, owner=self.owner)
        self.assertEqual(linked, self.req)

    def test_threading_token_outside_tail_window_not_examined(self):
        # The bounded-window trade-off is explicit: a token buried at the
        # head of a 5000-token References header is NOT examined (the
        # subject token remains the primary link for exotic chains).
        self._attempt("<junk0@x.invalid>", "k-big-2")
        junk = " ".join(f"<junk{i}@x.invalid>" for i in range(5000))
        m = parse(msg_bytes(references=junk))
        with self.assertNumQueries(10):
            linked = link_message(m, owner=self.owner)
        self.assertIsNone(linked)

    def test_in_reply_to_checked_independently_of_huge_references(self):
        # The direct parent in In-Reply-To links even when References is
        # pathological — and short-circuits the References scan.
        self._attempt("<parent@b.invalid>", "k-big-3")
        junk = " ".join(f"<junk{i}@x.invalid>" for i in range(5000))
        m = parse(msg_bytes(in_reply_to="<parent@b.invalid>", references=junk))
        # 1 lookup (In-Reply-To hit short-circuits the References scan)
        # + 2 FK fetches on the hit.
        with self.assertNumQueries(3):
            linked = link_message(m, owner=self.owner)
        self.assertEqual(linked, self.req)

    def test_huge_single_header_value_truncated(self):
        # A 500KB single-token header value is tail-truncated before
        # tokenizing: bounded work, no crash, no link.
        m = parse(msg_bytes(references="x" * 500_000))
        with self.assertNumQueries(1):
            linked = link_message(m, owner=self.owner)
        self.assertIsNone(linked)

    def test_delivery_ref_is_indexed(self):
        # Threading lookups hit delivery_ref per token; without an index
        # each is a full table scan (adversarial-review fix #2). The
        # migration existence is enforced by `makemigrations --check`.
        field = SubmissionAttempt._meta.get_field("delivery_ref")
        self.assertTrue(field.db_index)


class PersistTests(PipelineFixtureMixin, TestCase):
    def setUp(self):
        self.make_fixtures()
        self.req = self.make_request(reply_token="abc123")
        self.conn = self.make_connection()

    def test_persist_stores_redacted_snippet_only(self):
        m = parse(
            msg_bytes(
                subject="Removed",
                message_id="<r1@broker.invalid>",
                body="Contact someone@example.invalid or call +1 (555) 987-6543.",
            )
        )
        row = persist_inbound(
            m, request=self.req, connection=self.conn, uid="7", uid_validity="1"
        )
        self.assertIsNotNone(row)
        self.assertEqual(row.classification, "removal_confirmed")
        self.assertIn("[redacted]", row.snippet)
        self.assertNotIn("someone@example.invalid", row.snippet)
        self.assertNotIn("987", row.snippet)
        self.assertNotIn("555", row.snippet)
        self.assertEqual(row.message_id, "<r1@broker.invalid>")
        self.assertEqual(row.source_uid, "7")
        self.assertEqual(row.uid_validity, "1")
        self.assertEqual(row.mailbox_connection_id, self.conn.pk)
        self.assertEqual(row.removal_request_id, self.req.pk)
        self.assertLessEqual(len(row.snippet), 500)

    def test_duplicate_message_id_skipped(self):
        m = parse(msg_bytes(subject="Removed", message_id="<dup@broker.invalid>"))
        first = persist_inbound(m, request=self.req, connection=self.conn)
        self.assertIsNotNone(first)
        second = persist_inbound(m, request=self.req, connection=self.conn)
        self.assertIsNone(second)
        self.assertEqual(
            InboundMessage.objects.filter(message_id="<dup@broker.invalid>").count(), 1
        )
        # A different connection is a different dedupe scope.
        conn2 = self.make_connection(email_address="pipe2@mail.invalid")
        third = persist_inbound(m, request=self.req, connection=conn2)
        self.assertIsNotNone(third)

    def test_empty_message_id_persists_without_dedupe(self):
        m = parse(msg_bytes(subject="Removed"))  # no Message-ID header
        first = persist_inbound(m, request=self.req, connection=self.conn)
        second = persist_inbound(m, request=self.req, connection=self.conn)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(
            InboundMessage.objects.filter(mailbox_connection=self.conn).count(), 2
        )

    def test_operator_branch_persist_without_connection(self):
        m = parse(msg_bytes(subject="Removed", message_id="<op@broker.invalid>"))
        row = persist_inbound(m, request=self.req)
        self.assertIsNone(row.mailbox_connection_id)
        # Dedupe still applies within the null-connection scope.
        again = persist_inbound(m, request=self.req)
        self.assertIsNone(again)


class GateTests(PipelineFixtureMixin, TestCase):
    def setUp(self):
        self.make_fixtures()
        self.req = self.make_request(state="SENT")
        self.conn = self.make_connection()

    def test_gate_rules(self):
        self.assertEqual(gate_transition(self.req, "auto_ack", "high"), "ACKNOWLEDGED")
        # Medium/low never auto-transition (spec §5.6, owner-confirmed).
        self.assertIsNone(gate_transition(self.req, "auto_ack", "medium"))
        self.assertIsNone(gate_transition(self.req, "auto_ack", "low"))
        self.assertIsNone(gate_transition(self.req, "removal_confirmed", "medium"))
        # Unmapped class.
        self.assertIsNone(gate_transition(self.req, "ambiguous", "high"))
        self.assertIsNone(gate_transition(self.req, "delivery_failure", "high"))
        # Illegal transition for the current state.
        closed = self.make_request(state="CLOSED_NO_MATCH")
        self.assertIsNone(gate_transition(closed, "auto_ack", "high"))
        # removal_confirmed maps to broker claim only — never VERIFIED_REMOVED.
        self.assertEqual(
            gate_transition(self.req, "removal_confirmed", "high"),
            "BROKER_CLAIMS_REMOVED",
        )
        self.assertNotIn("VERIFIED_REMOVED", TRANSITION_MAP.values())

    def test_transition_applied_only_for_high(self):
        high = parse(
            msg_bytes(
                subject="Automated acknowledgement",
                message_id="<g1@b.invalid>",
                body="",
            )
        )
        high["Auto-Submitted"] = "auto-replied"
        row = persist_inbound(high, request=self.req, connection=self.conn)
        self.assertIsNotNone(row)
        self.req.refresh_from_db()
        self.assertEqual(self.req.state, "ACKNOWLEDGED")

        # Only one ACTIVE request may exist per (profile, broker) —
        # req2 gets its own broker.
        broker2 = Broker.objects.create(
            slug="pipe-broker-2", name="Pipe Broker 2 (fictional)"
        )
        req2 = RemovalRequest.objects.create(
            profile=self.profile,
            broker=broker2,
            jurisdiction=self.jurisdiction,
            state="SENT",
        )
        medium = parse(
            msg_bytes(subject="Your request is being processed", message_id="<g2@b.invalid>")
        )
        row2 = persist_inbound(medium, request=req2, connection=self.conn)
        self.assertIsNotNone(row2)
        req2.refresh_from_db()
        self.assertEqual(req2.state, "SENT")  # medium ⇒ recorded, no transition

    def test_oversized_marker_row(self):
        row = persist_oversized(
            request=self.req, connection=self.conn, uid="9", uid_validity="1"
        )
        self.assertEqual(row.classification, "ambiguous")
        self.assertEqual(row.confidence, "low")
        self.assertEqual(row.snippet, OVERSIZED_SNIPPET)
        self.assertEqual(row.source_uid, "9")
        self.assertEqual(row.uid_validity, "1")


class EnqueueTests(PipelineFixtureMixin, TestCase):
    def setUp(self):
        self.make_fixtures()
        self.conn = self.make_connection()

    def test_enqueue_guard(self):
        from core.models import ScheduledJob

        created = enqueue_mailbox_poll(self.conn)
        self.assertTrue(created)
        job = ScheduledJob.objects.get(payload__connection_id=self.conn.pk)
        self.assertEqual(job.job_type, "email_poll")
        self.assertEqual(job.owner_id, self.owner.pk)
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        # A pending job already exists ⇒ guard skips.
        self.assertFalse(enqueue_mailbox_poll(self.conn))
        self.assertEqual(
            ScheduledJob.objects.filter(payload__connection_id=self.conn.pk).count(), 1
        )
        # After completion, a successor may be enqueued.
        job.complete()
        self.assertTrue(enqueue_mailbox_poll(self.conn))
        self.assertEqual(
            ScheduledJob.objects.filter(payload__connection_id=self.conn.pk).count(), 2
        )


class PollStatsTests(TestCase):
    def test_defaults_are_zero(self):
        stats = PollStats()
        self.assertEqual(
            (
                stats.fetched,
                stats.linked,
                stats.dropped_unlinked,
                stats.persisted,
                stats.transitions,
                stats.oversized,
            ),
            (0, 0, 0, 0, 0, 0),
        )