"""IMAP client abstraction with production client and synthetic double (M5, M8).

M5 shipped the ``ImapClient`` abstraction and the ``FakeImap`` test
double. M8 upgrades ``RealImapClient`` to production grade (spec:
docs/superpowers/specs/2026-12-28-imap-mailbox-integration-design.md §8):

- TLS certificate + hostname validation by default
  (``ssl.create_default_context()``). The ``ssl_context`` parameter exists
  solely for tests against the synthetic CA — there is no code path that
  disables verification in production use.
- Socket timeouts on connect and I/O.
- XOAUTH2 (OAuth2 bearer) or LOGIN authentication.
- Read-only production path: ``connect()`` uses EXAMINE and never mutates
  mailbox state. The legacy ``\\Seen`` workflow (``fetch_unseen`` /
  ``mark_seen``) keeps read-write SELECT and exists only for the operator
  env-var mailbox path.

Tests never contact a real IMAP server: the protocol-level fake lives in
``core/tests/imap_test_server.py``.
"""

import email
import imaplib
import re
import ssl
from abc import ABC, abstractmethod
from email.policy import default


class ImapClient(ABC):
    @abstractmethod
    def fetch_unseen(self, max_messages=50, max_size_bytes=256 * 1024):
        pass

    @abstractmethod
    def mark_seen(self, uid):
        pass


# Header fields fetched for linking decisions (M8 spec §5.4 header-first:
# unrelated mail bodies are never downloaded).
LINK_HEADER_FIELDS = (
    "SUBJECT FROM TO MESSAGE-ID IN-REPLY-TO REFERENCES "
    "AUTO-SUBMITTED PRECEDENCE STATUS X-DSN-Action"
)

_STATUS_UIDVALIDITY_RE = re.compile(rb"UIDVALIDITY\s+(\d+)")
_STATUS_UIDNEXT_RE = re.compile(rb"UIDNEXT\s+(\d+)")


def _fetch_bytes(data):
    """Concatenate imaplib FETCH response fragments into bytes."""
    if not data:
        return b""
    parts = []
    for item in data:
        if isinstance(item, tuple):
            parts.append(item[0] or b"")
        elif isinstance(item, bytes):
            parts.append(item)
    return b" ".join(parts)


def _fetch_literal(data):
    """Extract the literal payload from an imaplib FETCH response, if any."""
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return None


