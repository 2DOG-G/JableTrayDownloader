"""主界面 + 右下角托盘 + 定时调度。"""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import browser, config, engine, util

APP_TITLE = "Jable 托盘下载器"
FONT = ("Microsoft YaHei UI", 9)
FONT_BOLD = ("Microsoft YaHei UI", 9, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 11, "bold")


def make_icon_image(size: int = 64):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = max(6, size // 5)
    d.rounded_rectangle([1, 1, size - 2, size - 2], radius=r, fill=(176, 32, 32, 255))
    d.polygon(
        [(size * 0.36, size * 0.26), (size * 0.76, size * 0.5), (size * 0.36, size * 0.74)],
        fill=(255, 255, 255, 255),
    )
    return img


def save_ico(path: Path, size: int = 256) -> None:
    img = make_icon_image(size)
    img.save(
        path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = config.load()
        self.logger = util.setup_logging()
        self.q: queue.Queue = queue.Queue()
        util.MEMORY_LOG.sink = lambda msg: self.q.put(("log", msg))

        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.schedule_enabled = True
        self.next_run_ts = time.time() + self.cfg.interval_hours * 3600.0
        self.tray_icon = None
        self._exiting = False

        self._build_ui()
        self._build_tray()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close_clicked)
        self.root.after(120, self._drain_queue)
        self.root.after(1000, self._tick)

        self.logger.info("程序已启动")
        self.logger.info(f"配置：每 {self.cfg.interval_hours:g} 小时运行一次｜输出 {self.cfg.resolved_output_dir()}")
        proxy = self.cfg.resolved_proxy()
        self.logger.info(f"代理：{proxy or '直连（未检测到系统代理）'}")
        br = browser.find_browser(self.cfg.browser_path)
        self.logger.info(f"浏览器：{br or '未找到（请手动指定）'}")

        if self.cfg.start_minimized:
            self.root.after(400, self.hide_to_tray)
        if self.cfg.auto_start:
            self.root.after(1500, self.start_run)

    # ============================================================ UI

    def _build_ui(self) -> None:
        self.root.title(APP_TITLE)
        self.root.geometry("780x660")
        self.root.minsize(720, 600)
        try:
            self.root.iconphoto(True, tk.PhotoImage(master=self.root, data=None) if False else None)
        except Exception:
            pass

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("TLabel", font=FONT)
        style.configure("TButton", font=FONT)
        style.configure("TEntry", font=FONT)
        style.configure("TCheckbutton", font=FONT)
        style.configure("Head.TLabel", font=FONT_TITLE)

        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        # ---- 状态区
        status_box = ttk.Frame(outer)
        status_box.pack(fill="x", pady=(0, 8))
        self.lbl_state = ttk.Label(status_box, text="空闲", style="Head.TLabel", foreground="#1a6b1a")
        self.lbl_state.pack(side="left")
        self.lbl_countdown = ttk.Label(status_box, text="", font=FONT)
        self.lbl_countdown.pack(side="right")

        # ---- 设置区
        lf = ttk.LabelFrame(outer, text="设置", padding=10)
        lf.pack(fill="x")
        lf.columnconfigure(1, weight=1)
        lf.columnconfigure(4, weight=1)

        self.var_interval = tk.StringVar(value=f"{self.cfg.interval_hours:g}")
        self.var_outdir = tk.StringVar(value=str(self.cfg.resolved_output_dir()))
        self.var_csv = tk.StringVar(value=str(self.cfg.resolved_csv_path()))
        self.var_threads = tk.StringVar(value=str(self.cfg.threads))
        self.var_parallel = tk.StringVar(value=str(self.cfg.parallel_videos))
        self.var_pages = tk.StringVar(value=str(self.cfg.pages))
        self.var_max = tk.StringVar(value=str(self.cfg.max_per_run))
        self.var_proxy = tk.StringVar(value=self.cfg.proxy)
        self.var_browser = tk.StringVar(value=self.cfg.browser_path)
        self.var_autostart = tk.BooleanVar(value=self.cfg.auto_start)
        self.var_minimized = tk.BooleanVar(value=self.cfg.start_minimized)

        row = 0
        ttk.Label(lf, text="每隔").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Spinbox(
            lf, from_=0.1, to=168, increment=0.5, width=8, textvariable=self.var_interval, font=FONT
        ).grid(row=row, column=1, sticky="w", padx=(4, 4))
        ttk.Label(lf, text="小时自动运行一次（0.1~168）").grid(row=row, column=2, columnspan=3, sticky="w")

        row += 1
        ttk.Label(lf, text="输出目录").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(lf, textvariable=self.var_outdir, font=FONT).grid(
            row=row, column=1, columnspan=3, sticky="ew", padx=(4, 4)
        )
        ttk.Button(lf, text="浏览…", command=self._pick_outdir).grid(row=row, column=4, sticky="ew")

        row += 1
        ttk.Label(lf, text="CSV 记录").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(lf, textvariable=self.var_csv, font=FONT).grid(
            row=row, column=1, columnspan=3, sticky="ew", padx=(4, 4)
        )
        ttk.Button(lf, text="浏览…", command=self._pick_csv).grid(row=row, column=4, sticky="ew")

        row += 1
        ttk.Label(lf, text="每部并发").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Spinbox(
            lf, from_=1, to=128, increment=1, width=8, textvariable=self.var_threads, font=FONT
        ).grid(row=row, column=1, sticky="w", padx=(4, 4))
        ttk.Label(lf, text="每次最多下载").grid(row=row, column=2, sticky="e")
        ttk.Spinbox(
            lf, from_=0, to=500, increment=1, width=8, textvariable=self.var_max, font=FONT
        ).grid(row=row, column=3, sticky="w", padx=(4, 4))
        ttk.Label(lf, text="部（0 = 不限，全部未下载的都下）").grid(row=row, column=4, sticky="w")

        row += 1
        ttk.Label(lf, text="并行下载").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Spinbox(
            lf, from_=1, to=8, increment=1, width=8, textvariable=self.var_parallel, font=FONT
        ).grid(row=row, column=1, sticky="w", padx=(4, 4))
        ttk.Label(lf, text="部（总并发 = 每部并发 × 本值）").grid(
            row=row, column=2, columnspan=3, sticky="w"
        )

        row += 1
        ttk.Label(lf, text="检测页数").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Spinbox(
            lf, from_=1, to=200, increment=1, width=8, textvariable=self.var_pages, font=FONT
        ).grid(row=row, column=1, sticky="w", padx=(4, 4))
        ttk.Label(lf, text="页（抓取 /hot/ 第 1 页到第 N 页，默认 1）").grid(
            row=row, column=2, columnspan=3, sticky="w"
        )

        row += 1
        ttk.Label(lf, text="代理").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(lf, textvariable=self.var_proxy, font=FONT).grid(
            row=row, column=1, columnspan=3, sticky="ew", padx=(4, 4)
        )
        ttk.Button(lf, text="自动检测", command=self._detect_proxy).grid(row=row, column=4, sticky="ew")
        row += 1
        ttk.Label(lf, text="代理留空 = 自动读取系统代理；填 none = 强制直连", foreground="#666").grid(
            row=row, column=1, columnspan=4, sticky="w"
        )

        row += 1
        ttk.Label(lf, text="浏览器").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(lf, textvariable=self.var_browser, font=FONT).grid(
            row=row, column=1, columnspan=3, sticky="ew", padx=(4, 4)
        )
        ttk.Button(lf, text="自动检测", command=self._detect_browser).grid(row=row, column=4, sticky="ew")

        row += 1
        opts = ttk.Frame(lf)
        opts.grid(row=row, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Checkbutton(opts, text="启动后立即开始计时", variable=self.var_autostart).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(opts, text="启动后直接最小化到托盘", variable=self.var_minimized).pack(side="left")

        # ---- 按钮区
        btns = ttk.Frame(outer)
        btns.pack(fill="x", pady=8)
        self.btn_save = ttk.Button(btns, text="保存设置", command=self.save_settings)
        self.btn_save.pack(side="left")
        self.btn_run = ttk.Button(btns, text="立即运行一次", command=self.start_run)
        self.btn_run.pack(side="left", padx=6)
        self.btn_stop = ttk.Button(btns, text="停止", command=self.stop_run, state="disabled")
        self.btn_stop.pack(side="left")
        self.btn_schedule = ttk.Button(btns, text="暂停定时", command=self.toggle_schedule)
        self.btn_schedule.pack(side="left", padx=6)
        ttk.Button(btns, text="最小化到托盘", command=self.hide_to_tray).pack(side="right")

        # ---- 进度
        prog = ttk.Frame(outer)
        prog.pack(fill="x", pady=(0, 6))
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.lbl_progress = ttk.Label(prog, text="", font=FONT)
        self.lbl_progress.pack(anchor="w", pady=(3, 0))

        # ---- 日志
        logf = ttk.LabelFrame(outer, text="运行日志", padding=6)
        logf.pack(fill="both", expand=True)
        wrap = ttk.Frame(logf)
        wrap.pack(fill="both", expand=True)
        self.txt_log = tk.Text(
            wrap, height=14, wrap="none", font=("Consolas", 9), state="disabled",
            background="#1e1e1e", foreground="#d4d4d4", insertbackground="#d4d4d4",
        )
        ys = ttk.Scrollbar(wrap, orient="vertical", command=self.txt_log.yview)
        xs = ttk.Scrollbar(logf, orient="horizontal", command=self.txt_log.xview)
        self.txt_log.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.txt_log.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        xs.pack(fill="x")

        self._append_log("欢迎使用。点「立即运行一次」可马上抓取 /hot/ 第一页。")

    # ============================================================ 托盘

    def _build_tray(self) -> None:
        try:
            import pystray
        except Exception as exc:  # noqa: BLE001
            self.logger.warning(f"托盘不可用（{exc}），关闭窗口将直接退出")
            self.tray_icon = None
            return

        image = make_icon_image(64)
        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", lambda *_: self.q.put(("show", None)), default=True),
            pystray.MenuItem("立即运行一次", lambda *_: self.q.put(("run", None))),
            pystray.MenuItem(
                "暂停/恢复定时",
                lambda *_: self.q.put(("toggle_schedule", None)),
            ),
            pystray.MenuItem("打开下载目录", lambda *_: self.q.put(("open_dir", None))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda *_: self.q.put(("quit", None))),
        )
        self.tray_icon = pystray.Icon("jable_tray", image, APP_TITLE, menu)
        threading.Thread(target=self._run_tray, daemon=True).start()

    def _run_tray(self) -> None:
        try:
            self.tray_icon.run()
        except Exception:
            pass

    def _update_tray_title(self, text: str) -> None:
        if self.tray_icon:
            try:
                self.tray_icon.title = f"{APP_TITLE}\n{text}"[:120]
            except Exception:
                pass

    # ============================================================ 事件队列

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "status":
                    self._set_state(payload)
                elif kind == "progress":
                    done, total, nbytes = payload
                    if total:
                        self.progress["value"] = done / total * 100
                        self.lbl_progress.configure(
                            text=f"分片 {done}/{total}（{util.human_size(nbytes)}）"
                        )
                    else:
                        self.progress["value"] = 0
                        self.lbl_progress.configure(text="")
                elif kind == "run_finished":
                    self._on_run_finished(payload)
                elif kind == "show":
                    self.show_window()
                elif kind == "run":
                    self.start_run()
                elif kind == "toggle_schedule":
                    self.toggle_schedule()
                elif kind == "open_dir":
                    util.open_folder(self.cfg.resolved_output_dir())
                elif kind == "quit":
                    self.quit_app()
        except queue.Empty:
            pass
        if not self._exiting:
            self.root.after(120, self._drain_queue)

    def _append_log(self, msg: str) -> None:
        try:
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", msg + "\n")
            # 控制长度，避免长时间运行内存膨胀
            if int(self.txt_log.index("end-1c").split(".")[0]) > 3000:
                self.txt_log.delete("1.0", "500.0")
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")
        except Exception:
            pass

    def _set_state(self, text: str) -> None:
        self.lbl_state.configure(text=text)
        color = "#1a6b1a" if text in ("空闲", "运行中") else "#8a4b00"
        if "失败" in text or "错误" in text:
            color = "#a11"
        self.lbl_state.configure(foreground=color)
        self._update_tray_title(text)

    # ============================================================ 调度

    def _tick(self) -> None:
        if self._exiting:
            return
        now = time.time()
        running = self.worker is not None and self.worker.is_alive()

        if self.schedule_enabled:
            if self.next_run_ts > now:
                left = int(self.next_run_ts - now)
                self.lbl_countdown.configure(
                    text=f"下次运行：{datetime.fromtimestamp(self.next_run_ts):%H:%M:%S}（还有 {util.human_duration(left)}）"
                )
            else:
                self.lbl_countdown.configure(text="正在按计划运行…")
                if not running:
                    self.start_run()
        else:
            self.lbl_countdown.configure(text="定时已暂停")

        self.btn_stop.configure(state="normal" if running else "disabled")
        self.btn_run.configure(state="disabled" if running else "normal")
        self.root.after(1000, self._tick)

    def toggle_schedule(self) -> None:
        self.schedule_enabled = not self.schedule_enabled
        self.btn_schedule.configure(text="恢复定时" if not self.schedule_enabled else "暂停定时")
        if self.schedule_enabled:
            self._reset_next_run()
            self.logger.info("定时已恢复")
        else:
            self.logger.info("定时已暂停")
        self._update_tray_title("定时已暂停" if not self.schedule_enabled else "空闲")

    def _reset_next_run(self) -> None:
        self.next_run_ts = time.time() + max(0.05, self.cfg.interval_hours) * 3600.0

    # ============================================================ 运行

    def start_run(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            return
        self.save_settings(silent=True)
        self.stop_event.clear()
        self.worker = threading.Thread(target=self._run_worker, daemon=True)
        self.worker.start()
        self.btn_run.configure(state="disabled")
        self.btn_stop.configure(state="normal")

    def _run_worker(self) -> None:
        try:
            eng = engine.Engine(
                cfg=self.cfg,
                log=self.logger.info,
                on_status=lambda s: self.q.put(("status", s)),
                on_progress=lambda d, t, b: self.q.put(("progress", (d, t, b))),
                should_stop=self.stop_event.is_set,
            )
            result = eng.run_once()
            self.q.put(("run_finished", result))
        except Exception as exc:  # noqa: BLE001
            self.logger.error(f"运行异常：{exc}")
            self.q.put(("run_finished", None))

    def _on_run_finished(self, result) -> None:
        self._reset_next_run()
        self.progress["value"] = 0
        self.lbl_progress.configure(text="")
        if result is not None:
            self._set_state("空闲" if not result.aborted else "已中断")
            self.logger.info(f"结果：{result.message}")
        else:
            self._set_state("出错")
        self.btn_run.configure(state="normal")
        self.btn_stop.configure(state="disabled")

    def stop_run(self) -> None:
        self.stop_event.set()
        self.logger.info("已请求停止，等待当前分片结束…")
        self._reset_next_run()

    # ============================================================ 配置

    def _collect_config(self) -> config.Config:
        cfg = self.cfg
        try:
            cfg.interval_hours = max(0.05, float(self.var_interval.get().strip() or 6))
        except Exception:
            cfg.interval_hours = 6.0
        cfg.output_dir = self.var_outdir.get().strip()
        cfg.csv_path = self.var_csv.get().strip()
        try:
            cfg.threads = max(1, min(128, int(self.var_threads.get().strip() or 32)))
        except Exception:
            cfg.threads = 32
        try:
            cfg.parallel_videos = max(1, min(8, int(self.var_parallel.get().strip() or 1)))
        except Exception:
            cfg.parallel_videos = 1
        try:
            cfg.pages = max(1, min(200, int(self.var_pages.get().strip() or 1)))
        except Exception:
            cfg.pages = 1
        try:
            cfg.max_per_run = max(0, int(self.var_max.get().strip() or 0))
        except Exception:
            cfg.max_per_run = 0
        cfg.proxy = self.var_proxy.get().strip()
        cfg.browser_path = self.var_browser.get().strip()
        cfg.auto_start = bool(self.var_autostart.get())
        cfg.start_minimized = bool(self.var_minimized.get())
        return cfg

    def save_settings(self, silent: bool = False) -> None:
        self._collect_config()
        config.save(self.cfg)
        self.var_outdir.set(str(self.cfg.resolved_output_dir()))
        self.var_csv.set(str(self.cfg.resolved_csv_path()))
        self._reset_next_run()
        if not silent:
            self.logger.info(
                f"设置已保存：每 {self.cfg.interval_hours:g} 小时一次，"
                f"抓取前 {self.cfg.pages} 页，每部并发 {self.cfg.threads}，"
                f"并行 {self.cfg.parallel_videos} 部（总并发 {self.cfg.threads * self.cfg.parallel_videos}），"
                f"每轮上限 {self.cfg.max_per_run or '不限'}"
            )

    def _pick_outdir(self) -> None:
        p = filedialog.askdirectory(initialdir=str(self.cfg.resolved_output_dir()))
        if p:
            self.var_outdir.set(p)

    def _pick_csv(self) -> None:
        p = filedialog.asksaveasfilename(
            initialdir=str(self.cfg.resolved_csv_path().parent),
            initialfile=self.cfg.resolved_csv_path().name,
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv")],
        )
        if p:
            self.var_csv.set(p)

    def _detect_proxy(self) -> None:
        p = util.detect_system_proxy()
        if p:
            self.var_proxy.set(p)
            self.logger.info(f"检测到系统代理：{p}")
        else:
            self.var_proxy.set("")
            self.logger.info("未检测到系统代理（将直连）。若无法访问站点，请手动填写代理地址。")

    def _detect_browser(self) -> None:
        p = browser.find_browser(self.var_browser.get().strip())
        if p:
            self.var_browser.set(p)
            self.logger.info(f"检测到浏览器：{p}")
        else:
            messagebox.showwarning(
                APP_TITLE,
                "没有找到 Edge / Chrome。\nWindows 10/11 默认自带 Edge，可手动指定 msedge.exe 路径。",
            )

    # ============================================================ 窗口

    def hide_to_tray(self) -> None:
        if not self.tray_icon:
            messagebox.showinfo(APP_TITLE, "托盘不可用，窗口将保持显示。")
            return
        self.root.withdraw()
        self.logger.info("已最小化到托盘")

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_close_clicked(self) -> None:
        if self.tray_icon:
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        if self._exiting:
            return
        self._exiting = True
        self.stop_event.set()
        self.logger.info("正在退出…")
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        try:
            self.root.after(200, self.root.destroy)
        except Exception:
            pass
