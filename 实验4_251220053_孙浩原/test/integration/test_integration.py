"""Integration test through the HTTP API, covering nine modules end to end."""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from app import maintenance
from app.core import initialize, transaction
from app.server import LedgerHandler
from http.server import ThreadingHTTPServer


class IntegrationCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.sqlite"
        initialize(self.path)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), LedgerHandler)
        self.server.database = self.path
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def post(self, route, payload, cookie=None, headers=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        request_headers = {"Content-Type": "application/json"}
        if cookie:
            request_headers["Cookie"] = f"ledger_session={cookie}"
        request_headers.update(headers or {})
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("POST", f"/api/{route}", body=body, headers=request_headers)
            response = connection.getresponse()
            status = response.status
            raw = response.read()
            set_cookie = response.getheader("Set-Cookie") or ""
        finally:
            connection.close()
        data = json.loads(raw.decode("utf-8")) if raw else None
        token = None
        if set_cookie.startswith("ledger_session="):
            token = set_cookie.split(";", 1)[0].split("=", 1)[1]
        return status, data, token

    def get(self, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def register(self, email, password="test-pass123"):
        status, data, token = self.post("register", {"email": email, "password": password})
        self.assertEqual(status, 200)
        return data["id"], token

    def test_full_workflow_across_nine_modules(self):
        owner, owner_cookie = self.register("owner@lab.cn")
        member, member_cookie = self.register("member@lab.cn")
        admin, admin_cookie = self.register("admin@lab.cn")
        with transaction(self.path) as db:
            db.execute("INSERT INTO administrators VALUES(?)", (admin,))

        status, created, _ = self.post("create-book", {"name": "集成账本"}, owner_cookie)
        self.assertEqual(status, 200)
        book = created["id"]

        status, invite, _ = self.post("invite", {"book": book}, owner_cookie)
        self.assertEqual(status, 200)
        status, preview, _ = self.post("preview-invite", {"token": invite["token"]}, member_cookie)
        self.assertEqual((status, preview["name"], preview["remaining"]), (200, "集成账本", 10))
        status, joined, _ = self.post("join", {"token": invite["token"]}, member_cookie)
        self.assertEqual((status, joined["id"]), (200, book))

        entry_form = {
            "book": book,
            "key": "integration-entry-1",
            "kind": "expense",
            "amount": "100.01",
            "payer": member,
            "category": 1,
            "day": "2026-11-05",
            "shares": [{"user": owner}, {"user": member}],
            "mode": "equal",
            "submit": True,
        }
        status, entry, _ = self.post("create", entry_form, member_cookie)
        self.assertEqual((status, entry["state"]), (200, "pending"))
        self.assertEqual(
            entry["shares"],
            [{"user": owner, "cents": 5001}, {"user": member, "cents": 5000}],
        )

        status, approved, _ = self.post(
            "transition",
            {
                "book": book,
                "entry": entry["id"],
                "version": entry["version"],
                "key": "integration-approve-1",
                "action": "approve",
            },
            owner_cookie,
        )
        self.assertEqual((status, approved["state"]), (200, "approved"))

        status, stats, _ = self.post("statistics", {"book": book, "month": "2026-11"}, owner_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(stats["total"], 10001)
        self.assertEqual(
            stats["members"],
            [{"id": owner, "email": "owner@lab.cn", "cents": 5001},
             {"id": member, "email": "member@lab.cn", "cents": 5000}],
        )

        status, _, _ = self.post(
            "budget", {"book": book, "month": "2026-11", "amount": "50"}, owner_cookie
        )
        self.assertEqual(status, 200)
        status, stats, _ = self.post("statistics", {"book": book, "month": "2026-11"}, owner_cookie)
        self.assertEqual(stats["budgets"][0]["status"], "已超支")

        status, found, _ = self.post(
            "search", {"book": book, "state": "approved", "minimum": "100.01"}, member_cookie
        )
        self.assertEqual((status, found["total"], found["items"][0]["id"]), (200, 1, entry["id"]))
        status, logs, _ = self.post("logs", {"book": book}, owner_cookie)
        self.assertEqual(status, 200)
        self.assertIn("创建记录", [item["action"] for item in logs])
        status, member_logs, _ = self.post("logs", {"book": book}, member_cookie)
        self.assertEqual(status, 200)
        self.assertNotIn("设置预算", [item["action"] for item in member_logs])

        status, first, _ = self.post("settle", {"book": book, "key": "integration-settle-1"}, owner_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(
            first["transfers"],
            [{"sender": owner, "receiver": member, "cents": 5001}],
        )
        status, snapshots, _ = self.post("snapshots", {"book": book}, member_cookie)
        self.assertEqual((status, snapshots[0]["sequence"]), (200, 1))
        status, fetched, _ = self.post(
            "snapshot", {"book": book, "id": first["id"]}, member_cookie
        )
        self.assertEqual((status, fetched), (200, first))

        status, ticket, _ = self.post(
            "ticket",
            {"book": book, "entry": entry["id"], "description": "核对分摊"},
            member_cookie,
        )
        self.assertEqual(status, 200)
        status, inbox, _ = self.post("support-inbox", {}, admin_cookie)
        self.assertEqual(status, 200)
        self.assertTrue(any(item["id"] == ticket["id"] for item in inbox))
        status, denied, _ = self.post("support-view", {"ticket": ticket["id"]}, admin_cookie)
        self.assertEqual(status, 403)
        status, _, _ = self.post(
            "consent", {"book": book, "ticket": ticket["id"], "allow": True}, owner_cookie
        )
        self.assertEqual(status, 200)
        status, viewed, _ = self.post("support-view", {"ticket": ticket["id"]}, admin_cookie)
        self.assertEqual((status, viewed["id"]), (200, entry["id"]))
        status, closed, _ = self.post("support-close", {"ticket": ticket["id"]}, admin_cookie)
        self.assertEqual((status, closed), (200, {"closed": True}))

        maintenance.daily(self.path)
        backups = list((self.path.parent / "backups").glob("*.sqlite"))
        self.assertEqual(len(backups), 1)

    def test_http_validation_and_regressions(self):
        owner, owner_cookie = self.register("owner@lab.cn")
        status, created, _ = self.post("create-book", {"name": "校验账本"}, owner_cookie)
        self.assertEqual(status, 200)
        book = created["id"]

        status, data, _ = self.post("preview-invite", {"token": ["bad"]}, owner_cookie)
        self.assertEqual(status, 400)
        self.assertIn("邀请码", data["error"])
        status, data, _ = self.post(
            "server-does-not-exist", {"book": book}, owner_cookie
        )
        self.assertEqual(status, 404)
        status, data, _ = self.post("book", b"{bad json", owner_cookie)
        self.assertEqual(status, 400)
        status, data, _ = self.post("book", {"book": book}, owner_cookie, {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        status, data, _ = self.post(
            "book", {"book": book}, owner_cookie, {"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)

        status, data, _ = self.post("search", {"book": book, "state": ["approved"]}, owner_cookie)
        self.assertEqual(status, 400)
        self.assertIn("未知记录状态", data["error"])
        status, data, _ = self.post("revoke", {"book": book, "digest": ["x"]}, owner_cookie)
        self.assertEqual(status, 400)
        self.assertIn("邀请标识", data["error"])

        form = {
            "book": book,
            "key": "  spaced-key  ",
            "kind": "expense",
            "amount": "5",
            "payer": owner,
            "category": 1,
            "day": "2026-11-01",
            "shares": [{"user": owner}],
            "mode": "equal",
            "submit": False,
        }
        status, first, _ = self.post("create", form, owner_cookie)
        status_again, again, _ = self.post("create", form, owner_cookie)
        self.assertEqual((status, status_again), (200, 200))
        self.assertEqual(first["id"], again["id"])

        status, data, _ = self.post(
            "transition",
            {
                "book": book,
                "entry": first["id"],
                "version": first["version"],
                "key": "bad-action",
                "action": [],
            },
            owner_cookie,
        )
        self.assertEqual(status, 400)
        self.assertIn("未知状态操作", data["error"])

        status, home, _ = self.post("home", {}, owner_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(home["books"][0]["id"], book)
        status, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<!doctype html>", html.lower())


if __name__ == "__main__":
    unittest.main()
