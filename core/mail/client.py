"""IMAP client abstraction with synthetic test double (M5).

Real IMAP access is gated behind UNVEIL_IMAP_* settings and requires
operator credentials -- out of scope for M5. FakeImap lets us test the
classification pipeline against handcrafted RFC822 messages.
"""

import email
import imaplib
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


class RealImapClient(ImapClient):
    def __init__(self, host, port, user, password, use_ssl=True):
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.use_ssl = use_ssl
        self._conn = None

    def _connect(self):
        if self.use_ssl:
            self._conn = imaplib.IMAP4_SSL(self.host, self.port, ssl_context=ssl.create_default_context())
        else:
            self._conn = imaplib.IMAP4(self.host, self.port)
        self._conn.login(self.user, self.password)
        self._conn.select("INBOX")

    def fetch_unseen(self, max_messages=50, max_size_bytes=256 * 1024):
        if self._conn is None:
            self._connect()
        typ, data = self._conn.search(None, "UNSEEN")
        if typ != "OK":
            return []
        uids = data[0].split()[:max_messages]
        result = []
        for uid in uids:
            typ, msg_data = self._conn.fetch(uid, "(RFC822)")
            if typ != "OK":
                continue
            raw = msg_data[0][1]
            if len(raw) > max_size_bytes:
                continue
            msg = email.message_from_bytes(raw, policy=default)
            result.append((uid.decode("utf-8") if isinstance(uid, bytes) else str(uid), msg))
        return result

    def mark_seen(self, uid):
        if self._conn is None:
            return
        self._conn.store(uid, "+FLAGS", "\\Seen")

    def close(self):
        if self._conn is not None:
            try:
                self._conn.logout()
            except Exception:
                pass
            self._conn = None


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
