"""사용자가 보유한 (블로그 id → 닉네임) 참고용 매핑.

`blogger_cache.json`(클릭 검증용 캐시)과는 별개다 — 이건 매칭 로직에 쓰이지
않고, 최종 결과 txt 파일에 사람이 알아보기 쉬운 닉네임을 붙여 검수를 돕기
위한 용도다(2026-07-07 사용자 요청 — 본인이 보유한 id-닉네임 조합 데이터를
프로그램에도 제공하겠다고 함).

형식: `{"blog_id": "닉네임", ...}` 단순 평면 딕셔너리. 파일이 없으면
조용히 건너뛴다(선택 사항 — 없어도 나머지 기능에 영향 없음).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

DEFAULT_PATH = Path("id_nickname_map.json")


class IdNicknameMap:
    def __init__(self, path: Path = DEFAULT_PATH):
        self._data: dict[str, str] = {}
        if path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                self._data = {}

    def get(self, blog_id: str) -> Optional[str]:
        return self._data.get(blog_id)
