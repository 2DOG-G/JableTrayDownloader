"""Jable 托盘下载器 —— 通用工具函数。"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

APP_NAME = "JableTrayDownloader"
LOG_DIR_NAME = "logs"


# ---------------------------------------------------------------- 路径

def app_dir() -> Path:
    """返回程序所在目录（打包后为 exe 所在目录，源码运行时为项目根目录）。

    所有配置、CSV、下载产物都放在这个目录下，保证绿色便携。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(rel: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return app_dir() / rel


# ---------------------------------------------------------------- 日志

class MemoryLogHandler(logging.Handler):
    """把日志同时收集到内存列表，供 GUI 展示，并回调通知界面刷新。"""

    def __init__(self, capacity: int = 2000):
        super().__init__()
        self.capacity = capacity
        self.records: list[str] = []
        self.sink = None  # callable(str)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:
            return
        self.records.append(msg)
        if len(self.records) > self.capacity:
            del self.records[: len(self.records) - self.capacity]
        if self.sink:
            try:
                self.sink(msg)
            except Exception:
                pass


MEMORY_LOG = MemoryLogHandler()


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    root = logging.getLogger(APP_NAME)
    if root.handlers:
        return root
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    log_dir = app_dir() / LOG_DIR_NAME
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(
            log_dir / f"run-{_today()}.log", encoding="utf-8", delay=True
        )
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception:
        pass

    MEMORY_LOG.setFormatter(fmt)
    root.addHandler(MEMORY_LOG)
    return root


def _today() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d")


# ---------------------------------------------------------------- 系统代理

def detect_system_proxy() -> str:
    """从注册表读取 Windows 系统代理，返回 'http://host:port' 或空串。"""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        try:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        finally:
            winreg.CloseKey(key)
        if not enabled or not server:
            return ""
        server = str(server).strip()
        if not server:
            return ""
        # 可能是 "host:port" 或 "http=host:port;https=host:port"
        if "=" in server:
            parts = {}
            for item in server.split(";"):
                if "=" in item:
                    k, v = item.split("=", 1)
                    parts[k.strip().lower()] = v.strip()
            server = parts.get("https") or parts.get("http") or ""
        if not server:
            return ""
        if not server.lower().startswith(("http://", "https://", "socks5://", "socks4://")):
            server = "http://" + server
        return server
    except Exception:
        return ""


# ---------------------------------------------------------------- 文本处理

_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SPACES = re.compile(r"\s+")


def sanitize_filename(name: str, max_len: int = 120) -> str:
    """清洗成 Windows 合法文件名。"""
    name = _ILLEGAL.sub(" ", name or "")
    name = _SPACES.sub(" ", name).strip(" .")
    # 去掉不可见/方向控制字符
    name = "".join(ch for ch in name if ch.isprintable())
    if not name:
        name = "video"
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    # Windows 保留名
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if name.upper() in reserved:
        name = "_" + name
    return name


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024.0:
            return f"{num:.1f}{unit}" if unit != "B" else f"{int(num)}B"
        num /= 1024.0
    return f"{num:.1f}PB"


def human_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}小时{m}分"
    if m:
        return f"{m}分{s}秒"
    return f"{s}秒"


# ---------------------------------------------------------------- 杂项

def open_folder(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]
    except Exception:
        pass


def no_window_flags() -> int:
    """子进程不弹黑框。"""
    if os.name != "nt":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def free_space_gb(path: Path) -> float:
    try:
        import shutil

        target = path
        while not target.exists() and target.parent != target:
            target = target.parent
        return shutil.disk_usage(str(target)).free / (1024 ** 3)
    except Exception:
        return -1.0


def set_dpi_aware() -> None:
    """高分屏下界面不模糊。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