class RealImapClient(ImapClient):
    """Production IMAP client (M8). Legacy-compatible constructor.

    ``use_ssl=False`` (plaintext) exists solely for the legacy operator
    env-var path (explicit ``UNVEIL_IMAP_SSL=false`` opt-in); per-user
    connections are always constructed with TLS. ``ssl_context`` exists
    solely for tests against the synthetic CA.
    """

    def __init__(
        self,
        host,
        port,
        user,
        password,
        use_ssl=True,
        *,
        timeout=30,
        oauth2_token=None,
        ssl_context=None,
    ):
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.use_ssl = use_ssl
        self.timeout = timeout
        self.oauth2_token = oauth2_token
        self._ssl_context = ssl_context
        self._conn = None

    # -- connection (production path: read-only) ---------------------------

    def _make_socket(self):
        if self.use_ssl:
            context = self._ssl_context or ssl.create_default_context()
            return imaplib.IMAP4_SSL(
                self.host, self.port, ssl_context=context, timeout=self.timeout
            )
        return imaplib.IMAP4(self.host, self.port, timeout=self.timeout)

    def _authenticate(self, conn):
        if self.oauth2_token:
            bearer = (
                f"user={self.user}\x01auth=Bearer {self.oauth2_token}\x01\x01"
            ).encode("utf-8")
            # imaplib base64-encodes the authenticator's return value
            # itself (verified against CPython 3.11 _Authenticator.encode).
            conn.authenticate("XOAUTH2", lambda _challenge: bearer)
        else:
            conn.login(self.user, self.password)

    def _shutdown_quietly(self, conn):
        try:
            conn.shutdown()
        except Exception:
            pass

    def connect(self):
        """Production connect: TLS-validated socket, auth, read-only EXAMINE.

        Raises on auth/socket failure (the job layer classifies errors).
        On failure ``self._conn`` stays None so ``close()`` remains safe.
        EXAMINE means the mailbox is never mutated: no \\Seen side effects,
        no STORE possible (spec §5.3).
        """
        if self._conn is not None:
            return
        conn = self._make_socket()
        try:
            self._authenticate(conn)
            conn.select("INBOX", readonly=True)
        except BaseException:
            self._shutdown_quietly(conn)
            raise
        self._conn = conn

    def mailbox_status(self):
        """Return ``(uid_validity, uid_next)`` via STATUS; degrade to ("", 0).

        Malformed or missing STATUS data never raises — callers treat
        ("", 0) as "unknown epoch" and adopt forward-only per spec §5.7.
        """
        if self._conn is None:
            self.connect()
        try:
            typ, data = self._conn.status("INBOX", "(UIDVALIDITY UIDNEXT)")
        except Exception:
            return ("", 0)
        if typ != "OK" or not data or data[0] is None:
            return ("", 0)
        raw = b" ".join(
            part if isinstance(part, bytes) else b"" for part in data
        )
        validity = _STATUS_UIDVALIDITY_RE.search(raw)
        uid_next = _STATUS_UIDNEXT_RE.search(raw)
        if not validity or not uid_next:
            return ("", 0)
        return (validity.group(1).decode("ascii"), int(uid_next.group(1)))

    # -- UID cursor sync primitives (M8 spec §5.7(1)/§8) --------------------

    def fetch_since(self, cursor_uid, max_messages=50):
        """Headers-only fetch of UIDs >= cursor (INCLUSIVE), ascending, bounded.

        The cursor holds "the next UID eligible for processing" (the server's
        ``UIDNEXT`` at bootstrap), so the inclusive search skips every
        pre-existing UID while still catching the first message arriving
        after connect. Bodies are NEVER downloaded here — linking decides
        that (spec §5.4 header-first). Per-UID fetch failures are skipped,
        not fatal.
        """
        if self._conn is None:
            self.connect()
        cursor = max(0, int(cursor_uid))
        try:
            typ, data = self._conn.uid("SEARCH", "UID", f"{cursor}:*")
        except Exception:
            return []
        if typ != "OK" or not data or data[0] is None:
            return []
        uids = data[0].split()[:max_messages]
        result = []
        for raw_uid in uids:
            uid = raw_uid.decode("utf-8") if isinstance(raw_uid, bytes) else str(raw_uid)
            try:
                typ, msg_data = self._conn.uid(
                    "FETCH",
                    uid,
                    f"(BODY.PEEK[HEADER.FIELDS ({LINK_HEADER_FIELDS})])",
                )
            except Exception:
                continue
            if typ != "OK" or not msg_data or msg_data[0] is None:
                continue
            item = msg_data[0]
            header_bytes = (
                item[1] if isinstance(item, tuple) and len(item) >= 2 else None
            )
            if header_bytes is None:
                continue
            result.append((uid, email.message_from_bytes(header_bytes)))
        return result

    def fetch_body(self, uid, max_size_bytes=256 * 1024):
        """Size-checked ``BODY.PEEK[]`` fetch; None when over limit/unknown.

        The ``RFC822.SIZE`` check happens BEFORE any body download, so
        oversized mail never crosses the wire. An unknown size degrades to
        None rather than downloading blindly; protocol failures raise
        ``imaplib.IMAP4.error`` for the job layer to classify as transient.
        """
        if self._conn is None:
            self.connect()
        typ, data = self._conn.uid("FETCH", uid, "(RFC822.SIZE)")
        if typ != "OK":
            raise imaplib.IMAP4.error(f"UID FETCH {uid} (RFC822.SIZE) failed")
        match = re.search(rb"RFC822\.SIZE\s+(\d+)", _fetch_bytes(data))
        if not match:
            return None
        if int(match.group(1)) > max_size_bytes:
            return None
        typ, data = self._conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if typ != "OK":
            raise imaplib.IMAP4.error(f"UID FETCH {uid} (BODY.PEEK[]) failed")
        payload = _fetch_literal(data)
        if payload is None:
            raise imaplib.IMAP4.error(
                f"UID FETCH {uid} (BODY.PEEK[]) returned no literal"
            )
        return payload

    def close(self):
        """Idempotent logout; swallows every socket error."""
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.logout()
        except Exception:
            pass
        self._shutdown_quietly(conn)

    # -- legacy \Seen workflow (operator env-var mailbox only) --------------

    def _connect_legacy(self):
        conn = self._make_socket()
        try:
            self._authenticate(conn)
            conn.select("INBOX")  # read-write: legacy mark_seen needs STORE
        except BaseException:
            self._shutdown_quietly(conn)
            raise
        self._conn = conn

    def fetch_unseen(self, max_messages=50, max_size_bytes=256 * 1024):
        if self._conn is None:
            self._connect_legacy()
        typ, data = self._conn.search(None, "UNSEEN")
        if typ != "OK":
            return []
        uids = data[0].split()[:max_messages]
        result = []
        for uid in uids:
            # M9 B-1: size pre-check BEFORE any download (same pattern as
            # fetch_body) — a hostile or buggy server's oversized message
            # must never cross the wire on the legacy path either. A
            # failing size probe degrades to the download (legacy path is
            # operator-only and bounded by max_messages).
            try:
                typ_size, size_data = self._conn.fetch(uid, "(RFC822.SIZE)")
                if typ_size == "OK":
                    match = re.search(
                        rb"RFC822\.SIZE\s+(\d+)", _fetch_bytes(size_data)
                    )
                    if match and int(match.group(1)) > max_size_bytes:
                        continue
            except Exception:
                pass  # probe failure is not fatal; fall through to download
            typ, msg_data = self._conn.fetch(uid, "(RFC822)")
            if typ != "OK":
                continue
            raw = msg_data[0][1]
            if len(raw) > max_size_bytes:
                # Defense in depth: the server-reported size may lie.
                continue
            msg = email.message_from_bytes(raw, policy=default)
            result.append(
                (uid.decode("utf-8") if isinstance(uid, bytes) else str(uid), msg)
            )
        return result

    def mark_seen(self, uid):
        if self._conn is None:
            return
        self._conn.store(uid, "+FLAGS", "\\Seen")


class FakeImap(ImapClient):
    def __init__(self, messages=None):
        self._messages = list(messages or [])
        self.seen = set()
        self.fetched = []

    def fetch_unseen(self, max_messages=50, max_size_bytes=256 * 1024):
        result = []
        for idx, raw in enumerate(self._messages):
            if idx in self.seen:
                continue
            if len(raw.encode("utf-8")) > max_size_bytes:
                continue
            msg = email.message_from_string(raw, policy=default)
            result.append((str(idx), msg))
            self.fetched.append(idx)
        return result[:max_messages]

    def mark_seen(self, uid):
        try:
            self.seen.add(int(uid))
        except ValueError:
            self.seen.add(uid)

    def add(self, rfc822):
        self._messages.append(rfc822)