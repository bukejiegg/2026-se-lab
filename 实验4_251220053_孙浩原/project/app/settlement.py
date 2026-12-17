"""Compute immutable, incremental postings from the approved ledger."""

from collections import defaultdict

from .core import Problem, access, audit, label, now, one, rows, transaction


def positions(db, book):
    """Net entitlement by entry and person. Positive means money to receive."""
    balances = defaultdict(int)
    versions = {}
    for entry in db.execute(
        "SELECT id,version,state,kind,payer,amount FROM entries WHERE book=?",
        (book,),
    ):
        identifier = entry["id"]
        versions[identifier] = entry["version"]
        if entry["state"] != "approved":
            continue
        sign = 1 if entry["kind"] == "expense" else -1
        balances[identifier, entry["payer"]] += sign * entry["amount"]
    for share in db.execute(
        """SELECT e.id,e.kind,s.user,s.cents FROM entries e
           JOIN shares s ON s.entry=e.id WHERE e.book=? AND e.state='approved'""",
        (book,),
    ):
        sign = -1 if share["kind"] == "expense" else 1
        balances[share["id"], share["user"]] += sign * share["cents"]
    for posted in db.execute(
        """SELECT p.entry,p.user,SUM(p.delta) AS total FROM postings p
           JOIN snapshots s ON s.id=p.snapshot WHERE s.book=?
           GROUP BY p.entry,p.user""",
        (book,),
    ):
        balances[posted["entry"], posted["user"]] -= posted["total"]
    return [
        (entry, versions[entry], user, delta)
        for (entry, user), delta in sorted(balances.items())
        if delta
    ]


def suggestions(postings):
    totals = defaultdict(int)
    for _, _, user, delta in postings:
        totals[user] += delta
    lenders = [[user, value] for user, value in sorted(totals.items()) if value > 0]
    debtors = [[user, -value] for user, value in sorted(totals.items()) if value < 0]
    if sum(totals.values()) != 0:
        raise RuntimeError("结算分录不平衡")
    result = []
    i = j = 0
    while i < len(debtors) and j < len(lenders):
        amount = min(debtors[i][1], lenders[j][1])
        result.append((debtors[i][0], lenders[j][0], amount))
        debtors[i][1] -= amount
        lenders[j][1] -= amount
        if debtors[i][1] == 0:
            i += 1
        if lenders[j][1] == 0:
            j += 1
    return result


def snapshot(db, user, book, identifier):
    access(db, user, book)
    result = one(
        db,
        "SELECT id,sequence,created FROM snapshots WHERE id=? AND book=?",
        (identifier, book),
    )
    result["postings"] = rows(
        db,
        "SELECT entry,version,user,delta FROM postings WHERE snapshot=? ORDER BY entry,user",
        (identifier,),
    )
    result["transfers"] = rows(
        db,
        "SELECT sender,receiver,cents FROM transfers WHERE snapshot=? ORDER BY sender,receiver",
        (identifier,),
    )
    return result


def history(db, user, book):
    access(db, user, book)
    return rows(
        db,
        "SELECT id,sequence,created FROM snapshots WHERE book=? ORDER BY sequence DESC",
        (book,),
    )


def settle(path, user, book, data):
    key = label(data.get("key"), "结算操作键", 128)
    with transaction(path) as db:
        meta = access(db, user, book, owner=True)
        existing = db.execute(
            "SELECT id FROM snapshots WHERE book=? AND key=?", (book, key)
        ).fetchone()
        if existing:
            return snapshot(db, user, book, existing["id"])
        if meta["job"]:
            raise Problem("账本正在结算，请稍后用原操作键重试", 409)
        db.execute("UPDATE books SET job=? WHERE id=?", (key, book))
    try:
        # Readers and submitters can observe the committed lock during calculation.
        with transaction(path, write=False) as db:
            postings = positions(db, book)
            transfers = suggestions(postings)
        with transaction(path) as db:
            meta = access(db, user, book, owner=True)
            if meta["job"] != key:
                raise Problem("结算锁已失效", 409)
            identifier = db.execute(
                """INSERT INTO snapshots(book,sequence,key,created)
                   SELECT ?,COALESCE(MAX(sequence),0)+1,?,? FROM snapshots WHERE book=?""",
                (book, key, now(), book),
            ).lastrowid
            db.executemany(
                "INSERT INTO postings VALUES(?,?,?,?,?)",
                [(identifier, *row) for row in postings],
            )
            db.executemany(
                "INSERT INTO transfers VALUES(?,?,?,?)",
                [(identifier, *row) for row in transfers],
            )
            db.execute("UPDATE books SET job=NULL WHERE id=?", (book,))
            audit(db, book, user, "生成快照", current=identifier)
            return snapshot(db, user, book, identifier)
    except BaseException:
        with transaction(path) as db:
            db.execute("UPDATE books SET job=NULL WHERE id=? AND job=?", (book, key))
            audit(db, book, user, "结算失败")
        raise
