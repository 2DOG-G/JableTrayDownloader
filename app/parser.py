"""页面解析：列表页条目、详情页 m3u8。

结构依据 2026-07 与 2026-11 两次实测（列表页 DOM 跨月稳定）：
  div.video-img-box > div.img-box.cover-md > a[href="/videos/{slug}/"]
                    > div.detail > h6.title > a  (标题)
                    另有 data-fav-video-id / span.label(时长) / data-src(缩略图)
详情页 m3u8 为服务端渲染：var hlsUrl = '...'
"""
from __future__ import annotations

import html as html_mod
import re
from dataclasses import dataclass

ITEM_SPLIT = re.compile(r'<div class="video-img-box', re.I)
HREF_ABS = re.compile(r'href="(https?://[^"]*?/videos/([^"/]+)/)"', re.I)
HREF_REL = re.compile(r'href="/videos/([^"/]+)/"', re.I)
FAV_ID = re.compile(r'data-fav-video-id="(\d+)"')
DURATION = re.compile(r'<span class="label">([^<]{1,20})</span>')
TITLE_H6 = re.compile(r'<h6 class="title">\s*<a[^>]*>(.*?)</a>', re.S | re.I)
THUMB = re.compile(r'data-src="([^"]+)"')
PAGE_TITLE = re.compile(r"<title>(.*?)</title>", re.S | re.I)
HLS_URL = re.compile(r"hlsUrl\s*=\s*['\"]([^'\"]+)['\"]")
TAG_STRIP = re.compile(r"<[^>]+>")

TITLE_SUFFIXES = (
    "- Jable.TV | 免費高清AV在線看 | J片 AV看到飽",
    "- Jable.TV",
)


@dataclass
class VideoItem:
    url: str
    code: str
    title: str
    video_id: str = ""
    duration: str = ""
    thumb: str = ""

    def display(self) -> str:
        return f"{self.code} · {self.title}" if self.title else self.code


def _clean(text: str) -> str:
    text = TAG_STRIP.sub("", text or "")
    text = html_mod.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_list(page_html: str, base: str = "https://jable.tv") -> list[VideoItem]:
    """从列表页 HTML 抠出所有视频条目（保持页面顺序）。"""
    if not page_html:
        return []
    starts = [m.start() for m in ITEM_SPLIT.finditer(page_html)]
    if not starts:
        return []
    bounds = starts + [len(page_html)]
    items: list[VideoItem] = []
    seen: set[str] = set()

    for i in range(len(starts)):
        block = page_html[bounds[i]: bounds[i + 1]]
        slug = ""
        url = ""
        m_abs = HREF_ABS.search(block)
        if m_abs:
            url, slug = m_abs.group(1), m_abs.group(2)
        else:
            m_rel = HREF_REL.search(block)
            if m_rel:
                slug = m_rel.group(1)
                url = f"{base.rstrip('/')}/videos/{slug}/"
        if not slug or not url:
            continue
        key = slug.lower()
        if key in seen:
            continue
        seen.add(key)

        title = ""
        m_title = TITLE_H6.search(block)
        if m_title:
            title = _clean(m_title.group(1))
        if not title:
            title = _clean(block)[:120]

        code = slug.upper()
        # 把标题里开头的番号去掉，避免文件名重复
        if title.upper().startswith(code):
            title = title[len(code):].strip(" -_·:：")

        items.append(
            VideoItem(
                url=url,
                code=code,
                title=title,
                video_id=(FAV_ID.search(block).group(1) if FAV_ID.search(block) else ""),
                duration=(DURATION.search(block).group(1).strip() if DURATION.search(block) else ""),
                thumb=(THUMB.search(block).group(1) if THUMB.search(block) else ""),
            )
        )
    return items


def extract_hls(page_html: str) -> str:
    """从详情页取 m3u8 地址。只信任变量名，不解析 URL 内部结构。"""
    if not page_html:
        return ""
    m = HLS_URL.search(page_html)
    if not m:
        return ""
    url = html_mod.unescape(m.group(1)).strip()
    return url


def extract_page_title(page_html: str) -> str:
    m = PAGE_TITLE.search(page_html or "")
    if not m:
        return ""
    title = _clean(m.group(1))
    for suffix in TITLE_SUFFIXES:
        if title.endswith(suffix):
            title = title[: -len(suffix)].strip()
            break
    return title


def has_video_dom(page_html: str) -> bool:
    return bool(page_html) and ('id="player"' in page_html or "hlsUrl" in page_html)
