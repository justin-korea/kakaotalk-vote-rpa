#!/usr/bin/env python3
"""검색으로 두 테스트 방에서 URL 추출."""

from __future__ import annotations

import json
import time

from kakaotalk_rpa.ax import (
    _ax_get,
    app_root,
    find_all,
    find_kakaotalk_pid,
    iter_tree,
    read_node,
    scroll_down,
)
from kakaotalk_rpa.search import find_chat_window_title, open_room_by_search
from kakaotalk_rpa.url_extractor import extract_urls_from_texts

ROOMS = [
    "💟 공감 좋아요",
    "네이버클립, 블로그, 티스토리",
]


def chat_window_for(pid: int, query: str):
    key = query.split(",")[0].strip()
    for ch in (_ax_get(app_root(pid), "AXChildren") or []):
        n = read_node(ch)
        if n.role == "AXWindow" and n.title and key in n.title:
            return ch, n.title
    return None, find_chat_window_title(pid, query)


def harvest_urls(chat_window, *, scroll_rounds: int = 12) -> dict:
    scroll = None
    for n in find_all(chat_window, roles=["AXScrollArea"], max_depth=8):
        for ch in (_ax_get(n.element, "AXChildren") or []):
            if read_node(ch).role == "AXTable":
                scroll = n
                break

    links, texts = [], []

    def collect():
        for n in iter_tree(chat_window, max_depth=10):
            if n.role == "AXLink":
                u = n.title or n.value
                if u and u not in links:
                    links.append(u)
            if n.value and "http" in n.value.lower():
                texts.append(n.value)

    collect()
    if scroll:
        for _ in range(scroll_rounds):
            scroll_down(scroll.element)
            time.sleep(0.45)
            collect()

    urls = list(dict.fromkeys(links + extract_urls_from_texts(texts)))
    return {
        "url_count": len(urls),
        "urls": urls,
        "samples": [t[:220] for t in texts[:8]],
    }


def main() -> int:
    pid = find_kakaotalk_pid()
    results = []

    for query in ROOMS:
        open_room_by_search(pid, query, pause_sec=2.0)
        win, title = chat_window_for(pid, query)
        entry = {"room_query": query, "window_title": title}
        if win:
            entry.update(harvest_urls(win))
        else:
            entry.update(url_count=0, urls=[], error="채팅방 윈도우 없음")
        results.append(entry)

    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
