"""채팅방 레지스트리 — name + 방별 투표 설정."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import List, Optional


DEFAULT_REGISTRY = Path("rooms.json")
_VOTE_MM_DD = re.compile(r"^(\d{1,2})\s*/\s*(\d{1,2})$")

BOARD_TAB_VOTE = "vote"
BOARD_TAB_SCHEDULE = "schedule"
# 서버 room_id. 투표고유번호 11·21·31·51·52·71은 일정 탭, 나머지는 투표 탭.
# rooms.json의 board_tabs를 고치면 이 기본값보다 그 값이 우선한다.
DEFAULT_SCHEDULE_ROOM_IDS = frozenset({4, 5, 6, 2, 13, 9})


def normalize_board_tab(value: object) -> Optional[str]:
    text = str(value or "").strip().lower()
    if text in (BOARD_TAB_SCHEDULE, "일정"):
        return BOARD_TAB_SCHEDULE
    if text in (BOARD_TAB_VOTE, "투표"):
        return BOARD_TAB_VOTE
    return None


class RoomRegistryLoadError(RuntimeError):
    """서버에서 방 목록을 받지 못했고 로컬 rooms.json 캐시도 없을 때."""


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
    - room_ids (공감누락찾기 Naverblog API 연동, 2026-07-10 사용자 요청):
      title_patterns와 같은 순서로, 각 투표 패턴이 대응하는 외부 API의
      room_id. 패턴이 없는 방은 원소 1개짜리로 취급. 값이 있는 패턴만
      추출 완료 후 그 room_id로 URL 목록을 API에 동기화한다(비어 있으면
      해당 패턴은 동기화하지 않음).
    - board_tabs: title_patterns와 같은 순서로 "vote"(투표 탭) 또는
      "schedule"(일정 탭). 비어 있으면 투표 탭. 댓글 수집은 같고, 목록을
      여는 탭만 다르다.
    """

    count: int = 1
    title_patterns: List[str] = field(default_factory=list)
    row_index: int = 0
    target_date: Optional[str] = None
    list_anchor_date: Optional[str] = None
    end_times: List[str] = field(default_factory=list)
    room_ids: List[int] = field(default_factory=list)
    board_tabs: List[str] = field(default_factory=list)

    def room_id_for_index(self, idx: int) -> Optional[int]:
        if 0 <= idx < len(self.room_ids):
            return self.room_ids[idx] or None
        return None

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

    def board_tab_for_index(self, idx: int) -> str:
        """이 패턴을 일정 탭에서 찾을지 투표 탭에서 찾을지. 기본은 투표 탭."""
        if 0 <= idx < len(self.board_tabs):
            tab = normalize_board_tab(self.board_tabs[idx])
            if tab:
                return tab
        return BOARD_TAB_VOTE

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
        if self.room_ids:
            out["room_ids"] = list(self.room_ids)
        if self.board_tabs:
            out["board_tabs"] = list(self.board_tabs)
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
        room_ids = data.get("room_ids")
        if room_ids is None:
            room_ids = []
        elif isinstance(room_ids, (int, str)):
            room_ids = [room_ids]
        room_ids = [int(r) for r in room_ids if str(r).strip()]
        board_tabs = data.get("board_tabs") or []
        if isinstance(board_tabs, str):
            board_tabs = [board_tabs] if board_tabs.strip() else []
        board_tabs = [normalize_board_tab(raw) or BOARD_TAB_VOTE for raw in board_tabs]
        if not data.get("board_tabs") and room_ids:
            board_tabs = [
                BOARD_TAB_SCHEDULE if rid in DEFAULT_SCHEDULE_ROOM_IDS else BOARD_TAB_VOTE
                for rid in room_ids
            ]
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
            room_ids=room_ids,
            board_tabs=board_tabs,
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
    seq: Optional[int] = None
    # DB room_name. 카카오톡 방 제목이 아니라 관리 라벨이고,
    # "짧은저녁 18~21~23"처럼 시작~종료~공감방문마감이 붙어 있다.
    label: Optional[str] = None

    def to_dict(self) -> dict:
        out: dict = {
            "name": self.name,
            "votes": self.votes.to_dict(),
        }
        if self.seq is not None:
            out["seq"] = self.seq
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
        if self.label:
            out["label"] = self.label
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "RoomRecord":
        seq = data.get("seq")
        label = str(data.get("label") or "").strip() or None
        return cls(
            name=data["name"],
            votes=VoteSettings.from_dict(data.get("votes")),
            verified=bool(data.get("verified", False)),
            matched_label=data.get("matched_label"),
            method=data.get("method"),
            last_found_at=data.get("last_found_at") or data.get("last_opened_at"),
            chat_id=data.get("chat_id"),
            seq=int(seq) if seq is not None else None,
            label=label,
        )


