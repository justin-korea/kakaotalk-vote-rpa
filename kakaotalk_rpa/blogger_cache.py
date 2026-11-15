"""블로그ID → 블로그ID 캐시 (ID 대 ID 매칭, 닉네임은 쓰지 않음).

네이버 블로그 URL은 `https://m.blog.naver.com/{blogId}/{postId}` 형태다.
같은 사람이 매일 새 글을 올리므로 `blogId`(영문+숫자 조합, OCR이 자주 틀림)는
한 번만 링크를 클릭해 브라우저 주소창에서 정확히 확인하면 그 뒤로는 재사용할
수 있고, 매번 바뀌는 `postId`(순수 숫자)만 OCR로 읽으면 된다
(2026-07-06, 사용자 요청 — 클릭 검증 1회 + 숫자만 OCR 하이브리드 방식).

**닉네임으로는 매칭하지 않는다**(2026-07-07, 사용자 정정) — 닉네임은 OCR로
읽은 값이라 같은 사람이라도 표기가 매번 다를 수 있어 신뢰할 수 없다. 대신
댓글의 URL 텍스트에서 OCR로 읽은 blog_id 후보(`ocr_id`)를, 클릭으로 검증해
저장해 둔 blog_id/ocr_id와 대조해 매칭한다. 클릭이 성공하면 (1) 실제 접속된
주소의 blog_id와 (2) 그 클릭을 유발한 당시 OCR이 읽은 id 텍스트를 함께
캐시에 저장해 둔다 — 다음에 같은 사람의 글을 OCR이 똑같이(혹은 비슷하게)
잘못 읽어도 매칭할 수 있게 하기 위함이다.

**도메인은 저장하지 않고 고정값을 가정한다**(2026-07-06, 사용자 결정) —
`m.blog.naver.com`/`blog.naver.com` 둘 다 실제로는 같은 글을 가리키고, 클립
(`clip.naver.com`)·숏폼(naver.me, /shorts)은 애초에 캐시 대상에서 제외되어
(`_ALWAYS_CLICK_MARKERS`, `chat_harvest.py`) 항상 클릭으로 확인하므로, 캐시가
다뤄야 하는 도메인은 사실상 하나뿐이다.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

DEFAULT_CACHE_PATH = Path("blogger_cache.json")

# URL 재구성 시 항상 이 도메인을 쓴다 — m.blog.naver.com/blog.naver.com을
# 구분해 저장할 필요 없다는 사용자 확인(2026-07-06).
FIXED_DOMAIN = "m.blog.naver.com"

_lock = threading.Lock()


@dataclass
class BloggerEntry:
    blog_id: str  # 클릭으로 검증된 실제 blog_id (정확)
    ocr_id: str  # 그 클릭을 유발한 당시 OCR이 읽은 id 텍스트 (부정확할 수 있음)
    last_seen: str

    def to_dict(self) -> dict:
        return asdict(self)


# 네이버 블로그 URL은 세 가지 형태가 실측됨(2026-07-06·2026-07-08):
#   1) 경로형: https://m.blog.naver.com/{blogId}/{postId}
#   2) 쿼리형: https://m.blog.naver.com/PostView.naver?blogId={blogId}&logNo={postId}
#   3) 클립형: https://m.blog.naver.com/{blogId}/clip/{postId}(2026-07-08 사용자
#      제보 — clip.naver.com 도메인이 아니라 blog.naver.com 안에서 "클립" 형식
#      으로 올린 글. postId 앞에 "clip/"이 하나 더 끼어 있어 기존 정규식(경로형)
#      과 안 맞아 blog_id 추출·캐시 학습이 전부 실패하고 있었음)
# 전부 같은 글을 가리키므로, 캐시 재구성 시에는 항상 1)번 짧은 형태로 만든다
# (단, 3)번은 "clip/" 자체가 주소의 일부라 그대로 유지 — post_id 문자열에
# "clip/" 접두어를 포함시켜 반환하면, 이 값을 그대로 이어붙이는 아래
# `normalize_blog_url`/`BloggerCache.build_url` 양쪽 다 수정 없이 정확한
# 주소를 만들어낸다).
_NAVER_URL_PATH_RE = re.compile(
    r"https?://(?P<domain>(?:m\.)?(?:blog|clip)\.naver\.com)/(?P<blog_id>[^/\s?]+)/"
    r"(?P<clip_prefix>clip/)?(?P<post_id>\d+)",
    re.I,
)
_NAVER_URL_QUERY_RE = re.compile(
    r"https?://(?P<domain>(?:m\.)?blog\.naver\.com)/PostView\.naver\?"
    r"(?=[^\s]*blogId=(?P<blog_id>[^&\s]+))(?=[^\s]*logNo=(?P<post_id>\d+))",
    re.I,
)


# OCR이 흔히 헷갈리는 글자들(2026-07-07 사용자 지적: l/I/1, O/o/0) — blog_id를
# URL 텍스트에서 갓 OCR로 읽었을 때는 완전히 정확하지 않을 수 있지만, 이미
# 클릭으로 검증해 캐시에 저장된 blog_id/ocr_id와 이 혼동을 감안해 비교하면
# 클릭 없이 같은 사람인지 확인할 수 있다 — "모든 URL을 OCR로 처리하지 않으면서
# 인식률을 높이는" 것이 목적(사용자 설명).
_ID_CONFUSION_MAP = str.maketrans({"l": "1", "I": "1", "O": "0", "o": "0"})


def _normalize_id_for_match(s: str) -> str:
    """blog_id 비교 전용 정규화 — 실제 저장/사용값은 원본 그대로 둔다."""
    return s.translate(_ID_CONFUSION_MAP).lower()


def parse_naver_url(url: str) -> Optional[tuple[str, str, str]]:
    """정확한(클릭으로 확인된) URL에서 (domain, blog_id, post_id) 추출.

    쿼리형(PostView.naver?blogId=...&logNo=...)도 지원 — blogId 값이 바로
    사용자 고유 ID다(2026-07-06 사용자 확인).
    """
    m = _NAVER_URL_PATH_RE.search(url)
    if m and m.group("blog_id").lower() != "postview.naver":
        post_id = m.group("post_id")
        if m.group("clip_prefix"):
            post_id = f"clip/{post_id}"
        return m.group("domain").lower(), m.group("blog_id"), post_id
    m = _NAVER_URL_QUERY_RE.search(url)
    if m:
        return m.group("domain").lower(), m.group("blog_id"), m.group("post_id")
    return None


def normalize_blog_url(url: str) -> str:
    """
    같은 글을 가리키는 여러 형태를 항상 같은 표준 모바일 주소로 정규화한다
    (2026-07-07 사용자 요청) — 예를 들어 아래 4개는 전부 같은 글이다:
      https://blog.naver.com/cassa11/224336531521?photoView=0
      https://blog.naver.com/cassa11/224336531521?referrerCode=1
      https://blog.naver.com/cassa11/224336531521
      https://m.blog.naver.com/cassa11/224336531521
    → 전부 `https://m.blog.naver.com/{blogId}/{postId}`로 통일(쿼리스트링
    제거, 도메인은 FIXED_DOMAIN 고정). blog 도메인이 아니면(클립 등 —
    복잡한 쿼리 전체가 실제 콘텐츠 식별에 필요해 단순화할 수 없음) 원본을
    그대로 반환한다.
    """
    parsed = parse_naver_url(url)
    if not parsed:
        return url
    domain, blog_id, post_id = parsed
    if "blog" not in domain:
        return url
    return f"https://{FIXED_DOMAIN}/{blog_id}/{post_id}"


def sanitize_harvested_url(url: str) -> str:
    """하위 호환 — normalize_harvested_url 로 위임."""
    from kakaotalk_rpa.naver_clip_url import normalize_harvested_url

    return normalize_harvested_url(url)


class BloggerCache:
    def __init__(self, path: Path = DEFAULT_CACHE_PATH):
        self.path = path
        self._data: dict[str, dict] = {}  # key: 검증된 blog_id
        self._id_index: Optional[dict[str, str]] = None  # 정규화된 id → blog_id 키
        # 읽기 실패 시 True — save()가 이 상태에서 그대로 저장하면 방금
        # 못 읽은 기존 데이터(수천 건 누적된 이력 포함) 전체를 빈 값으로
        # 덮어써버린다(2026-07-10 실사용자 실측 — 원인 불명의 읽기 실패
        # 한 번으로 6,024건이던 캐시가 628건까지 줄어든 사고, git 이력에서
        # 복구함). 절대 값을 잃으면 안 되는 파일이라 안전한 쪽(저장 생략)을
        # 택한다.
        self._load_failed = False
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            import sys

            print(
                f"[경고] blogger_cache.json 읽기 실패({exc}) — 이번 실행은 "
                "빈 캐시로 시작하지만, 기존 파일 내용을 잃지 않도록 이번 "
                "실행에서는 저장(save)을 생략합니다.",
                file=sys.stderr,
            )
            self._data = {}
            self._load_failed = True

    def _ensure_id_index(self) -> dict[str, str]:
        """
        정규화된 id → blog_id 키. blog_id 자신뿐 아니라, 그 blog_id를 검증한
        클릭 당시 OCR이 읽었던 ocr_id도 함께 인덱싱한다 — 다음에 같은 사람의
        글을 OCR이 비슷하게 잘못 읽어도(l/I/1·O/o/0 혼동 정규화로도 못 잡는
        경우 포함, ocr_id 자체가 그 사람 특유의 OCR 오독 패턴을 담고 있음)
        매칭될 수 있게 한다(2026-07-07 사용자 요청).
        """
        if self._id_index is None:
            self._id_index = {}
            for key, raw in self._data.items():
                blog_id = raw.get("blog_id")
                if blog_id:
                    self._id_index.setdefault(_normalize_id_for_match(blog_id), key)
                ocr_id = raw.get("ocr_id")
                if ocr_id:
                    self._id_index.setdefault(_normalize_id_for_match(ocr_id), key)
        return self._id_index

    def find_by_url_id(self, id_text: str) -> Optional[BloggerEntry]:
        """
        댓글 URL 텍스트에서 OCR로 읽은 blog_id 후보로 캐시를 찾는다.

        이미 클릭으로 검증된 blog_id 또는 그 검증 당시 OCR이 읽었던 ocr_id와
        (l/I/1·O/o/0 혼동을 감안해) 일치하면, 다시 클릭하지 않고 캐시를
        재사용할 수 있다(2026-07-07 사용자 요청).
        """
        if not id_text:
            return None
        target = _normalize_id_for_match(id_text)
        key = self._ensure_id_index().get(target)
        if not key:
            return None
        return self._entry_by_key(key)

    def _entry_by_key(self, key: str) -> Optional[BloggerEntry]:
        raw = self._data.get(key)
        if not raw:
            return None
        try:
            return BloggerEntry(
                blog_id=raw["blog_id"],
                ocr_id=raw.get("ocr_id", ""),
                last_seen=raw.get("last_seen", ""),
            )
        except Exception:
            return None

    def save(self) -> None:
        if self._load_failed:
            # 이번 인스턴스가 기존 파일을 못 읽고 시작했으면, 지금 이대로
            # 저장하는 건 "못 읽은 원래 내용"을 이번에 새로 쌓인(적을 수
            # 있는) 데이터로 덮어써버리는 것과 같다 — 절대 하지 않는다.
            return
        with _lock:
            try:
                tmp_path = self.path.with_name(self.path.name + ".tmp")
                tmp_path.write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                tmp_path.replace(self.path)
            except Exception:
                pass

    def remember(self, url: str, *, ocr_id: Optional[str] = None) -> Optional[BloggerEntry]:
        """
        클릭으로 확인된 정확한 URL을 blog_id로 캐시에 저장한다.

        ocr_id는 이 클릭을 유발한 후보 링크에서 OCR이 읽은 id 텍스트다 —
        실제 blog_id와 다를 수 있지만(OCR 오독), 다음에 같은 사람의 글을
        OCR이 똑같이 잘못 읽었을 때 매칭하는 참고 키로 함께 저장해 둔다.

        clip.naver.com(클립) 도메인은 저장하지 않는다 — 저장 형식이 도메인을
        고정값(m.blog.naver.com)으로 가정하므로, 실제로는 클립인데 캐시에
        남기면 다음부터 blog 도메인으로 잘못 재구성하게 된다(클립은 애초에
        `_ALWAYS_CLICK_MARKERS`로 항상 클릭 대상이라 여기 들어올 일이
        드물지만, 방어적으로 한 번 더 확인).
        """
        parsed = parse_naver_url(url)
        if not parsed:
            return None
        domain, blog_id, _post_id = parsed
        if "blog" not in domain:
            return None
        entry = BloggerEntry(
            blog_id=blog_id,
            ocr_id=ocr_id or "",
            last_seen=datetime.now().isoformat(),
        )
        self._data[blog_id] = entry.to_dict()
        self._id_index = None  # 새 항목이 추가됐으니 id 역인덱스를 다시 만들게 한다
        self.save()
        return entry

    def build_url(self, entry: BloggerEntry, post_id: str) -> str:
        return f"https://{FIXED_DOMAIN}/{entry.blog_id}/{post_id}"
