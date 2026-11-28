"""任务编排：抓 /hot/ 第一页 → 去重 → 取流下载（可多部并行）→ 写 CSV。"""
from __future__ import annotations

import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import browser, config, m3u8dl, parser, store, util

HOT_PAGE = "https://jable.tv/hot/"


@dataclass
class RunResult:
    pages: int = 1
    total_items: int = 0
    candidates: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    bytes: int = 0
    elapsed: float = 0.0
    aborted: bool = False
    message: str = ""

    def summary(self) -> str:
        scope = (
            f"{self.pages} 页共 {self.total_items} 部"
            if self.pages > 1
            else f"第一页 {self.total_items} 部"
        )
        parts = [
            scope,
            f"待下载 {self.candidates} 部",
            f"成功 {self.downloaded}",
            f"跳过 {self.skipped}",
            f"失败 {self.failed}",
            f"新增 {util.human_size(self.bytes)}",
            f"用时 {util.human_duration(self.elapsed)}",
        ]
        if self.aborted:
            parts.append("（已中断）")
        return "，".join(parts)


class Engine:
    def __init__(
        self,
        cfg: config.Config,
        log=None,
        on_status=None,
        on_progress=None,
        should_stop=None,
    ):
        self.cfg = cfg
        self.log = log or (lambda *_: None)
        self.on_status = on_status or (lambda *_: None)
        self.on_progress = on_progress or (lambda *_: None)
        self.should_stop = should_stop or (lambda: False)
        self.store = store.CsvStore(cfg.resolved_csv_path())
        self.store.load()

        # 多部并行时的共享状态
        self._prog_lock = threading.Lock()
        self._prog: dict[str, tuple[int, int, int]] = {}   # code -> (done, total, bytes)
        # 同时取流（启动浏览器）的部数上限：浏览器开销大，不宜全开
        self._browser_sem = threading.Semaphore(2)
        # 每个并行工作线程固定分配一个浏览器 profile 槽位，避免相互抢锁
        self._slot_lock = threading.Lock()
        self._next_slot = 0
        self._tls = threading.local()

    # ------------------------------------------------------------ 组件

    def _browser(self) -> str:
        path = browser.find_browser(self.cfg.browser_path)
        if not path:
            raise RuntimeError(
                "没有找到可用的浏览器（Edge / Chrome）。"
                "Windows 10/11 默认自带 Edge，若已被移除，请在设置里手动指定浏览器路径。"
            )
        return path

    def _proxy(self) -> str:
        return self.cfg.resolved_proxy()

    # ------------------------------------------------------------ 主流程

    def run_once(self) -> RunResult:
        started = time.time()
        res = RunResult()
        out_dir = self.cfg.resolved_output_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        self.store.load()

        try:
            br = self._browser()
        except RuntimeError as exc:
            res.message = str(exc)
            self.log(f"[错误] {exc}")
            return res

        proxy = self._proxy()
        self.log("=" * 62)
        self.log(
            f"开始新一轮：{datetime.now():%Y-%m-%d %H:%M:%S}"
            f"｜代理：{proxy or '直连'}"
            f"｜抓取 {max(1, int(self.cfg.pages or 1))} 页"
            f"｜每部并发 {self.cfg.threads} × 并行 {self.cfg.parallel_videos} 部"
        )
        self.log(f"浏览器：{br}")
        self.log(f"输出目录：{out_dir}")
        self.log(f"CSV 记录：{self.store.count()} 条")

        # 预先验证 CSV 可写，避免 24 部全下完才发现记不了账（会导致下次重复下载）
        try:
            self.store.path.parent.mkdir(parents=True, exist_ok=True)
            probe = self.store.path.with_name(self.store.path.name + ".probe")
            probe.write_text("", encoding="utf-8")
            probe.unlink()
        except Exception as exc:  # noqa: BLE001
            self.log(
                f"[警告] CSV 路径不可写：{self.store.path}（{exc}）"
                f"｜本轮仍会下载，但不会记账，下次会重复下载"
            )

        free = util.free_space_gb(out_dir)
        if 0 <= free < self.cfg.min_free_gb:
            res.message = f"磁盘剩余空间不足（{free:.1f}GB），已跳过本轮"
            self.log(f"[警告] {res.message}")
            return res

        # ---- 1. 抓列表页（1 ~ pages 页）
        pages = max(1, min(200, int(self.cfg.pages or 1)))
        items: list[parser.VideoItem] = []
        seen_codes: set[str] = set()
        page_failures = 0

        for p in range(1, pages + 1):
            if self.should_stop():
                res.aborted = True
                break
            url = HOT_PAGE if p == 1 else f"{HOT_PAGE}{p}/"
            self.on_status(f"正在抓取第 {p}/{pages} 页…")
            page, err = browser.fetch_html(
                br, url, browser.make_profile_dir(), proxy,
                budget_ms=self.cfg.headless_budget_ms, log=self.log,
            )
            if not page:
                page_failures += 1
                self.log(f"[警告] 第 {p} 页抓取失败：{err}")
                if p == 1 and pages == 1:
                    res.message = f"列表页抓取失败：{err}"
                    self.log(f"[错误] {res.message}")
                    res.elapsed = time.time() - started
                    return res
                continue

            page_items = parser.parse_list(page)
            added = 0
            for it in page_items:
                key = it.code.lower()
                if key in seen_codes:
                    continue
                seen_codes.add(key)
                items.append(it)
                added += 1
            self.log(f"第 {p}/{pages} 页：解析 {len(page_items)} 个，新增 {added} 个")
            if not page_items:
                self.log(f"第 {p} 页没有视频，停止翻页")
                break
            if p < pages:
                time.sleep(0.6)   # 翻页间隔，别把 CF 惹毛

        res.total_items = len(items)
        res.pages = pages
        if not items:
            res.message = (
                "列表页没解析出视频（页面结构可能变了）"
                if page_failures == 0
                else f"全部 {pages} 页抓取失败"
            )
            self.log(f"[错误] {res.message}")
            res.elapsed = time.time() - started
            return res
        self.log(f"共 {pages} 页，去重后 {len(items)} 个视频")

        # ---- 2. 去重
        todo: list[parser.VideoItem] = []
        for it in items:
            if self.store.is_downloaded(code=it.code, url=it.url):
                res.skipped += 1
            else:
                todo.append(it)
        res.candidates = len(todo)
        self.log(f"已下载跳过 {res.skipped} 部，本轮待下载 {len(todo)} 部")

        if self.cfg.max_per_run > 0 and len(todo) > self.cfg.max_per_run:
            self.log(f"按设置限制本轮最多下载 {self.cfg.max_per_run} 部")
            todo = todo[: self.cfg.max_per_run]

        if not todo:
            res.message = "第一页没有新视频，本轮结束"
            self.log(res.message)
            res.elapsed = time.time() - started
            return res

        # ---- 3. 下载（可多部并行）
        parallel = max(1, min(len(todo), int(self.cfg.parallel_videos or 1)))
        # 分片并发 = 单个视频的并发数；多部并行时总连接数 = 每部 × 并行部数
        per_threads = max(1, int(self.cfg.threads))
        total_conn = per_threads * parallel
        if parallel > 1:
            self.log(
                f"并行下载 {parallel} 部｜每部分片并发 {per_threads}｜总并发 {total_conn}"
            )
            if total_conn > 128:
                self.log(
                    f"[提示] 总并发 {total_conn} 偏高，容易触发 CDN 限速或代理不稳，建议合计控制在 128 以内"
                )

        with self._prog_lock:
            self._prog.clear()

        total_count = len(todo)
        stat_lock = threading.Lock()

        def work(idx: int, item: "parser.VideoItem") -> None:
            tag = f"[{idx}/{total_count}] {item.code}"
            if self.should_stop():
                return
            self.log(f"{tag} 开始 {item.title[:40]}")
            try:
                size = self._download_one(br, proxy, item, out_dir, per_threads)
                with stat_lock:
                    res.downloaded += 1
                    res.bytes += size
                self.log(f"{tag} 完成：{util.human_size(size)}")
            except m3u8dl.StreamExpired as exc:
                self.log(f"{tag} 签名过期，重新取流一次：{exc}")
                try:
                    size = self._download_one(br, proxy, item, out_dir, per_threads)
                    with stat_lock:
                        res.downloaded += 1
                        res.bytes += size
                    self.log(f"{tag} 重试成功：{util.human_size(size)}")
                except Exception as exc2:  # noqa: BLE001
                    with stat_lock:
                        res.failed += 1
                    self.log(f"{tag} 失败：{exc2}")
            except Exception as exc:  # noqa: BLE001
                with stat_lock:
                    res.failed += 1
                self.log(f"{tag} 失败：{exc}")
                self.log("    " + traceback.format_exc(limit=2).replace("\n", " | ")[:300])
            finally:
                with self._prog_lock:
                    self._prog.pop(item.code, None)

        if parallel == 1:
            for idx, item in enumerate(todo, 1):
                if self.should_stop():
                    res.aborted = True
                    self.log("收到停止信号，结束本轮")
                    break
                work(idx, item)
        else:
            with ThreadPoolExecutor(max_workers=parallel, thread_name_prefix="video") as pool:
                futures = [
                    pool.submit(work, idx, item) for idx, item in enumerate(todo, 1)
                ]
                for fut in as_completed(futures):
                    if self.should_stop() and not res.aborted:
                        res.aborted = True
                        self.log("收到停止信号，等待在途分片结束…")
                    try:
                        fut.result()
                    except Exception:  # noqa: BLE001
                        pass

        res.elapsed = time.time() - started
        res.message = res.summary()
        self.log("本轮结束：" + res.message)
        self.on_status("空闲")
        self.on_progress(0, 0, 0)
        return res

    # ------------------------------------------------------------

    def _profile_slot(self) -> int:
        """每个工作线程拿一个固定的 profile 槽位（浏览器不能共享同一 profile）。"""
        if not hasattr(self._tls, "slot"):
            with self._slot_lock:
                self._tls.slot = self._next_slot
                self._next_slot += 1
        return self._tls.slot

    def _download_one(
        self,
        br: str,
        proxy: str,
        item: parser.VideoItem,
        out_dir: Path,
        threads: int | None = None,
    ) -> int:
        """取流并下载一部，返回新增字节数。"""
        self.on_status(f"{item.code} 取流中…")
        # 限制同时取流的部数（每个浏览器实例都要占几百 MB）
        self._browser_sem.acquire()
        try:
            detail, err = browser.fetch_html(
                br, item.url, browser.make_profile_dir(self._profile_slot()), proxy,
                budget_ms=self.cfg.headless_budget_ms, log=self.log,
            )
        finally:
            self._browser_sem.release()
        if not detail:
            raise m3u8dl.HlsError(f"详情页抓取失败：{err}")

        hls = parser.extract_hls(detail)
        if not hls:
            raise m3u8dl.HlsError("详情页里没有找到 hlsUrl（可能需要重新抓取）")

        title = item.title or parser.extract_page_title(detail)
        stem = util.sanitize_filename(f"{item.code} {title}".strip(), max_len=110)
        out_stem = out_dir / stem

        work_dir = util.app_dir() / "work" / item.code.lower()
        self.on_status(f"{item.code} 下载中…")

        dl = m3u8dl.HlsDownloader(
            proxy=proxy,
            threads=int(threads or self.cfg.threads),
            log=self.log,
            progress=lambda d, t, b: self._on_part_progress(item.code, d, t, b),
            should_stop=self.should_stop,
        )
        final_path = dl.download(hls, work_dir, out_stem, keep_ts=self.cfg.keep_ts)

        if not final_path.exists():
            raise m3u8dl.HlsError("下载结束但产物不存在")

        size = final_path.stat().st_size
        # CSV 只是记账：写失败不能让已经下载好的视频被判失败，否则会重复下载
        try:
            self.store.add(final_path.name, item.url, item.code)
            self.log(f"    已写入 CSV：{final_path.name}")
        except Exception as exc:  # noqa: BLE001
            self.log(
                f"    [警告] CSV 写入失败（{exc}）｜文件已保存但未记账，下次可能重复下载"
                f"｜CSV={self.store.path}"
            )
        return size

    def _on_part_progress(self, code: str, done: int, total: int, nbytes: int) -> None:
        # 多部并行时把各部进度聚合成一个总进度，避免进度条来回跳
        with self._prog_lock:
            self._prog[code] = (done, total, nbytes)
            sum_done = sum(v[0] for v in self._prog.values())
            sum_total = sum(v[1] for v in self._prog.values())
            sum_bytes = sum(v[2] for v in self._prog.values())
            active = len(self._prog)
        pct = (done / total * 100) if total else 0
        suffix = f"（{active} 部同时进行）" if active > 1 else ""
        self.on_status(f"{code} 分片 {done}/{total}（{pct:.0f}%）{suffix}")
        self.on_progress(sum_done, sum_total, sum_bytes)
