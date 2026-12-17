"""Atheris coverage-guided fuzzer for the ledger JSON API dispatch layer.

Run inside WSL/Linux (Atheris needs a POSIX Python 3.10-3.13):

    LEDGER_PROJECT=/path/to/project python3 fuzz_dispatch.py seeds/ \
        -max_total_time=60 -artifact_prefix=artifacts/

Input format (bytes):
    byte 0      route index (mod len(ROUTES))
    byte 1      actor index (0..3 -> user id 1..4)
    bytes 2..   JSON payload; parsed to an object, else wrapped as {"value": ...}
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import atheris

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

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent.parent / "project"
PROJECT = Path(os.environ.get("LEDGER_PROJECT", str(DEFAULT_PROJECT))).resolve()
sys.path.insert(0, str(PROJECT))

with atheris.instrument_imports():
    from app import books, core, entries, server

WORKDIR = tempfile.mkdtemp(prefix="ledger-fuzz-")
TEMPLATE = os.path.join(WORKDIR, "template.sqlite")


def build_template():
    core.initialize(TEMPLATE)
    with core.transaction(TEMPLATE) as db:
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
        invite = books.issue_invite(db, 1, book)
        return invite


INVITE_TOKEN = build_template()


def make_seed(route, actor, payload):
    return (
        bytes([ROUTES.index(route), actor - 1])
        + json.dumps(payload, ensure_ascii=False).encode("utf-8")
    )


def write_seeds(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    entry_form = {
        "book": 1,
        "key": "seed-create",
        "kind": "expense",
        "amount": "10.01",
        "payer": 2,
        "category": 1,
        "day": "2026-11-01",
        "shares": [{"user": 1}, {"user": 2}],
        "mode": "equal",
        "submit": True,
    }
    seeds = {
        "create.json": make_seed("create", 2, entry_form),
        "search.json": make_seed("search", 1, {"book": 1, "state": "approved"}),
        "transition.json": make_seed(
            "transition",
            1,
            {
                "book": 1,
                "entry": 2,
                "version": 1,
                "key": "seed-fuzz-transition",
                "action": "approve",
            },
        ),
        "edit.json": make_seed(
            "edit",
            2,
            {
                "book": 1,
                "entry": 1,
                "version": 1,
                "key": "seed-fuzz-edit",
                **{k: v for k, v in entry_form.items() if k not in ("book", "key")},
            },
        ),
        "revoke.json": make_seed(
            "revoke", 1, {"book": 1, "digest": "0" * 64}
        ),
        "membership.json": make_seed(
            "membership", 1, {"book": 1, "action": "reader", "member": 2}
        ),
        "category.json": make_seed(
            "category", 1, {"book": 1, "action": "add", "name": "新类别"}
        ),
        "budget.json": make_seed(
            "budget", 1, {"book": 1, "month": "2026-11", "amount": "50"}
        ),
        "statistics.json": make_seed(
            "statistics", 2, {"book": 1, "month": "2026-11"}
        ),
        "logs.json": make_seed("logs", 2, {"book": 1}),
        "ticket.json": make_seed(
            "ticket", 2, {"book": 1, "entry": 2, "description": "问题"}
        ),
        "consent.json": make_seed(
            "consent", 1, {"book": 1, "ticket": 1, "allow": True}
        ),
        "entry.json": make_seed("entry", 2, {"book": 1, "entry": 1}),
    }
    for name, content in seeds.items():
        (folder / name).write_bytes(content)
    print(f"wrote {len(seeds)} seeds to {folder}")


def TestOneInput(data):
    if len(data) < 2:
        return
    route = ROUTES[data[0] % len(ROUTES)]
    actor = data[1] % 4 + 1
    raw = bytes(data[2:])
    if raw:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return
        if not isinstance(payload, dict):
            payload = {"value": payload}
    else:
        payload = {}
    if route in BOOK_ROUTES and "book" not in payload:
        payload["book"] = 1
    handle, target = tempfile.mkstemp(suffix=".sqlite", dir=WORKDIR)
    os.close(handle)
    try:
        shutil.copyfile(TEMPLATE, target)
        with core.transaction(target) as db:
            server.dispatch(
                db, {"id": actor, "email": "fuzz@lab.cn"}, route, payload
            )
    except core.Problem:
        pass
    finally:
        try:
            os.unlink(target)
        except OSError:
            pass


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--write-seeds":
        write_seeds(sys.argv[2])
        sys.exit(0)
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()
