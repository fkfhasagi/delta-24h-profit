# -*- coding: utf-8 -*-
"""
三角洲 · 24H 净收益（独立桌面客户端版）
--------------------------------------------------
- 无 cmd 黑窗口，使用系统原生 Edge WebView2 渲染独立桌面窗口
- 右下角系统托盘驻留（点 X 隐藏到托盘后台运行，双击托盘图标秒开）
- 支持窗口置顶（双屏/切屏随时看 24H 净收益）
- 支持自定义数据与缓存目录（可一键迁移至 D 盘等非 C 盘位置并自动清理旧 C 盘缓存）
- 单实例保护：重复双击自动唤起已有窗口
- 彻底与源码隔离：打包成 EXE 后绝不包含个人战绩与登录态，分享给别人 100% 纯净。
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

try:
    import winreg
except ImportError:
    winreg = None

import pystray
import webview
from PIL import Image

from backend.http_service import EmbeddedServer
from backend.qq_sync import DeltaAccountClient
from backend.storage import DataStore


APP_NAME = "三角洲 · 24H 净收益"
MUTEX_NAME = "Local\\Delta24HProfitDesktopAppMutex_v1"
ERROR_ALREADY_EXISTS = 183
APP_MARKER_FILES = ("delta_24h_profit.json", ".account_token.json", "webview_cache")


def is_frozen():
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def resource_path(rel_path):
    if is_frozen():
        return os.path.join(sys._MEIPASS, rel_path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


def _reg_subkey():
    return os.environ.get("DELTA24H_REG_SUBKEY") or r"Software\Delta24HProfit"


def _read_reg_str(name):
    if winreg is None:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _reg_subkey(), 0, winreg.KEY_READ) as key:
            val, _rtype = winreg.QueryValueEx(key, name)
            return str(val or "").strip()
    except OSError:
        return ""


def _write_reg_str(name, value):
    if winreg is None:
        raise RuntimeError("当前系统不支持注册表存储")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _reg_subkey(), 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))


def _delete_reg_value(name):
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _reg_subkey(), 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


def get_default_data_dir():
    """
    Default storage path when no custom directory is configured:
      - Frozen EXE: %LOCALAPPDATA%\\Delta24HProfit
      - Dev source run: desktop_app\\data
    """
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.abspath(os.path.join(base, "Delta24HProfit"))
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))


def _ensure_writable_dir(path):
    os.makedirs(path, exist_ok=True)
    probe = os.path.join(path, f".write_probe_{os.getpid()}_{int(time.time() * 1000)}")
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
    finally:
        try:
            if os.path.exists(probe):
                os.remove(probe)
        except OSError:
            pass


def get_data_dir_info():
    """
    Returns (active_data_dir, is_custom_dir).
    Priority:
      1. Env var DELTA24H_DATA_DIR (for isolated testing / CLI override)
      2. Windows Registry HKCU\\Software\\Delta24HProfit\\DataDir (zero config files on C: drive!)
      3. Default directory (%LOCALAPPDATA%\\Delta24HProfit when frozen, desktop_app/data in dev)
    """
    default_dir = get_default_data_dir()

    env_dir = (os.environ.get("DELTA24H_DATA_DIR") or "").strip()
    if env_dir:
        path = os.path.abspath(os.path.normpath(env_dir))
        os.makedirs(path, exist_ok=True)
        is_custom = os.path.normcase(path) != os.path.normcase(default_dir)
        return path, is_custom

    custom = _read_reg_str("DataDir")
    if custom:
        cand = os.path.abspath(os.path.normpath(custom))
        try:
            _ensure_writable_dir(cand)
            is_custom = os.path.normcase(cand) != os.path.normcase(default_dir)
            return cand, is_custom
        except OSError:
            # e.g. removable drive unplugged -> safely fall back to default
            pass

    os.makedirs(default_dir, exist_ok=True)
    return default_dir, False


def get_data_dir():
    path, _is_custom = get_data_dir_info()
    return path


def resolve_target_data_dir(chosen_dir):
    """
    Smart target directory guard:
      - If user picks a drive root (e.g. D:\\) or a non-empty folder that doesn't
        already contain our app data, automatically place files in <chosen>\\Delta24HProfit
        so we never clutter D:\\ or unrelated folders.
      - If user picks an empty folder or a folder already containing our app files,
        use it directly.
    """
    norm = os.path.abspath(os.path.normpath(chosen_dir))
    is_drive_root = os.path.dirname(norm) == norm
    if is_drive_root:
        return os.path.join(norm, "Delta24HProfit"), True
    if os.path.isdir(norm):
        try:
            entries = os.listdir(norm)
        except OSError:
            entries = []
        has_marker = any(name in entries for name in APP_MARKER_FILES)
        if entries and not has_marker:
            return os.path.join(norm, "Delta24HProfit"), True
    return norm, False


def _is_same_or_subpath(candidate, base):
    c = os.path.normcase(os.path.abspath(candidate))
    b = os.path.normcase(os.path.abspath(base))
    if c == b:
        return True
    try:
        return os.path.commonpath([c, b]) == b
    except ValueError:
        return False


def _atomic_copy_file(src, dst):
    tmp = f"{dst}.tmp.{os.getpid()}"
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def _enqueue_pending_cleanup(old_dir, remove_migrated=False):
    norm_old = os.path.abspath(os.path.normpath(old_dir))
    if os.path.dirname(norm_old) == norm_old:
        return
    try:
        raw = _read_reg_str("PendingCleanup")
        items = json.loads(raw) if raw else []
        if not isinstance(items, list):
            items = []
    except Exception:
        items = []

    norm_key = os.path.normcase(norm_old)
    updated = False
    for it in items:
        if isinstance(it, dict) and os.path.normcase(str(it.get("dir") or "")) == norm_key:
            it["removeMigrated"] = bool(it.get("removeMigrated") or remove_migrated)
            updated = True
            break
    if not updated:
        items.append({"dir": norm_old, "removeMigrated": bool(remove_migrated)})

    try:
        _write_reg_str("PendingCleanup", json.dumps(items, ensure_ascii=False))
    except Exception:
        pass


def _run_pending_cleanup(active_data_dir):
    """
    Runs at startup after the previous process has exited and released WebView2 locks.
    Only removes exact known app items (webview_cache, runtime_port.json, and migrated copies
    only if leaving the default C: folder), and removes the old directory ONLY if empty.
    """
    raw = _read_reg_str("PendingCleanup")
    if not raw:
        return
    try:
        items = json.loads(raw)
        if not isinstance(items, list):
            _delete_reg_value("PendingCleanup")
            return
    except Exception:
        _delete_reg_value("PendingCleanup")
        return

    active_norm = os.path.normcase(os.path.abspath(active_data_dir))
    default_norm = os.path.normcase(os.path.abspath(get_default_data_dir()))

    # Wait briefly for any exiting WebView2 child process to release file locks
    time.sleep(0.8)

    remaining = []
    for item in items:
        if not isinstance(item, dict):
            continue
        old_dir = os.path.abspath(os.path.normpath(str(item.get("dir") or "")))
        if not old_dir or os.path.dirname(old_dir) == old_dir:
            continue
        old_norm = os.path.normcase(old_dir)
        if old_norm == active_norm or not os.path.isdir(old_dir):
            continue

        allow_remove_migrated = bool(item.get("removeMigrated")) and (old_norm == default_norm)

        cleaned = False
        for _attempt in range(8):
            all_ok = True
            for rel_file in ("runtime_port.json",):
                fp = os.path.join(old_dir, rel_file)
                if os.path.isfile(fp):
                    try:
                        os.remove(fp)
                    except OSError:
                        all_ok = False

            cache_dir = os.path.join(old_dir, "webview_cache")
            if os.path.isdir(cache_dir):
                try:
                    shutil.rmtree(cache_dir)
                except OSError:
                    all_ok = False

            if allow_remove_migrated:
                for rel_file in ("delta_24h_profit.json", ".account_token.json"):
                    fp = os.path.join(old_dir, rel_file)
                    if os.path.isfile(fp):
                        try:
                            os.remove(fp)
                        except OSError:
                            all_ok = False
                b_dir = os.path.join(old_dir, "backups")
                if os.path.isdir(b_dir):
                    try:
                        shutil.rmtree(b_dir)
                    except OSError:
                        all_ok = False

            try:
                if os.path.isdir(old_dir) and not os.listdir(old_dir):
                    os.rmdir(old_dir)
            except OSError:
                pass

            if all_ok:
                cleaned = True
                break
            time.sleep(0.6)

        if not cleaned and os.path.isdir(old_dir):
            remaining.append(item)

    if remaining:
        try:
            _write_reg_str("PendingCleanup", json.dumps(remaining, ensure_ascii=False))
        except Exception:
            pass
    else:
        _delete_reg_value("PendingCleanup")


def _acquire_single_instance_mutex():
    """Returns (mutex_handle, already_running_bool)."""
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        last_err = kernel32.GetLastError()
        return handle, (last_err == ERROR_ALREADY_EXISTS)
    except Exception:
        return None, False


def _wake_existing_instance(data_dir):
    candidates = [data_dir]
    default_dir = get_default_data_dir()
    if os.path.normcase(default_dir) != os.path.normcase(data_dir):
        candidates.append(default_dir)

    for folder in candidates:
        port_file = os.path.join(folder, "runtime_port.json")
        if not os.path.exists(port_file):
            continue
        try:
            with open(port_file, "r", encoding="utf-8") as f:
                info = json.load(f)
            port = int(info.get("port") or 0)
            if port <= 0:
                continue
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/window/show",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.5) as r:
                if r.getcode() == 200:
                    return True
        except Exception:
            continue
    return False


class DesktopBridge:
    """Exposed to frontend JS as window.pywebview.api.*"""

    def __init__(self, app):
        self._app = app

    def get_info(self):
        return {
            "desktop": True,
            "onTop": self._app.on_top,
            "dataDir": self._app.data_dir,
            "defaultDataDir": get_default_data_dir(),
            "isCustomDir": self._app.is_custom_dir,
            "cacheRestartPending": self._app.cache_restart_pending,
        }

    def toggle_on_top(self):
        new_val = self._app.toggle_on_top()
        return {"ok": True, "onTop": new_val}

    def open_data_dir(self):
        self._app.open_data_dir()
        return {"ok": True}

    def choose_data_dir(self):
        win = self._app.window
        if not win:
            return {"ok": False, "msg": "窗口未就绪"}
        try:
            init_dir = self._app.data_dir if os.path.isdir(self._app.data_dir) else ""
            chosen = win.create_file_dialog(
                webview.FileDialog.FOLDER,
                directory=init_dir,
            )
            if not chosen:
                return {"ok": True, "cancelled": True}
            target = chosen[0] if isinstance(chosen, (list, tuple)) else str(chosen)
            if not target:
                return {"ok": True, "cancelled": True}
            return self._app.switch_data_dir(target, is_reset=False)
        except Exception as e:
            return {"ok": False, "msg": f"打开目录选择器失败：{e}"}

    def reset_data_dir(self):
        return self._app.switch_data_dir(get_default_data_dir(), is_reset=True)

    def restart_app(self):
        threading.Thread(target=self._app.restart_app, daemon=True).start()
        return {"ok": True}

    def quit_app(self):
        threading.Thread(target=self._app.quit_completely, daemon=True).start()
        return {"ok": True}

    def save_text_file(self, default_name, content):
        win = self._app.window
        if not win:
            return {"saved": False, "error": "窗口未就绪"}
        try:
            ext = os.path.splitext(default_name)[1].lower()
            if ext == ".csv":
                ftypes = ("CSV 表格 (*.csv)", "所有文件 (*.*)")
            elif ext == ".json":
                ftypes = ("JSON 备份 (*.json)", "所有文件 (*.*)")
            else:
                ftypes = ("所有文件 (*.*)",)

            chosen = win.create_file_dialog(
                webview.FileDialog.SAVE,
                save_filename=default_name,
                file_types=ftypes,
            )
            if not chosen:
                return {"saved": False, "cancelled": True}
            target = chosen[0] if isinstance(chosen, (list, tuple)) else str(chosen)
            with open(target, "w", encoding="utf-8") as f:
                f.write(content)
            return {"saved": True, "path": target}
        except Exception as e:
            return {"saved": False, "error": str(e)}


class DeltaDesktopApp:
    def __init__(self):
        self.data_dir, self.is_custom_dir = get_data_dir_info()
        self.initial_data_dir = self.data_dir
        self.cache_restart_pending = False

        self.web_dir = resource_path("web")
        self.icon_path = resource_path("delta_icon.ico")
        self.port_file = os.path.join(self.data_dir, "runtime_port.json")

        self.store = DataStore(self.data_dir)
        self.account = DeltaAccountClient(self.data_dir)
        self.server = EmbeddedServer(
            self.web_dir,
            self.store,
            self.account,
            on_show_window=self.show_window,
        )

        self.window = None
        self.tray = None
        self.on_top = False
        self.quitting = False
        self.notified_tray = False

    def _write_runtime_port(self):
        try:
            with open(self.port_file, "w", encoding="utf-8") as f:
                json.dump({"port": self.server.port, "pid": os.getpid()}, f)
        except OSError:
            pass

    def _clear_runtime_port(self):
        try:
            if os.path.exists(self.port_file):
                os.remove(self.port_file)
        except OSError:
            pass

    def switch_data_dir(self, raw_dir, is_reset=False):
        if is_reset:
            new_dir = get_default_data_dir()
            auto_sub = False
        else:
            new_dir, auto_sub = resolve_target_data_dir(raw_dir)

        old_dir = self.data_dir
        if os.path.normcase(os.path.abspath(new_dir)) == os.path.normcase(os.path.abspath(old_dir)):
            return {
                "ok": True,
                "changed": False,
                "dataDir": old_dir,
                "defaultDataDir": get_default_data_dir(),
                "isCustomDir": self.is_custom_dir,
                "cacheRestartPending": self.cache_restart_pending,
                "msg": "所选目录与当前数据目录相同",
            }

        if _is_same_or_subpath(new_dir, old_dir):
            return {"ok": False, "msg": "不能选择当前数据目录的子文件夹，请选择其他位置"}

        try:
            _ensure_writable_dir(new_dir)
        except Exception as e:
            return {"ok": False, "msg": f"目标目录不可写或无权限：{e}"}

        target_db = os.path.join(new_dir, "delta_24h_profit.json")
        target_token = os.path.join(new_dir, ".account_token.json")
        target_has_existing_db = os.path.isfile(target_db)
        migrated_db = False

        try:
            with self.store.lock, self.account.lock:
                old_db = os.path.join(old_dir, "delta_24h_profit.json")
                if os.path.isfile(old_db):
                    if not target_has_existing_db:
                        _atomic_copy_file(old_db, target_db)
                        migrated_db = True
                    elif is_reset:
                        # When resetting back to default, preserve any existing default file in backups/
                        # and migrate the current active DB so recent matches aren't lost.
                        new_backups = os.path.join(new_dir, "backups")
                        os.makedirs(new_backups, exist_ok=True)
                        snap = os.path.join(new_backups, f"before_reset_{int(time.time())}.json")
                        _atomic_copy_file(target_db, snap)
                        _atomic_copy_file(old_db, target_db)
                        migrated_db = True
                        target_has_existing_db = False

                old_token = os.path.join(old_dir, ".account_token.json")
                if os.path.isfile(old_token) and (not os.path.isfile(target_token) or is_reset):
                    _atomic_copy_file(old_token, target_token)

                old_backups = os.path.join(old_dir, "backups")
                if os.path.isdir(old_backups):
                    new_backups = os.path.join(new_dir, "backups")
                    os.makedirs(new_backups, exist_ok=True)
                    for fn in os.listdir(old_backups):
                        src_b = os.path.join(old_backups, fn)
                        dst_b = os.path.join(new_backups, fn)
                        if os.path.isfile(src_b) and not os.path.exists(dst_b):
                            _atomic_copy_file(src_b, dst_b)
        except Exception as e:
            return {"ok": False, "msg": f"迁移数据文件失败：{e}"}

        default_dir = get_default_data_dir()
        now_custom = os.path.normcase(os.path.abspath(new_dir)) != os.path.normcase(os.path.abspath(default_dir))
        try:
            if now_custom:
                _write_reg_str("DataDir", new_dir)
            else:
                _delete_reg_value("DataDir")
        except Exception as e:
            return {"ok": False, "msg": f"保存目录配置失败：{e}"}

        # Schedule safe cleanup of old webview_cache on next restart;
        # when migrating away from C: default folder, also clean old copies so C: stays clean.
        old_is_default = os.path.normcase(os.path.abspath(old_dir)) == os.path.normcase(os.path.abspath(default_dir))
        _enqueue_pending_cleanup(old_dir, remove_migrated=(migrated_db and old_is_default))

        # Hot-switch storage, account token client, and runtime port file immediately
        self._clear_runtime_port()
        self.data_dir = new_dir
        self.is_custom_dir = now_custom
        self.port_file = os.path.join(self.data_dir, "runtime_port.json")
        if self.server.port:
            self._write_runtime_port()

        self.store = DataStore(self.data_dir)
        self.account = DeltaAccountClient(self.data_dir)
        self.server.store = self.store
        self.server.account = self.account

        self.cache_restart_pending = (
            os.path.normcase(os.path.abspath(self.data_dir))
            != os.path.normcase(os.path.abspath(self.initial_data_dir))
        )

        return {
            "ok": True,
            "changed": True,
            "dataDir": self.data_dir,
            "defaultDataDir": default_dir,
            "isCustomDir": self.is_custom_dir,
            "autoSubfolder": auto_sub,
            "migrated": migrated_db,
            "loadedExisting": target_has_existing_db,
            "cacheRestartPending": self.cache_restart_pending,
        }

    def show_window(self, *_args):
        if not self.window:
            return
        try:
            self.window.show()
            self.window.restore()
        except Exception:
            pass

    def toggle_on_top(self, *_args):
        self.on_top = not self.on_top
        if self.window:
            try:
                self.window.on_top = self.on_top
            except Exception:
                pass
            try:
                val_js = "true" if self.on_top else "false"
                self.window.evaluate_js(f"window.onDesktopOnTopChanged && window.onDesktopOnTopChanged({val_js});")
            except Exception:
                pass
        if self.tray:
            try:
                self.tray.update_menu()
            except Exception:
                pass
        return self.on_top

    def open_data_dir(self, *_args):
        try:
            os.startfile(self.data_dir)
        except Exception:
            pass

    def restart_app(self, *_args):
        if self.quitting:
            return
        if is_frozen():
            cmd = [sys.executable, "--restarting"]
        else:
            cmd = [sys.executable, os.path.abspath(__file__), "--restarting"]

        # Strip PyInstaller onefile bootloader env vars so the child extracts cleanly
        child_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("_PYI_") and k not in ("_MEIPASS2",)
        }
        creation_flags = 0
        if os.name == "nt":
            creation_flags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
        try:
            subprocess.Popen(
                cmd,
                env=child_env,
                close_fds=True,
                creationflags=creation_flags,
            )
        except Exception:
            return
        self.quit_completely()

    def quit_completely(self, *_args):
        if self.quitting:
            return
        self.quitting = True
        self._clear_runtime_port()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.server.stop()
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass

    def _on_window_closing(self):
        if self.quitting:
            return True
        if self.window:
            try:
                self.window.hide()
            except Exception:
                pass
        if self.tray and not self.notified_tray:
            self.notified_tray = True
            try:
                self.tray.notify("已最小化到系统托盘，双击三角洲图标可随时重新打开", APP_NAME)
            except Exception:
                pass
        return False

    def _start_tray(self):
        try:
            img = Image.open(self.icon_path)
        except Exception:
            img = Image.new("RGBA", (64, 64), (16, 185, 129, 255))

        menu = pystray.Menu(
            pystray.MenuItem("打开主界面", self.show_window, default=True),
            pystray.MenuItem("窗口置顶", self.toggle_on_top, checked=lambda _item: self.on_top),
            pystray.MenuItem("打开数据文件夹", self.open_data_dir),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出程序", self.quit_completely),
        )
        self.tray = pystray.Icon("Delta24HProfit", img, APP_NAME, menu)
        self.tray.run_detached()

    def run(self):
        url = self.server.start()
        self._write_runtime_port()

        saved_theme = (self.store.get_db().get("settings") or {}).get("theme", "dark")
        bg_hex = "#f3f5f9" if saved_theme == "light" else "#0d1117"

        bridge = DesktopBridge(self)
        self.window = webview.create_window(
            title=APP_NAME,
            url=url,
            js_api=bridge,
            width=1280,
            height=840,
            min_size=(860, 600),
            background_color=bg_hex,
            text_select=True,
            on_top=False,
        )
        self.window.events.closing += self._on_window_closing

        self._start_tray()

        wv_cache = os.path.join(self.data_dir, "webview_cache")
        os.makedirs(wv_cache, exist_ok=True)

        try:
            webview.start(
                gui="edgechromium",
                icon=self.icon_path if os.path.exists(self.icon_path) else None,
                private_mode=False,
                storage_path=wv_cache,
            )
        finally:
            self.quit_completely()


def main():
    # Support automated headless smoke test flag: --self-test (does not touch single-instance mutex)
    if "--self-test" in sys.argv:
        app = DeltaDesktopApp()
        url = app.server.start()
        try:
            with urllib.request.urlopen(url + "api/health", timeout=5) as r:
                info = json.loads(r.read().decode("utf-8"))
            with urllib.request.urlopen(url, timeout=5) as r:
                html = r.read().decode("utf-8")
            assert info.get("ok") is True and info.get("desktop") is True
            assert "三角洲 · 24H 净收益" in html and "pinWindowBtn" in html
            assert "changeDataDirBtn" in html and "resetDataDirBtn" in html
            assert "todayMidnightNet" in html and "yestMidnightNet" in html
            assert "openQQQuickBtn" in html and "quickLoginBox" in html
            print("SELF_TEST_OK", json.dumps(info, ensure_ascii=False))
        finally:
            app.server.stop()
        return

    restarting = "--restarting" in sys.argv
    data_dir = get_data_dir()
    mutex, already_running = _acquire_single_instance_mutex()
    if already_running and restarting:
        for _ in range(50):
            if mutex:
                try:
                    ctypes.windll.kernel32.CloseHandle(mutex)
                except Exception:
                    pass
                mutex = None
            time.sleep(0.2)
            mutex, already_running = _acquire_single_instance_mutex()
            if not already_running:
                break

    if already_running:
        if _wake_existing_instance(data_dir):
            return

    # Clean up any previously migrated old cache folders in background
    threading.Thread(target=_run_pending_cleanup, args=(data_dir,), daemon=True).start()

    app = DeltaDesktopApp()
    try:
        app.run()
    finally:
        if mutex:
            try:
                ctypes.windll.kernel32.CloseHandle(mutex)
            except Exception:
                pass


if __name__ == "__main__":
    main()
