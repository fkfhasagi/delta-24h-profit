# -*- coding: utf-8 -*-
"""
三角洲 · 24小时净收益追踪器 (Local HTTP Server)
Zero external dependencies — Python 3.10+ standard library only.
"""

import argparse
import http.server
import json
import mimetypes
import os
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser

from qq_sync import AuthExpiredError, DeltaAccountClient
from storage import DataStore


HOST = "127.0.0.1"
DEFAULT_PORT = 8765
APP_VERSION = "3.3.0"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
START_TIME = time.time()

STORE = DataStore(BASE_DIR)
ACCOUNT = DeltaAccountClient(os.path.join(BASE_DIR, "data"))

mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("image/svg+xml", ".svg")


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = f"Delta24HProfit/{APP_VERSION}"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_image(self, data, mime="image/png"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 20 * 1024 * 1024:
            raise ValueError("Payload too large")
        return json.loads(self.rfile.read(length).decode("utf-8", "replace") or "{}")

    def _serve_static(self, req_path):
        rel = req_path.lstrip("/")
        if not rel or rel.endswith("/"):
            rel += "index.html"
        rel = urllib.parse.unquote(rel)
        abs_web = os.path.abspath(WEB_DIR)
        target = os.path.abspath(os.path.join(abs_web, rel))
        if os.path.commonpath([abs_web, target]) != abs_web:
            self.send_error(403)
            return
        if not os.path.isfile(target):
            self.send_error(404)
            return
        mime, _ = mimetypes.guess_type(target)
        if not mime:
            mime = "application/octet-stream"
        elif mime.startswith("text/") and "charset" not in mime:
            mime += "; charset=utf-8"
        with open(target, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        if target.endswith("echarts.min.js"):
            self.send_header("Cache-Control", "public, max-age=86400")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/health":
                return self._send_json(
                    {
                        "ok": True,
                        "version": APP_VERSION,
                        "uptimeSec": int(time.time() - START_TIME),
                    }
                )
            if path == "/api/db":
                return self._send_json({"ok": True, "db": STORE.get_db()})
            if path == "/api/account/status":
                return self._send_json({"ok": True, **ACCOUNT.status()})
            if path == "/api/auth/qq/quick/accounts":
                return self._send_json({"ok": True, **ACCOUNT.qq_quick_detect()})
            if path == "/api/auth/qq/qrcode":
                img = ACCOUNT.qq_get_qrcode()
                return self._send_image(img, "image/png")
            if path == "/api/auth/qq/poll":
                return self._send_json({"ok": True, **ACCOUNT.qq_poll()})
            if path == "/api/auth/wx/qrcode":
                img = ACCOUNT.wx_get_qrcode()
                mime = "image/jpeg" if img[:2] == b"\xff\xd8" else "image/png"
                return self._send_image(img, mime)
            if path == "/api/auth/wx/poll":
                return self._send_json({"ok": True, **ACCOUNT.wx_poll()})

            return self._serve_static(path)
        except Exception as e:
            print(f"[ERROR GET {path}] {e}\n{traceback.format_exc()}", flush=True)
            return self._send_json({"ok": False, "msg": str(e)}, 500)

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            if parsed.path == "/api/db":
                payload = self._read_json()
                db_in = payload.get("db") if isinstance(payload, dict) and "db" in payload else payload
                saved = STORE.replace_db(db_in)
                return self._send_json({"ok": True, "updatedAt": saved["updatedAt"]})
            self.send_error(404)
        except Exception as e:
            print(f"[ERROR PUT {parsed.path}] {e}", flush=True)
            return self._send_json({"ok": False, "msg": str(e)}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/auth/logout":
                ACCOUNT.logout()
                return self._send_json({"ok": True})
            if path == "/api/auth/qq/quick/login":
                payload = self._read_json()
                res = ACCOUNT.qq_quick_login(payload.get("uin"))
                return self._send_json({"ok": True, **res})
            if path == "/api/sync/records":
                if not ACCOUNT.cred:
                    return self._send_json({"ok": False, "authExpired": True, "msg": "请先登录 QQ 或微信账号"}, 401)
                payload = self._read_json()
                max_pages = min(15, max(1, int(payload.get("maxPages") or 10)))
                cover_hours = min(168, max(24, int(payload.get("coverHours") or 72)))
                fetched = ACCOUNT.fetch_sol_records(max_pages=max_pages, cover_hours=cover_hours)
                merged = STORE.merge_official_records(fetched["records"])
                return self._send_json(
                    {
                        "ok": True,
                        "records": merged["records"],
                        "added": merged["added"],
                        "updated": merged["updated"],
                        "fetchedCount": len(fetched["records"]),
                        "pagesFetched": fetched["pagesFetched"],
                        "errors": fetched["errors"],
                        "syncedAt": fetched["syncedAt"],
                        "diagnostics": ACCOUNT.diagnostics[-18:],
                    }
                )
            self.send_error(404)
        except AuthExpiredError as ae:
            return self._send_json(
                {
                    "ok": False,
                    "authExpired": True,
                    "msg": str(ae),
                    "diagnostics": ACCOUNT.diagnostics[-18:],
                },
                401,
            )
        except Exception as e:
            print(f"[ERROR POST {path}] {e}\n{traceback.format_exc()}", flush=True)
            return self._send_json(
                {
                    "ok": False,
                    "msg": str(e),
                    "diagnostics": ACCOUNT.diagnostics[-18:],
                },
                500,
            )


def start_server(port=DEFAULT_PORT, open_browser=True):
    httpd = None
    chosen = port
    for p in range(port, port + 20):
        try:
            httpd = http.server.ThreadingHTTPServer((HOST, p), Handler)
            chosen = p
            break
        except OSError:
            continue
    if httpd is None:
        print(f"端口 {port}-{port + 19} 均被占用。", flush=True)
        sys.exit(1)

    url = f"http://{HOST}:{chosen}/"
    print("=" * 58, flush=True)
    print(f"  三角洲 · 24小时净收益追踪器 v{APP_VERSION}", flush=True)
    print(f"  页面地址: {url}", flush=True)
    print(f"  数据存储: {STORE.db_path}", flush=True)
    print("  关闭本窗口即停止服务", flush=True)
    print("=" * 58, flush=True)

    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务。", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    start_server(port=args.port, open_browser=not args.no_browser)
