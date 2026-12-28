"""Protocol-level fake IMAP4rev1 server for tests (M8, spec §11.1).

A loopback TLS server speaking the minimal IMAP subset the production
client uses. Deterministic: fixed mailboxes, fixed UIDs, injectable
delays (timeout tests), injectable auth failures, and injectable
malformed responses. Every connection records its command sequence so
tests can assert privacy-critical behavior (read-only EXAMINE, never
SELECT/STORE, no body fetch for unlinkable mail, bounded fetch counts).

Tests must never contact a real IMAP server.

Certificate handling: ``generate_test_cert`` produces a self-signed cert
(CN=localhost, SAN DNS=localhost + IP=127.0.0.1, 1-day validity) with the
``cryptography`` package; the client under test receives an ssl_context
trusting it. The production client keeps default validation (a test pins
that the default context REJECTS this cert).
"""

import binascii
import datetime
import ipaddress
import os
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field

# XOAUTH2 SASL bundle: user=<addr>\x01auth=Bearer <token>\x01\x01
_BUNDLE_RE = re.compile(
    rb"^user=(?P<user>[^\x01]+)\x01auth=Bearer (?P<token>[^\x01]+)\x01\x01$"
)

_UID_SEARCH_RE = re.compile(r"^SEARCH\s+UID\s+(\d+):(\*|\d+)\s*$", re.IGNORECASE)
_UID_FETCH_RE = re.compile(r"^FETCH\s+(\d+)\s+\((.*)\)\s*$", re.IGNORECASE | re.DOTALL)
_HEADER_FIELDS_RE = re.compile(r"HEADER\.FIELDS\s*\(([^)]*)\)", re.IGNORECASE)


def _header_subset(raw: bytes, fields_str: str) -> bytes:
    """Build the header-only literal for BODY.PEEK[HEADER.FIELDS (...)]."""
    import email as _email

    msg = _email.message_from_bytes(raw)  # legacy parser: raw header values
    wanted = {f.strip().lower() for f in fields_str.split() if f.strip()}
    lines = [
        f"{name}: {value}\r\n"
        for name, value in msg.items()
        if name.lower() in wanted
    ]
    return "".join(lines).encode("utf-8", "replace")


