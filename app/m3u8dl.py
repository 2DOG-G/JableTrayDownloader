"""HLS 下载引擎：解析 m3u8 → 并发拉取分片 → AES-128 解密 → 拼接 → (可选) 转 MP4。

性能要点：
- **连接复用**：用 urllib3 连接池，TLS 握手只做一次，而不是每个分片都重建连接
  （到境外 CDN 每次握手约 300ms，2000+ 分片时这是最大瓶颈）
- 分片级断点续传：解密后的分片落盘到 work/<slug>/，已存在则跳过
- 滑动窗口并发：内存占用固定，不会因 2000+ 分片爆内存
- 顺序拼接保证时间轴正确
"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from . import util

REFERER = "https://jable.tv/"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": UA,
    "Referer": REFERER,
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "identity",
    "Connection": "keep-alive",
}

HTTP_RETRY = 3
CHUNK = 256 * 1024


class HlsError(Exception):
    """一般性下载错误。"""


class StreamExpired(HlsError):
    """m3u8 签名过期（CDN 返回 410/403），需要重新取流。"""


# ---------------------------------------------------------------- HTTP 客户端

class HttpClient:
    """带连接池的 HTTP 客户端（线程安全）。

    同一 TLD 的连接会被复用，这是把 2000+ 分片下载从"每片一次 TLS 握手"
    变成"总共几十次握手"的关键。
    """

    def __init__(self, proxy: str = "", threads: int = 32):
        self.proxy = proxy or ""
        pool = max(threads + 8, 16)
        try:
            import urllib3

            retries = urllib3.Retry(
                total=2,
                connect=2,
                read=2,
                backoff_factor=0.2,
                status_forcelist=[500, 502, 503, 504],
                raise_on_status=False,
            )
            kw = dict(
                maxsize=pool,
                block=False,
                num_pools=pool,
                retries=retries,
                headers=DEFAULT_HEADERS,
            )
            if self.proxy and not self.proxy.lower().startswith("socks"):
                self._http = urllib3.ProxyManager(self.proxy, **kw)
                self._mode = "proxy"
            else:
                self._http = urllib3.PoolManager(**kw)
                self._mode = "direct"
            self._Timeout = urllib3.Timeout
            self._timeout = urllib3.Timeout(connect=12, read=60)
        except Exception:
            import urllib.request

            self._http = None
            handlers = []
            if self.proxy:
                handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
            self._opener = urllib.request.build_opener(*handlers)
            self._mode = "urllib"
            self._timeout = 60

    def get(self, url: str, read_timeout: int = 60) -> bytes:
        if self._http is None:
            import urllib.request

            req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
            try:
                with self._opener.open(req, timeout=read_timeout) as resp:
                    return resp.read()
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "code", None)
                if code in (410, 403):
                    raise StreamExpired(f"HTTP {code}") from exc
                raise

        # 用局部变量构造超时，不写到 self 上：多线程并发下载时共享 self._timeout
        # 会让一个线程读到另一个线程的 read_timeout（值不同时行为不可预测）。
        timeout = self._Timeout(connect=12, read=read_timeout)
        try:
            resp = self._http.request(
                "GET", url, timeout=timeout, preload_content=True, redirect=True
            )
        except StreamExpired:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HlsError(f"网络错误：{exc}") from exc

        if resp.status in (410, 403):
            raise StreamExpired(f"HTTP {resp.status}")
        if resp.status >= 400:
            raise HlsError(f"HTTP {resp.status}")
        data = resp.data or b""
        if not data:
            raise HlsError("空响应")
        return data

    def get_text(self, url: str, read_timeout: int = 30) -> str:
        return self.get(url, read_timeout=read_timeout).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            if self._http is not None:
                self._http.clear()
        except Exception:
            pass


# ---------------------------------------------------------------- m3u8 解析

@dataclass
class KeyInfo:
    method: str = ""          # "" | "AES-128" | "NONE"
    uri: str = ""             # 绝对地址
    iv: bytes | None = None


@dataclass
class Segment:
    url: str
    key: KeyInfo | None
    seq: int
    duration: float = 0.0


@dataclass
class Playlist:
    segments: list[Segment] = field(default_factory=list)
    total_duration: float = 0.0
    is_master: bool = False
    variants: list[str] = field(default_factory=list)


KEY_ATTR = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def _parse_key_line(line: str, base_url: str) -> KeyInfo:
    body = line.split(":", 1)[1] if ":" in line else ""
    attrs: dict[str, str] = {}
    for m in KEY_ATTR.finditer(body):
        attrs[m.group(1).upper()] = m.group(2).strip().strip('"')
    method = (attrs.get("METHOD") or "").upper()
    uri = attrs.get("URI") or ""
    if uri:
        uri = urllib.parse.urljoin(base_url, uri)
    iv = None
    if attrs.get("IV"):
        raw = attrs["IV"].lower()
        if raw.startswith("0x"):
            raw = raw[2:]
        raw = raw.rjust(32, "0")[:32]
        try:
            iv = bytes.fromhex(raw)
        except ValueError:
            iv = None
    return KeyInfo(method=method, uri=uri, iv=iv)


def parse_playlist(text: str, base_url: str) -> Playlist:
    pl = Playlist()
    lines = [ln.strip() for ln in (text or "").splitlines()]
    cur_key: KeyInfo | None = None
    seq_base = 0
    pending_duration = 0.0
    idx = 0
    last_variant_idx = -1

    for line in lines:
        if not line:
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                seq_base = int(line.split(":", 1)[1].strip())
            except ValueError:
                seq_base = 0
            continue
        if line.startswith("#EXT-X-STREAM-INF"):
            bw = 0
            for m in KEY_ATTR.finditer(line.split(":", 1)[1] if ":" in line else ""):
                if m.group(1).upper() == "BANDWIDTH":
                    try:
                        bw = int(m.group(2).strip().strip('"'))
                    except ValueError:
                        bw = 0
            pl.variants.append(str(bw))
            pl.is_master = True
            last_variant_idx = len(pl.variants) - 1
            continue
        if line.startswith("#EXT-X-KEY:"):
            cur_key = _parse_key_line(line, base_url)
            if cur_key.method in ("NONE", ""):
                cur_key = None
            continue
        if line.startswith("#EXTINF:"):
            raw = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                pending_duration = float(raw)
            except ValueError:
                pending_duration = 0.0
            continue
        if line.startswith("#"):
            continue
        if pl.is_master and last_variant_idx >= 0:
            pl.variants[last_variant_idx] = urllib.parse.urljoin(base_url, line)
            last_variant_idx = -1
            continue
        url = line if line.lower().startswith("http") else urllib.parse.urljoin(base_url, line)
        pl.segments.append(
            Segment(url=url, key=cur_key, seq=seq_base + idx, duration=pending_duration)
        )
        pl.total_duration += pending_duration
        pending_duration = 0.0
        idx += 1

    return pl


def _iv_for(key: KeyInfo, seg_seq: int) -> bytes:
    if key.iv:
        return key.iv
    return struct.pack(">QQ", 0, seg_seq)


def _decrypt(data: bytes, key_bytes: bytes, iv: bytes) -> bytes:
    if not key_bytes:
        return data
    try:
        from Crypto.Cipher import AES  # type: ignore

        if len(data) % 16:
            data = data[: len(data) - (len(data) % 16)]
        return AES.new(key_bytes, AES.MODE_CBC, iv).decrypt(data)
    except Exception:
        from .aes_fallback import aes128_cbc_decrypt

        return aes128_cbc_decrypt(data, key_bytes, iv)


# ---------------------------------------------------------------- 下载器

class HlsDownloader:
    def __init__(
        self,
        proxy: str = "",
        threads: int = 32,
        log=None,
        progress=None,
        should_stop=None,
    ):
        self.proxy = proxy
        self.threads = max(1, min(128, int(threads)))
        self.log = log or (lambda *_: None)
        self.progress = progress or (lambda *_: None)
        self.should_stop = should_stop or (lambda: False)
        self.client = HttpClient(proxy, self.threads)
        self._key_lock = threading.Lock()
        self._key_cache: dict[str, bytes] = {}

    # ---------------- 内部 ----------------

    def _fetch_key(self, key: KeyInfo) -> bytes:
        with self._key_lock:
            if key.uri in self._key_cache:
                return self._key_cache[key.uri]
        last = ""
        for attempt in range(1, HTTP_RETRY + 1):
            try:
                data = self.client.get(key.uri, read_timeout=30)
                if len(data) not in (16, 24, 32):
                    raise HlsError(f"密钥长度异常：{len(data)}")
                with self._key_lock:
                    self._key_cache[key.uri] = data
                return data
            except StreamExpired:
                raise
            except Exception as exc:  # noqa: BLE001
                last = str(exc)
                time.sleep(0.5 * attempt)
        raise HlsError(f"密钥下载失败：{last}")

    def _fetch_segment(self, seg: Segment, key_bytes: bytes | None) -> bytes:
        last = ""
        for attempt in range(1, HTTP_RETRY + 1):
            try:
                raw = self.client.get(seg.url, read_timeout=60)
                if key_bytes:
                    return _decrypt(raw, key_bytes, _iv_for(seg.key, seg.seq))
                return raw
            except StreamExpired:
                raise
            except Exception as exc:  # noqa: BLE001
                last = str(exc)
                if attempt < HTTP_RETRY:
                    time.sleep(0.4 * attempt)
        raise HlsError(f"分片失败 {seg.url[-36:]}：{last}")

    # ---------------- 对外 ----------------

    def resolve_playlist(self, m3u8_url: str) -> Playlist:
        text = self.client.get_text(m3u8_url, read_timeout=30)
        pl = parse_playlist(text, m3u8_url)
        if pl.is_master:
            variants = [v for v in pl.variants if str(v).startswith("http")]
            if not variants:
                raise HlsError("master playlist 里没有可用子列表")
            best = variants[-1]
            self.log("    检测到多码率清单，选用最高档")
            text = self.client.get_text(best, read_timeout=30)
            pl = parse_playlist(text, best)
        if not pl.segments:
            raise HlsError("m3u8 中没有分片")
        return pl

    def download(
        self,
        m3u8_url: str,
        work_dir: Path,
        out_stem: Path,
        keep_ts: bool = False,
    ) -> Path:
        """下载并输出 MP4（无 ffmpeg 时退回 .ts）。返回最终文件路径。"""
        pl = self.resolve_playlist(m3u8_url)
        total = len(pl.segments)
        encrypted = bool(pl.segments[0].key and pl.segments[0].key.method == "AES-128")
        self.log(
            f"    分片 {total} 个，时长约 {pl.total_duration/60:.1f} 分钟，"
            f"加密={'AES-128' if encrypted else '无'}，并发 {self.threads}"
        )

        work_dir.mkdir(parents=True, exist_ok=True)
        part_paths = [work_dir / f"seg_{i:05d}.ts" for i in range(total)]

        # 预取密钥
        key_list: list[bytes | None] = []
        for seg in pl.segments:
            if seg.key and seg.key.method == "AES-128":
                key_list.append(self._fetch_key(seg.key))
            else:
                key_list.append(None)

        done0 = 0
        bytes0 = 0
        for p in part_paths:
            try:
                if p.stat().st_size > 0:
                    done0 += 1
                    bytes0 += p.stat().st_size
            except OSError:
                pass
        if done0:
            self.log(f"    断点续传：已有 {done0}/{total} 个分片")

        lock = threading.Lock()
        state = {"done": done0, "bytes": bytes0, "t": time.time(), "b": bytes0}

        def report() -> None:
            self.progress(state["done"], total, state["bytes"])

        report()

        def task(i: int) -> tuple[int, int]:
            part = part_paths[i]
            try:
                if part.exists() and part.stat().st_size > 0:
                    return i, 0
            except OSError:
                pass
            data = self._fetch_segment(pl.segments[i], key_list[i])
            tmp = part.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, part)
            return i, len(data)

        pool = ThreadPoolExecutor(max_workers=self.threads)
        failed: list[int] = []
        last_speed_log = time.time()

        def note_progress(nbytes: int) -> None:
            with lock:
                if nbytes:
                    state["done"] += 1
                    state["bytes"] += nbytes
            report()

        def maybe_log_speed() -> None:
            nonlocal last_speed_log
            now = time.time()
            if now - last_speed_log >= 5:
                last_speed_log = now
                elapsed = max(0.001, now - state["t"])
                speed = (state["bytes"] - state["b"]) / elapsed / 1024 / 1024
                state["t"], state["b"] = now, state["bytes"]
                self.log(
                    f"    进度 {state['done']}/{total}"
                    f"（{state['done']/total*100:.0f}%）"
                    f"｜{speed:.2f} MB/s"
                    f"｜已下载 {util.human_size(state['bytes'])}"
                )

        # 关键改动：完成即落盘，不做按序等待。
        # 每个 task 自己把分片写进 part_paths[i]，谁先下完谁先写，互不阻塞。
        # 这样某个分片被路由到慢节点时，只影响它自己，不会卡住整条流水线
        # （多节点负载均衡才可能真正叠加带宽）。拼接阶段仍按序号读，时间轴不受影响。
        todo: list[int] = []
        for i in range(total):
            try:
                if part_paths[i].stat().st_size > 0:
                    continue
            except OSError:
                pass
            todo.append(i)

        try:
            futures = {pool.submit(task, i): i for i in todo}

            for fut in as_completed(futures):
                if self.should_stop():
                    for f in futures:
                        f.cancel()
                    raise HlsError("已停止")
                idx = futures[fut]
                try:
                    _i, nbytes = fut.result()
                except StreamExpired:
                    raise
                except Exception as exc:  # noqa: BLE001
                    failed.append(idx)
                    self.log(f"    分片 #{idx} 失败：{exc}")
                    continue
                note_progress(nbytes)
                maybe_log_speed()

            # 失败分片再补一轮（乱序，不阻塞已完成的部分）
            if failed:
                self.log(f"    补下 {len(failed)} 个失败分片…")
                retry_map = {pool.submit(task, i): i for i in failed}
                still_failed: list[int] = []
                for fut in as_completed(retry_map):
                    idx = retry_map[fut]
                    try:
                        _i, nbytes = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        still_failed.append(idx)
                        self.log(f"    分片 #{idx} 二次失败：{exc}")
                        continue
                    note_progress(nbytes)
                failed = still_failed
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        missing = [i for i, p in enumerate(part_paths) if not p.exists() or p.stat().st_size == 0]
        if missing:
            raise HlsError(f"仍有 {len(missing)} 个分片未完成")

        ts_path = out_stem.with_suffix(".ts")
        self.log(f"    拼接 {total} 个分片 → {ts_path.name}")
        with ts_path.open("wb") as out:
            for part in part_paths:
                with part.open("rb") as fh:
                    shutil.copyfileobj(fh, out, CHUNK)

        final_path = ts_path
        mp4_path = self._try_remux(ts_path)
        if mp4_path:
            final_path = mp4_path
            if not keep_ts:
                try:
                    ts_path.unlink()
                except OSError:
                    pass

        shutil.rmtree(work_dir, ignore_errors=True)
        return final_path

    def _try_remux(self, ts_path: Path) -> Path | None:
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            return None
        mp4_path = ts_path.with_suffix(".mp4")
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(ts_path),
            "-c", "copy", "-bsf:a", "aac_adtstoasc",
            "-movflags", "+faststart",
            str(mp4_path),
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, timeout=3600,
                creationflags=util.no_window_flags(),
            )
            if proc.returncode == 0 and mp4_path.exists() and mp4_path.stat().st_size > 0:
                self.log(f"    已转封装 MP4（无损）→ {mp4_path.name}")
                return mp4_path
            err = (proc.stderr or b"").decode("utf-8", "replace").strip()[-200:]
            self.log(f"    ffmpeg 转封装失败，保留 .ts：{err}")
        except Exception as exc:  # noqa: BLE001
            self.log(f"    ffmpeg 调用异常，保留 .ts：{exc}")
        return None


def find_ffmpeg() -> str:
    """优先用工具目录下的 ffmpeg，其次 PATH。没有就返回空串。"""
    for cand in (util.app_dir() / "ffmpeg.exe", util.app_dir() / "bin" / "ffmpeg.exe"):
        if cand.is_file():
            return str(cand)
    try:
        from shutil import which

        return which("ffmpeg") or ""
    except Exception:
        return ""