_CLOCK = r"(\d{1,2})(?::(\d{2}))?"
_SCHEDULE_TRIPLE = re.compile(rf"{_CLOCK}\s*~\s*{_CLOCK}\s*~\s*{_CLOCK}")
_SCHEDULE_PAIR = re.compile(rf"{_CLOCK}\s*~\s*{_CLOCK}")


@dataclass(frozen=True)
class RoomScheduleWindow:
    """DB 방 이름에 적힌 하루 일정. 시작 전에는 투표 목록이 없다."""

    start: time
    end: time
    visit_deadline: Optional[time] = None


def _clock(hour: str, minute: Optional[str]) -> time:
    hh = int(hour)
    mm = int(minute or 0)
    if hh == 24 and mm == 0:
        return time(23, 59)
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"시각이 아님: {hour}:{minute}")
    return time(hh, mm)


def parse_room_schedule(text: str) -> List[RoomScheduleWindow]:
    """
    DB `room_name`에 붙은 시간.

    `18~21~23`은 18시 시작, 21시 투표 종료, 23시 공감방문 마감이다.
    `00~15 15~22`, `06~21, 21~23:55`처럼 가운데 시각이 이어진 두 쌍도
    같은 세 시각으로 읽는다. 시작 시각 전에는 목록이 생기지 않는다.
    """
    if not text:
        return []
    windows: List[RoomScheduleWindow] = []
    covered: List[tuple[int, int]] = []
    for match in _SCHEDULE_TRIPLE.finditer(text):
        try:
            windows.append(
                RoomScheduleWindow(
                    start=_clock(match.group(1), match.group(2)),
                    end=_clock(match.group(3), match.group(4)),
                    visit_deadline=_clock(match.group(5), match.group(6)),
                )
            )
        except ValueError:
            continue
        covered.append((match.start(), match.end()))

    pairs: List[tuple[time, time]] = []
    for match in _SCHEDULE_PAIR.finditer(text):
        if any(start <= match.start() < end for start, end in covered):
            continue
        try:
            pairs.append(
                (_clock(match.group(1), match.group(2)), _clock(match.group(3), match.group(4)))
            )
        except ValueError:
            continue

    index = 0
    while index < len(pairs):
        start, end = pairs[index]
        if index + 1 < len(pairs) and pairs[index + 1][0] == end:
            windows.append(
                RoomScheduleWindow(
                    start=start, end=end, visit_deadline=pairs[index + 1][1]
                )
            )
            index += 2
            continue
        windows.append(RoomScheduleWindow(start=start, end=end))
        index += 1
    return windows


def schedule_windows_for_room(room: RoomRecord) -> List[RoomScheduleWindow]:
    """라벨(DB room_name)을 먼저 보고, 시간이 없으면 카카오톡 방 이름을 본다."""
    found = parse_room_schedule(room.label or "")
    if found:
        return found
    return parse_room_schedule(room.name or "")


def vote_list_starts_at(
    room: RoomRecord, *, now: Optional[datetime] = None
) -> Optional[time]:
    """
    오늘 일정 중 이미 시작된 창이 하나도 없으면 가장 이른 시작 시각.
    그 시각 전에는 채팅창을 열지 않는다. 시간이 없거나 이미 시작됐으면 None.
    """
    windows = schedule_windows_for_room(room)
    if not windows:
        return None
    now = now or datetime.now()
    now_t = now.time().replace(microsecond=0)
    if any(now_t >= window.start for window in windows):
        return None
    return min(window.start for window in windows)


