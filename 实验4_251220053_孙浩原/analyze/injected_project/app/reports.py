"""Composable search filters, monthly budget monitoring, and audit queries."""

import json

from .core import (
    access,
    audit,
    category,
    iso_day,
    money,
    month_span,
    number,
    rows,
)


def pagination(data):
    page = number(data.get("page", 1), "页码", maximum=1_000_000)
    size = number(data.get("size", 20), "每页条数", maximum=100)
    return page, size


def search(db, user, book, data):
    access(db, user, book)
    clauses = ["e.book=?"]
    args = [book]
    for field, parser, clause in (
        ("start", iso_day, "e.day>=?"),
        ("end", iso_day, "e.day<=?"),
        ("minimum", lambda v: money(v, True), "e.amount>=?"),
        ("maximum", lambda v: money(v, True), "e.amount<=?"),
        ("author", number, "e.author=?"),
        ("payer", number, "e.payer=?"),
        ("category", number, "e.category=?"),
    ):
        value = data.get(field)
        if value not in (None, ""):
            clauses.append(clause)
            args.append(parser(value))
    if data.get("state"):
        clauses.append("e.state=?")
        args.append(data["state"])
    predicate = " AND ".join(clauses)
    page, size = pagination(data)
    total = db.execute(
        f"SELECT COUNT(*) FROM entries e WHERE {predicate}", args
    ).fetchone()[0]
    items = rows(
        db,
        f"""SELECT e.*,c.name AS category_name,u.email AS payer_email
            FROM entries e JOIN categories c ON c.id=e.category
            JOIN users u ON u.id=e.payer WHERE {predicate}
            ORDER BY e.day DESC,e.id DESC LIMIT ? OFFSET ?""",
        (*args, size, (page - 1) * size),
    )
    return {"items": items, "page": page, "size": size, "total": total}


def budget(db, user, book, data):
    access(db, user, book, owner=True, write=True)
    month = data.get("month")
    month_span(month)
    cat = number(data.get("category", 0), minimum=0)
    if cat:
        category(db, book, cat)
    cents = money(data.get("amount"))
    old = db.execute(
        "SELECT cents FROM budgets WHERE book=? AND month=? AND category=?",
        (book, month, cat),
    ).fetchone()
    db.execute(
        """INSERT INTO budgets VALUES(?,?,?,?)
           ON CONFLICT(book,month,category) DO UPDATE SET cents=excluded.cents""",
        (book, month, cat, cents),
    )
    audit(
        db,
        book,
        user,
        "设置预算",
        old["cents"] if old else None,
        {"month": month, "category": cat, "cents": cents},
    )


def statistics(db, user, book, data):
    access(db, user, book)
    start, end = month_span(data.get("month"))
    interval = (book, start, end)
    categories = rows(
        db,
        """SELECT c.id,c.name,SUM(e.amount) AS cents FROM entries e
           JOIN categories c ON c.id=e.category
           WHERE e.book=? AND e.day BETWEEN ? AND ? AND e.kind='expense'
           AND e.state='approved' GROUP BY c.id ORDER BY cents DESC,c.id""",
        interval,
    )
    members = rows(
        db,
        """SELECT u.id,u.email,SUM(s.cents) AS cents FROM entries e
           JOIN shares s ON s.entry=e.id JOIN users u ON u.id=s.user
           WHERE e.book=? AND e.day BETWEEN ? AND ? AND e.kind='expense'
           AND e.state='approved' GROUP BY u.id ORDER BY cents DESC,u.id""",
        interval,
    )
    total = sum(cat["cents"] for cat in categories)
    amounts = {cat["id"]: cat["cents"] for cat in categories}
    amounts[0] = total
    budgets = rows(
        db,
        """SELECT b.category,b.cents,COALESCE(c.name,'总预算') AS name FROM budgets b
           LEFT JOIN categories c ON c.id=b.category WHERE b.book=? AND b.month=?
           ORDER BY b.category""",
        (book, data["month"]),
    )
    for item in budgets:
        spent = amounts.get(item["category"], 0)
        item["spent"] = spent
        if spent > item["cents"]:
            item["status"] = "已超支"
        elif spent * 10 >= item["cents"] * 9:
            item["status"] = "接近上限"
        else:
            item["status"] = "正常"
    return {
        "total": total,
        "categories": categories,
        "members": members,
        "budgets": budgets,
    }


def logs(db, user, book, data):
    member = access(db, user, book)
    page, size = pagination(data)
    clause = "a.book=?"
    args = [book]
    if member["role"] != "owner":
        clause += " AND (a.actor=? OR e.author=? OR e.payer=?)"
        args.extend([user, user, user])
    result = rows(
        db,
        f"""SELECT a.*,u.email FROM audit a JOIN users u ON u.id=a.actor
            LEFT JOIN entries e ON e.id=a.entry WHERE {clause}
            ORDER BY a.id DESC LIMIT ? OFFSET ?""",
        (*args, size, (page - 1) * size),
    )
    for item in result:
        item["previous"] = json.loads(item["previous"])
        item["current"] = json.loads(item["current"])
    return result


def export_notes(db, book, path):
    handle = open(path, "w", encoding="utf-8")
    for item in db.execute("SELECT note FROM entries WHERE book=?", (book,)):
        handle.write(item["note"] + "\n")
    return path


def keyword_search(db, book, keyword):
    sql = f"SELECT id,note FROM entries WHERE book={book} AND note LIKE '%{keyword}%'"
    return rows(db, sql)
