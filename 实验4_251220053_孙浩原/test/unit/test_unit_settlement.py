"""Unit tests for settlement robustness: lock recovery on interruption."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import books, entries, settlement
from app.core import Problem, initialize, transaction


class SettlementCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.sqlite"
        initialize(self.path)
        with transaction(self.path) as db:
            db.execute(
                "INSERT INTO users(email,salt,digest) VALUES('owner@lab.cn',X'00',X'00')"
            )
            self.book = books.create(db, 1, {"name": "结算测试"})["id"]
            entries.create(
                db,
                1,
                self.book,
                {
                    "key": "seed",
                    "kind": "expense",
                    "amount": "10.01",
                    "payer": 1,
                    "category": 1,
                    "day": "2026-11-01",
                    "shares": [{"user": 1}],
                    "mode": "equal",
                    "submit": True,
                },
            )

    def test_lock_is_released_after_keyboard_interrupt(self):
        with patch.object(settlement, "suggestions", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                settlement.settle(self.path, 1, self.book, {"key": "interrupted"})
        with transaction(self.path) as db:
            job = db.execute(
                "SELECT job FROM books WHERE id=?", (self.book,)
            ).fetchone()["job"]
        self.assertIsNone(job)
        result = settlement.settle(self.path, 1, self.book, {"key": "after-interrupt"})
        self.assertEqual(result["sequence"], 1)

    def test_lock_is_released_after_normal_failure(self):
        with patch.object(settlement, "suggestions", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                settlement.settle(self.path, 1, self.book, {"key": "failed"})
        with transaction(self.path) as db:
            job = db.execute(
                "SELECT job FROM books WHERE id=?", (self.book,)
            ).fetchone()["job"]
        self.assertIsNone(job)
        self.assertEqual(
            settlement.settle(self.path, 1, self.book, {"key": "retry"})["sequence"], 1
        )

    def test_non_owner_cannot_settle(self):
        with transaction(self.path) as db:
            db.execute(
                "INSERT INTO users(email,salt,digest) VALUES('other@lab.cn',X'00',X'00')"
            )
        with self.assertRaises(Problem) as ctx:
            settlement.settle(self.path, 2, self.book, {"key": "forbidden"})
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
