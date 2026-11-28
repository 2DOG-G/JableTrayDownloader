"""组装发布目录：exe + 内置浏览器内核 + ffmpeg。

产物结构：
    release/JableTrayDownloader/
        JableTrayDownloader.exe     主程序（24MB，单文件）
        ffmpeg.exe                   转 MP4 用（105MB）
        browser/chrome-win64/...     内置内核（436MB，不依赖系统浏览器）
        使用说明.txt

整个文件夹可任意拷贝；若只拷 exe 不拷 browser/，程序会自动回退到系统 Edge/Chrome。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "JableTrayDownloader"
RELEASE = ROOT / "release" / NAME

TXT = """Jable 托盘下载器 v1.0
========================================

【快速开始】
双击 JableTrayDownloader.exe 即可。程序常驻右下角托盘，
每 6 小时自动抓取 jable.tv/hot/ 第一页，下载其中没下过的视频。

【本目录内容】
JableTrayDownloader.exe   主程序
ffmpeg.exe                视频转 MP4 用（内置，无需另装）
browser\\chrome-win64\\     内置浏览器内核（过 Cloudflare 用，无需装浏览器）

⚠ 请保留整个文件夹结构。只拷 exe 也能跑，但会退回到使用系统自带的
   Edge/Chrome，且没有内置 ffmpeg 时输出为 .ts 而非 .mp4。

【首次使用】
1. 双击运行，窗口出现后检查「代理」一栏：
   - 留空 = 自动读取 Windows 系统代理
   - 你的网络需要代理才能访问该站点时，确认代理已开启
2. 根据需要改设置（间隔小时数、输出目录、分片并发、每次最多下载几部）
3. 点「保存设置」
4. 点「立即运行一次」可马上验证

【关闭窗口】
点右上角 × 只是收进托盘，程序继续按计划运行。
真正退出：托盘图标右键 → 退出。

【产物】
默认输出到本目录下 downloads\\，格式为 MP4（H.264 + AAC）。
CSV 记录在同目录 downloaded.csv，字段：文件名 / 视频链接 / 番号。
判重同时看番号和链接，重复运行不会重复下载。

【提速】
设置里「分片并发」默认 32，可调到 64~96。
实测 48 并发约 15~26 MB/s（取决于你的代理带宽）。

【命令行】
JableTrayDownloader.exe --selftest   自检（探测浏览器 + 抓一页 + 解析）
JableTrayDownloader.exe --once       无界面跑一轮后退出

【换电脑】
整个文件夹拷走即可，配置和历史记录一起带走。
"""


def run_build() -> int:
    print("[1/3] 打包主程序…")
    proc = subprocess.run([sys.executable, str(ROOT / "build.py")], cwd=str(ROOT))
    return proc.returncode


def assemble() -> int:
    exe = ROOT / "dist" / f"{NAME}.exe"
    if not exe.exists():
        print("[!] 未找到 exe，打包可能失败")
        return 1

    print(f"[2/3] 组装发布目录 → {RELEASE}")
    if RELEASE.exists():
        shutil.rmtree(RELEASE, ignore_errors=True)
    RELEASE.mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe, RELEASE / exe.name)

    ff = ROOT / "ffmpeg.exe"
    if ff.exists():
        shutil.copy2(ff, RELEASE / "ffmpeg.exe")
    else:
        print("[!] 缺少 ffmpeg.exe（产物将输出 .ts 而不是 .mp4）")

    browser_src = ROOT / "browser"
    if browser_src.is_dir():
        print("      复制内置内核（约 436MB，稍等）…")
        shutil.copytree(browser_src, RELEASE / "browser", dirs_exist_ok=True)
    else:
        print("[!] 缺少 browser/ 目录（将回退使用系统浏览器）")

    (RELEASE / "使用说明.txt").write_text(TXT, encoding="utf-8-sig")

    shutil.copy2(ROOT / "README.md", RELEASE / "README.md")

    total = sum(f.stat().st_size for f in RELEASE.rglob("*") if f.is_file())
    print(f"[3/3] 完成：{RELEASE}")
    print(f"      总大小 {total/1024/1024:.1f} MB")
    print("      用法：拷走整个文件夹即可")
    return 0


def main() -> int:
    if "--assemble-only" not in sys.argv:
        rc = run_build()
        if rc != 0:
            return rc
    return assemble()


if __name__ == "__main__":
    raise SystemExit(main())
