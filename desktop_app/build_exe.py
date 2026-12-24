# -*- coding: utf-8 -*-
"""
Clean Whitelist PyInstaller Builder for Delta Force 24H Net Profit Desktop App.

Guarantees:
  - ONLY bundles source code + web/ + delta_icon.ico
  - NEVER includes data/, .account_token.json, delta_24h_profit.json, or backups/
  - Outputs a single clean console-free EXE into desktop_app/release/三角洲24H净收益.exe
"""

import os
import shutil
import subprocess
import sys


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RELEASE_DIR = os.path.join(BASE_DIR, "release")
BUILD_DIR = os.path.join(BASE_DIR, "build_tmp")
EXE_NAME = "三角洲24H净收益"

FORBIDDEN_NAMES = (".account_token.json", "delta_24h_profit.json", "runtime_port.json")


def verify_web_clean():
    web_dir = os.path.join(BASE_DIR, "web")
    for root, _dirs, files in os.walk(web_dir):
        for fn in files:
            if fn in FORBIDDEN_NAMES or fn.endswith(".pyc"):
                raise RuntimeError(f"检测到不应打包的文件: {os.path.join(root, fn)}")


def build():
    verify_web_clean()
    os.makedirs(RELEASE_DIR, exist_ok=True)
    if os.path.exists(BUILD_DIR):
        shutil.rmtree(BUILD_DIR, ignore_errors=True)

    python_exe = sys.executable
    icon_path = os.path.join(BASE_DIR, "delta_icon.ico")
    web_path = os.path.join(BASE_DIR, "web")
    entry_script = os.path.join(BASE_DIR, "main.py")

    cmd = [
        python_exe,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--noconsole",
        f"--name={EXE_NAME}",
        f"--icon={icon_path}",
        f"--distpath={RELEASE_DIR}",
        f"--workpath={BUILD_DIR}",
        f"--specpath={BUILD_DIR}",
        f"--add-data={web_path};web",
        f"--add-data={icon_path};.",
        "--collect-all=webview",
        "--collect-all=clr_loader",
        "--collect-all=pythonnet",
        "--hidden-import=pystray._win32",
        "--hidden-import=PIL._tkinter_finder",
        "--exclude-module=tkinter",
        "--exclude-module=matplotlib",
        "--exclude-module=numpy",
        "--exclude-module=scipy",
        "--exclude-module=pandas",
        entry_script,
    ]

    print("=" * 64)
    print("  正在打包纯净单文件桌面客户端（不含任何个人缓存与登录态）")
    print("=" * 64)
    proc = subprocess.run(cmd, cwd=BASE_DIR)
    if proc.returncode != 0:
        sys.exit(proc.returncode)

    exe_out = os.path.join(RELEASE_DIR, f"{EXE_NAME}.exe")
    if not os.path.isfile(exe_out):
        raise RuntimeError(f"未找到输出文件: {exe_out}")

    # Clean temp build artifacts
    shutil.rmtree(BUILD_DIR, ignore_errors=True)

    size_mb = os.path.getsize(exe_out) / (1024 * 1024)
    print("\n" + "=" * 64)
    print("  打包完成！（100% 纯净，零个人战绩/零登录凭证）")
    print(f"  输出文件: {exe_out}")
    print(f"  文件大小: {size_mb:.2f} MB")
    print("  可直接把该单个 EXE 发给朋友双击运行！")
    print("=" * 64)


if __name__ == "__main__":
    build()
