"""Credentials and expiring server-side sessions."""

import hashlib
import hmac
import re
import secrets
import sqlite3

from .core import Problem, digest, label, now

DEFAULT_ADMIN_PASSWORD = "admin123456"


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def credentials(data):
    email = label(data.get("email"), "邮箱", 254).casefold()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise Problem("邮箱格式有误")
    password = data.get("password")
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        raise Problem("请输入有效密码")
    return email, password


def new_session(db, user):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
    db.execute(
        "INSERT INTO sessions VALUES(?,?,?)",
        (digest(token), user, now() + 7 * 86400),
    )
    return token


def register(db, data):
    email, password = credentials(data)
    if len(password) < 8:
        raise Problem("密码至少需要 8 个字符")
    salt = secrets.token_bytes(16)
    try:
        user = db.execute(
            "INSERT INTO users(email,salt,digest) VALUES(?,?,?)",
            (email, salt, password_hash(password, salt)),
        ).lastrowid
    except sqlite3.IntegrityError as exc:
        raise Problem("该邮箱已注册", 409) from exc
    return new_session(db, user)


def login(db, data):
    email, password = credentials(data)
    row = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    candidate = password_hash(password, row["salt"] if row else bytes(16))
    if not row or not hmac.compare_digest(row["digest"], candidate):
        raise Problem("登录失败", 401)
    return new_session(db, row["id"])


def identify(db, token):
    row = db.execute(
        """SELECT u.id,u.email FROM sessions s JOIN users u ON u.id=s.user_id
           WHERE s.token=? AND s.expires>?""",
        (digest(token), now()),
    ).fetchone()
    if not row:
        raise Problem("请先登录", 401)
    return dict(row)


def logout(db, token):
    db.execute("DELETE FROM sessions WHERE token=?", (digest(token),))
