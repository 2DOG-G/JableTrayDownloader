"""程序入口。

用法：
    JableTrayDownloader.exe              正常启动（托盘常驻）
    JableTrayDownloader.exe --selftest   自检：探测浏览器 + 抓一页 + 解析（不下片）
    JableTrayDownloader.exe --once       无界面跑一轮完整任务后退出
"""
from __future__ import annotations

import ctypes
import sys
import traceback

from app import config, util

MUTEX_NAME = "Global\\JableTrayDownloader_Mutex_v1"
WINDOW_TITLE = "Jable 托盘下载器"


def _single_instance() -> bool:
    """已有实例在运行时返回 False，并尝试把已有窗口拉到前面。"""
    try:
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            try:
                hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_TITLE)
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return False
        globals()["_MUTEX_HANDLE"] = handle
        return True
    except Exception:
        return True


def _fatal_log(exc: BaseException) -> None:
    try:
        logger = util.setup_logging()
        logger.error("程序异常退出：%s", exc)
        logger.error(traceback.format_exc())
    except Exception:
        pass


# ---------------------------------------------------------------- 无界面模式

def run_selftest() -> int:
    from app import browser, parser

    logger = util.setup_logging()
    cfg = config.load()
    logger.info("=== 自检开始 ===")
    br = browser.find_browser(cfg.browser_path)
    print(f"浏览器      : {br or '未找到'}")
    proxy = cfg.resolved_proxy()
    print(f"代理        : {proxy or '直连'}")
    if not br:
        print("结果        : 失败（无浏览器）")
        return 2

    html, err = browser.fetch_html(
        br, "https://jable.tv/hot/", browser.make_profile_dir(), proxy,
        budget_ms=cfg.headless_budget_ms, log=print,
    )
    if not html:
        print(f"结果        : 失败（{err}）")
        return 3

    items = parser.parse_list(html)
    print(f"列表页条目  : {len(items)}")
    for it in items[:6]:
        print(f"  - {it.code:<12} {it.duration:<9} {it.title[:46]}")
    print("结果        : 成功")
    return 0


def run_once_headless() -> int:
    from app import engine

    logger = util.setup_logging()

    def say(msg: str) -> None:
        logger.info(msg)
        print(msg, flush=True)

    cfg = config.load()
    eng = engine.Engine(cfg=cfg, log=say)
    result = eng.run_once()
    print("\n" + result.message, flush=True)
    return 0 if result.failed == 0 else 1


# ---------------------------------------------------------------- 主入口

def main() -> int:
    args = [a.lower() for a in sys.argv[1:]]

    if "--selftest" in args:
        return run_selftest()
    if "--once" in args:
        return run_once_headless()

    if not _single_instance():
        return 0

    util.set_dpi_aware()
    import tkinter as tk

    from app.gui import App

    root = tk.Tk()
    try:
        App(root)
    except Exception as exc:  # noqa: BLE001
        _fatal_log(exc)
        raise
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001
        _fatal_log(exc)
        sys.exit(1)
