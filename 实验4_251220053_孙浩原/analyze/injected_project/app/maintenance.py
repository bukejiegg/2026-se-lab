"""Single-process ownership, daily SQLite backups and retention."""

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from .core import connect, now, transaction


@contextmanager
def exclusive(path):
    with Path(path).open("a+b") as handle:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                if not handle.read(1):
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("此数据目录已由其他进程使用") from exc
        yield


def daily(path):
    today = date.today()
    folder = Path(path).parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"{today.isoformat()}.sqlite"
    if not target.exists():
        temporary = target.with_suffix(".partial")
        source = connect(path)
        copy = sqlite3.connect(temporary)
        try:
            source.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("备份校验失败")
        finally:
            copy.close()
            source.close()
        temporary.replace(target)
    cutoff = (today - timedelta(days=29)).isoformat()
    for file in folder.glob("*.sqlite"):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", file.stem) and file.stem < cutoff:
            file.unlink()
    with transaction(path) as db:
        db.execute("DELETE FROM books WHERE delete_after<=?", (now(),))
        db.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
        db.execute(
            """DELETE FROM audit WHERE created<? AND action!='生成快照'
               AND NOT EXISTS (
                   SELECT 1 FROM postings p JOIN snapshots s ON s.id=p.snapshot
                   WHERE s.book=audit.book AND p.entry=audit.entry
               ) AND NOT EXISTS (
                   SELECT 1 FROM entries e WHERE e.id=audit.entry AND e.state IN ('approved','void')
               )""",
            (now() - 365 * 86400,),
        )


def discard(path):
    try:
        Path(path).unlink()
    except:
        pass
