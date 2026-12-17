"""Book membership, invitations and category management."""

import secrets
import sqlite3

from .core import (
    Problem,
    access,
    active_member,
    audit,
    category,
    digest,
    label,
    now,
    number,
    one,
    rows,
)


def list_books(db, user):
    return rows(
        db,
        """SELECT b.id,b.name,b.job,b.delete_after,m.role FROM books b
           JOIN members m ON m.book=b.id WHERE m.user=? AND m.exited IS NULL
           ORDER BY b.id""",
        (user,),
    )


def create(db, user, data):
    name = label(data.get("name"), "账本名称", 60)
    book = db.execute("INSERT INTO books(name) VALUES(?)", (name,)).lastrowid
    db.execute("INSERT INTO members VALUES(?,?,'owner',NULL)", (book, user))
    db.executemany(
        "INSERT INTO categories(book,name) VALUES(?,?)",
        [(book, name) for name in ("餐饮", "交通", "日用", "其他")],
    )
    audit(db, book, user, "创建账本", current=name)
    return {"id": book}


def details(db, user, book):
    meta = access(db, user, book)
    members = rows(
        db,
        """SELECT u.id,u.email,m.role,m.exited FROM members m
           JOIN users u ON u.id=m.user WHERE m.book=? ORDER BY u.id""",
        (book,),
    )
    cats = rows(db, "SELECT * FROM categories WHERE book=? ORDER BY id", (book,))
    return {"id": book, **meta, "members": members, "categories": cats}


def issue_invite(db, user, book):
    access(db, user, book, owner=True, write=True)
    token = secrets.token_urlsafe(24)
    expires = now() + 7 * 86400
    db.execute(
        "INSERT INTO invites(digest,book,expires) VALUES(?,?,?)",
        (digest(token), book, expires),
    )
    audit(db, book, user, "生成邀请", current={"expires": expires})
    return {"token": token, "expires": expires}


def invitations(db, user, book):
    access(db, user, book, owner=True)
    return rows(
        db,
        "SELECT digest,expires,used,revoked FROM invites WHERE book=? ORDER BY expires DESC",
        (book,),
    )


def revoke(db, user, book, data):
    access(db, user, book, owner=True, write=True)
    identifier = label(data.get("digest"), "邀请标识", 128)
    result = db.execute(
        "UPDATE invites SET revoked=1 WHERE book=? AND digest=? AND revoked=0",
        (book, identifier),
    )
    if result.rowcount != 1:
        raise Problem("邀请不存在或已撤销")
    audit(db, book, user, "撤销邀请", current=identifier)


def inspect_invite(db, data, check_capacity=True):
    token = label(data.get("token"), "邀请码", 128)
    invite = one(
        db,
        """SELECT i.*,b.name,b.delete_after,b.job FROM invites i JOIN books b
           ON b.id=i.book WHERE digest=?""",
        (digest(token),),
        "邀请无效",
    )
    if (
        invite["revoked"]
        or invite["expires"] <= now()
        or (check_capacity and invite["used"] >= 10)
    ):
        raise Problem("邀请已失效", 409)
    if invite["delete_after"] is not None or invite["job"]:
        raise Problem("账本暂不可加入", 409)
    return invite


def join(db, user, data):
    invite = inspect_invite(db, data, check_capacity=False)
    book = invite["book"]
    if db.execute(
        "SELECT 1 FROM members WHERE book=? AND user=? AND exited IS NULL", (book, user)
    ).fetchone():
        return {"id": book}
    if invite["used"] >= 10:
        raise Problem("邀请名额已用完", 409)
    result = db.execute(
        """INSERT INTO members VALUES(?,?,'writer',NULL)
           ON CONFLICT(book,user) DO UPDATE SET role='writer',exited=NULL
           WHERE exited IS NOT NULL""",
        (book, user),
    )
    if result.rowcount:
        db.execute("UPDATE invites SET used=used+1 WHERE digest=?", (invite["digest"],))
        audit(db, book, user, "加入账本", current=user)
    return {"id": book}


def membership(db, user, book, data):
    action = data.get("action")
    if action == "leave":
        member = access(db, user, book)
        if member["role"] == "owner":
            raise Problem("所有者须先转让账本")
        if member["job"]:
            raise Problem("正在结算", 409)
        db.execute(
            "UPDATE members SET exited=? WHERE book=? AND user=?", (now(), book, user)
        )
        audit(db, book, user, "退出账本", previous=member["role"])
        return
    access(db, user, book, owner=True, write=True)
    target = number(data.get("member"))
    member = active_member(db, book, target)
    if target == user:
        raise Problem("不能变更自己的所有者权限")
    if action == "transfer":
        db.execute(
            "UPDATE members SET role='writer' WHERE book=? AND user=?", (book, user)
        )
        role = "owner"
    elif action in ("reader", "writer"):
        role = action
    else:
        raise Problem("未知角色操作")
    db.execute(
        "UPDATE members SET role=? WHERE book=? AND user=?", (role, book, target)
    )
    audit(db, book, user, "变更权限", member, {"user": target, "role": role})


def archive(db, user, book, restore):
    meta = access(db, user, book, owner=True, write=True, archived=True)
    if restore:
        if not meta["delete_after"] or meta["delete_after"] <= now():
            raise Problem("账本不在可恢复期限内")
        deadline = None
    else:
        if meta["delete_after"]:
            raise Problem("账本已解散")
        deadline = now() + 30 * 86400
    db.execute("UPDATE books SET delete_after=? WHERE id=?", (deadline, book))
    audit(
        db,
        book,
        user,
        "恢复账本" if restore else "解散账本",
        meta["delete_after"],
        deadline,
    )


def change_category(db, user, book, data):
    access(db, user, book, owner=True, write=True)
    action = data.get("action")
    if action == "add":
        name = label(data.get("name"), "类别", 40)
        try:
            identifier = db.execute(
                "INSERT INTO categories(book,name) VALUES(?,?)", (book, name)
            ).lastrowid
        except sqlite3.IntegrityError as exc:
            raise Problem("类别名称重复") from exc
        audit(db, book, user, "新增类别", current=name)
        return {"id": identifier}
    identifier = number(data.get("category"))
    old = category(db, book, identifier, enabled=False)
    if action == "delete":
        used = db.execute(
            "SELECT 1 FROM entries WHERE category=?", (identifier,)
        ).fetchone()
        if used:
            raise Problem("已有记录使用此类别，可选择停用")
        db.execute(
            "DELETE FROM budgets WHERE book=? AND category=?", (book, identifier)
        )
        db.execute("DELETE FROM categories WHERE id=?", (identifier,))
    elif action in ("enable", "disable"):
        db.execute(
            "UPDATE categories SET enabled=? WHERE id=?",
            (action == "enable", identifier),
        )
    else:
        raise Problem("未知类别操作")
    audit(db, book, user, "变更类别", old, action)