def _saved_board_tabs_by_room_id(saved: Optional[dict]) -> dict[int, str]:
    """이전에 저장해 둔 rooms.json에서 room_id별 탭 선택을 읽는다."""
    found: dict[int, str] = {}
    if not saved:
        return found
    for room in saved.get("rooms") or []:
        votes = room.get("votes") or {}
        room_ids = votes.get("room_ids") or []
        tabs = votes.get("board_tabs") or []
        for idx, room_id in enumerate(room_ids):
            if idx >= len(tabs):
                continue
            tab = normalize_board_tab(tabs[idx])
            if tab and str(room_id).strip():
                found[int(room_id)] = tab
    return found


def apply_board_tabs(payload: dict, saved: Optional[dict] = None) -> dict:
    """
    패턴마다 일정/투표 탭을 붙인다.

    이미 rooms.json에 적어 둔 값이 있으면 그걸 유지하고, 없는 room_id만
    기본값(일정: 1·2·3포, 달달, 하트 / 투표: 2분방, 짧은저녁)을 쓴다.
    서버 갱신이 파일을 다시 써도 사용자가 고친 탭은 남는다.
    """
    saved_tabs = _saved_board_tabs_by_room_id(saved)
    for room in payload.get("rooms") or []:
        votes = room.setdefault("votes", {})
        patterns = list(votes.get("title_patterns") or [])
        room_ids = [int(r) for r in (votes.get("room_ids") or []) if str(r).strip()]
        count = len(patterns) or len(room_ids) or 1
        tabs: List[str] = []
        for idx in range(count):
            room_id = room_ids[idx] if idx < len(room_ids) else None
            if room_id is not None and room_id in saved_tabs:
                tabs.append(saved_tabs[room_id])
            elif room_id is not None and room_id in DEFAULT_SCHEDULE_ROOM_IDS:
                tabs.append(BOARD_TAB_SCHEDULE)
            else:
                tabs.append(BOARD_TAB_VOTE)
        votes["board_tabs"] = tabs
    return payload


