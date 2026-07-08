"""채팅방 레지스트리 — name + 방별 투표 설정."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional


DEFAULT_REGISTRY = Path("rooms.json")
_VOTE_MM_DD = re.compile(r"^(\d{1,2})\s*/\s*(\d{1,2})$")
_TARGET_TODAY = frozenset({"today", "오늘", "today()"})


def _parse_mm_dd(text: str, *, today: Optional[date] = None) -> Optional[date]:
    today = today or date.today()
    m = _VOTE_MM_DD.match((text or "").strip())
    if not m:
        return None
    month, day = int(m.group(1)), int(m.group(2))
    year = today.year
    try:
        d = date(year, month, day)
    except ValueError:
        return None
    if (d - today).days > 60:
        try:
            d = date(year - 1, month, day)
        except ValueError:
            return None
    return d


def infer_vote_list_top_date(*, today: Optional[date] = None) -> date:
    """투표 목록 맨 위 행 날짜 추정 (포방: 보통 내일 일정 투표가 최상단)."""
    today = today or date.today()
    return today + timedelta(days=1)


@dataclass
class VoteSettings:
    """방별 투표창 설정.

    - title_patterns 비어 있으면: 최근 투표 1개만
    - title_patterns 있으면: 패턴 매칭 투표 중 최근 count개
    - row_index (Windows): 목록 텍스트 미노출 시 N번째 행 클릭 (0=맨 위)
    - target_date (Windows): "07/06" 또는 "today"/"오늘" — 맨 위 날짜 대비 행 자동 계산
    - list_anchor_date (Windows): 맨 위 투표 날짜 수동 지정 (미지정 시 내일 날짜 추정)
    - end_times (수동 모드, 2026-07-07 사용자 요청): title_patterns와 같은 순서로
      투표 카드별 종료시간("HH:MM", 24시간제, 오늘 날짜 기준). 종료시간 전에는
      몇 번 다시 추출해도 "완료"로 스킵하지 않고 이전 결과에 새로 찾은 URL만
      이어붙인다 — 종료시간이 지난 뒤 추출을 완료하면 그때부터 "투표완료"로
      기록하고 그 다음부터는 건너뛴다. 비워두면(기존 방식) 기존과 동일하게
      한 번 성공하면 바로 완료로 취급한다.
    """

    count: int = 1
    title_patterns: List[str] = field(default_factory=list)
    row_index: int = 0
    target_date: Optional[str] = None
    list_anchor_date: Optional[str] = None
    end_times: List[str] = field(default_factory=list)

    def effective_count(self) -> int:
        if not self.title_patterns:
            return 1
        return max(1, int(self.count or 1))

    def _resolved_target_date(self, *, today: Optional[date] = None) -> Optional[date]:
        today = today or date.today()
        if self.target_date:
            raw = self.target_date.strip().lower()
            if raw in _TARGET_TODAY:
                return today
            return _parse_mm_dd(self.target_date, today=today)
        for p in self.title_patterns:
            if _VOTE_MM_DD.match(p.strip()):
                return _parse_mm_dd(p, today=today)
        return None

    def effective_row_index(self, *, today: Optional[date] = None) -> int:
        target = self._resolved_target_date(today=today)
        if target is not None:
            anchor_raw = self.list_anchor_date
            anchor = _parse_mm_dd(anchor_raw, today=today) if anchor_raw else None
            if anchor is None:
                anchor = infer_vote_list_top_date(today=today)
            return max(0, (anchor - target).days)
        return max(0, int(self.row_index or 0))

    def target_date_labels(self, *, today: Optional[date] = None) -> tuple[str, ...]:
        """제목 문자열 매칭용 MM/DD 라벨."""
        target = self._resolved_target_date(today=today)
        if target is None:
            return ()
        return (f"{target.month:02d}/{target.day:02d}", f"{target.month}/{target.day}")

    def to_dict(self) -> dict:
        out = {
            "count": self.effective_count(),
            "title_patterns": list(self.title_patterns),
        }
        if self.row_index:
            out["row_index"] = max(0, int(self.row_index))
        if self.target_date:
            out["target_date"] = self.target_date
        if self.list_anchor_date:
            out["list_anchor_date"] = self.list_anchor_date
        if self.end_times:
            out["end_times"] = list(self.end_times)
        return out

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "VoteSettings":
        if not data:
            return cls(count=1, title_patterns=[])
        patterns = data.get("title_patterns") or []
        if isinstance(patterns, str):
            patterns = [patterns] if patterns.strip() else []
        patterns = [str(p).strip() for p in patterns if str(p).strip()]
        count = int(data.get("count") or 1)
        row_index = int(data.get("row_index") or 0)
        target_date = data.get("target_date")
        list_anchor_date = data.get("list_anchor_date")
        end_times = data.get("end_times") or []
        if isinstance(end_times, str):
            end_times = [end_times] if end_times.strip() else []
        end_times = [str(t).strip() for t in end_times if str(t).strip()]
        if target_date:
            target_date = str(target_date).strip() or None
        if list_anchor_date:
            list_anchor_date = str(list_anchor_date).strip() or None
        if not patterns:
            count = 1
        return cls(
            count=max(1, count),
            title_patterns=patterns,
            row_index=max(0, row_index),
            target_date=target_date,
            list_anchor_date=list_anchor_date,
            end_times=end_times,
        )


@dataclass
class RoomRecord:
    name: str
    votes: VoteSettings = field(default_factory=VoteSettings)
    verified: bool = False
    matched_label: Optional[str] = None
    method: Optional[str] = None
    last_found_at: Optional[str] = None
    chat_id: Optional[str] = None

    def to_dict(self) -> dict:
        out: dict = {
            "name": self.name,
            "votes": self.votes.to_dict(),
        }
        if self.verified:
            out["verified"] = True
        if self.matched_label:
            out["matched_label"] = self.matched_label
        if self.method:
            out["method"] = self.method
        if self.last_found_at:
            out["last_found_at"] = self.last_found_at
        if self.chat_id:
            out["chat_id"] = self.chat_id
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "RoomRecord":
        return cls(
            name=data["name"],
            votes=VoteSettings.from_dict(data.get("votes")),
            verified=bool(data.get("verified", False)),
            matched_label=data.get("matched_label"),
            method=data.get("method"),
            last_found_at=data.get("last_found_at") or data.get("last_opened_at"),
            chat_id=data.get("chat_id"),
        )


@dataclass
class RoomRegistry:
    rooms: List[RoomRecord] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path = DEFAULT_REGISTRY) -> "RoomRegistry":
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data.get("rooms"), list):
            rooms = [RoomRecord.from_dict(item) for item in data["rooms"]]
        else:
            rooms = []
        return cls(rooms=rooms)

    def save(self, path: Path = DEFAULT_REGISTRY) -> None:
        payload = {"rooms": [room.to_dict() for room in self.rooms]}
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_by_name(self, name: str) -> Optional[RoomRecord]:
        for room in self.rooms:
            if room.name == name or name in room.name:
                return room
        return None

    def update_after_find(
        self,
        name: str,
        *,
        matched_label: str,
        method: Optional[str] = None,
        chat_id: Optional[str] = None,
        verified: bool = True,
    ) -> RoomRecord:
        room = self.get_by_name(name)
        if not room:
            raise KeyError(f"등록되지 않은 방: {name}")
        room.matched_label = matched_label
        room.method = method
        if chat_id:
            room.chat_id = str(chat_id)
        room.verified = verified
        room.last_found_at = datetime.now(timezone.utc).isoformat()
        return room
