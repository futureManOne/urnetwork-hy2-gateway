"""Run with python3 -m xui.app behind a local HTTPS reverse proxy."""
from __future__ import annotations

import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from .services import Panel, Problem
from .switcher import Store, Switcher

WEB = Path(__file__).with_name("web")
FILES = {
    "/": ("index.html", "text/html"),
    "/ui.js": ("ui.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


class Sessions:
    def __init__(self, password):
        if len(password) < 16:
            raise Problem("请设置至少 16 位的 PANEL_PASSWORD。")
        self.password = password.encode()
        self.sessions = {}
        self.failures = []
        self.lock = threading.Lock()

    def login(self, password):
        with self.lock:
            now = time.monotonic()
            self.failures = [t for t in self.failures if now - t < 60]
            if len(self.failures) >= 8:
                raise Problem("尝试次数过多，请稍后再试。")
            if not isinstance(password, str) or not hmac.compare_digest(password.encode(), self.password):
                self.failures.append(now)
                raise Problem("管理密码不正确。")
            self.failures.clear()
            sid = secrets.token_urlsafe(32)
            self.sessions = {s: t for s, t in self.sessions.items() if t > now}
            if len(self.sessions) >= 8:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[sid] = now + 8 * 3600
            return sid

    def valid(self, sid):
        with self.lock:
            return self.sessions.get(sid, 0) > time.monotonic()

    def logout(self, sid):
        with self.lock:
            self.sessions.pop(sid, None)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def send(self, code, payload, mime="application/json", cookie=None):
        if isinstance(payload, dict):
            payload = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie is not None:
            value = f"urx_session={cookie}; Path=/; HttpOnly; SameSite=Strict"
            host = self.headers.get("Host", "").split(":")[0]
            if host not in {"127.0.0.1", "localhost"} or self.headers.get("X-Forwarded-Proto") == "https":
                value += "; Secure"
            if not cookie:
                value += "; Max-Age=0"
            self.send_header("Set-Cookie", value)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path not in FILES:
            return self.send(404, {"error": "路径不存在。"})
        name, mime = FILES[self.path]
        self.send(200, (WEB / name).read_bytes(), mime)

    def do_POST(self):
        try:
            self.api()
        except Problem as exc:
            self.send(400, {"error": str(exc)})
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            self.send(500, {"error": "无法完成操作，请检查服务配置、状态文件和上游响应。"})

    def api(self):
        origin = self.headers.get("Origin")
        if (self.headers.get("X-URX-Client") != "web" or
                self.headers.get_content_type() != "application/json" or
                (origin and urlsplit(origin).netloc != self.headers.get("Host"))):
            return self.send(403, {"error": "请求来源无效，请使用管理页面操作。"})
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 8192 or self.headers.get("Transfer-Encoding"):
            return self.send(400, {"error": "无效的请求长度。"})
        params = json.loads(self.rfile.read(length))
        if not isinstance(params, dict):
            return self.send(400, {"error": "请求格式错误。"})
        sessions, switcher = self.server.sessions, self.server.switcher
        if self.path == "/api/login":
            return self.send(200, {"ok": True}, cookie=sessions.login(params.get("password")))
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        sid = cookie["urx_session"].value if "urx_session" in cookie else ""
        if not sessions.valid(sid):
            return self.send(401, {"error": "请重新登录。"})
        if self.path == "/api/logout":
            sessions.logout(sid)
            return self.send(200, {"ok": True}, cookie="")
        if self.path == "/api/status":
            return self.send(200, switcher.status())
        if self.path == "/api/countries":
            return self.send(200, {"items": switcher.countries()})
        if self.path in {"/api/switch", "/api/key", "/api/retry", "/api/provision"}:
            message = switcher.act(self.path[5:], params)
            return self.send(200, {"message": message, "status": switcher.status()})
        self.send(404, {"error": "接口不存在。"})


def serve(port, password, switcher):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.sessions = Sessions(password)
    server.switcher = switcher
    return server


def main():
    os.umask(0o077)
    get = os.environ.get
    panel = Panel(get("XUI_URL", "").strip(), get("XUI_TOKEN", "").strip())
    tag = get("XUI_OUTBOUND_TAG", "urnetwork-out").strip()
    names = get("XUI_INBOUND_TAGS", "vless-ws-ur")
    tags = list(dict.fromkeys(t.strip() for t in names.split(",") if t.strip()))
    if (not tags or "api" in tags or tag in {"api", "direct", "blocked", "block"} or
            not re.fullmatch(r"[\w.-]{1,80}", tag)):
        raise Problem("请为 URnetwork 选择独立出站和至少一个业务入站。")
    store = Store(Path(get("STATE_DIRECTORY", "./.urx-data")) / "state.json")
    store.read()
    service = Switcher(panel, store, tag, tags)
    with serve(int(get("LISTEN_PORT", "28788")), get("PANEL_PASSWORD", ""), service) as server:
        print(f"URnetwork / 3x-ui http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Problem as problem:
        raise SystemExit(str(problem)) from None