def _group_api_rooms(rows: List[dict]) -> dict:
    """
    서버 `get_chat_rooms` 응답(행 하나 = 방 하나의 투표 패턴 하나, 예:
    room_id 10/11/12가 같은 카카오톡 방의 패턴 1/2/3)을 `rooms.json`과 같은
    구조로 묶는다. `kakao_room_name`이 같은 행들을 하나의 방으로 모아
    title_patterns/end_times/room_ids를 순서대로 쌓는다.

    end_times는 모든 패턴에 값이 있을 때만 싣는다 — 일부만 비어 있으면
    `VoteSettings.from_dict`가 빈 문자열을 걸러내면서 title_patterns와
    인덱스가 어긋나 버리므로(예: 3개 중 2번째만 비면 end_times가 2개로
    줄어 3번째 패턴의 값으로 오인식됨), 차라리 이 방 전체를 "종료시간
    없음"으로 두는 쪽이 안전하다.

    `seq`(2026-07-13 사용자 요청 — "--roomlist 순서를 DB room_name/
    created_at 순서로 보이게, rooms.json에 room_name 가나다순 seq를 넣어서
    사용")는 DB의 내부 라벨(`room_name`, 예: "① 1포방", "④ 2분방①/②/③")을
    가나다순(=코드포인트 순, ①②③...ⓞ가 자연스럽게 그 순서로 정렬됨)으로
    매긴 번호다 — 카카오톡 실제 방 이름(`kakao_room_name`)이 아니라 이
    내부 라벨 기준인 이유는, 관리자가 이미 ①②③...로 방을 원하는 순서로
    정렬해뒀기 때문(가나다순 자체가 목적이 아니라 그 라벨의 의도된 순서를
    그대로 따라가는 수단). 패턴이 여러 개(같은 kakao_room_name에 room_id
    여러 개)인 방은 그중 room_id가 가장 작은 행의 room_name을 대표로 쓴다.
    """
    grouped: "dict[str, dict]" = {}
    for row in rows:
        kakao_name = str(row.get("kakao_room_name") or "").strip()
        if not kakao_name:
            continue  # 서버에 아직 kakao_room_name이 안 채워진 행은 건너뜀
        bucket = grouped.setdefault(
            kakao_name,
            {"title_patterns": [], "end_times": [], "room_ids": [], "sort_room_name": None, "sort_room_id": None},
        )
        pattern = row.get("title_pattern")
        if pattern:
            bucket["title_patterns"].append(str(pattern))
        bucket["end_times"].append(str(row.get("end_time") or ""))
        room_id = row.get("room_id")
        if room_id is not None and str(room_id).strip():
            room_id = int(room_id)
            bucket["room_ids"].append(room_id)
            if bucket["sort_room_id"] is None or room_id < bucket["sort_room_id"]:
                bucket["sort_room_id"] = room_id
                bucket["sort_room_name"] = str(row.get("room_name") or "")

    rooms_out = []
    for name, bucket in grouped.items():
        votes: dict = {"target_date": "today"}
        if bucket["title_patterns"]:
            votes["count"] = len(bucket["title_patterns"])
            votes["title_patterns"] = bucket["title_patterns"]
        if bucket["end_times"] and all(bucket["end_times"]):
            votes["end_times"] = bucket["end_times"]
        if bucket["room_ids"]:
            votes["room_ids"] = bucket["room_ids"]
        room_out = {
            "name": name,
            "votes": votes,
            "_sort_room_name": bucket["sort_room_name"] or name,
        }
        label = (bucket["sort_room_name"] or "").strip()
        if label:
            room_out["label"] = label
        rooms_out.append(room_out)

    rooms_out.sort(key=lambda r: r["_sort_room_name"])
    for seq, room in enumerate(rooms_out, start=1):
        room["seq"] = seq
        del room["_sort_room_name"]
    return {"rooms": rooms_out}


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

    @classmethod
    def load_authorized(cls, path: Path = DEFAULT_REGISTRY) -> "RoomRegistry":
        """
        방 목록·투표 설정을 로컬 파일 대신 서버(공감누락찾기 API)에서 계정
        권한에 따라 받아온다(2026-07-13 사용자 요청). 성공하면 그 결과를
        `path`에 rooms.json과 같은 구조로 저장해 캐시로 남기고, API 호출이
        실패하면(네트워크 오류 등 — 실사용자 실측으로 DNS 실패 확인된 바
        있음) 경고만 남기고 이 캐시 파일로 폴백한다. 캐시조차 없으면 빈
        레지스트리로 시작한다(추출할 방이 없다는 뜻이라 뒷단에서 자연히
        안내됨) — API 실패로 스크립트 전체가 죽는 것보다 낫다.
        """
        import sys

        import time

        from kakaotalk_rpa.naverblog_api import fetch_authorized_rooms

        api_ok = False
        last_exc: Optional[BaseException] = None
        saved_payload: Optional[dict] = None
        if path.exists():
            try:
                saved_payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                saved_payload = None
        for attempt in range(3):
            try:
                rows = fetch_authorized_rooms()
                payload = apply_board_tabs(_group_api_rooms(rows), saved_payload)
                path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(
                    f"[안내] 방 목록을 서버에서 갱신했습니다 → {path} "
                    f"({len(payload['rooms'])}개 방)"
                )
                api_ok = True
                break
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(2)
                    continue
                print(
                    f"[경고] 방 목록을 서버에서 받아오지 못했습니다({exc}) — "
                    f"마지막으로 캐시해둔 목록으로 계속 진행합니다({path}).",
                    file=sys.stderr,
                )

        if not api_ok and not path.exists():
            msg = (
                f"방 목록을 서버에서 받지 못했고, 로컬 캐시({path})도 없습니다. "
                "네트워크·config.yaml의 admin_id를 확인한 뒤 다시 실행하세요."
            )
            if last_exc is not None:
                raise RoomRegistryLoadError(msg) from last_exc
            raise RoomRegistryLoadError(msg)
        return cls.load(path)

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
        room.last_found_at = datetime.now().isoformat()
        return room
