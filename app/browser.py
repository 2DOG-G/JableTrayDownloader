"""浏览器探测与页面抓取（用系统 Edge/Chrome 的 headless dump-dom 过 Cloudflare）。

不依赖 Playwright / selenium，也不下载浏览器二进制：
Windows 10/11 自带 Edge，任何一台电脑上都能跑。
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import util

# 真实浏览器 UA：headless 默认 UA 含 HeadlessChrome，必被 Cloudflare 识破
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)

CHALLENGE_MARKERS = (
    "Just a moment",
    "请稍候",
    "challenge-platform",
    "cf-challenge",
    "cf_chl_opt",
    "_cf_chl",
    "Attention Required",
    "Verifying you are human",
)

_BROWSER_NAMES = ("msedge.exe", "chrome.exe")


def _registry_paths() -> list[str]:
    out: list[str] = []
    try:
        import winreg

        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
        ]
        for hive, sub in roots:
            for name in _BROWSER_NAMES:
                try:
                    with winreg.OpenKey(hive, sub + "\\" + name) as key:
                        val, _ = winreg.QueryValueEx(key, "")
                        if val:
                            out.append(str(val))
                except Exception:
                    continue
    except Exception:
        pass
    return out


def _static_paths() -> list[str]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    out: list[str] = []
    for base in (pf86, pf):
        out.append(os.path.join(base, r"Microsoft\Edge\Application\msedge.exe"))
        out.append(os.path.join(base, r"Google\Chrome\Application\chrome.exe"))
    if local:
        out.append(os.path.join(local, r"Microsoft\Edge\Application\msedge.exe"))
        out.append(os.path.join(local, r"Google\Chrome\Application\chrome.exe"))
    return out


def _edge_core_paths() -> list[str]:
    """新版 Edge 走 EdgeCore\\<版本>\\msedge.exe 布局。"""
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    roots = [
        Path(pf86) / "Microsoft" / "EdgeCore",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "EdgeCore",
    ]
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for child in root.iterdir():
                exe = child / "msedge.exe"
                if exe.is_file():
                    found.append(exe)
        except Exception:
            continue
    # 版本号从大到小
    def ver(p: Path) -> tuple:
        nums = re.findall(r"\d+", p.parent.name)
        return tuple(int(n) for n in nums) if nums else (0,)

    found.sort(key=ver, reverse=True)
    return [str(p) for p in found]


BUILTIN_BROWSER_PATHS = (
    "browser/chrome-win64/chrome.exe",
    "browser/chrome.exe",
    "browser/chrome-win/chrome.exe",
    "browser/msedge.exe",
    "browser/edge/msedge.exe",
)


def find_builtin_browser() -> str:
    """程序自带的内核（随包分发，不依赖系统浏览器）。"""
    base = util.app_dir()
    for rel in BUILTIN_BROWSER_PATHS:
        p = base / rel
        try:
            if p.is_file():
                return str(p)
        except Exception:
            continue
    # 兜底：browser/ 下任意一层找 chrome.exe
    root = base / "browser"
    if root.is_dir():
        try:
            for exe in root.rglob("chrome.exe"):
                return str(exe)
        except Exception:
            pass
    return ""


def find_browser(explicit: str = "") -> str:
    """返回可用的浏览器 exe 路径；找不到返回空串。

    优先级：用户指定 → 自带内核 → 系统 Edge/Chrome。
    """
    if explicit and Path(explicit).is_file():
        return explicit
    builtin = find_builtin_browser()
    if builtin:
        return builtin
    candidates: list[str] = []
    candidates += _registry_paths()
    candidates += _static_paths()
    candidates += _edge_core_paths()
    for name in _BROWSER_NAMES:
        candidates += _which(name)
    for c in candidates:
        try:
            if c and Path(c).is_file() and not c.lower().endswith("msedgewebview2.exe"):
                return c
        except Exception:
            continue
    return ""


def _which(name: str) -> list[str]:
    try:
        from shutil import which

        p = which(name)
        return [p] if p else []
    except Exception:
        return []


def is_challenge(html: str) -> bool:
    if not html or len(html) < 2000:
        return True
    low = html.lower()
    for marker in CHALLENGE_MARKERS:
        if marker.lower() in low:
            # 正文页也可能提到广告脚本含 challenge 字样，需再确认没拿到内容
            if "video-img-box" in low or "hlsurl" in low or "video-description" in low:
                return False
            return True
    return False


def build_cmd(
    browser: str,
    url: str,
    profile_dir: Path,
    proxy: str,
    budget_ms: int,
    ua: str = DEFAULT_UA,
) -> list[str]:
    args = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--mute-audio",
        "--disable-blink-features=AutomationControlled",
        "--lang=zh-CN",
        f"--user-data-dir={profile_dir}",
        f"--user-agent={ua}",
        f"--virtual-time-budget={budget_ms}",
        "--dump-dom",
        url,
    ]
    if proxy:
        args.insert(-2, f"--proxy-server={proxy}")
    return args


def fetch_html(
    browser: str,
    url: str,
    profile_dir: Path,
    proxy: str,
    budget_ms: int = 45000,
    timeout: int = 150,
    attempts: int = 3,
    log=None,
) -> tuple[str, str]:
    """抓取渲染后的 DOM。

    返回 (html, error)。error 非空表示失败。
    """
    if not browser:
        return "", "未找到可用浏览器（Edge/Chrome）"

    budgets = [budget_ms]
    for extra in (15000, 30000):
        budgets.append(min(180000, budget_ms + extra))

    last_err = ""
    for attempt in range(1, max(1, attempts) + 1):
        budget = budgets[min(attempt - 1, len(budgets) - 1)]
        cmd = build_cmd(browser, url, profile_dir, proxy, budget)

        # 注意：必须重定向到文件而不是用管道。
        # 浏览器会派生子进程并继承 stdout 句柄，用 capture_output 会一直等不到 EOF 而挂死。
        out_path = err_path = ""
        try:
            fd, out_path = tempfile.mkstemp(prefix="jable_dom_", suffix=".html")
            os.close(fd)
            fd, err_path = tempfile.mkstemp(prefix="jable_err_", suffix=".log")
            os.close(fd)
            with open(out_path, "wb") as fout, open(err_path, "wb") as ferr:
                subprocess.run(
                    cmd,
                    stdout=fout,
                    stderr=ferr,
                    timeout=timeout,
                    creationflags=util.no_window_flags(),
                )
        except subprocess.TimeoutExpired:
            last_err = f"浏览器超时（{timeout}s）"
            if log:
                log(f"    · 第 {attempt} 次抓取超时，重试…")
            _cleanup(out_path, err_path)
            continue
        except Exception as exc:  # noqa: BLE001
            _cleanup(out_path, err_path)
            return "", f"启动浏览器失败：{exc}"

        try:
            html = Path(out_path).read_bytes().decode("utf-8", "replace")
        except Exception:
            html = ""
        err_txt = ""
        try:
            err_txt = Path(err_path).read_bytes().decode("utf-8", "replace").strip()[-300:]
        except Exception:
            pass
        _cleanup(out_path, err_path)

        if not html.strip():
            last_err = f"浏览器无输出{('：' + err_txt) if err_txt else ''}"
        elif is_challenge(html):
            last_err = "被 Cloudflare 挑战页拦截"
            if log:
                log(f"    · 第 {attempt} 次遇到挑战页（budget={budget}ms），重试…")
        else:
            return html, ""
        if log and attempt < attempts:
            log(f"    · {last_err}，准备第 {attempt + 1} 次尝试")

    return "", last_err or "抓取失败"


def _cleanup(*paths: str) -> None:
    for p in paths:
        if not p:
            continue
        try:
            os.unlink(p)
        except Exception:
            pass


def make_profile_dir(slot: int = 0) -> Path:
    """返回浏览器 profile 目录。

    多部并行时必须给每个并发槽独立目录：同一 profile 被两个浏览器实例
    同时使用会触发单例锁冲突，导致其中一路直接取流失败。
    目录固定复用，以便保留 Cloudflare 的 clearance，避免每次都重新挑战。
    """
    base = util.app_dir() / "browser_profile"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except Exception:
        base = Path(tempfile.gettempdir()) / "jable_tray_profile"
        base.mkdir(parents=True, exist_ok=True)
    if slot > 0:
        sub = base / f"p{slot}"
        try:
            sub.mkdir(parents=True, exist_ok=True)
        except Exception:
            return base
        return sub
    return base
