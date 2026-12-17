"""Replay an Atheris crash artifact against a project checkout.

Usage:
    python repro.py <path-to-project> <crash-artifact>

Prints whether the input is rejected as an expected Problem (4xx) or crashes.
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROUTES = [
    "home",
    "support-inbox",
    "support-view",
    "support-close",
    "create-book",
    "preview-invite",
    "join",
    "book",
    "tickets",
    "invite",
    "invites",
    "snapshots",
    "snapshot",
    "entry",
    "archive",
    "restore",
    "membership",
    "category",
    "revoke",
    "create",
    "edit",
    "transition",
    "search",
    "budget",
    "statistics",
    "logs",
    "ticket",
    "consent",
]

BOOK_ROUTES = {
    "book",
    "tickets",
    "invite",
    "invites",
    "snapshots",
    "snapshot",
    "entry",
    "archive",
    "restore",
    "membership",
    "category",
    "revoke",
    "create",
    "edit",
    "transition",
    "search",
    "budget",
    "statistics",
    "logs",
    "ticket",
    "consent",
}


def build_template(project):
    sys.path.insert(0, str(project))
    from app import books, core, entries

    workdir = tempfile.mkdtemp(prefix="ledger-repro-")
    template = os.path.join(workdir, "template.sqlite")
    core.initialize(template)
    with core.transaction(template) as db:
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
        book = books.create(db, 1, {"name": "fuzz"})["id"]
        token = books.issue_invite(db, 1, book)
        books.join(db, 2, token)
        books.join(db, 3, token)
        books.membership(db, 1, book, {"member": 3, "action": "reader"})
        db.execute("INSERT INTO administrators VALUES(4)")
        base = {
            "kind": "expense",
            "amount": "10.01",
            "payer": 2,
            "category": 1,
            "day": "2026-11-01",
            "shares": [{"user": 1}, {"user": 2}],
            "mode": "equal",
        }
        entries.create(db, 2, book, {**base, "key": "seed-draft", "submit": False})
        entries.create(db, 2, book, {**base, "key": "seed-pending", "submit": True})
        approved = entries.create(
            db, 2, book, {**base, "key": "seed-approved", "submit": True}
        )
        entries.transition(
            db,
            1,
            book,
            {
                "entry": approved["id"],
                "version": approved["version"],
                "key": "seed-approve",
                "action": "approve",
            },
        )
        books.issue_invite(db, 1, book)
    return workdir, template


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        raise SystemExit(2)
    project = Path(sys.argv[1]).resolve()
    artifact = Path(sys.argv[2])
    data = artifact.read_bytes()
    route = ROUTES[data[0] % len(ROUTES)]
    actor = data[1] % 4 + 1
    raw = bytes(data[2:])
    payload = json.loads(raw.decode("utf-8")) if raw else {}
    if not isinstance(payload, dict):
        payload = {"value": payload}
    if route in BOOK_ROUTES and "book" not in payload:
        payload["book"] = 1

    workdir, template = build_template(project)
    from app import core, server

    target = os.path.join(workdir, "case.sqlite")
    shutil.copyfile(template, target)
    print(f"project = {project}")
    print(f"artifact = {artifact.name} ({len(data)} bytes)")
    print(f"decoded: route={route} actor={actor} payload={payload}")
    try:
        with core.transaction(target) as db:
            result = server.dispatch(
                db, {"id": actor, "email": "fuzz@lab.cn"}, route, payload
            )
        print("RESULT: success ->", str(result)[:120])
    except core.Problem as exc:
        print(f"HANDLED Problem({exc.status}): {exc}")
    except Exception as exc:  # noqa: BLE001 - repro script reports the crash
        import traceback

        print(f"CRASH: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        raise SystemExit(1)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
