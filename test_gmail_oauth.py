"""Offline regression tests; no real Google account, token or send is used."""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

import gmail_oauth as g
from mail_service import MailStore


def config():
    return g.GmailConfig("fake-client.apps.googleusercontent.com", "test-secret-not-real",
                         "https://test-code-8091.app.github.dev/oauth/callback",
                         "owner@example.com")


def tokens(**changes):
    response = {"access_token": "mock-access", "refresh_token": "mock-refresh",
                "expires_in": 3600, "token_type": "Bearer", "scope": " ".join(sorted(g.SCOPES))}
    response.update(changes)
    return response


def profile():
    return {"emailAddress": "owner@example.com", "historyId": "100"}


class FakeAPI:
    def __init__(self):
        self.config = config()
        self.current_history = "100"
        self.initial = []
        self.headers = {}
        self.pages = {}
        self.expired = False
        self.calls = []
        self.sent = []
        self.fail = False
    def verify(self):
        self.calls.append(("verify",))
        return {"historyId": self.current_history, "emailAddress": self.config.expected_address}
    def resolve_label(self, label):
        self.calls.append(("label", label))
        return "Label_1" if label == "ARK Watch" else label
    def list_ids(self, label, count):
        self.calls.append(("list", label, count))
        return self.initial[:count]
    def history(self, label, cursor, page):
        self.calls.append(("history", label, cursor, page))
        if self.expired:
            raise g.GmailHTTPError(404)
        return self.pages[(cursor, page)]
    def metadata(self, mid, label):
        self.calls.append(("metadata", mid, label))
        if self.fail:
            raise g.GmailError("mock failure")
        return self.headers.get(mid)
    def post_approved_message(self, mail):
        self.sent.append(mail)
        return {"id": "sent001"}


def preview(mid):
    return {"id": mid, "from": "sender@example.com", "subject": f"Private text {mid}",
            "metadata_only": True, "untrusted_email_data": True}


