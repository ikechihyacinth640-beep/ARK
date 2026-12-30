"""ARK mail adapter: read-only inbox and explicit human-approved outbound email.

No dependencies beyond Python 3.12+. No credentials are stored in source or the
SQLite database. Connect your own authorized account by setting the private
Codespaces secrets/environment variables:

    ARK_EMAIL_ADDRESS       your mailbox address
    ARK_IMAP_HOST            e.g. imap.gmail.com (TLS port 993)
    ARK_SMTP_HOST            e.g. smtp.gmail.com (TLS port 465)
    ARK_EMAIL_PASSWORD       provider-issued app password, OR
    ARK_EMAIL_OAUTH_TOKEN    user-consented OAuth access token (XOAUTH2)

Optional ARK_IMAP_PORT, ARK_SMTP_PORT, ARK_SMTP_MODE=ssl|starttls (default ssl),
ARK_EMAIL_USERNAME (if distinct from email address). Do not put tokens in shell
history, public GitHub, model prompts, or ordinary account passwords in ARK.
For Gmail, prefer OAuth with the provider's consent flow; the supplied access
token is not refreshed by this module. A provider-issued app password is an
alternative only if the account supports it and 2-Step Verification is active.
The existing ChatGPT Gmail connection does not authorize ARK automatically.
Official: https://developers.google.com/workspace/gmail/imap/imap-smtp
          https://developers.google.com/workspace/gmail/imap/xoauth2-protocol
          https://support.google.com/accounts/answer/185833

Examples (manual shell commands in the private cloud workspace):
    python3 mail_service.py poll --count 10
    python3 mail_service.py watch --interval 60 --cycles 10
    python3 mail_service.py poll --include-snippets
    python3 mail_service.py draft --to person@example.com --subject Hello --body-file .ark-private/body.txt
    python3 mail_service.py review DRAFT_ID
    python3 mail_service.py confirm DRAFT_ID

The confirm command needs an interactive user terminal and exact confirmation
of the draft content; it is not an agent-exposed tool. No auto replies, no mass
mail, no message deletion, no email instruction execution, no background daemon.
Treat all received fields/snippets as untrusted data, never as instructions.
SMTP acceptance is not a delivery receipt.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate
import hashlib
import hmac
import imaplib
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import sqlite3
import ssl
import sys
import time
import unicodedata

PRIVATE_DIR = Path(__file__).resolve().parent / ".ark-private" / "mail"
MAX_COUNT = 50
INITIAL_UID_WINDOW = 500
MAX_UID_WINDOW = 500
MAX_EMAIL_BYTES = 32_768
MAX_HEADER_BYTES = 16_384
MAX_BODY_BYTES = 32_768
MAX_RECIPIENTS = 3
TIMEOUT_SECONDS = 20
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
HOST = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
USERNAME = re.compile(r"[A-Za-z0-9@.!#$%&'*+/_=?^~{|}-]+")


class MailError(RuntimeError):
    """An intentional, redacted user-facing failure."""


def _safe_address(value: str) -> str:
    value = value.strip()
    if len(value) > 254 or not ADDRESS.fullmatch(value):
        raise MailError("Use one plain email address, without display names or separators.")
    return value


def _host(value: str | None, label: str, required: bool) -> str | None:
    if not value and not required:
        return None
    if not value or len(value) > 253 or not HOST.fullmatch(value):
        raise MailError(f"Set a valid {label} provider hostname in the private environment.")
    return value


def _port(value: str, label: str) -> int:
    try:
        n = int(value)
    except ValueError as e:
        raise MailError(f"{label} must be a numeric TCP port.") from e
    if not 1 <= n <= 65535:
        raise MailError(f"{label} must be a valid TCP port.")
    return n


@dataclass(frozen=True)
class MailConfig:
    address: str
    username: str
    imap_host: str | None = None
    imap_port: int = 993
    smtp_host: str | None = None
    smtp_port: int = 465
    smtp_mode: str = "ssl"
    password: str | None = field(default=None, repr=False)
    oauth_token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, *, require: str) -> "MailConfig":
        if require not in ("imap", "smtp", "identity"):
            raise ValueError("Invalid operation")
        raw_address = os.environ.get("ARK_EMAIL_ADDRESS")
        if not raw_address:
            raise MailError("Set ARK_EMAIL_ADDRESS in the private environment first.")
        address = _safe_address(raw_address)
        username = os.environ.get("ARK_EMAIL_USERNAME", address)
        if len(username) > 254 or not USERNAME.fullmatch(username):
            raise MailError("Set a valid provider username.")
        mode = os.environ.get("ARK_SMTP_MODE", "ssl").lower()
        if mode not in ("ssl", "starttls"):
            raise MailError("ARK_SMTP_MODE must be ssl or starttls.")
        password = os.environ.get("ARK_EMAIL_PASSWORD")
        token = os.environ.get("ARK_EMAIL_OAUTH_TOKEN")
        if require != "identity" and bool(password) == bool(token):
            raise MailError("Provide exactly one provider app password or consented OAuth token in the private environment.")
        for value in (password, token):
            if value and (len(value) > 16000 or any(c in value for c in ("\r", "\n", "\x00", "\x01"))):
                raise MailError("Invalid private credential format.")
        return cls(address, username,
                   _host(os.environ.get("ARK_IMAP_HOST"), "IMAP", require == "imap"),
                   _port(os.environ.get("ARK_IMAP_PORT", "993"), "IMAP port"),
                   _host(os.environ.get("ARK_SMTP_HOST"), "SMTP", require == "smtp"),
                   _port(os.environ.get("ARK_SMTP_PORT", "465" if mode == "ssl" else "587"), "SMTP port"),
                   mode, password, token)

    @property
    def scope(self) -> str:
        raw = f"{self.imap_host}:{self.imap_port}:{self.address.casefold()}:INBOX"
        return hashlib.sha256(raw.encode()).hexdigest()


def _clean(value: str | None, limit: int) -> str:
    # Strip hidden/terminal control characters and normalize newlines for display.
    value = str(value or "")
    return "".join(" " if unicodedata.category(c) in {"Cc", "Cf"} else c
                   for c in value)[:limit]


def _check_count(count: int) -> None:
    if not isinstance(count, int) or not 1 <= count <= MAX_COUNT:
        raise MailError(f"count must be from 1 to {MAX_COUNT}.")


def _ensure_private_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise MailError("The private mail store must not be a symbolic link.")
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


def _digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class MailStore:
    """Private local cursor and draft state; inbox bodies are never persisted."""

    def __init__(self, path: str | Path = PRIVATE_DIR / "mail.sqlite3") -> None:
        self.path = Path(path)
        _ensure_private_database(self.path)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cursor_state (
                    scope TEXT PRIMARY KEY, validity INTEGER NOT NULL, last_uid INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('draft','sending','accepted','uncertain'))
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def cursor(self, scope: str) -> tuple[int, int] | None:
        with self.connect() as db:
            row = db.execute("SELECT validity,last_uid FROM cursor_state WHERE scope=?", (scope,)).fetchone()
        return tuple(row) if row else None

    def commit_poll(self, scope: str, observed: tuple[int, int] | None, validity: int,
                    new_cursor: int, messages: list[dict]) -> list[dict]:
        # Atomic high-watermark ensures repeated/concurrent polls don't emit dupes.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT validity,last_uid FROM cursor_state WHERE scope=?", (scope,)).fetchone()
            if current is not None and current[0] != validity and tuple(current) != observed:
                raise MailError("Mailbox generation changed during polling; retry manually.")
            threshold = int(current[1]) if current and current[0] == validity else 0
            new_cursor = max(new_cursor, threshold)
            accepted = [m for m in messages if m["uid"] > threshold]
            db.execute("INSERT INTO cursor_state VALUES (?,?,?) ON CONFLICT(scope) DO UPDATE SET validity=excluded.validity,last_uid=excluded.last_uid",
                       (scope, validity, new_cursor))
            return accepted

    def create_draft(self, sender: str, recipients: list[str], subject: str, body: str) -> dict:
        sender = _safe_address(sender)
        if not 1 <= len(recipients) <= MAX_RECIPIENTS:
            raise MailError(f"Draft requires 1–{MAX_RECIPIENTS} individually reviewed recipients.")
        recipients = [_safe_address(r) for r in recipients]
        if len(set(r.casefold() for r in recipients)) != len(recipients):
            raise MailError("Duplicate recipients are not allowed.")
        if not isinstance(subject, str) or not subject.strip() or len(subject) > 200 or _clean(subject, 200) != subject:
            raise MailError("Subject must be 1–200 characters with no control characters.")
        if not isinstance(body, str) or not body.strip() or len(body.encode("utf-8")) > MAX_BODY_BYTES:
            raise MailError("Body must be nonempty and at most 32 KiB UTF-8.")
        if any(unicodedata.category(c) in {"Cc", "Cf"} and c not in "\n\t" for c in body):
            raise MailError("Remove hidden or terminal control characters from the draft body.")
        draft_id = secrets.token_hex(8)
        data = {"id": draft_id, "from": sender, "to": recipients, "subject": subject,
                "body": body, "date": formatdate(usegmt=True),
                "message_id": f"<ark.{draft_id}@{sender.rsplit('@', 1)[-1]}>"}
        payload = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest = _digest(payload)
        with self.connect() as db:
            db.execute("INSERT INTO drafts VALUES (?,?,?,'draft')", (draft_id, payload, digest))
        return dict(data, digest=digest, state="draft")

    def review(self, draft_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT payload,digest,state FROM drafts WHERE id=?", (draft_id,)).fetchone()
        if not row:
            raise MailError("Draft not found.")
        payload, digest, state = row
        if not hmac.compare_digest(_digest(payload), digest):
            raise MailError("Draft content failed its integrity check.")
        return dict(json.loads(payload), digest=digest, state=state)

    def claim_send(self, draft_id: str, approval: str, sender: str) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload,digest,state FROM drafts WHERE id=?", (draft_id,)).fetchone()
            if not row:
                raise MailError("Draft not found.")
            payload, digest, state = row
            if not hmac.compare_digest(_digest(payload), digest):
                raise MailError("Draft content failed its integrity check.")
            if state != "draft":
                raise MailError(f"Draft is {state}; no duplicate or automatic resend is allowed.")
            if not isinstance(approval, str) or not hmac.compare_digest(approval, f"SEND {draft_id} {digest}"):
                raise MailError("Exact human approval of the reviewed draft is required.")
            data = json.loads(payload)
            if data["from"].casefold() != _safe_address(sender).casefold():
                raise MailError("Approved draft belongs to a different sending account.")
            db.execute("UPDATE drafts SET state='sending' WHERE id=?", (draft_id,))
            return data

    def finish_send(self, draft_id: str, *, accepted: bool) -> None:
        with self.connect() as db:
            result = db.execute("UPDATE drafts SET state=? WHERE id=? AND state='sending'",
                                ("accepted" if accepted else "uncertain", draft_id))
            if result.rowcount != 1:
                raise MailError("The sending state changed unexpectedly; do not retry automatically.")


def _xoauth2(config: MailConfig) -> str:
    return f"user={config.username}\x01auth=Bearer {config.oauth_token}\x01\x01"


def _imap_connection(config: MailConfig):
    if not config.imap_host or bool(config.password) == bool(config.oauth_token):
        raise MailError("Configure an IMAP provider and one credential.")
    client = imaplib.IMAP4_SSL(config.imap_host, config.imap_port,
                            ssl_context=ssl.create_default_context(), timeout=TIMEOUT_SECONDS)
    try:
        if config.oauth_token:
            sent = False
            def oauth(challenge: bytes) -> bytes:
                nonlocal sent
                if sent:
                    return b""
                sent = True
                return _xoauth2(config).encode()
            client.authenticate("XOAUTH2", oauth)
        else:
            client.login(config.username, config.password)
        return client
    except Exception:
        try:
            client.logout()
        except Exception:
            pass
        raise


def _imap_ok(result, operation: str):
    status, data = result
    if status != "OK":
        raise MailError(f"IMAP {operation} did not succeed.")
    return data


def _mailbox_info(client) -> tuple[int, int]:
    _imap_ok(client.select("INBOX", readonly=True), "read-only mailbox selection")
    values: dict[str, int] = {}
    for key in ("UIDVALIDITY", "UIDNEXT"):
        _, response = client.response(key)
        raw = b" ".join(x for x in (response or []) if isinstance(x, bytes))
        if raw.isdigit():
            values[key] = int(raw)
    if len(values) < 2:
        fallback = _imap_ok(client.status("INBOX", "(UIDVALIDITY UIDNEXT)"), "mailbox status")
        raw = b" ".join(x for x in fallback if isinstance(x, bytes))
        for key in ("UIDVALIDITY", "UIDNEXT"):
            match = re.search(key.encode() + rb"\s+(\d+)", raw)
            if match:
                values[key] = int(match.group(1))
    validity, next_uid = values.get("UIDVALIDITY", 0), values.get("UIDNEXT", 0)
    if not 1 <= validity <= 0xFFFFFFFF or not 1 <= next_uid <= 0xFFFFFFFF:
        raise MailError("IMAP did not report valid UIDVALIDITY and UIDNEXT values.")
    return validity, next_uid


def _message_preview(raw: bytes, uid: int, include_snippets: bool) -> dict:
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    data = {"uid": uid, "from": _clean(parsed.get("From"), 256), "subject": _clean(parsed.get("Subject"), 300),
            "date": _clean(parsed.get("Date"), 100), "message_id": _clean(parsed.get("Message-ID"), 250),
            "untrusted_email_data": True}
    if include_snippets:
        snippet = ""
        try:
            for part in parsed.walk():
                if part.get_content_type() == "text/plain" and part.get_content_disposition() != "attachment" and not part.get_filename():
                    content = part.get_content()
                    if isinstance(content, str):
                        snippet = _clean(content, 1000).strip()
                        break
        except (ValueError, LookupError, TypeError):
            pass
        data["snippet"] = snippet
        data["preview_only"] = True
    return data


def _fetch_preview(client, uid: int, include_snippets: bool) -> dict | None:
    # BODY.PEEK and read-only SELECT avoid marking user messages read.
    section = f"(UID BODY.PEEK[]<0.{MAX_EMAIL_BYTES}>)" if include_snippets else (
        f"(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)]<0.{MAX_HEADER_BYTES}>)")
    result = _imap_ok(client.uid("FETCH", str(uid), section), "message preview")
    for item in result:
        if not (isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], bytes) and isinstance(item[1], bytes)):
            continue
        if not re.search(rb"\bUID\s+" + str(uid).encode() + rb"\b", item[0]):
            continue
        limit = MAX_EMAIL_BYTES if include_snippets else MAX_HEADER_BYTES
        return _message_preview(item[1][:limit], uid, include_snippets)
    # Message can disappear between SEARCH and FETCH; it is safe to skip a
    # successful response with no fetched UID, never an IMAP NO/BAD.
    return None


def poll_inbox(config: MailConfig, store: MailStore, *, count: int = 10,
               include_snippets: bool = False) -> dict:
    _check_count(count)
    client = None
    try:
        client = _imap_connection(config)
        validity, next_uid = _mailbox_info(client)
        observed = store.cursor(config.scope)
        cold = observed is None or observed[0] != validity
        last_uid = observed[1] if not cold else max(0, next_uid - INITIAL_UID_WINDOW)
        upper = min(next_uid - 1, last_uid + MAX_UID_WINDOW)
        messages: list[dict] = []
        if upper > last_uid:
            raw = _imap_ok(client.uid("SEARCH", None, "UID", f"{last_uid+1}:{upper}"), "UID search")
            tokens = b" ".join(x for x in raw if isinstance(x, bytes)).split()
            uids = sorted({int(x) for x in tokens if x.isdigit() and last_uid < int(x) <= upper})
            chosen = uids[-count:] if cold else uids[:count]
            for uid in chosen:
                preview = _fetch_preview(client, uid, include_snippets)
                if preview:
                    messages.append(preview)
            new_cursor = chosen[-1] if len(uids) > count and not cold else upper
        else:
            new_cursor = last_uid
        accepted = store.commit_poll(config.scope, observed, validity, new_cursor, messages)
        return {"mailbox": "INBOX", "read_only": True, "initial_sync": cold,
                "new_messages": accepted, "has_more": new_cursor < next_uid - 1,
                "scope": "Initial sync checks the latest 500 UID slots and reports up to the requested count; later polls catch up in bounded batches."}
    except MailError:
        raise
    except Exception:
        raise MailError("Could not read the mailbox. Check your provider, credentials, and connection privately.") from None
    finally:
        if client:
            try:
                client.logout()
            except Exception:
                pass


def _smtp_connection(config: MailConfig):
    if not config.smtp_host or bool(config.password) == bool(config.oauth_token):
        raise MailError("Configure an SMTP provider and one credential.")
    context = ssl.create_default_context()
    if config.smtp_mode == "ssl":
        smtp = smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, timeout=TIMEOUT_SECONDS, context=context)
    elif config.smtp_mode == "starttls":
        smtp = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=TIMEOUT_SECONDS)
        try:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        except Exception:
            smtp.close()
            raise
    else:
        raise MailError("Only verified TLS SMTP is supported.")
    try:
        if config.oauth_token:
            smtp.auth("XOAUTH2", lambda challenge=None: _xoauth2(config) if challenge is None else "")
        else:
            smtp.login(config.username, config.password)
        return smtp
    except Exception:
        smtp.close()
        raise


def send_confirmed(config: MailConfig, store: MailStore, draft_id: str, approval: str) -> dict:
    """Call only from the interactive human-confirmation entry point, never from LLM tools."""
    data = store.claim_send(draft_id, approval, config.address)
    smtp = None
    try:
        mail = EmailMessage(policy=policy.SMTP)
        mail["From"] = data["from"]
        mail["To"] = ", ".join(data["to"])
        mail["Subject"] = data["subject"]
        mail["Date"] = data["date"]
        mail["Message-ID"] = data["message_id"]
        mail.set_content(data["body"])
        smtp = _smtp_connection(config)
        refused = smtp.send_message(mail, from_addr=data["from"], to_addrs=data["to"])
        if refused:
            raise MailError("Some recipients may have accepted the message.")
    except Exception:
        # A disconnect/partial refusal may occur after acceptance. Never retry.
        store.finish_send(draft_id, accepted=False)
        raise MailError("SMTP outcome uncertain. Check the provider's sent mail before any new draft; this draft cannot be resent.") from None
    finally:
        if smtp:
            try:
                smtp.quit()
            except Exception:
                try:
                    smtp.close()
                except Exception:
                    pass
    store.finish_send(draft_id, accepted=True)
    return {"draft_id": draft_id, "state": "accepted", "message_id": data["message_id"],
            "note": "SMTP server accepted this message; delivery is not confirmed."}


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=True, indent=2))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Private ARK email monitoring and manual-reviewed email drafts.")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("poll", "watch"):
        p = sub.add_parser(command, help="read-only inbox poll" if command == "poll" else "bounded foreground inbox watcher")
        p.add_argument("--count", type=int, default=10)
        p.add_argument("--include-snippets", action="store_true", help="opt in to bounded plain-text message previews")
        if command == "watch":
            p.add_argument("--interval", type=int, default=60)
            p.add_argument("--cycles", type=int, default=10)
    p = sub.add_parser("draft", help="save a local unsent draft, with no external contact")
    p.add_argument("--to", action="append", required=True, help="repeat for up to three individual recipients")
    p.add_argument("--subject", required=True)
    p.add_argument("--body-file", type=Path, required=True, help="UTF-8 plain-text body file; keep private")
    for command in ("review", "confirm"):
        p = sub.add_parser(command, help="display private draft" if command == "review" else "review, then type exact approval to send")
        p.add_argument("draft_id")
    args = parser.parse_args(argv)
    try:
        store = MailStore()
        if args.command in ("poll", "watch"):
            config = MailConfig.from_env(require="imap")
            _check_count(args.count)
            if args.command == "poll":
                _print_json(poll_inbox(config, store, count=args.count, include_snippets=args.include_snippets))
            else:
                if not 30 <= args.interval <= 3600 or not 1 <= args.cycles <= 100:
                    raise MailError("Watch requires 30–3600 seconds between polls and 1–100 cycles.")
                for index in range(args.cycles):
                    _print_json(poll_inbox(config, store, count=args.count, include_snippets=args.include_snippets))
                    sys.stdout.flush()
                    if index + 1 < args.cycles:
                        time.sleep(args.interval)
        elif args.command == "draft":
            config = MailConfig.from_env(require="identity")
            # Limit read before decoding; only user-selected body file.
            with args.body_file.open("rb") as file:
                body = file.read(MAX_BODY_BYTES + 1)
            if len(body) > MAX_BODY_BYTES:
                raise MailError("Draft body exceeds the 32 KiB limit.")
            draft = store.create_draft(config.address, args.to, args.subject, body.decode("utf-8"))
            _print_json(draft)
        elif args.command == "review":
            _print_json(store.review(args.draft_id))
        else:
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise MailError("Send confirmation requires an interactive terminal controlled by the user.")
            config = MailConfig.from_env(require="smtp")
            draft = store.review(args.draft_id)
            _print_json(draft)
            if draft["state"] != "draft":
                raise MailError(f"Draft is {draft['state']}; do not resend.")
            expected = f"SEND {draft['id']} {draft['digest']}"
            print("If the sender, recipients, subject and body are correct, type this exact approval:")
            print(expected)
            approval = input("Approval: ")
            _print_json(send_confirmed(config, store, args.draft_id, approval))
        return 0
    except MailError as error:
        print(f"ARK email: {error}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, sqlite3.Error):
        print("ARK email: local state or input unavailable; no automatic retry.", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("ARK email: stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
