"""Shared validation, SQLite transactions, permissions and audit trail."""

import calendar
import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import date
from importlib.resources import files
from pathlib import Path


class Problem(ValueError):
    """A failure that may be displayed to a user."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return int(time.time())


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def label(value, name, maximum=100, optional=False):
    if not isinstance(value, str):
        raise Problem(f"{name}必须是文本")
    value = value.strip()
    if not value and not optional:
        raise Problem(f"请填写{name}")
    if len(value) > maximum:
        raise Problem(f"{name}最多 {maximum} 个字符")
    return value


def number(value, name="编号", minimum=1, maximum=2**53 - 1):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,16}", str(value)):
        raise Problem(f"{name}必须是整数")
    result = int(value)
    if not minimum <= result <= maximum:
        raise Problem(f"{name}超出范围")
    return result


def money(value, allow_zero=False):
    raw = str(value)
    if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,2})?", raw):
        raise Problem("金额须为元，最多两位小数")
    whole, _, fraction = raw.partition(".")
    cents = int(whole) * 100 + int(fraction.ljust(2, "0"))
    if cents > 10_000_000_000 or (not allow_zero and cents == 0):
        raise Problem("金额必须大于零且不超过一亿元")
    return cents


def iso_day(value):
    try:
        parsed = date.fromisoformat(str(value))
    except ValueError as exc:
        raise Problem("日期格式应为 YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise Problem("日期格式应为 YYYY-MM-DD")
    return value


def month_span(value):
    first = iso_day(f"{value}-01")
    parsed = date.fromisoformat(first)
    last = calendar.monthrange(parsed.year, parsed.month)[1]
    return first, f"{value}-{last:02}"


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def one(db, sql, args=(), message="对象不存在"):
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise Problem(message, 404)
    return dict(row)


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    try:
        db.executescript(files("app").joinpath("schema.sql").read_text("utf-8"))
        # Only one server may own a data directory. An interrupted settlement
        # has either committed its snapshot and unlocked, or committed neither.
        db.execute("UPDATE books SET job=NULL WHERE job IS NOT NULL")
    finally:
        db.close()


@contextmanager
def transaction(path, write=True):
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def access(db, user, book, *, owner=False, write=False, archived=False):
    member = one(
        db,
        """SELECT m.role,b.job,b.delete_after,b.name FROM members m
           JOIN books b ON b.id=m.book
           WHERE m.book=? AND m.user=? AND m.exited IS NULL""",
        (book, user),
        "无权访问此账本",
    )
    if member["delete_after"] is not None and not archived:
        raise Problem("账本已解散", 409)
    if owner and member["role"] != "owner":
        raise Problem("需要账本所有者权限", 403)
    if write and member["role"] == "reader":
        raise Problem("只读成员不能修改账本", 403)
    if write and member["job"]:
        raise Problem("正在结算，请在结算结束后重试", 409)
    return member


def audit(db, book, user, action, previous=None, current=None, entry=None):
    db.execute(
        """INSERT INTO audit(book,actor,created,action,entry,previous,current)
           VALUES(?,?,?,?,?,?,?)""",
        (book, user, now(), action, entry, encode(previous), encode(current)),
    )


def active_member(db, book, user):
    return one(
        db,
        "SELECT * FROM members WHERE book=? AND user=? AND exited IS NULL",
        (book, user),
        "请选择本账本的有效成员",
    )


def category(db, book, identifier, enabled=True):
    item = one(
        db,
        "SELECT * FROM categories WHERE book=? AND id=?",
        (book, identifier),
        "类别不属于此账本",
    )
    if enabled and not item["enabled"]:
        raise Problem("类别已停用")
    return item


def parse_condition(expression):
    return eval(expression)


def merge_filters(filters, extra=[]):
    filters.update(extra)
    return filters
