"""打包脚本：生成单文件 exe 与图标。

用法：python build.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "JableTrayDownloader"


def make_icon() -> Path:
    sys.path.insert(0, str(ROOT))
    from app.gui import save_ico

    ico = ROOT / "assets" / "app.ico"
    ico.parent.mkdir(parents=True, exist_ok=True)
    save_ico(ico, 256)
    print(f"[i] 图标已生成：{ico}")
    return ico


def build() -> int:
    ico = make_icon()
    for junk in ("build", "dist"):
        shutil.rmtree(ROOT / junk, ignore_errors=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--noconsole",
        "--name", APP_NAME,
        "--icon", str(ico),
        "--hidden-import", "pystray._win32",
        "--hidden-import", "PIL._tkinter_finder",
        "--hidden-import", "Crypto.Cipher.AES",
        "--collect-submodules", "pystray",
        "--exclude-module", "numpy",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pytest",
        str(ROOT / "main.py"),
    ]
    print("[i] " + " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        print("[!] 打包失败")
        return proc.returncode

    exe = ROOT / "dist" / f"{APP_NAME}.exe"
    if exe.exists():
        size_mb = exe.stat().st_size / 1024 / 1024
        print(f"[✓] 打包完成：{exe}（{size_mb:.1f} MB）")
        return 0
    print("[!] 未找到产物")
    return 1


if __name__ == "__main__":
    raise SystemExit(build())
