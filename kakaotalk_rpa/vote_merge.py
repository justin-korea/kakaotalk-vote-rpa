"""자동/수동 모드가 공유하는 "이전 결과와 이어서 합치기" 로직.

`vote_extractor.py`(수동 모드 루프)와 `chat_harvest.py`(자동 모드
`extract_vote_urls_for_room`) 양쪽에서 다 써야 하는데, `vote_extractor.py`가
이미 `chat_harvest.py`를 임포트하고 있어(순환 임포트 방지) 별도 모듈로 뺐다
(2026-07-10 — 자동 모드도 수동 모드와 같은 방식으로 "투표완료가 아니면
이어서 추출"하게 만들면서 필요해짐).
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional


def _is_after_end_time(end_time: str, *, now: Optional[datetime] = None) -> bool:
    """
    투표 카드별 종료시간("HH:MM", 오늘 날짜 기준)이 이미 지났는지 확인
    (2026-07-07 사용자 요청 — 수동 모드 중간 추출용).

    형식이 이상하면(파싱 실패) 과탐(아직 안 끝났다고 오판)보다 "아직
    안 지남"으로 보수적으로 처리해 계속 추출을 시도하게 한다.
    """
    now = now or datetime.now()
    try:
        hh, mm = end_time.strip().split(":")
        end_dt = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    except Exception:
        return False
    return now >= end_dt


from kakaotalk_rpa.naver_clip_url import merge_url_lists


def _merge_urls(prior_urls: List[str], new_urls: List[str]) -> List[str]:
    """이전 URL + 신규 URL — 클립/숏츠는 seedMediaId 기준 병합."""
    return merge_url_lists(prior_urls, new_urls)


def _find_prior_vote(
    prior_votes: List[dict], *, pattern: Optional[str], vote_title: str
) -> Optional[dict]:
    """
    저장된 투표(vote) 중 지금 처리 중인 패턴에 해당하는 걸 찾는다.

    자동 모드는 화면에서 실제로 읽은 제목(예: "07/10 금요일 공감&투표")을
    `vote_title`로 쓰고, 수동 모드는 방이름 기반 합성 제목(예: "방이름
    (수동)")을 쓴다 — 같은 투표라도 어느 모드로 추출했는지에 따라
    `vote_title` 문자열이 완전히 달라, 문자열만으로 매칭하면 다른 모드로
    이어서 추출할 때 기존 데이터를 못 찾아 통째로 새로 시작해버린다(기존
    데이터 유실, 2026-07-10 사용자 실측 — "자동모드로 1번방을 취합한 후에
    수동으로 다시 1번 방을 했더니 기존 추출정보가 다 지워졌어"). 두 모드가
    공통으로 아는 rooms.json의 title_pattern 문구를 각 vote에 저장해뒀다가
    (`title_pattern` 필드) 그걸로 먼저 매칭하고, 그 필드가 없는(이 수정
    이전에 저장된) 예전 데이터만 vote_title 문자열로 폴백한다.
    """
    if pattern:
        for v in prior_votes:
            if v.get("title_pattern") == pattern:
                return v
    for v in prior_votes:
        if v.get("vote_title") == vote_title:
            return v
    return None


def resume_start_seq(prior_vote: Optional[dict], prior_urls: List[str]) -> int:
    """
    이어서 추출을 시작할 댓글 순번.

    예전엔 "이미 받은 URL 개수 + 1"만 썼는데, 댓글 하나에 링크가 둘씩 달리는
    방에서는 URL 개수가 실제 마지막 순번보다 커져, 그 사이 순번의 새 댓글을
    "이미 받은 구간"으로 보고 건너뛸 수 있다. 지난 실행에서 실제로 읽은 최대
    순번(`max_seq_seen`)이 저장돼 있으면 그 다음 번호와 비교해 **더 작은 쪽**을
    쓴다 — 시작점이 낮으면 이미 받은 댓글을 조금 더 읽을 뿐(중복은 합칠 때
    걸러짐) 놓치는 것은 없다. 순번으로 잘못 읽힌 큰 숫자가 저장돼 있어도
    URL 개수 기준보다 뒤로 밀리지 않는다.
    """
    by_count = len(prior_urls) + 1
    max_seq = (prior_vote or {}).get("max_seq_seen")
    if isinstance(max_seq, int) and max_seq > 0:
        return min(by_count, max_seq + 1)
    return by_count


def merged_max_seq(
    prior_vote: Optional[dict], load_info: Optional[dict], *, accumulate: bool
) -> Optional[int]:
    """이번에 읽은 최대 순번(이어서 추출이면 이전 값과 합쳐서). 모르면 None."""
    seq_range = (load_info or {}).get("seq_range")
    values = [seq_range[1]] if seq_range else []
    if accumulate:
        values.append((prior_vote or {}).get("max_seq_seen"))
    values = [v for v in values if isinstance(v, int) and v > 0]
    return max(values) if values else None
