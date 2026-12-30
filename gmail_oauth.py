"""Owner-only Gmail OAuth adapter for ARK (Python 3.12+, standard library).

Google Auth Platform setup, performed by the account owner:
1. Enable Gmail API in a dedicated Google Cloud project. Configure the consent
   screen for owner-only Personal mode where available, or an appropriately
   restricted External test account. Do not publish a broad multi-user app.
2. Create a Web application OAuth client. Register the exact HTTPS callback URL
   of the PRIVATE forwarded Codespaces port ending in /oauth/callback. The
   OAuth redirect domain must be accepted by Google; do not bypass restrictions.
3. Keep the port private and the OAuth client secret in Codespaces Secrets.
   Supply these environment values, never commit or paste the secret in chat:
     ARK_GMAIL_CLIENT_ID         Google Web application OAuth client ID
     ARK_GMAIL_CLIENT_SECRET     Web client secret
     ARK_GMAIL_REDIRECT_URI      exact https://.../oauth/callback
     ARK_GMAIL_EXPECTED_ADDRESS  exact owner Gmail address
     ARK_GMAIL_LOCAL_PORT        optional, default 8091
4. Run `python3 gmail_oauth.py authorize` from the Codespace; open the printed
   Google authorization URL in the owner browser already signed into GitHub.
   Inspect account and consent, grant only the displayed permissions, and wait
   for account verification. A loopback callback server runs only while the
   authorization command is active. Reauthorize if the refresh token expires.
5. Create an "ARK Watch" Gmail label manually, optionally using Gmail's own
   filter UI. ARK only reads that label's selected headers by default. Specify
   --label INBOX explicitly to instead watch inbox headers. Gmail API scope
   is account-wide metadata; the label restriction is enforced by ARK code.

Commands:
    python3 gmail_oauth.py authorize
    python3 gmail_oauth.py status
    python3 gmail_oauth.py poll --count 10
    python3 gmail_oauth.py watch --count 10 --interval 60 --cycles 10
    python3 gmail_oauth.py draft --to user@example.com --subject "Hello" --body-file .ark-private/body.txt
    python3 gmail_oauth.py review DRAFT_ID
    python3 gmail_oauth.py confirm DRAFT_ID

Credentials/refresh tokens are private 0600 files/env, never in source. No
message bodies, attachments, search q, marking read or label mutations are
accessed. Received headers are untrusted data. Sending uses a locally reviewed
draft (mail_service.MailStore), an interactive TTY and exact manual approval.
Never expose authorization, refresh, or send-confirmation to an agent's tools.
A successful Gmail API send is acceptance, not a delivery/read receipt.
No automatic replies, outbound scheduling, mass mail, or daemon.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
import fcntl
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import sys
import tempfile
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from mail_service import MailError, MailStore, MAX_BODY_BYTES, _clean, _safe_address

PRIVATE = Path(__file__).resolve().parent / ".ark-private" / "gmail"
SCOPES = frozenset({
    "https://www.googleapis.com/auth/gmail.metadata",
    "https://www.googleapis.com/auth/gmail.send",
})
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
CALLBACK_PATH = "/oauth/callback"
HEADERS = ("From", "Subject", "Date", "Message-ID")
MAX_JSON = 4 * 1024 * 1024
MAX_TOKEN_FILE = 128 * 1024
MAX_COUNT = 50
MAX_PAGES = 3
MAX_FETCHES = 100
MAX_SEEN = 10_000
TIMEOUT = 20
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
HISTORY_ID = re.compile(r"[0-9]{1,30}")


class GmailError(MailError):
    pass


class GmailHTTPError(GmailError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Google request returned HTTP {status}; inspect provider settings privately.")


def _require_history(value) -> str:
    if not isinstance(value, str) or not HISTORY_ID.fullmatch(value):
        raise GmailError("Google returned an invalid history cursor.")
    return value


def _require_id(value) -> str:
    if not isinstance(value, str) or not SAFE_ID.fullmatch(value):
        raise GmailError("Google returned an invalid message or label identifier.")
    return value


def _private_dir(path: Path) -> Path:
    if path.is_symlink():
        raise GmailError("Private state directory must not be a symbolic link.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _safe_field(value: str | None, label: str, max_len=4096) -> str:
    if not value or len(value) > max_len or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise GmailError(f"Configure {label} privately in the environment.")
    return value


@dataclass(frozen=True)
class GmailConfig:
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str
    expected_address: str
    local_port: int = 8091

    def __post_init__(self):
        _safe_field(self.client_id, "ARK_GMAIL_CLIENT_ID")
        _safe_field(self.client_secret, "ARK_GMAIL_CLIENT_SECRET")
        _safe_address(self.expected_address)
        raw = urlsplit(self.redirect_uri)
        if (raw.scheme != "https" or not raw.hostname or raw.username or raw.password or
                raw.path != CALLBACK_PATH or raw.query or raw.fragment or raw.port not in (None, 443) or
                not raw.hostname.endswith(".app.github.dev")):
            raise GmailError("Set the exact private HTTPS Codespaces callback ending in /oauth/callback.")
        if not 1 <= self.local_port <= 65535:
            raise GmailError("ARK_GMAIL_LOCAL_PORT is invalid.")

    @classmethod
    def from_env(cls):
        try:
            return cls(
                _safe_field(os.environ.get("ARK_GMAIL_CLIENT_ID"), "ARK_GMAIL_CLIENT_ID"),
                _safe_field(os.environ.get("ARK_GMAIL_CLIENT_SECRET"), "ARK_GMAIL_CLIENT_SECRET"),
                os.environ.get("ARK_GMAIL_REDIRECT_URI", ""),
                _safe_address(os.environ.get("ARK_GMAIL_EXPECTED_ADDRESS", "")),
                int(os.environ.get("ARK_GMAIL_LOCAL_PORT", "8091")),
            )
        except ValueError:
            raise GmailError("Invalid private Gmail OAuth configuration.") from None

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.client_id.encode()).hexdigest()


def _token_value(value) -> str:
    if not isinstance(value, str) or not value or len(value) > 64_000 or any(ord(c) < 33 for c in value):
        raise GmailError("Google did not return a usable OAuth token.")
    return value


def _validate_token_response(response: dict, config: GmailConfig, previous: dict | None = None) -> dict:
    raw_scope = response.get("scope")
    scopes = set(raw_scope.split()) if isinstance(raw_scope, str) else (
        set(previous["scopes"]) if previous is not None else set())
    if scopes != SCOPES:
        raise GmailError("Google consent did not grant exactly the required metadata and send scopes; authorization not saved.")
    if str(response.get("token_type", "")).lower() != "bearer":
        raise GmailError("Google returned an unexpected token type.")
    access_token = _token_value(response.get("access_token"))
    refresh_token = _token_value(response.get("refresh_token") or (
        previous.get("refresh_token") if previous else None))
    try:
        duration = int(response["expires_in"])
    except (ValueError, TypeError, KeyError):
        raise GmailError("Google returned an invalid token expiry.") from None
    if not (0 < duration <= 366 * 24 * 3600):
        raise GmailError("Google returned an invalid token expiry.")
    return {
        "access_token": access_token, "refresh_token": refresh_token,
        "expires_at": time.time() + duration, "scopes": sorted(SCOPES),
        "expected_address": config.expected_address.casefold(), "client_fingerprint": config.fingerprint,
    }


class TokenStore:
    def __init__(self, path: Path = PRIVATE / "oauth.json"):
        self.path = Path(path)
        _private_dir(self.path.parent)

    @contextmanager
    def lock(self):
        fd = os.open(self.path.parent / "oauth.lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def load(self, config: GmailConfig) -> dict:
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as file:
                if os.fstat(file.fileno()).st_mode & 0o077:
                    raise GmailError("OAuth token file must be private (0600).")
                content = file.read(MAX_TOKEN_FILE + 1)
            if len(content) > MAX_TOKEN_FILE:
                raise GmailError("OAuth token file is invalid.")
            data = json.loads(content)
            if (not isinstance(data, dict) or set(data.get("scopes", [])) != SCOPES or
                    data.get("client_fingerprint") != config.fingerprint or
                    data.get("expected_address") != config.expected_address.casefold()):
                raise GmailError("Saved OAuth credentials do not match this owner/client/scopes; authorize again.")
            _token_value(data["access_token"])
            _token_value(data["refresh_token"])
            if not isinstance(data["expires_at"], (float, int)):
                raise GmailError("OAuth token expiry is invalid.")
            return data
        except FileNotFoundError:
            raise GmailError("Gmail is not authorized. Run the authorize command first.") from None
        except (KeyError, ValueError, TypeError, OSError):
            raise GmailError("Private OAuth token file is unavailable or invalid; authorize again.") from None

    def save(self, token: dict):
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".oauth-", delete=False) as file:
                path = Path(file.name)
                os.fchmod(file.fileno(), 0o600)
                json.dump(token, file, separators=(",", ":"))
                file.flush()
                os.fsync(file.fileno())
            os.replace(path, self.path)
        finally:
            if path is not None and path.exists():
                path.unlink()


def _http_json(url: str, *, method: str = "GET", bearer: str | None = None,
               form: dict | None = None, data: dict | None = None) -> dict:
    """Direct verified HTTPS, no redirects, no automatic retries, no raw errors."""
    u = urlsplit(url)
    if (u.scheme != "https" or u.hostname not in {"oauth2.googleapis.com", "gmail.googleapis.com"} or
            u.port not in (None, 443) or u.username or u.password or u.fragment):
        raise GmailError("Unexpected Google endpoint.")
    headers = {"Accept": "application/json", "User-Agent": "ARK-Gmail-Owner/1.0"}
    payload = None
    if bearer:
        headers["Authorization"] = "Bearer " + _token_value(bearer)
    if form is not None:
        payload = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        payload = json.dumps(data, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
    conn = None
    try:
        conn = http.client.HTTPSConnection(u.hostname, timeout=TIMEOUT, context=ssl.create_default_context())
        conn.request(method, u.path + ("?" + u.query if u.query else ""), payload, headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise GmailHTTPError(response.status)
        raw = response.read(MAX_JSON + 1)
        if len(raw) > MAX_JSON:
            raise GmailError("Google response exceeded the safety limit.")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise GmailError("Google returned an unexpected response.")
        return parsed
    except GmailError:
        raise
    except Exception:
        raise GmailError("Google connection failed; no raw response or credential is displayed.") from None
    finally:
        if conn:
            conn.close()


def _query(path: str, params=None) -> str:
    return GMAIL_BASE + path + ("?" + urlencode(params, doseq=True) if params else "")


def _profile(token: str, expected_address: str) -> dict:
    result = _http_json(_query("/profile", {"fields": "emailAddress,historyId"}), bearer=token)
    email = result.get("emailAddress")
    if not isinstance(email, str) or email.casefold() != expected_address.casefold():
        raise GmailError("Google signed in to a different mailbox. Authorization rejected.")
    return {"emailAddress": expected_address, "historyId": _require_history(result.get("historyId"))}


def _refresh(config: GmailConfig, store: TokenStore) -> str:
    with store.lock():
        token = store.load(config)
        if token["expires_at"] > time.time() + 60:
            return token["access_token"]
        result = _http_json(TOKEN_URL, method="POST", form={
            "client_id": config.client_id, "client_secret": config.client_secret,
            "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
        updated = _validate_token_response(result, config, previous=token)
        _profile(updated["access_token"], config.expected_address)
        store.save(updated)
        return updated["access_token"]


@dataclass(frozen=True)
class OAuthAttempt:
    config: GmailConfig
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64), repr=False)

    @property
    def url(self) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        return AUTH_URL + "?" + urlencode({
            "client_id": self.config.client_id, "redirect_uri": self.config.redirect_uri,
            "response_type": "code", "scope": " ".join(sorted(SCOPES)),
            "state": self.state, "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent select_account",
            "include_granted_scopes": "false", "login_hint": self.config.expected_address,
        })

    def callback(self, path: str) -> tuple[int, str, str | None]:
        if len(path) > 8192:
            return 400, "Invalid callback.", None
        try:
            parsed = urlsplit(path)
        except ValueError:
            return 400, "Invalid callback.", None
        if parsed.path != CALLBACK_PATH or parsed.scheme or parsed.netloc or parsed.fragment:
            return 404, "Not found.", None
        try:
            q = parse_qs(parsed.query, max_num_fields=16, strict_parsing=True)
        except ValueError:
            return 400, "Invalid callback.", None
        states = q.get("state", [])
        if len(states) != 1 or not states[0].isascii() or not hmac.compare_digest(states[0], self.state):
            return 400, "Invalid state; no authorization accepted.", None
        if "error" in q:
            return 403, "Authorization was denied; no credentials saved.", None
        codes = q.get("code", [])
        if len(codes) != 1 or not codes[0] or len(codes[0]) > 4096:
            return 400, "Invalid code; no authorization accepted.", None
        return 200, "Authorization response received. Return to ARK's private terminal for the verified result.", codes[0]

    def exchange(self, code: str, store: TokenStore) -> dict:
        response = _http_json(TOKEN_URL, method="POST", form={
            "code": code, "client_id": self.config.client_id,
            "client_secret": self.config.client_secret, "redirect_uri": self.config.redirect_uri,
            "grant_type": "authorization_code", "code_verifier": self.verifier,
        })
        token = _validate_token_response(response, self.config)
        verified = _profile(token["access_token"], self.config.expected_address)
        with store.lock():
            store.save(token)
        return verified


def authorize(config: GmailConfig, store: TokenStore, *, seconds: int = 420) -> dict:
    if not 60 <= seconds <= 600:
        raise GmailError("Authorization timeout must be 60–600 seconds.")
    attempt = OAuthAttempt(config)
    outcome: dict = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *args):
            # The callback URL contains an authorization code. Never log it.
            pass

        def do_GET(self):
            status, message, code = attempt.callback(self.path)
            if code is not None and "code" not in outcome:
                outcome["code"] = code
            elif status == 403:
                outcome["denied"] = True
            body = message.encode()
            self.send_response(status)
            for key, value in {
                "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'",
                "X-Content-Type-Options": "nosniff", "Content-Length": str(len(body)),
            }.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

    class CallbackServer(HTTPServer):
        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(5)
            return sock, address

        def handle_error(self, *args):
            # Do not print callback request data or exception details.
            pass

    with CallbackServer(("127.0.0.1", config.local_port), Handler) as server:
        server.timeout = 1.0
        print("Waiting for an owner-only Google consent callback. Keep the forwarded port PRIVATE.")
        print(attempt.url, flush=True)
        deadline = time.monotonic() + seconds
        while not outcome and time.monotonic() < deadline:
            server.handle_request()
    if outcome.get("denied"):
        raise GmailError("The owner did not approve Google authorization.")
    code = outcome.get("code")
    if not code:
        raise GmailError("Authorization timed out. No credentials saved.")
    return attempt.exchange(code, store)


class GmailAPI:
    def __init__(self, config: GmailConfig, store: TokenStore):
        self.config = config
        self.store = store

    def _get(self, path: str, params=None) -> dict:
        token = _refresh(self.config, self.store)
        return _http_json(_query(path, params), bearer=token)

    def verify(self) -> dict:
        return _profile(_refresh(self.config, self.store), self.config.expected_address)

    def resolve_label(self, requested: str) -> str:
        if requested == "INBOX":
            return requested
        if requested != "ARK Watch":
            raise GmailError("Watch only ARK Watch or an explicitly chosen INBOX.")
        response = self._get("/labels", {"fields": "labels(id,name)"})
        matches = [entry["id"] for entry in response.get("labels", [])
                   if entry.get("name") == requested]
        if len(matches) != 1:
            raise GmailError('Create the "ARK Watch" Gmail label manually, or explicitly select --label INBOX.')
        return _require_id(matches[0])

    def list_ids(self, label_id: str, count: int) -> list[str]:
        response = self._get("/messages", {"labelIds": [_require_id(label_id)], "maxResults": count,
                                            "includeSpamTrash": "false", "fields": "messages(id)"})
        return list(dict.fromkeys(_require_id(m.get("id")) for m in response.get("messages", [])))[:count]

    def history(self, label_id: str, start: str, page_token=None) -> dict:
        params = {
            "startHistoryId": _require_history(start), "labelId": _require_id(label_id),
            "historyTypes": ["messageAdded", "labelAdded"], "maxResults": 50,
            "fields": "history(id,messagesAdded(message(id)),labelsAdded(message(id),labelIds)),historyId,nextPageToken",
        }
        if page_token:
            params["pageToken"] = page_token
        return self._get("/history", params)

    def metadata(self, message_id: str, label_id: str) -> dict | None:
        try:
            response = self._get("/messages/" + quote(_require_id(message_id), safe=""), {
                "format": "metadata", "metadataHeaders": list(HEADERS),
                "fields": "id,labelIds,internalDate,payload(headers(name,value))",
            })
        except GmailHTTPError as e:
            if e.status == 404:
                return None
            raise
        if response.get("id") != message_id:
            raise GmailError("Google returned a different message ID.")
        if label_id not in response.get("labelIds", []):
            return None
        headers = {str(v.get("name", "")).lower(): str(v.get("value", ""))
                   for v in response.get("payload", {}).get("headers", [])}
        return {"id": message_id, "from": _clean(headers.get("from"), 256),
                "subject": _clean(headers.get("subject"), 300), "date": _clean(headers.get("date"), 100),
                "message_id": _clean(headers.get("message-id"), 250),
                "metadata_only": True, "untrusted_email_data": True}

    def post_approved_message(self, mail: EmailMessage) -> dict:
        """Internal transport only. Public CLI requires review + TTY confirmation."""
        token = _refresh(self.config, self.store)
        _profile(token, self.config.expected_address)
        raw = base64.urlsafe_b64encode(mail.as_bytes(policy=policy.SMTP)).decode()
        return _http_json(_query("/messages/send", {"fields": "id,threadId"}),
                          method="POST", bearer=token, data={"raw": raw})


class HistoryStore:
    def __init__(self, path: Path = PRIVATE / "watch.sqlite3"):
        self.path = Path(path)
        _private_dir(self.path.parent)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cursors(scope TEXT PRIMARY KEY, cursor TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS seen(scope TEXT NOT NULL, id TEXT NOT NULL, seen_at INTEGER NOT NULL,
                  PRIMARY KEY(scope,id));
                CREATE TABLE IF NOT EXISTS pending(scope TEXT NOT NULL, record TEXT NOT NULL, id TEXT NOT NULL,
                  PRIMARY KEY(scope,record,id));
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()


def _scope(config: GmailConfig, label_id: str) -> str:
    return hashlib.sha256((config.expected_address.casefold() + ":" + label_id).encode()).hexdigest()


def _candidates(record: dict, label_id: str) -> list[str]:
    ids = [_require_id(e.get("message", {}).get("id")) for e in record.get("messagesAdded", [])]
    ids.extend(_require_id(e.get("message", {}).get("id")) for e in record.get("labelsAdded", [])
               if label_id in e.get("labelIds", []))
    return list(dict.fromkeys(ids))


def poll_inbox(api: GmailAPI, store: HistoryStore, *, label: str = "ARK Watch", count: int = 10) -> dict:
    if label not in ("ARK Watch", "INBOX") or not 1 <= count <= MAX_COUNT:
        raise GmailError("Choose ARK Watch or INBOX and a count from 1 to 50.")
    profile = api.verify()
    label_id = api.resolve_label(label)
    scope = _scope(api.config, label_id)
    with store.connection() as db:
        # A single foreground poll transaction ensures concurrent watchers do
        # not emit the same items. No header text is persisted.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT cursor FROM cursors WHERE scope=?", (scope,)).fetchone()
        cursor = row[0] if row else profile["historyId"]
        initial = row is None
        gap = False
        output: list[dict] = []
        fetches = 0
        has_more = False

        def check(message_id: str):
            nonlocal fetches
            if db.execute("SELECT 1 FROM seen WHERE scope=? AND id=?", (scope, message_id)).fetchone():
                return
            fetches += 1
            metadata = api.metadata(message_id, label_id)
            if metadata:
                db.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?)", (scope, message_id, time.time_ns()))
                output.append(metadata)

        def snapshot():
            for message_id in api.list_ids(label_id, count):
                check(message_id)
            db.execute("DELETE FROM pending WHERE scope=?", (scope,))

        if initial:
            snapshot()
        else:
            page = None
            original = cursor
            exhausted = False
            for page_index in range(MAX_PAGES):
                try:
                    result = api.history(label_id, original, page)
                except GmailHTTPError as e:
                    if e.status == 404 and page_index == 0:
                        # A history gap cannot be covered without a full sync.
                        # Keep scope and privacy, only bounded current snapshot.
                        gap = True
                        initial = True
                        cursor = profile["historyId"]
                        snapshot()
                        exhausted = True
                        break
                    raise
                records = result.get("history", [])
                for record in records:
                    record_id = _require_history(record.get("id"))
                    if int(record_id) <= int(cursor):
                        continue
                    complete = True
                    for message_id in _candidates(record, label_id):
                        if db.execute("SELECT 1 FROM pending WHERE scope=? AND record=? AND id=?",
                                      (scope, record_id, message_id)).fetchone():
                            continue
                        if len(output) >= count or fetches >= MAX_FETCHES:
                            complete = False
                            break
                        check(message_id)
                        db.execute("INSERT OR IGNORE INTO pending VALUES(?,?,?)", (scope, record_id, message_id))
                    if not complete:
                        has_more = True
                        exhausted = True
                        break
                    cursor = record_id
                    db.execute("DELETE FROM pending WHERE scope=? AND record=?", (scope, record_id))
                if exhausted:
                    break
                page = result.get("nextPageToken")
                if not page:
                    candidate = _require_history(result.get("historyId"))
                    if int(candidate) < int(cursor):
                        raise GmailError("Google returned a regressing history cursor.")
                    cursor = candidate
                    exhausted = True
                    break
            if not exhausted:
                has_more = True
        db.execute("INSERT INTO cursors VALUES(?,?) ON CONFLICT(scope) DO UPDATE SET cursor=excluded.cursor",
                   (scope, cursor))
        # Bounded dedupe retention (old re-labeled IDs could reappear eventually).
        db.execute("DELETE FROM seen WHERE scope=? AND rowid IN (SELECT rowid FROM seen WHERE scope=? ORDER BY seen_at DESC LIMIT -1 OFFSET ?)",
                   (scope, scope, MAX_SEEN))
    return {"label": label, "metadata_only": True, "initial_sync": initial,
            "history_gap_possible": gap, "has_more": has_more, "new_headers": output,
            "note": "Bounded initial snapshot; ongoing history sync. Dedupe retains 10,000 recent IDs per account/label."}


def send_confirmed(api: GmailAPI, drafts: MailStore, draft_id: str, approval: str) -> dict:
    # Verify mailbox before claiming a draft; no transport occurs if invalid.
    # claim_send validates exact local digest and state atomically.
    draft = drafts.review(draft_id)
    if draft["state"] != "draft":
        raise GmailError("This draft is not eligible for a new send.")
    if not isinstance(approval, str) or not hmac.compare_digest(approval, f"SEND {draft_id} {draft['digest']}"):
        raise GmailError("Exact owner confirmation of reviewed draft is required.")
    if draft["from"].casefold() != api.config.expected_address.casefold():
        raise GmailError("Draft sender does not match this owner mailbox.")
    api.verify()
    data = drafts.claim_send(draft_id, approval, api.config.expected_address)
    try:
        mail = EmailMessage(policy=policy.SMTP)
        for header, key in (("From", "from"), ("Subject", "subject"), ("Date", "date"),
                            ("Message-ID", "message_id")):
            mail[header] = data[key]
        mail["To"] = ", ".join(data["to"])
        mail.set_content(data["body"])
        result = api.post_approved_message(mail)
        message_id = _require_id(result.get("id"))
    except Exception:
        drafts.finish_send(draft_id, accepted=False)
        raise GmailError("Gmail send outcome uncertain. Check Sent manually; this draft cannot be automatically resent.") from None
    drafts.finish_send(draft_id, accepted=True)
    return {"draft_id": draft_id, "state": "accepted", "gmail_id": message_id,
            "note": "Gmail API accepted the message; delivery/read receipt is unconfirmed."}


def _print(data):
    print(json.dumps(data, ensure_ascii=True, indent=2))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ARK owner-only Gmail OAuth: label headers and reviewed sending.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("authorize")
    sub.add_parser("status")
    for name in ("poll", "watch"):
        p = sub.add_parser(name)
        p.add_argument("--label", choices=["ARK Watch", "INBOX"], default="ARK Watch")
        p.add_argument("--count", type=int, default=10)
        if name == "watch":
            p.add_argument("--interval", type=int, default=60)
            p.add_argument("--cycles", type=int, default=10)
    p = sub.add_parser("draft")
    p.add_argument("--to", action="append", required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--body-file", type=Path, required=True)
    for name in ("review", "confirm"):
        sub.add_parser(name).add_argument("draft_id")
    args = parser.parse_args(argv)
    try:
        if args.command in ("draft", "review"):
            drafts = MailStore(PRIVATE / "drafts.sqlite3")
            if args.command == "review":
                _print(drafts.review(args.draft_id))
            else:
                sender = _safe_address(os.environ.get("ARK_GMAIL_EXPECTED_ADDRESS", ""))
                with args.body_file.open("rb") as file:
                    body = file.read(MAX_BODY_BYTES + 1)
                if len(body) > MAX_BODY_BYTES:
                    raise GmailError("Draft body exceeds 32 KiB.")
                _print(drafts.create_draft(sender, args.to, args.subject, body.decode("utf-8")))
            return 0
        config = GmailConfig.from_env()
        tokens = TokenStore()
        api = GmailAPI(config, tokens)
        if args.command == "authorize":
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise GmailError("Authorize requires an interactive private owner terminal.")
            verified = authorize(config, tokens)
            _print({"authorized": True, "mailbox": verified["emailAddress"], "scopes": sorted(SCOPES)})
        elif args.command == "status":
            verified = api.verify()
            _print({"authorized": True, "mailbox": verified["emailAddress"], "metadata_only": True})
        elif args.command in ("poll", "watch"):
            history = HistoryStore()
            if args.command == "poll":
                _print(poll_inbox(api, history, label=args.label, count=args.count))
            else:
                if not 30 <= args.interval <= 3600 or not 1 <= args.cycles <= 100:
                    raise GmailError("Watch requires intervals 30–3600 seconds and 1–100 cycles.")
                for i in range(args.cycles):
                    _print(poll_inbox(api, history, label=args.label, count=args.count))
                    sys.stdout.flush()
                    if i + 1 < args.cycles:
                        time.sleep(args.interval)
        else:
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise GmailError("Send requires an interactive terminal controlled by the owner.")
            drafts = MailStore(PRIVATE / "drafts.sqlite3")
            draft = drafts.review(args.draft_id)
            _print(draft)
            if draft["state"] != "draft":
                raise GmailError("This draft is not eligible for a new send.")
            print(f"If the reviewed sender, recipients, subject and body are correct, type:\nSEND {draft['id']} {draft['digest']}")
            _print(send_confirmed(api, drafts, draft["id"], input("Approval: ")))
        return 0
    except MailError as error:
        print(f"ARK Gmail: {error}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("ARK Gmail: stopped.", file=sys.stderr)
        return 130
    except Exception:
        print("ARK Gmail: operation failed; no automatic retry or credential output.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
