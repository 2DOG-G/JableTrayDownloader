"""CSV 状态库：记录已下载视频（文件名 / 视频链接 / 番号）。

- 追加写，UTF-8 带 BOM（Excel 直接双击不乱码）
- 线程安全
- 读取时容错：BOM、空行、列顺序变化、历史文件缺表头
"""
from __future__ import annotations

import csv
import io
import threading
from pathlib import Path

HEADER = ["文件名", "视频链接", "番号"]


class CsvStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._codes: set[str] = set()
        self._urls: set[str] = set()

    # ------------------------------------------------------------ 读取

    def load(self) -> None:
        with self._lock:
            self._codes.clear()
            self._urls.clear()
            if not self.path.exists():
                return
            try:
                text = self.path.read_text(encoding="utf-8-sig", errors="replace")
            except Exception:
                return
            if not text.strip():
                return
            rows = list(csv.reader(io.StringIO(text)))
            if not rows:
                return

            # 按表头名定位列，而不是硬按位置取：
            # 用户可能手工调整过列顺序，或用别的工具生成过 CSV。
            header = [c.strip().lower() for c in rows[0]]
            col_url: int | None = None
            col_code: int | None = None
            for idx, name in enumerate(header):
                if col_url is None and name in ("视频链接", "链接", "url", "link"):
                    col_url = idx
                elif col_code is None and name in ("番号", "编号", "code"):
                    col_code = idx
            has_header = col_url is not None or col_code is not None
            start = 1 if has_header else 0
            if col_url is None:
                col_url = 1
            if col_code is None:
                col_code = 2

            for row in rows[start:]:
                if not row or all(not str(c).strip() for c in row):
                    continue
                url = str(row[col_url]).strip() if len(row) > col_url else ""
                code = str(row[col_code]).strip() if len(row) > col_code else ""
                if code:
                    self._codes.add(self._norm_code(code))
                if url:
                    self._urls.add(self._norm_url(url))

    # ------------------------------------------------------------ 查询

    @staticmethod
    def _norm_code(code: str) -> str:
        return (code or "").strip().upper().replace(" ", "")

    @staticmethod
    def _norm_url(url: str) -> str:
        u = (url or "").strip().lower()
        if u.endswith("/"):
            u = u[:-1]
        if u.startswith("http://"):
            u = "https://" + u[len("http://"):]
        return u

    def is_downloaded(self, code: str = "", url: str = "") -> bool:
        with self._lock:
            if code and self._norm_code(code) in self._codes:
                return True
            if url and self._norm_url(url) in self._urls:
                return True
            return False

    def count(self) -> int:
        with self._lock:
            return len(self._codes)

    # ------------------------------------------------------------ 写入

    def _ensure_header(self) -> None:
        if self.path.exists() and self.path.stat().st_size > 0:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(HEADER)

    def add(self, filename: str, url: str, code: str) -> None:
        with self._lock:
            self._ensure_header()
            with self.path.open("a", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow([filename, url, code])
                fh.flush()
            if code:
                self._codes.add(self._norm_code(code))
            if url:
                self._urls.add(self._norm_url(url))