def generate_test_cert(dirpath):
    """Write a self-signed test cert+key into ``dirpath``; return paths."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = os.path.join(dirpath, "imap-test-cert.pem")
    key_path = os.path.join(dirpath, "imap-test-key.pem")
    with open(cert_path, "wb") as fh:
        fh.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as fh:
        fh.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
    return cert_path, key_path


@dataclass
class MailboxFixture:
    """A deterministic mailbox: UIDVALIDITY epoch + (uid, rfc822) messages.

    ``uid_next`` defaults to max-uid+1 (min 1). Messages are consumed by
    the UID SEARCH/FETCH handling (Task 6 extends the server for those).
    """

    uid_validity: str = "1"
    uid_next: int | None = None
    messages: list = field(default_factory=list)

    def resolved_uid_next(self) -> int:
        if self.uid_next is not None:
            return int(self.uid_next)
        if not self.messages:
            return 1
        return max(uid for uid, _ in self.messages) + 1

    def message_bytes(self, uid: int):
        for candidate_uid, rfc822 in self.messages:
            if int(candidate_uid) == int(uid):
                return rfc822.encode("utf-8") if isinstance(rfc822, str) else rfc822
        return None


class FakeImapServer:
    """Threaded loopback TLS IMAP4rev1 server for tests."""

    def __init__(self, cert_path, key_path, mailbox=None, host="127.0.0.1"):
        self.cert_path = cert_path
        self.key_path = key_path
        self.mailbox = mailbox if mailbox is not None else MailboxFixture()
        self.host = host

        # -- injectable behavior (set before start()) --
        self.auth_fail = False
        self.auth_expected_user = None
        self.auth_expected_password = None
        self.auth_expected_token = None
        self.delay_before_greeting = 0.0
        self.delay_before_response = {}  # command word -> seconds
        self.malformed_responses = set()  # command words answered with garbage+BAD
        self.malformed_uid_fetch = set()  # UID FETCH targets answered with garbage+BAD

        # -- observations --
        # One dict per connection: {"commands": [...], "authenticate_mechanisms":
        # [...], "saw_expected_password": bool, "saw_expected_token": bool}
        self.connections = []
        self._lock = threading.Lock()

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, 0))
        self._sock.listen(8)
        self._running = False
        self._accept_thread = None
        self._conn_threads = []

    @property
    def port(self):
        return self._sock.getsockname()[1]

    # -- lifecycle ----------------------------------------------------------

    def start(self):
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def stop(self):
        self._running = False
        try:
            self._sock.close()
        except OSError:
            pass
        for thread in [self._accept_thread, *self._conn_threads]:
            if thread is not None:
                thread.join(timeout=2)

    def reset_observations(self):
        with self._lock:
            self.connections = []

    # -- internals ------------------------------------------------------------

    def _accept_loop(self):
        while self._running:
            try:
                raw, _addr = self._sock.accept()
            except OSError:
                return
            thread = threading.Thread(
                target=self._handle_connection, args=(raw,), daemon=True
            )
            self._conn_threads.append(thread)
            thread.start()

    def _handle_connection(self, raw):
        rec = {
            "commands": [],
            "authenticate_mechanisms": [],
            "saw_expected_password": False,
            "saw_expected_token": False,
            "uid_searches": [],   # raw "SEARCH UID <start>:<end>" keys
            "uid_fetches": [],    # (uid:int, kind in size|headers|body)
            "seq": 0,
        }
        with self._lock:
            self.connections.append(rec)
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=self.cert_path, keyfile=self.key_path)
            conn = ctx.wrap_socket(raw, server_side=True)
        except OSError:
            try:
                raw.close()
            except OSError:
                pass
            return
        try:
            self._serve(conn, rec)
        except Exception:
            pass  # client aborts are expected noise in timeout tests
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve(self, conn, rec):
        conn.settimeout(15)
        if self.delay_before_greeting:
            time.sleep(self.delay_before_greeting)
        conn.sendall(b"* OK [ALERT] fake IMAP4rev1 ready\r\n")
        buf = b""
        while True:
            try:
                chunk = conn.recv(65536)
            except (OSError, ssl.SSLError):
                return
            if not chunk:
                return
            buf += chunk
            while b"\r\n" in buf:
                line, buf = buf.split(b"\r\n", 1)
                if line and not self._handle_line(conn, line, rec):
                    return

    def _record(self, rec, command):
        with self._lock:
            rec["commands"].append(command)

    def _next_seq(self, rec):
        with self._lock:
            rec["seq"] += 1
            return rec["seq"]

    def _handle_uid(self, conn, uid_rest, tag, rec):
        """UID SEARCH UID <start>:<end> and UID FETCH <uid> (<items>)."""
        uid_rest = uid_rest.strip()

        match = _UID_SEARCH_RE.match(uid_rest)
        if match:
            self._record(rec, "UID")
            with self._lock:
                rec["uid_searches"].append(uid_rest)
            start = int(match.group(1))
            end = None if match.group(2) == "*" else int(match.group(2))
            uids = [
                str(uid)
                for uid, _ in sorted(self.mailbox.messages, key=lambda t: int(t[0]))
                if int(uid) >= start and (end is None or int(uid) <= end)
            ]
            conn.sendall(
                f"* SEARCH {' '.join(uids)}\r\n{tag} OK search completed\r\n".encode("utf-8")
            )
            return True

        match = _UID_FETCH_RE.match(uid_rest)
        if match:
            self._record(rec, "UID")
            uid = int(match.group(1))
            items = match.group(2).strip()
            items_upper = items.upper()
            raw = self.mailbox.message_bytes(uid)
            if raw is None:
                # Unknown UID: OK with no FETCH data (client skips).
                conn.sendall(f"{tag} OK fetch completed\r\n".encode("utf-8"))
                return True
            if self.malformed_uid_fetch and uid in self.malformed_uid_fetch:
                conn.sendall(
                    b"* garbage-fetch-response\r\n"
                    + f"{tag} BAD malformed\r\n".encode("utf-8")
                )
                return True
            seq = self._next_seq(rec)
            if "RFC822.SIZE" in items_upper:
                with self._lock:
                    rec["uid_fetches"].append((uid, "size"))
                conn.sendall(
                    f"* {seq} FETCH (RFC822.SIZE {len(raw)})\r\n"
                    f"{tag} OK fetch completed\r\n".encode("utf-8")
                )
                return True
            if "BODY.PEEK[]" in items_upper or "BODY[]" in items_upper:
                with self._lock:
                    rec["uid_fetches"].append((uid, "body"))
                # RFC 3501: the literal is exactly {n} bytes and the
                # closing ")" follows immediately — an extra CRLF before
                # it desynchronizes imaplib's trailer parsing.
                conn.sendall(
                    f"* {seq} FETCH (BODY[] {{{len(raw)}}}\r\n".encode("utf-8")
                    + raw
                    + b")\r\n"
                    + f"{tag} OK fetch completed\r\n".encode("utf-8")
                )
                return True
            if "HEADER.FIELDS" in items_upper:
                with self._lock:
                    rec["uid_fetches"].append((uid, "headers"))
                fields_match = _HEADER_FIELDS_RE.search(items)
                fields = fields_match.group(1) if fields_match else ""
                literal = _header_subset(raw, fields)
                conn.sendall(
                    f"* {seq} FETCH (BODY[HEADER.FIELDS ({fields})] {{{len(literal)}}}\r\n".encode("utf-8")
                    + literal
                    + b")\r\n"
                    + f"{tag} OK fetch completed\r\n".encode("utf-8")
                )
                return True
            # Unsupported items: OK with no data.
            conn.sendall(f"{tag} OK fetch completed\r\n".encode("utf-8"))
            return True

        conn.sendall(f"{tag} BAD unknown UID command\r\n".encode("utf-8"))
        return True

    def _handle_line(self, conn, line, rec):
        """Process one client command line. False => close connection."""
        text = line.decode("utf-8", "replace")
        tag, _, rest = text.partition(" ")
        command = rest.split(" ", 1)[0].upper() if rest.strip() else ""

        delay = self.delay_before_response.get(command)
        if delay:
            time.sleep(delay)

        if command in self.malformed_responses:
            # Untagged garbage followed by a tagged BAD: imaplib skips the
            # garbage and surfaces BAD — degradation, not a hang.
            conn.sendall(
                b"* garbage-not-an-imap-response\r\n"
                + f"{tag} BAD malformed\r\n".encode("utf-8")
            )
            return True

        if command == "LOGIN":
            self._record(rec, "LOGIN")
            parts = rest.split(" ", 2)
            password = parts[2] if len(parts) > 2 else ""
            # imaplib quotes the password on the wire (self._quote).
            password = password.strip('"')
            ok = not self.auth_fail and (
                self.auth_expected_password is None
                or password == self.auth_expected_password
            )
            if ok and password == self.auth_expected_password:
                rec["saw_expected_password"] = True
            conn.sendall(
                f"{tag} {'OK' if ok else 'NO'} [PRIVACY] login "
                f"{'completed' if ok else 'failed'}\r\n".encode("utf-8")
            )
            return True

        if command == "AUTHENTICATE":
            self._record(rec, "AUTHENTICATE")
            mech = rest.split(" ", 1)[1].strip() if " " in rest else ""
            with self._lock:
                rec["authenticate_mechanisms"].append(mech)
            if mech != "XOAUTH2" or self.auth_fail:
                conn.sendall(f"{tag} BAD [PRIVACY] authentication failed\r\n".encode())
                return True
            # Empty continuation challenge; imaplib base64-encodes the
            # authenticator's bundle and sends it as one line.
            conn.sendall(b"+ \r\n")
            data = b""
            try:
                while b"\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
            except OSError:
                pass
            b64 = data.split(b"\r\n")[0].strip()
            try:
                decoded = binascii.a2b_base64(b64)
            except Exception:
                decoded = b""
            match = _BUNDLE_RE.match(decoded)
            ok = False
            if match:
                token = match.group("token").decode("utf-8", "replace")
                user = match.group("user").decode("utf-8", "replace")
                if self.auth_expected_token is not None:
                    ok = token == self.auth_expected_token
                    if ok:
                        rec["saw_expected_token"] = True
                else:
                    ok = True
                if self.auth_expected_user is not None and user != self.auth_expected_user:
                    ok = False
            conn.sendall(
                f"{tag} {'OK' if ok else 'BAD'} [PRIVACY] authentication "
                f"{'completed' if ok else 'failed'}\r\n".encode("utf-8")
            )
            return True

        if command == "UID":
            uid_rest = rest.split(" ", 1)[1] if " " in rest else ""
            return self._handle_uid(conn, uid_rest, tag, rec)

        if command == "CAPABILITY":
            # imaplib issues CAPABILITY during IMAP4 initialization.
            self._record(rec, "CAPABILITY")
            conn.sendall(b"* CAPABILITY IMAP4rev1 AUTH=XOAUTH2\r\n")
            conn.sendall(f"{tag} OK capability completed\r\n".encode("utf-8"))
            return True

        if command in ("EXAMINE", "SELECT"):
            self._record(rec, command)
            count = len(self.mailbox.messages)
            readonly = command == "EXAMINE"
            conn.sendall(
                f"* {count} EXISTS\r\n{tag} OK "
                f"[{'READ-ONLY' if readonly else 'READ-WRITE'}] "
                f"{'examine' if readonly else 'select'} completed\r\n".encode("utf-8")
            )
            return True

        if command == "STATUS":
            self._record(rec, "STATUS")
            fixture = self.mailbox
            conn.sendall(
                f"* STATUS INBOX (UIDVALIDITY {fixture.uid_validity} "
                f"UIDNEXT {fixture.resolved_uid_next()})\r\n"
                f"{tag} OK status completed\r\n".encode("utf-8")
            )
            return True

        if command == "NOOP":
            self._record(rec, "NOOP")
            conn.sendall(f"{tag} OK noop completed\r\n".encode("utf-8"))
            return True

        if command == "LOGOUT":
            self._record(rec, "LOGOUT")
            conn.sendall(
                f"* BYE fake server logging out\r\n{tag} OK logout completed\r\n".encode("utf-8")
            )
            return False

        self._record(rec, command or "??")
        conn.sendall(f"{tag} BAD unknown command\r\n".encode("utf-8"))
        return True