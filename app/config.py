"""配置读写：全部放在 exe 同级目录，绿色便携。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from . import util

CONFIG_NAME = "config.json"


@dataclass
class Config:
    # 调度
    interval_hours: float = 6.0          # 每隔几小时运行一次
    auto_start: bool = False             # 程序启动即开始计时

    # 路径（空串表示使用默认：exe 同级 downloads / downloaded.csv）
    output_dir: str = ""
    csv_path: str = ""

    # 抓取范围
    pages: int = 1                       # 抓取 /hot/ 前几页（1 = 只抓第一页）

    # 下载
    threads: int = 32                    # 分片并发总预算（多部并行时会分摊）
    parallel_videos: int = 1             # 同时下载几部
    max_per_run: int = 0                 # 每次最多下载几部，0 = 不限制
    keep_ts: bool = False                # 转 mp4 后是否保留 .ts
    min_free_gb: float = 5.0             # 低于此剩余空间则跳过下载

    # 网络
    proxy: str = ""                      # ""=自动读系统代理, "none"=直连, 或 http://host:port
    browser_path: str = ""               # 空=自动探测 Edge/Chrome
    headless_budget_ms: int = 45000      # 过 Cloudflare 的等待预算

    # 界面
    start_minimized: bool = False

    # ------ 派生路径 ------
    def resolved_output_dir(self) -> Path:
        p = Path(self.output_dir.strip()) if self.output_dir.strip() else util.app_dir() / "downloads"
        return p

    def resolved_csv_path(self) -> Path:
        raw = (self.csv_path or "").strip()
        p = Path(raw) if raw else util.app_dir() / "downloaded.csv"
        # 用户可能把「CSV 记录」填成了目录（浏览按钮容易选到目录），
        # 直接拿目录去 open() 会 PermissionError，所以自动补成该目录下的文件名。
        try:
            if p.is_dir() or raw.endswith(("\\", "/")):
                p = p / "downloaded.csv"
        except Exception:
            pass
        if p.suffix.lower() != ".csv":
            p = p.with_name(p.name + ".csv") if not p.suffix else p.with_suffix(".csv")
        return p

    def resolved_proxy(self) -> str:
        """返回实际使用的代理串；空串表示直连。"""
        val = (self.proxy or "").strip()
        if not val:
            return util.detect_system_proxy()
        if val.lower() in ("none", "direct", "off", "0"):
            return ""
        return val


def default_path() -> Path:
    return util.app_dir() / CONFIG_NAME


def load(path: Path | None = None) -> Config:
    p = path or default_path()
    cfg = Config()
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            known = {f for f in cfg.__dataclass_fields__}
            for k, v in (data or {}).items():
                if k in known and v is not None:
                    setattr(cfg, k, v)
    except Exception:
        pass
    # 类型/范围纠正
    try:
        cfg.interval_hours = float(cfg.interval_hours)
    except Exception:
        cfg.interval_hours = 6.0
    if cfg.interval_hours < 0.05:
        cfg.interval_hours = 0.05
    try:
        cfg.pages = max(1, min(200, int(cfg.pages)))
    except Exception:
        cfg.pages = 1
    try:
        cfg.threads = max(1, min(128, int(cfg.threads)))
    except Exception:
        cfg.threads = 32
    try:
        cfg.parallel_videos = max(1, min(8, int(cfg.parallel_videos)))
    except Exception:
        cfg.parallel_videos = 1
    try:
        cfg.max_per_run = max(0, int(cfg.max_per_run))
    except Exception:
        cfg.max_per_run = 0
    try:
        cfg.headless_budget_ms = max(15000, min(180000, int(cfg.headless_budget_ms)))
    except Exception:
        cfg.headless_budget_ms = 45000
    return cfg


def save(cfg: Config, path: Path | None = None) -> None:
    p = path or default_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
