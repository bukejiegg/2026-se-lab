"""Unit tests for the entries sub-function: creation, editing and review workflow."""

import tempfile
import unittest
from pathlib import Path

from app import books, entries
from app.core import Problem, initialize, transaction


class EntriesCase(unittest.TestCase):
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
                "outsider@lab.cn",
            ):
                db.execute(
                    "INSERT INTO users(email,salt,digest) VALUES(?,X'00',X'00')",
                    (email,),
                )
            self.book = books.create(db, 1, {"name": "活动经费"})["id"]
            token = books.issue_invite(db, 1, self.book)
            for user in (2, 3):
                books.join(db, user, token)
            db.execute("UPDATE categories SET name='餐饮' WHERE id=1")
            db.execute("UPDATE categories SET name='交通' WHERE id=2")
        self.seq = 0

    def perform(self, method, actor, data):
        with transaction(self.path) as db:
            return method(db, actor, self.book, data)

    def form(self, **changes):
        self.seq += 1
        return {
            "key": f"unit-{self.seq}",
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
                "key": f"{action}-{item['id']}-{item['version']}-{self.seq}",
                "action": action,
                **extra,
            },
        )

    def test_01_get_missing_entry_is_404(self):
        with self.assertRaises(Problem) as ctx:
            self.perform(lambda db, actor, book, data: entries.get(db, book, 999), 1, {})
        self.assertEqual(ctx.exception.status, 404)

    def test_02_allocation_rejects_bad_share_list(self):
        for shares in (None, [], "1", {"user": 1}, [{"user": 1}] * 1001):
            with self.subTest(shares=type(shares).__name__):
                with self.assertRaisesRegex(Problem, "分摊成员"):
                    self.create(shares=shares)

    def test_03_allocation_rejects_unknown_mode(self):
        with self.assertRaisesRegex(Problem, "未知分摊方式"):
            self.create(mode="average")

    def test_04_allocation_rejects_malformed_item(self):
        with self.assertRaisesRegex(Problem, "分摊明细格式错误"):
            self.create(shares=["owner"])
        with self.assertRaises(Problem):
            self.create(shares=[{"user": "abc"}])
        with self.assertRaisesRegex(Problem, "分摊成员重复"):
            self.create(shares=[{"user": 1}, {"user": 1}])

    def test_05_custom_shares_must_sum_to_amount(self):
        with self.assertRaisesRegex(Problem, "分摊合计"):
            self.create(
                mode="custom",
                shares=[{"user": 1, "amount": "1"}, {"user": 2, "amount": "2"}],
            )
        item = self.create(
            mode="custom",
            shares=[{"user": 1, "amount": "10.01"}, {"user": 2, "amount": "0"}],
        )
        self.assertEqual(
            item["shares"],
            [{"user": 1, "cents": 1001}, {"user": 2, "cents": 0}],
        )

    def test_06_fields_rejects_invalid_kind(self):
        with self.assertRaisesRegex(Problem, "收入或支出"):
            self.create(kind="transfer")

    def test_07_create_state_depends_on_role_and_submit_flag(self):
        owner_draft = self.create(1, submit=False)
        owner_submitted = self.create(1)
        writer_draft = self.create(2, submit=False)
        writer_submitted = self.create(2)
        self.assertEqual(owner_draft["state"], "draft")
        self.assertEqual(owner_submitted["state"], "approved")
        self.assertEqual(writer_draft["state"], "draft")
        self.assertEqual(writer_submitted["state"], "pending")
        self.assertEqual(
            [share["cents"] for share in writer_submitted["shares"]],
            [501, 500],
        )

    def test_08_source_entry_must_exist_and_be_void(self):
        original = self.create()
        with self.assertRaisesRegex(Problem, "更正来源"):
            self.create(source=original["id"])
        self.change(1, original, "void", reason="重复报销")
        replacement = self.create(amount="6", source=original["id"])
        self.assertEqual(replacement["source"], original["id"])
        with self.assertRaises(Problem) as ctx:
            self.create(source=999)
        self.assertEqual(ctx.exception.status, 404)

    def test_09_edit_rules_and_version_check(self):
        draft = self.create(2, submit=False)
        edited = self.perform(
            entries.edit,
            2,
            self.form(
                entry=draft["id"],
                version=draft["version"],
                amount="8.00",
                shares=[{"user": 1}, {"user": 2}],
            ),
        )
        self.assertEqual(edited["version"], draft["version"] + 1)
        self.assertEqual(edited["amount"], 800)
        with self.assertRaisesRegex(Problem, "仅创建人"):
            self.perform(
                entries.edit,
                1,
                self.form(entry=draft["id"], version=edited["version"]),
            )
        with self.assertRaisesRegex(Problem, "请刷新"):
            self.perform(
                entries.edit,
                2,
                self.form(entry=draft["id"], version=draft["version"]),
            )
        approved = self.create(2)
        self.change(1, approved, "approve", key="approve-one")
        with self.assertRaisesRegex(Problem, "不可编辑"):
            self.perform(
                entries.edit,
                2,
                self.form(entry=approved["id"], version=approved["version"] + 1),
            )

    def test_10_create_replay_and_conflicting_payload(self):
        form = self.form()
        first = self.perform(entries.create, 1, form)
        again = self.perform(entries.create, 1, form)
        self.assertEqual(first, again)
        with self.assertRaisesRegex(Problem, "操作键"):
            self.perform(entries.create, 1, {**form, "amount": "3"})

    def test_11_whitespace_idempotency_key_is_normalized(self):
        form = self.form(key="  retry-key  ")
        first = self.perform(entries.create, 1, form)
        again = self.perform(entries.create, 1, form)
        self.assertEqual(first["id"], again["id"])
        with self.assertRaisesRegex(Problem, "操作键"):
            self.perform(entries.create, 1, {**form, "amount": "2"})

    def test_12_transition_rejects_unknown_and_unhashable_action(self):
        item = self.create(2)
        for action in ("cancel", [], {}, 1, None):
            with self.subTest(action=action):
                with self.assertRaisesRegex(Problem, "未知状态操作"):
                    self.change(1, item, action)

    def test_13_transition_permission_guards(self):
        item = self.create(2)
        for action in ("submit", "withdraw", "delete"):
            with self.subTest(action=action):
                with self.assertRaisesRegex(Problem, "仅创建人"):
                    self.change(1, item, action)
        for action in ("approve", "reject", "void"):
            with self.subTest(action=action):
                with self.assertRaisesRegex(Problem, "所有者权限"):
                    self.change(2, item, action)

    def test_14_transition_state_and_reason_guards(self):
        draft = self.create(2, submit=False)
        with self.assertRaisesRegex(Problem, "不允许此操作"):
            self.change(1, draft, "approve")
        with self.assertRaisesRegex(Problem, "不允许此操作"):
            self.change(2, draft, "withdraw")
        pending = self.create(2)
        with self.assertRaisesRegex(Problem, "不允许此操作"):
            self.change(2, pending, "delete")
        with self.assertRaisesRegex(Problem, "原因"):
            self.change(1, pending, "reject", reason="")
        rejected = self.change(1, pending, "reject", reason="请更正金额")
        self.assertEqual((rejected["state"], rejected["reason"]), ("rejected", "请更正金额"))
        approved = self.change(1, self.create(2), "approve")
        with self.assertRaisesRegex(Problem, "原因"):
            self.change(1, approved, "void", reason=" ")
        voided = self.change(1, approved, "void", reason="重复报销")
        self.assertEqual(voided["state"], "void")

    def test_15_transition_replay_returns_previous_result(self):
        item = self.create(2)
        data = {
            "entry": item["id"],
            "version": item["version"],
            "key": "  approve-replay  ",
            "action": "approve",
        }
        first = self.perform(entries.transition, 1, data)
        again = self.perform(entries.transition, 1, data)
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(first["version"], again["version"])
        with self.assertRaisesRegex(Problem, "操作键"):
            self.perform(entries.transition, 1, {**data, "action": "reject", "reason": "x"})

    def test_16_submit_checks_category_and_member_activity(self):
        draft = self.create(2, submit=False, category=2, shares=[{"user": 1}, {"user": 3}])
        self.perform(
            books.change_category,
            1,
            {"action": "disable", "category": 2},
        )
        with self.assertRaisesRegex(Problem, "类别已停用"):
            self.change(2, draft, "submit")
        self.perform(
            books.change_category,
            1,
            {"action": "enable", "category": 2},
        )
        self.perform(books.membership, 3, {"action": "leave"})
        with self.assertRaisesRegex(Problem, "有效成员"):
            self.change(2, draft, "submit")

    def test_17_delete_draft_removes_entry(self):
        draft = self.create(2, submit=False)
        deleted = self.change(2, draft, "delete")
        self.assertEqual(deleted, {"deleted": draft["id"]})
        with self.assertRaises(Problem):
            self.perform(lambda db, actor, book, data: entries.get(db, book, draft["id"]), 1, {})


if __name__ == "__main__":
    unittest.main()
