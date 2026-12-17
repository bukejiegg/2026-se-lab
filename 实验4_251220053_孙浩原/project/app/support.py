"""Owner-authorized support access is limited to a single reported entry."""

from .core import Problem, access, audit, label, number, one, rows
from .entries import get


def is_admin(db, user):
    return (
        db.execute("SELECT 1 FROM administrators WHERE user=?", (user,)).fetchone()
        is not None
    )


def open_ticket(db, user, book, data):
    access(db, user, book)
    identifier = number(data.get("entry"))
    get(db, book, identifier)
    desc = label(data.get("description"), "问题描述", 500)
    ticket = db.execute(
        "INSERT INTO tickets(book,entry,reporter,description) VALUES(?,?,?,?)",
        (book, identifier, user, desc),
    ).lastrowid
    audit(db, book, user, "创建工单", current=ticket, entry=identifier)
    return {"id": ticket}


def book_tickets(db, user, book):
    access(db, user, book, owner=True)
    return rows(db, "SELECT * FROM tickets WHERE book=? ORDER BY id DESC", (book,))


def consent(db, user, book, data):
    access(db, user, book, owner=True, write=True)
    identifier = number(data.get("ticket"))
    old = one(
        db,
        "SELECT * FROM tickets WHERE id=? AND book=? AND closed=0",
        (identifier, book),
    )
    value = data.get("allow")
    if not isinstance(value, bool):
        raise Problem("请明确选择是否授权")
    db.execute("UPDATE tickets SET consent=? WHERE id=?", (value, identifier))
    audit(db, book, user, "工单授权变更", old["consent"], value, old["entry"])


def inbox(db, user):
    if not is_admin(db, user):
        raise Problem("需要平台管理员权限", 403)
    return rows(
        db,
        """SELECT t.id,t.description,t.consent,t.closed FROM tickets t
           JOIN books b ON b.id=t.book WHERE b.delete_after IS NULL ORDER BY t.id DESC""",
    )


def handle_ticket(db, user, data, close=False):
    if not is_admin(db, user):
        raise Problem("需要平台管理员权限", 403)
    ticket = one(
        db,
        """SELECT t.* FROM tickets t JOIN books b ON b.id=t.book
           WHERE t.id=? AND b.delete_after IS NULL AND t.closed=0""",
        (number(data.get("ticket")),),
    )
    book = ticket["book"]
    entry = ticket["entry"]
    if close:
        db.execute("UPDATE tickets SET closed=1,consent=0 WHERE id=?", (ticket["id"],))
        audit(db, book, user, "关闭工单", current=ticket["id"], entry=entry)
        return {"closed": True}
    if not ticket["consent"]:
        raise Problem("此工单尚未获得账本所有者授权", 403)
    result = get(db, book, entry)
    audit(db, book, user, "按工单查看记录", current=ticket["id"], entry=entry)
    return result
