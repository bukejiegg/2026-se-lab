"""Regression tests using real file-backed SQLite transactions."""

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import accounts, books, entries, maintenance, reports, settlement, support
from app.core import Problem, initialize, money, now, transaction


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.sqlite"
        initialize(self.path)
        with transaction(self.path) as db:
            for email in (
                "owner@lab.cn",
                "writer@lab.cn",
                "reader@lab.cn",
                "admin@lab.cn",
            ):
                db.execute(
                    "INSERT INTO users(email,salt,digest) VALUES(?,X'00',X'00')",
                    (email,),
                )
            self.book = books.create(db, 1, {"name": "活动经费"})["id"]
            token = books.issue_invite(db, 1, self.book)
            for user in (2, 3):
                books.join(db, user, token)
            books.membership(db, 1, self.book, {"member": 3, "action": "reader"})
            db.execute("INSERT INTO administrators VALUES(4)")
        self.seq = 0

    def perform(self, method, user, data):
        with transaction(self.path) as db:
            return method(db, user, self.book, data)

    def form(self, **changes):
        self.seq += 1
        return {
            "key": str(self.seq),
            "kind": "expense",
            "amount": "10.01",
            "payer": 1,
            "category": 1,
            "day": "2026-11-01",
            "shares": [{"user": 1}, {"user": 2}],
            "mode": "equal",
            "submit": True,
            **changes,
        }

    def create(self, actor=1, **changes):
        return self.perform(entries.create, actor, self.form(**changes))

    def change(self, actor, item, action, **extra):
        return self.perform(
            entries.transition,
            actor,
            {
                "entry": item["id"],
                "version": item["version"],
                "key": f"{action}{item['id']}.{item['version']}",
                "action": action,
                **extra,
            },
        )

    def settle(self, key):
        return settlement.settle(self.path, 1, self.book, {"key": key})

    def test_credentials_and_expiry(self):
        data = {"email": "New@lab.cn", "password": "test-pass123"}
        with transaction(self.path) as db:
            token = accounts.register(db, data)
            self.assertEqual(accounts.identify(db, token)["email"], "new@lab.cn")
            with self.assertRaises(Problem):
                accounts.register(db, data)
            with self.assertRaisesRegex(Problem, "登录失败"):
                accounts.login(db, {**data, "password": "incorrect"})
            second = accounts.login(db, data)
            accounts.logout(db, token)
            with self.assertRaises(Problem):
                accounts.identify(db, token)
            db.execute("UPDATE sessions SET expires=0")
            with self.assertRaises(Problem):
                accounts.identify(db, second)

    def test_money_and_allocations(self):
        for invalid in ("0", "-2", "100000000.01", "NaN", "1.005", "2e2"):
            with self.subTest(invalid=invalid), self.assertRaises(Problem):
                money(invalid)
        self.assertEqual(money("100000000.00"), 10_000_000_000)
        item = self.create()
        self.assertEqual([s["cents"] for s in item["shares"]], [501, 500])
        with self.assertRaises(Problem):
            self.create(mode="custom", shares=[{"user": 1, "amount": "10"}])
        with self.assertRaises(Problem):
            self.create(shares=[{"user": 1}, {"user": 1}])

    def test_review_cycle_and_draft_delete(self):
        item = self.create(2, submit=False)
        with self.assertRaises(Problem):
            self.change(1, item, "submit")
        pending = self.change(2, item, "submit")
        draft = self.change(2, pending, "withdraw")
        pending = self.change(2, draft, "submit")
        with self.assertRaises(Problem):
            self.change(1, pending, "reject", reason="")
        rejected = self.change(1, pending, "reject", reason="请更正金额")
        edited = self.perform(
            entries.edit,
            2,
            self.form(entry=item["id"], version=rejected["version"], amount="8.00"),
        )
        approved = self.change(1, self.change(2, edited, "submit"), "approve")
        self.assertEqual((approved["state"], approved["amount"]), ("approved", 800))
        with self.assertRaises(Problem):
            self.change(2, approved, "withdraw")
        draft = self.create(2, submit=False)
        self.assertEqual(self.change(2, draft, "delete"), {"deleted": draft["id"]})

    def test_racing_review_and_withdraw(self):
        item = self.create(2)
        start = threading.Barrier(2)

        def attempt(args):
            start.wait()
            try:
                return self.change(*args)["state"]
            except Problem as exc:
                return exc.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(attempt, [(1, item, "approve"), (2, item, "withdraw")])
            )
        self.assertEqual(results.count(409), 1)
        self.assertTrue("approved" in results or "draft" in results)

    def test_idempotency_and_lock(self):
        form = self.form()
        a = self.perform(entries.create, 1, form)
        with transaction(self.path) as db:
            db.execute("UPDATE books SET job='busy'")
        self.assertEqual(self.perform(entries.create, 1, form), a)
        with self.assertRaisesRegex(Problem, "操作键"):
            self.perform(entries.create, 1, {**form, "amount": "3"})
        with self.assertRaisesRegex(Problem, "正在结算"):
            self.create(2)

    def test_incremental_snapshots_with_late_entry_and_reversal(self):
        original = self.create()
        first = self.settle("first")
        self.assertEqual(
            first["transfers"], [{"sender": 2, "receiver": 1, "cents": 500}]
        )
        self.assertEqual(self.settle("first"), first)
        self.change(1, original, "void", reason="重复报销")
        replacement = self.create(amount="6", source=original["id"], day="2026-01-01")
        self.assertEqual(replacement["source"], original["id"])
        second = self.settle("second")
        self.assertEqual(
            second["transfers"], [{"sender": 1, "receiver": 2, "cents": 200}]
        )
        self.assertEqual(self.settle("third")["postings"], [])
        with transaction(self.path) as db:
            self.assertEqual(settlement.snapshot(db, 2, self.book, first["id"]), first)

    def test_income_and_custom_shares(self):
        self.create(
            kind="income",
            mode="custom",
            shares=[{"user": 1, "amount": "0.01"}, {"user": 2, "amount": "10"}],
        )
        self.assertEqual(
            self.settle("income")["transfers"],
            [{"sender": 1, "receiver": 2, "cents": 1000}],
        )

    def test_failed_settlement_unlocks(self):
        self.create()
        with (
            patch.object(
                settlement, "suggestions", side_effect=RuntimeError("simulation")
            ),
            self.assertRaises(RuntimeError),
        ):
            self.settle("retry")
        self.assertEqual(self.settle("retry")["sequence"], 1)

    def test_member_scope_and_exit(self):
        for user in (3, 4):
            with self.assertRaises(Problem):
                self.create(user)
        item = self.create(2)
        self.perform(books.membership, 2, {"action": "leave"})
        with self.assertRaises(Problem):
            self.perform(reports.search, 2, {})
        self.assertEqual(
            self.perform(reports.search, 1, {})["items"][0]["id"], item["id"]
        )

    def test_invitation_limits_and_revocation(self):
        with transaction(self.path) as db:
            invite = books.issue_invite(db, 1, self.book)
            for i in range(11):
                actor = db.execute(
                    "INSERT INTO users(email,salt,digest) VALUES(?,X'00',X'00')",
                    (f"{i}@lab.cn",),
                ).lastrowid
                if i == 10:
                    with self.assertRaises(Problem):
                        books.join(db, actor, invite)
                else:
                    books.join(db, actor, invite)
                    books.join(db, actor, invite)
            fresh = books.issue_invite(db, 1, self.book)
            meta = books.inspect_invite(db, fresh)
            books.revoke(db, 1, self.book, meta)
            with self.assertRaises(Problem):
                books.inspect_invite(db, fresh)

    def test_query_budget_and_category_history(self):
        item = self.create()
        self.create(2)
        self.perform(reports.budget, 1, {"month": "2026-11", "amount": "10"})
        monthly = self.perform(reports.statistics, 2, {"month": "2026-11"})
        self.assertEqual(monthly["total"], 1001)
        self.assertEqual(monthly["budgets"][0]["status"], "已超支")
        query = {"minimum": "10.01", "maximum": "10.01", "size": 1, "state": "approved"}
        self.assertEqual(
            self.perform(reports.search, 1, query)["items"][0]["id"], item["id"]
        )
        self.perform(books.change_category, 1, {"action": "disable", "category": 1})
        with self.assertRaises(Problem):
            self.create()
        with self.assertRaises(Problem):
            self.perform(books.change_category, 1, {"action": "delete", "category": 1})

    def test_support_requires_consent_and_logs_each_read(self):
        item = self.create(2)
        ticket = self.perform(
            support.open_ticket, 2, {"entry": item["id"], "description": "核对收支"}
        )
        data = {"ticket": ticket["id"]}
        with transaction(self.path) as db:
            with self.assertRaises(Problem):
                support.handle_ticket(db, 4, data)
            support.consent(db, 1, self.book, {**data, "allow": True})
            self.assertEqual(support.handle_ticket(db, 4, data)["id"], item["id"])
            self.assertEqual(
                reports.logs(db, 1, self.book, {})[0]["action"], "按工单查看记录"
            )
            support.handle_ticket(db, 4, data, close=True)
            with self.assertRaises(Problem):
                support.handle_ticket(db, 4, data)

    def test_ownership_archive_cleanup_and_backup(self):
        self.create()
        self.settle("before")
        self.perform(books.membership, 1, {"action": "transfer", "member": 2})
        with self.assertRaises(Problem):
            self.settle("after")
        with transaction(self.path) as db:
            books.archive(db, 2, self.book, False)
            books.archive(db, 2, self.book, True)
            books.archive(db, 2, self.book, False)
            db.execute("UPDATE books SET delete_after=?", (now() - 1,))
        maintenance.daily(self.path)
        with transaction(self.path) as db:
            self.assertEqual(books.list_books(db, 2), [])
        backup = next((self.path.parent / "backups").glob("*.sqlite"))
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 1
            )
