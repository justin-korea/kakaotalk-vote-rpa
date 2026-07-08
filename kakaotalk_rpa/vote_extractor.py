"""rooms.json 방 순차 진입 → 투표 URL 추출."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, List, Optional

import yaml

from kakaotalk_rpa.ax import find_kakaotalk_pid
from kakaotalk_rpa.chat_harvest import extract_vote_urls_for_room, focus_main_chat_list
from kakaotalk_rpa.platform import current_platform
from kakaotalk_rpa.room_registry import RoomRecord, VoteSettings


@dataclass
class VoteConfig:
    chat_scroll_rounds: int = 18
    vote_scroll_rounds: int = 20
    room_pause_sec: float = 1.5

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "VoteConfig":
        if path is None or not path.exists():
            return cls()
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        comments = data.get("comments") or {}
        return cls(
            chat_scroll_rounds=int(comments.get("chat_scroll_rounds", 18)),
            vote_scroll_rounds=int(comments.get("vote_scroll_rounds", 20)),
            room_pause_sec=float(comments.get("room_pause_sec", 1.5)),
        )


@dataclass
class RoomExtractResult:
    name: str
    status: str
    method: str
    url_count: int
    votes: List[dict] = field(default_factory=list)
    steps: List[str] = field(default_factory=list)
    error: Optional[str] = None
    scope: Optional[str] = None
    window_title: Optional[str] = None
    title_patterns: List[str] = field(default_factory=list)
    votes_requested: int = 0
    votes_succeeded: int = 0

    def to_dict(self) -> dict:
        out = {
            "name": self.name,
            "status": self.status,
            "method": self.method,
            "url_count": self.url_count,
            "votes": self.votes,
            "title_patterns": self.title_patterns,
            "votes_requested": self.votes_requested,
            "votes_succeeded": self.votes_succeeded,
        }
        if self.scope:
            out["scope"] = self.scope
        if self.window_title:
            out["window_title"] = self.window_title
        if self.steps:
            out["steps"] = self.steps
        if self.error:
            out["error"] = self.error
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "RoomExtractResult":
        """이전 실행에서 저장된 결과를 복원 (재개 실행 시 이미 끝난 방 재사용)."""
        return cls(
            name=data.get("name", ""),
            status=data.get("status", "error"),
            method=data.get("method", "none"),
            url_count=int(data.get("url_count", 0)),
            votes=data.get("votes") or [],
            steps=data.get("steps") or [],
            error=data.get("error"),
            scope=data.get("scope"),
            window_title=data.get("window_title"),
            title_patterns=data.get("title_patterns") or [],
            votes_requested=int(data.get("votes_requested", 0)),
            votes_succeeded=int(data.get("votes_succeeded", 0)),
        )


def extract_room(room: RoomRecord, pid: int, config: VoteConfig) -> RoomExtractResult:
    print(f"\n=== {room.name} ===")
    settings = room.votes
    if settings.title_patterns:
        print(
            f"[vote] 설정: count={settings.effective_count()}, "
            f"patterns={settings.title_patterns}"
        )
    else:
        print("[vote] 설정: title_patterns 미지정 → 최근 1개")

    try:
        data = extract_vote_urls_for_room(
            pid,
            room.name,
            vote_settings=settings,
            chat_scroll_rounds=config.chat_scroll_rounds,
            vote_scroll_rounds=config.vote_scroll_rounds,
        )
    except Exception as exc:
        print(f"[vote] 오류: {exc}")
        return RoomExtractResult(
            name=room.name,
            status="error",
            method="none",
            url_count=0,
            votes=[],
            error=str(exc),
            title_patterns=list(settings.title_patterns),
        )

    # steps 는 extract 과정에서 [단계] OK/FAIL | 방식 | ... 로 이미 출력됨
    for vote in data.get("votes", []):
        print(f"[vote] ▸ {vote.get('vote_title')}")
        print(
            f"[vote]   URL {vote.get('url_count', 0)}개 "
            f"(이전댓글 {vote.get('prev_comment_clicks', 0)}회, "
            f"min_seq={vote.get('min_seq_seen')})"
        )
    if data.get("error"):
        print(f"[vote] 오류: {data['error']}")

    votes_requested = int(data.get("votes_requested", 0))
    votes_succeeded = int(data.get("votes_succeeded", 0))
    if votes_requested and votes_succeeded < votes_requested:
        print(f"[vote] 부분 성공: {votes_succeeded}/{votes_requested}개만 URL 확보")

    return RoomExtractResult(
        name=room.name,
        status=data.get("status", "error"),
        method=data.get("method", "none"),
        url_count=int(data.get("url_count", 0)),
        votes=data.get("votes", []),
        steps=data.get("steps", []),
        error=data.get("error"),
        scope=data.get("scope"),
        window_title=data.get("window_title"),
        title_patterns=list(settings.title_patterns),
        votes_requested=votes_requested,
        votes_succeeded=votes_succeeded,
    )


def extract_all_rooms(
    rooms: List[RoomRecord],
    *,
    config: Optional[VoteConfig] = None,
    config_path: Optional[Path] = None,
) -> List[RoomExtractResult]:
    cfg = config or VoteConfig.load(config_path)
    pid = find_kakaotalk_pid()
    print(f"[platform] {current_platform()}")
    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import prepare_kakaotalk_window

        rect = prepare_kakaotalk_window(pid)
        print(f"[win] 창 배치: 우측 1/3 · 세로 최대 rect={rect}")
    results: List[RoomExtractResult] = []
    for room in rooms:
        focus_main_chat_list(pid)
        results.append(extract_room(room, pid, cfg))
        time.sleep(cfg.room_pause_sec)
    return results


def _room_progress_key(name: str, title_patterns: List[str]) -> tuple[str, tuple[str, ...]]:
    """
    (방 이름, 투표 패턴) 조합을 재개 판단 키로 쓴다.

    rooms.json에는 **같은 방 이름이 title_patterns만 다르게 여러 번** 등록될 수
    있다(예: "네이버클립..." 방이 참여1/참여2/참여3 패턴으로 4번 등록된 사례를
    2026-07-06 실측 확인) — 방 이름만으로 완료 여부를 판단하면 같은 방의 다른
    투표(패턴)를 실수로 건너뛰게 된다. 완전히 동일한 (이름+패턴) 중복 등록은
    의도적으로 같은 결과로 취급해 건너뛴다.
    """
    return name, tuple(sorted(title_patterns or ()))


def load_prior_room_results(
    output_path: Optional[Path],
) -> dict[tuple[str, tuple[str, ...]], dict]:
    """
    이전 실행에서 저장된 결과 파일을 읽어 (방 이름, 투표 패턴) → 결과(dict)
    매핑을 만든다. 파일이 없거나 읽기 실패하면 빈 dict (처음부터 시작).
    """
    if not output_path or not output_path.exists():
        return {}
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[tuple[str, tuple[str, ...]], dict] = {}
    for room in data.get("rooms") or []:
        name = room.get("name")
        if not name:
            continue
        key = _room_progress_key(name, room.get("title_patterns") or [])
        out[key] = room
    return out


def _room_is_done(prior: Optional[dict], *, today: Optional[str] = None) -> bool:
    """
    이 방이 **오늘** 이미 성공적으로 끝났는지(URL 1개 이상 확보).

    투표는 매일 새로 열리지만 title_patterns(예: "공감&투표")는 날짜와
    무관하게 고정이라, (방이름, 패턴)만 같으면 무조건 "완료"로 보면 어제
    끝낸 결과가 오늘도 계속 완료된 것으로 남아 오늘 치 투표를 건너뛰게
    된다(2026-07-06 사용자 지적 — 실측: 어제 완료한 방 2개가 오늘 실행에서도
    스킵됨). `votes[].date`(추출 시 제목의 MM/DD로 계산해 저장됨)에 오늘
    날짜가 하나라도 있어야 "오늘 완료"로 인정한다.
    """
    if not prior or prior.get("status") != "ok" or int(prior.get("url_count") or 0) <= 0:
        return False
    today = today or date.today().isoformat()
    votes = prior.get("votes") or []
    if not votes:
        return False
    return any(v.get("date") == today for v in votes)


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


def _merge_urls(prior_urls: List[str], new_urls: List[str]) -> List[str]:
    """이전에 이미 찾은 URL 뒤에, 이번에 새로 찾은 것 중 중복 아닌 것만 이어붙인다."""
    seen: set = set()
    combined: List[str] = []
    for u in list(prior_urls) + list(new_urls):
        key = u.lower()
        if key in seen:
            continue
        seen.add(key)
        combined.append(u)
    return combined


def extract_all_rooms_resumable(
    rooms: List[RoomRecord],
    *,
    config: Optional[VoteConfig] = None,
    config_path: Optional[Path] = None,
    output_path: Optional[Path] = None,
    force: bool = False,
    on_progress: Optional[Callable[[List[RoomExtractResult]], None]] = None,
) -> List[RoomExtractResult]:
    """
    방 목록을 순서대로 추출하되, 중간에 멈췄다가 다시 실행해도 이미 성공한
    방은 다시 열지 않고 건너뛴 뒤 이어서 진행한다(2026-07-06, 사용자 요청).

    - output_path에 이전 실행 결과가 있으면 그걸 불러와, 이미 status="ok"이고
      URL이 1개 이상 있던 방은 재사용(스킵)한다. force=True면 전부 새로 한다.
    - 방 하나가 끝날 때마다 on_progress(현재까지의 전체 결과)를 호출한다 —
      호출부(extract_votes.py)가 그때그때 파일에 저장해, 실행이 중간에
      멈춰도 이미 끝난 방의 결과는 사라지지 않는다.
    """
    cfg = config or VoteConfig.load(config_path)
    prior_by_key = {} if force else load_prior_room_results(output_path)
    today = date.today().isoformat()

    pid = find_kakaotalk_pid()
    print(f"[platform] {current_platform()}")
    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import prepare_kakaotalk_window

        rect = prepare_kakaotalk_window(pid)
        print(f"[win] 창 배치: 우측 1/3 · 세로 최대 rect={rect}")

    results: List[RoomExtractResult] = []
    for room in rooms:
        key = _room_progress_key(room.name, room.votes.title_patterns)
        prior = prior_by_key.get(key)
        if _room_is_done(prior, today=today):
            print(
                f"\n=== {room.name} (patterns={list(key[1])}) === "
                f"[스킵 — 이미 완료됨, URL {prior.get('url_count')}개]"
            )
            results.append(RoomExtractResult.from_dict(prior))
            if on_progress:
                on_progress(results)
            continue

        try:
            focus_main_chat_list(pid)
        except Exception as exc:
            # 카카오톡이 실행 도중 재시작되면(2026-07-06 실측: 크래시 후 재시작)
            # 이전에 잡아둔 pid가 무효해진다. 한 번 재탐색해서 이어서 진행하고,
            # 그래도 안 되면 이 방만 실패로 기록하고 나머지 방은 계속 처리한다
            # — 방 하나 문제로 전체가 멈춰 이후 방 진행 상황을 못 남기면 안 된다.
            print(f"[경고] 카카오톡 연결 끊김({exc}) — pid 재탐색 시도")
            try:
                pid = find_kakaotalk_pid()
                if current_platform() == "win":
                    from kakaotalk_rpa.platform.win.win32_ui import (
                        prepare_kakaotalk_window,
                    )

                    prepare_kakaotalk_window(pid)
                focus_main_chat_list(pid)
            except Exception as exc2:
                # pid 재탐색도 실패하면 카카오톡 프로세스 자체가 죽었을
                # 가능성이 높다 — Windows에서는 강제 종료 후 재실행을
                # 시도한다(2026-07-07 사용자 요청). 재시작도 실패하면 이
                # 방만 실패로 기록하고 나머지 방은 계속 처리한다.
                restarted = False
                if current_platform() == "win":
                    from kakaotalk_rpa.ax import restart_kakaotalk

                    if restart_kakaotalk is not None:
                        print(f"[경고] pid 재탐색 실패({exc2}) — 카카오톡 자동 재시작 시도")
                        try:
                            pid = restart_kakaotalk()
                            from kakaotalk_rpa.platform.win.win32_ui import (
                                prepare_kakaotalk_window,
                            )

                            prepare_kakaotalk_window(pid)
                            focus_main_chat_list(pid)
                            print(f"[안내] 카카오톡 재시작 성공 (PID={pid})")
                            restarted = True
                        except Exception as exc3:
                            exc2 = exc3  # 아래 에러 메시지에 재시작 실패 사유를 남긴다
                if not restarted:
                    print(f"[오류] 카카오톡 재연결 실패, 이 방 건너뜀: {exc2}")
                    results.append(
                        RoomExtractResult(
                            name=room.name,
                            status="error",
                            method="none",
                            url_count=0,
                            error=f"카카오톡 재연결 실패: {exc2}",
                            title_patterns=list(room.votes.title_patterns),
                        )
                    )
                    if on_progress:
                        on_progress(results)
                    continue

        results.append(extract_room(room, pid, cfg))
        if on_progress:
            on_progress(results)
        time.sleep(cfg.room_pause_sec)
    return results


def extract_all_rooms_manual(
    rooms: List[RoomRecord],
    *,
    output_path: Optional[Path] = None,
    force: bool = False,
    on_progress: Optional[Callable[[List[RoomExtractResult]], None]] = None,
) -> List[RoomExtractResult]:
    """
    반자동(수동 준비) 모드 — 2026-07-07 사용자 요청.

    방 열기~톡게시판 진입~투표 탭~투표 카드 클릭~이전 댓글 전체 로드~맨 위
    스크롤까지 이어지는 자동화 경로가 길어서, 중간 어느 한 곳만 실패해도 방
    전체가 0건으로 끝나는 문제가 반복됐다. 이 모드에서는 그 준비 과정을
    사용자가 직접 하고(방을 열고, 원하는 투표 상세로 들어가 "이전 댓글 보기"를
    끝까지 눌러 전체를 로드한 뒤 맨 위로 스크롤), 준비되면 Enter를 눌러
    신호를 준다 — 그 시점부터는 화면에 보이는 링크만 자동으로 훑는다.

    rooms.json 순서대로 안내 메시지를 띄우고 Enter를 기다린다(rooms.json은
    "어떤 방을, 어떤 패턴으로" 준비해야 하는지 사용자에게 알려주는 안내
    목적으로만 쓰이고, 실제로 그 방을 여는 동작은 자동 모드와 달리 전혀
    하지 않는다).
    """
    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.chat_harvest import (
        check_current_screen_vote_title,
        harvest_urls_from_current_screen,
    )

    prior_by_key = {} if force else load_prior_room_results(output_path)
    today = date.today().isoformat()

    pid = find_kakaotalk_pid()
    results: List[RoomExtractResult] = []
    for room in rooms:
        settings = room.votes
        key = _room_progress_key(room.name, settings.title_patterns)
        prior = prior_by_key.get(key)

        # end_times가 없는 방(기존 대다수)은 예전과 동일하게 한 번 성공하면
        # 바로 "완료"로 보고 방 전체를 건너뛴다. end_times가 있는 방은
        # 투표 카드별로 종료시간이 지났는지 따로 판단해야 하므로(2026-07-07
        # 사용자 요청 — 종료시간 전에는 몇 번을 다시 추출해도 이어붙이고,
        # 종료시간이 지난 뒤에야 "완료" 처리) 이 방 전체 스킵은 건너뛰고
        # 아래 패턴별 루프에서 개별적으로 처리한다.
        if not settings.end_times and _room_is_done(prior, today=today):
            print(
                f"\n=== {room.name} (patterns={list(key[1])}) === "
                f"[스킵 — 이미 완료됨, URL {prior.get('url_count')}개]"
            )
            results.append(RoomExtractResult.from_dict(prior))
            if on_progress:
                on_progress(results)
            continue

        prior_votes_by_title = {
            v.get("vote_title"): v for v in ((prior or {}).get("votes") or [])
        }

        # 방 하나에 투표 카드가 여러 개(count>1) 있을 수 있다(2026-07-07
        # 실사용자 지적) — 예: "네이버클립, 블로그, 티스토리 공감&댓글&체류"
        # 방은 title_patterns가 "참여 1★/2★/3★ 공감+2분체류" 3개로, 서로
        # 다른 투표 카드 3개를 각각 준비해서 추출해야 한다(자동 모드의
        # "패턴마다 최신 1개씩" 규칙과 동일한 의도). 이전엔 방마다 딱 한
        # 번만 준비~Enter~추출을 하고 바로 다음 방으로 넘어가, 패턴이
        # 여러 개인 방은 첫 번째 투표 카드만 추출되고 나머지 2개는
        # 아예 시도조차 안 됐다. patterns가 비어 있으면(단일 최근 투표)
        # 기존과 동일하게 한 번만 진행한다.
        patterns = list(settings.title_patterns) or [None]
        end_times = list(settings.end_times or [])
        multi = len(patterns) > 1
        merged_votes: List[dict] = []
        merged_steps: List[str] = []
        total_url_count = 0
        votes_succeeded = 0
        last_error: Optional[str] = None
        last_scope = None
        last_window_title = None

        for idx, pattern in enumerate(patterns, start=1):
            vote_title = f"{room.name} - {pattern}" if (multi and pattern) else f"{room.name} (수동)"
            end_time_str = end_times[idx - 1] if idx - 1 < len(end_times) else None
            prior_vote = prior_votes_by_title.get(vote_title)
            prior_urls = list((prior_vote or {}).get("urls") or [])

            # 종료시간이 설정돼 있고 이미 지났고, 그 시점까지 URL을 이미
            # 확보했다면 "투표완료" — 다시 준비/추출을 시키지 않고 그냥
            # 넘어간다(사용자 요청: "종료시간 이후에 추출을 완료하면 로그상에
            # 투표완료 표시를 해주고 이 경우는 그냥 넘어가도 돼").
            if end_time_str and _is_after_end_time(end_time_str) and prior_urls:
                print(f"\n=== {room.name} ===")
                label = f"{pattern} ({idx}/{len(patterns)})" if (multi and pattern) else (pattern or "")
                print(
                    f"[vote] {label} [투표완료 — 종료시간 {end_time_str} 경과, "
                    f"URL {len(prior_urls)}개로 마감]"
                )
                merged_votes.append(dict(prior_vote))
                total_url_count += len(prior_urls)
                votes_succeeded += 1
                continue

            print(f"\n=== {room.name} ===")
            if pattern:
                label = f"{pattern} ({idx}/{len(patterns)})" if multi else pattern
                if end_time_str:
                    label += f" [종료 {end_time_str}]"
                print(f"[vote] 준비할 패턴: {label}")
            if end_time_str and prior_urls:
                # 종료 전에 이미 한 번 이상 추출해 URL을 확보해둔 상태에서
                # 다시 준비하는 경우(2026-07-08 사용자 지적) — 이전과 똑같이
                # "이전 댓글 보기"를 처음부터 다 눌러 맨 위까지 스크롤하라고
                # 안내하면, 이미 확보해둔 부분까지 매번 처음부터 다시 훑게
                # 되어 시간이 그대로 걸린다(병합 자체는 되지만 비효율적).
                # 이미 아는 부분은 다시 스크롤할 필요가 없으니, 맨 위로
                # 돌아가지 말고 **최근 댓글(맨 아래)**부터 준비하도록 안내를
                # 바꾼다.
                print(
                    f"[수동 준비] 이미 URL {len(prior_urls)}개를 확보해둔 상태입니다 — "
                    "맨 위로 스크롤할 필요 없이, 이 방을 열고 → 톡게시판 → 투표 탭 → "
                    "해당 투표 상세로 진입해서 **최근 댓글(맨 아래)**까지만 스크롤한 뒤 "
                    "Enter를 눌러주세요. 새로 달린 댓글만 이어서 추출하고 이미 확보한 "
                    "URL과 합칩니다."
                )
            else:
                print(
                    "[수동 준비] 이 방을 열고 → 톡게시판 → 투표 탭 → 해당 투표 상세로 "
                    "진입 → \"이전 댓글 보기\"를 끝까지 눌러 전체 로드 → 맨 위(첫 댓글)로 "
                    "스크롤한 뒤, 준비가 끝나면 Enter를 눌러주세요."
                )
            input("Enter를 누르면 지금 화면부터 URL 추출을 시작합니다...")

            pid = find_kakaotalk_pid()
            # 종료 전 이어서 추출하는 경우(위에서 "최근 댓글부터 준비하라"고
            # 안내한 경우)엔 화면이 맨 아래(최근 댓글)로 스크롤돼 있어 투표
            # 제목·패턴 문구는 이미 위로 스크롤돼 화면 밖에 있을 수 있다 —
            # 이 검증은 "다른 방/투표를 열어둔 채 Enter를 누르는 실수"를
            # 잡기 위한 것(이슈 65)인데, 이 경우엔 정상 상황에서도 오탐이
            # 나기 쉬워 건너뛴다.
            if not (end_time_str and prior_urls):
                check_patterns = [pattern] if pattern else settings.title_patterns
                matched, sample = check_current_screen_vote_title(pid, check_patterns)
                if not matched:
                    print(
                        "[경고] 화면에 보이는 내용에서 기대한 투표 패턴"
                        f"({list(check_patterns)})을 못 찾았습니다 — "
                        "이전 화면을 그대로 열어둔 채 Enter를 누른 건 아닌지 확인해주세요."
                    )
                    if sample:
                        print(f"[경고] 현재 화면 텍스트 일부: {sample}")
                    input("그래도 계속하려면 Enter, 취소하려면 Ctrl+C...")

            try:
                data = harvest_urls_from_current_screen(pid, room.name)
            except Exception as exc:
                print(f"[vote] 오류: {exc}")
                data = {
                    "status": "error",
                    "error": str(exc),
                    "votes": [],
                    "url_count": 0,
                    "method": "manual",
                }

            for vote in data.get("votes", []):
                vote["vote_title"] = vote_title
                new_urls = list(vote.get("urls") or [])
                combined = _merge_urls(prior_urls, new_urls) if end_time_str else new_urls
                added = len(combined) - len(prior_urls)
                vote["urls"] = combined
                vote["url_count"] = len(combined)
                print(f"[vote] ▸ {vote_title}")
                if end_time_str:
                    print(
                        f"[vote]   URL {len(combined)}개 "
                        f"(이전 {len(prior_urls)}개 + 신규 {added}개)"
                    )
                else:
                    print(f"[vote]   URL {len(combined)}개")
                merged_votes.append(vote)
                total_url_count += len(combined)
            if data.get("error"):
                print(f"[vote] 오류: {data['error']}")
                last_error = data["error"]
            else:
                votes_succeeded += 1
            merged_steps.extend(data.get("steps", []))
            last_scope = data.get("scope")
            last_window_title = data.get("window_title")

        result = RoomExtractResult(
            name=room.name,
            status="ok" if merged_votes else "error",
            method="manual",
            url_count=total_url_count,
            votes=merged_votes,
            steps=merged_steps,
            error=None if merged_votes else last_error,
            scope=last_scope,
            window_title=last_window_title,
            title_patterns=list(settings.title_patterns),
            votes_requested=len(patterns),
            votes_succeeded=votes_succeeded,
        )
        results.append(result)
        if on_progress:
            on_progress(results)
    return results
