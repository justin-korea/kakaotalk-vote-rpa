"""닉네임 → (도메인, 블로그ID) 캐시.

네이버 블로그/클립 URL은 `https://{domain}/{blogId}/{postId}` 형태다.
같은 사람이 매일 새 글을 올리므로 `blogId`(영문+숫자 조합, OCR이 자주 틀림)는
한 번만 링크를 클릭해 브라우저 주소창에서 정확히 확인하면 그 뒤로는 재사용할
수 있고, 매번 바뀌는 `postId`(순수 숫자)만 OCR로 읽으면 된다
(2026-07-06, 사용자 요청 — 클릭 검증 1회 + 숫자만 OCR 하이브리드 방식).

카카오톡 표시 닉네임을 키로 쓴다. 닉네임도 OCR로 읽으므로 완전히 안전하진
않지만(다른 사람과 겹치는 닉네임이면 오매칭 가능), 최소한 "틀린 blogId를
만들어내는" 실패 모드는 없다 — 캐시가 없으면 반드시 클릭해서 검증하기 때문.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_CACHE_PATH = Path("blogger_cache.json")

_lock = threading.Lock()


@dataclass
class BloggerEntry:
    nickname: str
    domain: str
    blog_id: str
    last_verified_url: str
    last_seen: str

    def to_dict(self) -> dict:
        return asdict(self)


# 네이버 블로그 URL은 두 가지 형태가 실측됨(2026-07-06):
#   1) 경로형: https://m.blog.naver.com/{blogId}/{postId}
#   2) 쿼리형: https://m.blog.naver.com/PostView.naver?blogId={blogId}&logNo={postId}
# 둘 다 같은 글을 가리키므로, 캐시 재구성 시에는 항상 1)번 짧은 형태로 만든다.
_NAVER_URL_PATH_RE = re.compile(
    r"https?://(?P<domain>(?:m\.)?(?:blog|clip)\.naver\.com)/(?P<blog_id>[^/\s?]+)/(?P<post_id>\d+)",
    re.I,
)
_NAVER_URL_QUERY_RE = re.compile(
    r"https?://(?P<domain>(?:m\.)?blog\.naver\.com)/PostView\.naver\?"
    r"(?=[^\s]*blogId=(?P<blog_id>[^&\s]+))(?=[^\s]*logNo=(?P<post_id>\d+))",
    re.I,
)


def parse_naver_url(url: str) -> Optional[tuple[str, str, str]]:
    """정확한(클릭으로 확인된) URL에서 (domain, blog_id, post_id) 추출.

    쿼리형(PostView.naver?blogId=...&logNo=...)도 지원 — blogId 값이 바로
    사용자 고유 ID다(2026-07-06 사용자 확인).
    """
    m = _NAVER_URL_PATH_RE.search(url)
    if m and m.group("blog_id").lower() != "postview.naver":
        return m.group("domain").lower(), m.group("blog_id"), m.group("post_id")
    m = _NAVER_URL_QUERY_RE.search(url)
    if m:
        return m.group("domain").lower(), m.group("blog_id"), m.group("post_id")
    return None


class BloggerCache:
    def __init__(self, path: Path = DEFAULT_CACHE_PATH):
        self.path = path
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self._data = {}

    def save(self) -> None:
        with _lock:
            try:
                self.path.write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            except Exception:
                pass

    def get(self, nickname: str) -> Optional[BloggerEntry]:
        raw = self._data.get(nickname.strip())
        if not raw:
            return None
        try:
            return BloggerEntry(**raw)
        except Exception:
            return None

    def remember(self, nickname: str, *, url: str) -> Optional[BloggerEntry]:
        """클릭으로 확인된 정확한 URL을 닉네임에 연결해 캐시에 저장."""
        parsed = parse_naver_url(url)
        if not parsed:
            return None
        domain, blog_id, _post_id = parsed
        entry = BloggerEntry(
            nickname=nickname.strip(),
            domain=domain,
            blog_id=blog_id,
            last_verified_url=url,
            last_seen=datetime.now(timezone.utc).isoformat(),
        )
        self._data[entry.nickname] = entry.to_dict()
        self.save()
        return entry

    def build_url(self, entry: BloggerEntry, post_id: str) -> str:
        return f"https://{entry.domain}/{entry.blog_id}/{post_id}"
