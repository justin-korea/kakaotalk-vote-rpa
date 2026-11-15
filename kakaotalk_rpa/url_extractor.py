"""댓글·화면 텍스트에서 URL 추출."""

from __future__ import annotations

import re
from typing import Iterable, List, Set
from urllib.parse import urlparse

# 흔한 URL 패턴 — 따옴표(%22/")에서 자르지 않음(2026-09-03 클립 URL 규칙)
URL_PATTERN = re.compile(
    r"(?:https?://|www\.)[^\s<>]+",
    re.IGNORECASE,
)

TRAILING_PUNCT = re.compile(r"[.,;:!?)>\]]+$")
# URL 뒤에 조사 등 한글이 공백 없이 바로 붙는 경우(예: "https://a.com에서") 제거
TRAILING_HANGUL = re.compile(r"[가-힣]+$")


def normalize_url(raw: str) -> str:
    url = raw.strip()
    url = TRAILING_HANGUL.sub("", url)
    url = TRAILING_PUNCT.sub("", url)
    if url.lower().startswith("www."):
        url = "https://" + url
    return url


def is_valid_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc:
        return False
    return "." in parsed.netloc


def extract_urls(text: str) -> List[str]:
    found: List[str] = []
    seen: Set[str] = set()
    for match in URL_PATTERN.findall(text):
        url = normalize_url(match)
        if not is_valid_url(url):
            continue
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(url)
    return found


def extract_urls_from_texts(texts: Iterable[str]) -> List[str]:
    all_urls: List[str] = []
    seen: Set[str] = set()
    for text in texts:
        for url in extract_urls(text):
            key = url.lower()
            if key in seen:
                continue
            seen.add(key)
            all_urls.append(url)
    return all_urls
