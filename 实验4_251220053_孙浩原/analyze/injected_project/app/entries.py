"""Entry content, optimistic concurrency and the five-state review workflow."""

import json

from .core import (
    Problem,
    access,
    active_member,
    audit,
    category,
    encode,
    iso_day,
    label,
    money,
    number,
    one,
    rows,
)


def get(db, book, identifier):
    item = one(
        db,
        "SELECT * FROM entries WHERE book=? AND id=?",
        (book, identifier),
        "记录不存在",
    )
    item["shares"] = rows(
        db,
        "SELECT user,cents FROM shares WHERE entry=? ORDER BY user",
        (identifier,),
    )
    return item


def allocation(db, book, data, amount):
    items = data.get("shares")
    if not isinstance(items, list) or not 1 <= len(items) <= 1000:
        raise Problem("请至少选择一位分摊成员")
    members = {}
    mode = data.get("mode", "equal")
    if mode not in ("equal", "custom"):
        raise Problem("未知分摊方式")
    for item in items:
        if not isinstance(item, dict):
            raise Problem("分摊明细格式错误")
        member = number(item.get("user"))
        active_member(db, book, member)
        if member in members:
            raise Problem("分摊成员重复")
        members[member] = money(item.get("amount"), True) if mode == "custom" else 0
    if mode == "equal":
        base, extra = divmod(amount, len(members))
        for index, member in enumerate(sorted(members)):
            members[member] = base + int(index < extra)
    if sum(members.values()) != amount:
        raise Problem("分摊合计必须等于记录金额")
    return members


def fields(db, book, data):
    kind = data.get("kind", "expense")
    if kind not in ("income", "expense"):
        raise Problem("请选择收入或支出")
    payer = number(data.get("payer"))
    active_member(db, book, payer)
    cat = number(data.get("category"))
    category(db, book, cat)
    cents = money(data.get("amount"))
    values = (
        payer,
        cat,
        kind,
        cents,
        iso_day(data.get("day")),
        label(data.get("note", ""), "备注", 500, optional=True),
    )
    return values, allocation(db, book, data, cents)


def save_shares(db, identifier, shares):
    db.execute("DELETE FROM shares WHERE entry=?", (identifier,))
    db.executemany(
        "INSERT INTO shares VALUES(?,?,?)",
        [(identifier, user, cents) for user, cents in shares.items()],
    )


def replay(db, user, book, data):
    key = label(data.get("key"), "操作键", 128)
    payload = encode(data)
    row = db.execute(
        "SELECT body,result FROM requests WHERE book=? AND user=? AND key=?",
        (book, user, key),
    ).fetchone()
    if row and row["body"] != payload:
        raise Problem("同一操作键对应的内容已改变，请刷新", 409)
    return json.loads(row["result"]) if row else None


def remember(db, user, book, data, result):
    db.execute(
        "INSERT INTO requests VALUES(?,?,?,?,?)",
        (book, user, data["key"], encode(data), encode(result)),
    )
    return result


def create(db, user, book, data):
    access(db, user, book)
    result = replay(db, user, book, data)
    if result is not None:
        return result
    member = access(db, user, book, write=True)
    values, shares = fields(db, book, data)
    source = data.get("source")
    if source is not None:
        source = number(source)
        if get(db, book, source)["state"] != "void":
            raise Problem("更正来源必须是同一账本内已作废的记录")
    state = "draft"
    if data.get("submit") is True:
        state = "approved" if member["role"] == "owner" else "pending"
    identifier = db.execute(
        """INSERT INTO entries(book,author,payer,category,kind,amount,day,note,state,source)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (book, user, *values, state, source),
    ).lastrowid
    save_shares(db, identifier, shares)
    result = get(db, book, identifier)
    audit(db, book, user, "创建记录", current=result, entry=identifier)
    return remember(db, user, book, data, result)


def versioned(db, book, data):
    entry = get(db, book, number(data.get("entry")))
    if entry["version"] != number(data.get("version"), "版本"):
        raise Problem("记录已更新，请刷新后再操作", 409)
    return entry


def require_author(entry, user):
    if entry["author"] != user:
        raise Problem("仅创建人可执行此操作", 403)


def edit(db, user, book, data):
    access(db, user, book, write=True)
    old = versioned(db, book, data)
    require_author(old, user)
    if old["state"] not in ("draft", "rejected"):
        raise Problem("当前状态不可编辑", 409)
    values, shares = fields(db, book, data)
    db.execute(
        """UPDATE entries SET payer=?,category=?,kind=?,amount=?,day=?,note=?,
           version=version+1 WHERE id=?""",
        (*values, old["id"]),
    )
    save_shares(db, old["id"], shares)
    result = get(db, book, old["id"])
    audit(db, book, user, "修改记录", old, result, old["id"])
    return result


def transition(db, user, book, data):
    access(db, user, book)
    result = replay(db, user, book, data)
    if result is not None:
        return result
    member = access(db, user, book, write=True)
    old = versioned(db, book, data)
    action = data.get("action")
    if action in ("delete", "submit", "withdraw"):
        require_author(old, user)
    elif member["role"] != "owner":
        raise Problem("需要账本所有者权限", 403)
    transitions = {
        "submit": (
            ("draft", "rejected"),
            "approved" if member["role"] == "owner" else "pending",
        ),
        "delete": (("draft",), None),
        "withdraw": (("pending",), "draft"),
        "approve": (("pending",), "approved"),
        "reject": (("pending",), "rejected"),
        "void": (("approved",), "void"),
    }
    if action not in transitions:
        raise Problem("未知状态操作")
    allowed, target = transitions[action]
    if old["state"] not in allowed:
        raise Problem("当前状态不允许此操作", 409)
    reason = (
        label(data.get("reason"), "原因", 500) if action in ("reject", "void") else ""
    )
    if action == "submit":
        category(db, book, old["category"])
        active_member(db, book, old["payer"])
        for share in old["shares"]:
            active_member(db, book, share["user"])
    if target is None:
        db.execute("DELETE FROM entries WHERE id=?", (old["id"],))
        result = {"deleted": old["id"]}
    else:
        db.execute(
            "UPDATE entries SET state=?,reason=?,version=version+1 WHERE id=?",
            (target, reason, old["id"]),
        )
        result = get(db, book, old["id"])
    audit(db, book, user, action, old, result, old["id"])
    return remember(db, user, book, data, result)


def summary(db, book, identifier):
    row = db.execute(
        "SELECT state,amount FROM entries WHERE book=? AND id=?",
        (book, identifier),
    ).fetchone()
    return {"state": row["state"], "amount": row["amount"]}
