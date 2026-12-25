# -*- coding: utf-8 -*-
"""
Embedded loopback HTTP server for the PyWebView Desktop App.
Binds 127.0.0.1 on an ephemeral port (0) so it never conflicts with the
original web server on port 8765 or any other local application.
"""

import http.server
import json
import mimetypes
import os
import threading
import time
import traceback
import urllib.parse

from backend.qq_sync import AuthExpiredError


APP_VERSION = "3.3.0-desktop"

mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/x-icon", ".ico")


class EmbeddedServer:
    def __init__(self, web_dir, store, account, on_show_window=None):
        self.web_dir = os.path.abspath(web_dir)
        self.store = store
        self.account = account
        self.on_show_window = on_show_window
        self.start_time = time.time()
        self.httpd = None
        self.port = 0
        self.thread = None

    def start(self):
        server_ref = self

        class DesktopHandler(http.server.BaseHTTPRequestHandler):
            server_version = f"Delta24HDesktop/{APP_VERSION}"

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
                target = os.path.abspath(os.path.join(server_ref.web_dir, rel))
                if os.path.commonpath([server_ref.web_dir, target]) != server_ref.web_dir:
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
                                "desktop": True,
                                "version": APP_VERSION,
                                "dataDir": server_ref.store.data_dir,
                                "uptimeSec": int(time.time() - server_ref.start_time),
                            }
                        )
                    if path == "/api/db":
                        return self._send_json({"ok": True, "db": server_ref.store.get_db()})
                    if path == "/api/account/status":
                        return self._send_json({"ok": True, **server_ref.account.status()})
                    if path == "/api/auth/qq/quick/accounts":
                        return self._send_json({"ok": True, **server_ref.account.qq_quick_detect()})
                    if path == "/api/auth/qq/qrcode":
                        return self._send_image(server_ref.account.qq_get_qrcode(), "image/png")
                    if path == "/api/auth/qq/poll":
                        return self._send_json({"ok": True, **server_ref.account.qq_poll()})
                    if path == "/api/auth/wx/qrcode":
                        img = server_ref.account.wx_get_qrcode()
                        mime = "image/jpeg" if img[:2] == b"\xff\xd8" else "image/png"
                        return self._send_image(img, mime)
                    if path == "/api/auth/wx/poll":
                        return self._send_json({"ok": True, **server_ref.account.wx_poll()})
                    return self._serve_static(path)
                except Exception as e:
                    return self._send_json({"ok": False, "msg": str(e)}, 500)

            def do_PUT(self):
                parsed = urllib.parse.urlparse(self.path)
                try:
                    if parsed.path == "/api/db":
                        payload = self._read_json()
                        db_in = payload.get("db") if isinstance(payload, dict) and "db" in payload else payload
                        saved = server_ref.store.replace_db(db_in)
                        return self._send_json({"ok": True, "updatedAt": saved["updatedAt"]})
                    self.send_error(404)
                except Exception as e:
                    return self._send_json({"ok": False, "msg": str(e)}, 500)

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                try:
                    if path == "/api/window/show":
                        if server_ref.on_show_window:
                            server_ref.on_show_window()
                        return self._send_json({"ok": True})
                    if path == "/api/auth/logout":
                        server_ref.account.logout()
                        return self._send_json({"ok": True})
                    if path == "/api/auth/qq/quick/login":
                        payload = self._read_json()
                        res = server_ref.account.qq_quick_login(payload.get("uin"))
                        return self._send_json({"ok": True, **res})
                    if path == "/api/sync/records":
                        if not server_ref.account.cred:
                            return self._send_json({"ok": False, "authExpired": True, "msg": "请先登录 QQ 或微信账号"}, 401)
                        payload = self._read_json()
                        max_pages = min(15, max(1, int(payload.get("maxPages") or 10)))
                        cover_hours = min(168, max(24, int(payload.get("coverHours") or 72)))
                        fetched = server_ref.account.fetch_sol_records(max_pages=max_pages, cover_hours=cover_hours)
                        merged = server_ref.store.merge_official_records(fetched["records"])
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
                                "diagnostics": server_ref.account.diagnostics[-18:],
                            }
                        )
                    self.send_error(404)
                except AuthExpiredError as ae:
                    return self._send_json(
                        {
                            "ok": False,
                            "authExpired": True,
                            "msg": str(ae),
                            "diagnostics": server_ref.account.diagnostics[-18:],
                        },
                        401,
                    )
                except Exception as e:
                    return self._send_json(
                        {
                            "ok": False,
                            "msg": str(e),
                            "diagnostics": server_ref.account.diagnostics[-18:],
                        },
                        500,
                    )

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DesktopHandler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.port}/"

    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