def event(hid, *mids):
    return {"id": hid, "messagesAdded": [{"message": {"id": mid}} for mid in mids]}


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = config()
        self.store = g.TokenStore(self.root / "oauth.json")
        self.history = g.HistoryStore(self.root / "watch.sqlite3")
        self.drafts = MailStore(self.root / "drafts.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_url_no_secret_correct_pkce_scope_redirect(self):
        attempt = g.OAuthAttempt(self.cfg)
        query = parse_qs(urlsplit(attempt.url).query)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(g.SCOPES, set(query["scope"][0].split()))
        self.assertEqual([challenge], query["code_challenge"])
        self.assertEqual(["S256"], query["code_challenge_method"])
        self.assertEqual([self.cfg.redirect_uri], query["redirect_uri"])
        self.assertEqual(["offline"], query["access_type"])
        self.assertEqual(["false"], query["include_granted_scopes"])
        self.assertNotIn(self.cfg.client_secret, attempt.url)
        self.assertNotIn(self.cfg.client_secret, repr(attempt))

    def test_callback_state_and_exact_path_and_denial(self):
        a = g.OAuthAttempt(self.cfg)
        q = urlencode({"state": a.state, "code": "test-code"})
        self.assertEqual((200, "test-code"), (a.callback("/oauth/callback?" + q)[0], a.callback("/oauth/callback?" + q)[2]))
        for malformed in ["/oauth/callback?state=wrong&code=test-code", "/oauth/callback?state=%E2%98%83&code=xyz",
                          "/oauth/callback?state=" + a.state + "&state=other&code=xyz",
                          "//[", "/other?" + q, "/oauth/callback?state=" + a.state + "&code="]:
            status, _, code = a.callback(malformed)
            self.assertNotEqual(200, status, malformed)
            self.assertIsNone(code)
        self.assertEqual(403, a.callback("/oauth/callback?" + urlencode({"state": a.state, "error": "access_denied"}))[0])

    def test_private_redirect_required(self):
        for redirect in ["http://test-code-8091.app.github.dev/oauth/callback",
                         "https://example.com/oauth/callback",
                         "https://test-code-8091.app.github.dev/oauth/callback?x=1",
                         "https://test-code-8091.app.github.dev/wrong"]:
            with self.assertRaises(g.GmailError):
                g.GmailConfig(self.cfg.client_id, self.cfg.client_secret, redirect, self.cfg.expected_address)

    def test_wrong_account_not_saved(self):
        a = g.OAuthAttempt(self.cfg)
        with patch("gmail_oauth._http_json", side_effect=[tokens(), {"emailAddress": "wrong@example.com", "historyId": "100"}]):
            with self.assertRaisesRegex(g.GmailError, "different mailbox"):
                a.exchange("test-code", self.store)
        self.assertFalse(self.store.path.exists())

    def test_exact_scope_or_reject(self):
        for scope in ["https://www.googleapis.com/auth/gmail.send", " ".join(g.SCOPES) + " https://mail.google.com/"]:
            with patch("gmail_oauth._http_json", return_value=tokens(scope=scope)) as http:
                with self.assertRaisesRegex(g.GmailError, "exactly"):
                    g.OAuthAttempt(self.cfg).exchange("test-code", self.store)
                self.assertEqual(1, http.call_count)
                self.assertFalse(self.store.path.exists())

    def test_exchange_saves_private_tokens_and_checks_verifier(self):
        a = g.OAuthAttempt(self.cfg)
        with patch("gmail_oauth._http_json", side_effect=[tokens(), profile()]) as http:
            result = a.exchange("test-code", self.store)
            form = http.call_args_list[0].kwargs["form"]
            self.assertEqual(a.verifier, form["code_verifier"])
            self.assertEqual(self.cfg.redirect_uri, form["redirect_uri"])
        self.assertEqual(self.cfg.expected_address, result["emailAddress"])
        self.assertNotIn("access_token", result)
        self.assertEqual(0o600, self.store.path.stat().st_mode & 0o777)
        self.assertEqual(0o700, self.store.path.parent.stat().st_mode & 0o777)
        self.assertEqual("mock-refresh", self.store.load(self.cfg)["refresh_token"])
        self.assertNotIn(self.cfg.client_secret.encode(), self.store.path.read_bytes())

    def test_refresh_keeps_old_refresh_token_and_owner(self):
        token = g._validate_token_response(tokens(), self.cfg)
        token["expires_at"] = time.time() - 100
        self.store.save(token)
        refreshed = tokens(access_token="new-access")
        del refreshed["refresh_token"]
        del refreshed["scope"]
        with patch("gmail_oauth._http_json", side_effect=[refreshed, profile()]) as http:
            self.assertEqual("new-access", g._refresh(self.cfg, self.store))
            self.assertEqual("mock-refresh", http.call_args_list[0].kwargs["form"]["refresh_token"])
        self.assertEqual("mock-refresh", self.store.load(self.cfg)["refresh_token"])
        self.assertEqual("new-access", self.store.load(self.cfg)["access_token"])

    def test_refresh_wrong_owner_does_not_replace(self):
        token = g._validate_token_response(tokens(), self.cfg)
        token["expires_at"] = time.time() - 100
        self.store.save(token)
        with patch("gmail_oauth._http_json", side_effect=[tokens(access_token="wrong-access"), {"emailAddress":"other@example.com","historyId":"100"}]):
            with self.assertRaises(g.GmailError):
                g._refresh(self.cfg, self.store)
        self.assertEqual("mock-access", self.store.load(self.cfg)["access_token"])

    def test_unsafe_token_file_mode_rejected(self):
        self.store.save(g._validate_token_response(tokens(), self.cfg))
        self.store.path.chmod(0o644)
        with self.assertRaisesRegex(g.GmailError, "private"):
            self.store.load(self.cfg)

    def test_api_metadata_only_fields_and_label_guard(self):
        api = g.GmailAPI(self.cfg, self.store)
        with patch.object(api, "_get", return_value={"id": "abc", "labelIds": ["Label_1"],
                    "payload": {"headers": [{"name": "Subject", "value": "hello"}, {"name":"To", "value":"not requested"}],
                                "body": {"data": "must-not-surface"}}}) as get:
            data = api.metadata("abc", "Label_1")
            self.assertEqual("hello", data["subject"])
            self.assertTrue(data["metadata_only"])
            self.assertNotIn("body", data)
            self.assertNotIn("to", data)
            query = get.call_args.args[1]
            self.assertEqual("metadata", query["format"])
            self.assertEqual(list(g.HEADERS), query["metadataHeaders"])
            self.assertNotIn("q", query)
            self.assertIsNone(api.metadata("abc", "INBOX"))
        with patch.object(api, "_get", return_value={"messages": [{"id":"abc"}]}) as get:
            self.assertEqual(["abc"], api.list_ids("Label_1", 10))
            self.assertEqual(["Label_1"], get.call_args.args[1]["labelIds"])
            self.assertNotIn("q", get.call_args.args[1])
        with self.assertRaises(g.GmailError):
            api.resolve_label("SENT")

    def test_history_dedupe_and_label_events(self):
        api = FakeAPI()
        api.initial = ["m1"]
        api.headers = {m: preview(m) for m in ["m1", "m2", "m3"]}
        first = g.poll_inbox(api, self.history)
        self.assertTrue(first["initial_sync"])
        self.assertEqual(["m1"], [m["id"] for m in first["new_headers"]])
        api.current_history = "105"
        api.pages[("100", None)] = {"history": [event("101", "m1", "m2"), {"id":"102",
                        "labelsAdded":[{"message":{"id":"m3"},"labelIds":["Label_1"]}]}],
                        "historyId": "105"}
        second = g.poll_inbox(api, self.history)
        self.assertEqual(["m2", "m3"], [m["id"] for m in second["new_headers"]])
        api.pages[("105", None)] = {"history": [], "historyId": "105"}
        self.assertEqual([], g.poll_inbox(api, self.history)["new_headers"])
        self.assertNotIn(b"Private text", self.history.path.read_bytes())

    def test_partial_record_cursor_and_resume(self):
        api = FakeAPI()
        g.poll_inbox(api, self.history)
        api.headers = {m: preview(m) for m in ["m1", "m2", "m3", "m4"]}
        api.pages[("100", None)] = {"history": [event("101", "m1", "m2", "m3"), event("102", "m4")], "historyId":"102"}
        a = g.poll_inbox(api, self.history, count=2)
        b = g.poll_inbox(api, self.history, count=2)
        self.assertEqual(["m1", "m2"], [x["id"] for x in a["new_headers"]])
        self.assertTrue(a["has_more"])
        self.assertEqual(["m3", "m4"], [x["id"] for x in b["new_headers"]])
        self.assertFalse(b["has_more"])

    def test_history_gap_bounded_resync(self):
        api = FakeAPI()
        api.initial = ["m1"]
        api.headers = {m: preview(m) for m in ["m1","m2"]}
        g.poll_inbox(api, self.history)
        api.expired = True
        api.current_history = "200"
        api.initial = ["m1","m2"]
        result = g.poll_inbox(api, self.history)
        self.assertTrue(result["history_gap_possible"])
        self.assertEqual(["m2"], [m["id"] for m in result["new_headers"]])

    def test_no_cursor_advance_on_failed_fetch(self):
        api = FakeAPI()
        g.poll_inbox(api, self.history)
        api.headers = {"m1": preview("m1")}
        api.pages[("100", None)] = {"history": [event("101", "m1")], "historyId":"101"}
        api.fail = True
        with self.assertRaises(g.GmailError):
            g.poll_inbox(api, self.history)
        api.fail = False
        self.assertEqual(["m1"], [m["id"] for m in g.poll_inbox(api, self.history)["new_headers"]])

    def test_draft_approval_no_duplicate_or_bad_sender(self):
        api = FakeAPI()
        d = self.drafts.create_draft(api.config.expected_address, ["friend@example.com"], "hello", "test body")
        proof = f"SEND {d['id']} {d['digest']}"
        with self.assertRaises(g.GmailError):
            g.send_confirmed(api, self.drafts, d["id"], "yes")
        self.assertEqual([], api.calls)
        self.assertEqual([], api.sent)
        sent = g.send_confirmed(api, self.drafts, d["id"], proof)
        self.assertEqual("accepted", sent["state"])
        self.assertEqual("test body", api.sent[0].get_content().strip())
        with self.assertRaises(g.GmailError):
            g.send_confirmed(api, self.drafts, d["id"], proof)
        self.assertEqual(1, len(api.sent))

    def test_send_network_failure_uncertain_never_retry(self):
        api = FakeAPI()
        d = self.drafts.create_draft(api.config.expected_address, ["friend@example.com"], "hello", "test body")
        proof = f"SEND {d['id']} {d['digest']}"
        with patch.object(api, "post_approved_message", side_effect=g.GmailError("mock network failure")) as send:
            with self.assertRaisesRegex(g.GmailError, "uncertain"):
                g.send_confirmed(api, self.drafts, d["id"], proof)
            with self.assertRaises(g.GmailError):
                g.send_confirmed(api, self.drafts, d["id"], proof)
            send.assert_called_once()
        self.assertEqual("uncertain", self.drafts.review(d["id"])["state"])

    def test_cli_help_and_noninteractive_authorize(self):
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("gmail_oauth.py")), "--help"],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(0, result.returncode)
        self.assertIn("authorize", result.stdout)
        with patch("gmail_oauth.GmailConfig.from_env", return_value=self.cfg), patch(
                "gmail_oauth.TokenStore", return_value=self.store), patch("sys.stdin.isatty", return_value=False), patch(
                "gmail_oauth.authorize") as authorize, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(2, g.main(["authorize"]))
            authorize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
