"""Loopback-only JSON API and static web UI, using the standard library."""

import argparse
import json
import logging
import threading
from datetime import date
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from . import accounts, books, entries, reports, settlement, support
from .core import Problem, access, initialize, number, transaction
from .maintenance import daily, exclusive

logger = logging.getLogger(__name__)


def dispatch(db, user, route, data):
    if route == "home":
        return {
            "user": user,
            "books": books.list_books(db, user["id"]),
            "admin": support.is_admin(db, user["id"]),
        }
    actor = user["id"]
    if route == "support-inbox":
        return support.inbox(db, actor)
    if route in ("support-view", "support-close"):
        return support.handle_ticket(db, actor, data, close=route == "support-close")
    if route == "create-book":
        return books.create(db, actor, data)
    if route == "preview-invite":
        invite = books.inspect_invite(db, data)
        return {"name": invite["name"], "remaining": 10 - invite["used"]}
    if route == "join":
        return books.join(db, actor, data)
    book = number(data.get("book"), "账本编号")
    if route == "book":
        return books.details(db, actor, book)
    if route == "tickets":
        return support.book_tickets(db, actor, book)
    if route == "invite":
        return books.issue_invite(db, actor, book)
    if route == "invites":
        return books.invitations(db, actor, book)
    if route == "snapshots":
        return settlement.history(db, actor, book)
    if route == "snapshot":
        return settlement.snapshot(db, actor, book, number(data.get("id")))
    if route == "entry":
        access(db, actor, book)
        return entries.get(db, book, number(data.get("entry")))
    if route in ("archive", "restore"):
        return books.archive(db, actor, book, route == "restore")
    handlers = {
        "membership": books.membership,
        "category": books.change_category,
        "revoke": books.revoke,
        "create": entries.create,
        "edit": entries.edit,
        "transition": entries.transition,
        "search": reports.search,
        "budget": reports.budget,
        "statistics": reports.statistics,
        "logs": reports.logs,
        "ticket": support.open_ticket,
        "consent": support.consent,
    }
    if route not in handlers:
        raise Problem("未知操作", 404)
    return handlers[route](db, actor, book, data)


class LedgerHandler(BaseHTTPRequestHandler):
    """One transaction per command except the two-phase settlement command."""

    def send_body(self, status, content, mime, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(content)

    def trusted_host(self):
        return self.headers.get("Host") in (
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        )

    def do_GET(self):
        routes = {
            "/": ("index.html", "text/html"),
            "/ui.js": ("ui.js", "text/javascript"),
            "/forms.js": ("forms.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        route = routes.get(urlsplit(self.path).path)
        if not self.trusted_host() or not route:
            self.send_error(404)
            return
        content = files("app").joinpath("web", route[0]).read_bytes()
        self.send_body(200, content, route[1] + "; charset=utf-8")

    def read_payload(self):
        origin = self.headers.get("Origin")
        if not self.trusted_host() or (
            origin and origin != "http://" + self.headers["Host"]
        ):
            raise Problem("请求来源不受信任", 403)
        if self.headers.get_content_type() != "application/json":
            raise Problem("请求必须为 JSON", 415)
        length = number(self.headers.get("Content-Length"), "请求长度", maximum=128_000)
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise Problem("JSON 数据格式有误") from exc
        if not isinstance(payload, dict):
            raise Problem("请求内容必须为对象")
        return payload

    def session_token(self):
        cookies = SimpleCookie()
        cookies.load(self.headers.get("Cookie", ""))
        cookie = cookies.get("ledger_session")
        return cookie.value if cookie else ""

    def perform(self, route, data):
        path = self.server.database
        cookie = None
        if route == "settle":
            with transaction(path, False) as db:
                actor = accounts.identify(db, self.session_token())
            return settlement.settle(
                path, actor["id"], number(data.get("book")), data
            ), cookie
        readonly = route in {
            "home",
            "book",
            "preview-invite",
            "invites",
            "entry",
            "search",
            "statistics",
            "logs",
            "snapshot",
            "snapshots",
        }
        with transaction(path, not readonly) as db:
            if route in ("login", "register"):
                method = accounts.login if route == "login" else accounts.register
                token = method(db, data)
                cookie = f"ledger_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800"
                return accounts.identify(db, token), cookie
            token = self.session_token()
            user = accounts.identify(db, token)
            if route == "logout":
                accounts.logout(db, token)
                return (
                    {},
                    "ledger_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0",
                )
            return dispatch(db, user, route, data), cookie

    def do_POST(self):
        cookie = None
        try:
            if not self.path.startswith("/api/"):
                raise Problem("接口不存在", 404)
            data = self.read_payload()
            result, cookie = self.perform(self.path[5:], data)
            status = 200
        except Problem as exc:
            result = {"error": str(exc)}
            status = exc.status
        except Exception:
            logger.exception("处理请求失败")
            result = {"error": "服务内部错误，请查看终端日志"}
            status = 500
        content = json.dumps(result, ensure_ascii=False).encode()
        self.send_body(status, content, "application/json; charset=utf-8", cookie)


def serve():
    parser = argparse.ArgumentParser(description="多人共享记账系统")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--grant-admin", metavar="EMAIL", help="将已有本地账号设为工单管理员后退出"
    )
    parser.add_argument("--data", type=Path, default=Path("ledger-data"))
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    path = args.data / "ledger.sqlite"
    with exclusive(args.data / "server.lock"):
        initialize(path)
        if args.grant_admin:
            with transaction(path) as db:
                row = db.execute(
                    "SELECT id FROM users WHERE email=?", (args.grant_admin,)
                ).fetchone()
                if not row:
                    parser.error("该邮箱尚未注册")
                db.execute(
                    "INSERT OR IGNORE INTO administrators VALUES(?)", (row["id"],)
                )
            print("已设置工单管理员")
            return
        daily(path)
        stop = threading.Event()

        def maintain():
            last = date.today()
            while not stop.wait(60):
                if last != date.today():
                    try:
                        daily(path)
                        last = date.today()
                    except Exception:
                        logger.exception("日常维护失败")

        with ThreadingHTTPServer(("127.0.0.1", args.port), LedgerHandler) as server:
            server.database = path
            thread = threading.Thread(target=maintain, daemon=True)
            thread.start()
            print(
                f"请在浏览器打开 http://127.0.0.1:{server.server_port} ，按 Ctrl+C 退出",
                flush=True,
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()
                thread.join()
