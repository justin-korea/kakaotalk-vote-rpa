"""rooms.json 방 순차 진입 → 투표 URL 추출."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

import yaml

from kakaotalk_rpa.ax import find_kakaotalk_pid
from kakaotalk_rpa.chat_harvest import extract_vote_urls_for_room, focus_main_chat_list
from kakaotalk_rpa.platform import current_platform
from kakaotalk_rpa.room_registry import RoomRecord, VoteSettings, vote_list_starts_at
from kakaotalk_rpa.vote_merge import (
    _find_prior_vote,
    _is_after_end_time,
    _merge_urls,
    resume_start_seq,
)


def _skip_if_vote_not_started(room: RoomRecord) -> bool:
    """시작 시각 전에는 목록이 없으므로 채팅창을 열지 않는다. 결과는 저장하지 않는다."""
    start = vote_list_starts_at(room)
    if start is None:
        return False
    print(
        f"\n=== {room.name} (patterns={list(room.votes.title_patterns)}) === "
        f"[스킵 — {start.strftime('%H:%M')} 이전에는 투표 목록이 없어 창을 열지 않음]"
    )
    return True


def _manual_vote_title(room_name: str, pattern: Optional[str]) -> str:
    """
    수동 모드 vote_title — patterns가 여러 개인 방인지(multi)와 무관하게
    pattern이 있으면 항상 포함해 패턴별로 유일하게 만든다.

    예전엔 `multi and pattern`일 때만 패턴을 넣었는데, --roomlist/vote_id로
    패턴 하나만 골라 좁힌 실행(`_narrow_room_to_pattern`)은 patterns 길이가
    항상 1이 돼 multi가 항상 False가 된다 — 그러면 어떤 패턴을 골랐든
    vote_title이 똑같이 "{방이름} (수동)"이 되어, `_find_prior_vote`의
    vote_title 폴백 매칭이 title_pattern이 다른 이전 저장분과 뒤섞이는
    사고가 났다(2026-07-13 실사용자 실측 — 41번 패턴 데이터 122개가 42번
    패턴 실행에 "이미 확보됨"으로 그대로 나타남).
    """
    return f"{room_name} - {pattern}" if pattern else f"{room_name} (수동)"


@dataclass
class VoteConfig:
    chat_scroll_rounds: int = 18
    vote_scroll_rounds: int = 20
    room_pause_sec: float = 1.5

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "VoteConfig":
        try:
            if path is None or not path.exists():
                return cls()
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except OSError:
            # OneDrive 등 클라우드 동기화 폴더 일시적 접근 실패(2026-07-11
            # 실사용자 실측) — 타이밍 설정일 뿐이라 기본값으로 폴백해도 안전.
            return cls()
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


def extract_room(
    room: RoomRecord, pid: int, config: VoteConfig, *, prior: Optional[dict] = None
) -> RoomExtractResult:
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
            prior_room=prior,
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
        # 주소 추출 방법 통계(2026-07-13 사용자 요청) — 클릭으로 확인한
        # 것(clicked_new)과, 이미 클릭으로 검증해둔 blog_id에 이번에 새로
        # 읽은 글번호만 조합해 클릭 없이 재구성한 것(cache_hits) 두 가지뿐.
        # 이 두 경로 말고 URL이 만들어지는 제3의 방법은 없다
        # (`chat_harvest.harvest_links_in_view` 참고).
        print(
            f"[vote]   추출방법: 클릭 {vote.get('clicked_new', 0)}개 / "
            f"캐시(ID+글번호 조합) {vote.get('cache_hits', 0)}개"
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


def _room_progress_key(name: str, title_patterns: List[str]) -> str:
    """
    방 이름을 재개 판단 키로 쓴다.

    예전엔 (방 이름, title_patterns) 조합으로 키를 잡았다 — 그땐 rooms.json에
    같은 방 이름이 title_patterns만 다르게 여러 번 등록되던 시절이라 방
    이름만으로는 완료 여부를 구분할 수 없었다. 지금 rooms.json은 방 하나당
    하나의 항목에 title_patterns를 여러 개 담는 구조로 정리됐는데, 이 옛
    키 방식이 그대로 남아있던 탓에 **자동 모드(방 전체 patterns)와 수동
    모드(패턴 하나만 좁힘)가 같은 방인데 서로 다른 키를 써서** 서로의 오늘
    진행분을 못 찾고 처음부터 다시 시작하는 사고가 반복됐다(2026-07-10
    이슈 125, 2026-07-11 재발 — "네이버클립..." 방 참여2* 패턴). 어느
    패턴인지는 room["votes"][i]["title_pattern"] 단위로 `_find_prior_vote`가
    이미 정확히 구분하므로, 방 단위 키는 이름만으로 충분하다. title_patterns
    인자는 호출부를 덜 건드리기 위해 시그니처만 유지하고 더 이상 키에 쓰지 않는다.
    """
    del title_patterns
    return name


def _merge_duplicate_room_dicts(rooms_raw: List[dict]) -> Dict[str, dict]:
    """
    저장 파일의 rooms[] 중 같은 이름이 여러 항목으로 쪼개져 있으면 하나로 합친다.

    위 키 변경 이전에 이미 쪼개져 저장된 데이터(같은 방이 patterns 조합만
    다른 여러 rooms[] 항목으로 나뉜 상태)를 여기서 흡수한다 — 그러지 않으면
    이름만으로 찾을 때 어느 항목이 "그 방의 데이터"인지 하나만 골라야 해서
    다른 항목에 있던 패턴의 진행분을 잃어버린다. title_pattern이 같은 vote가
    여러 항목에 겹쳐 있으면 url_count가 더 큰(더 완전한) 쪽만 남긴다.
    """
    buckets: Dict[str, dict] = {}
    for room in rooms_raw:
        name = room.get("name")
        if not name:
            continue
        bucket = buckets.setdefault(
            name,
            {"status": "error", "method": "none", "votes_by_pattern": {}, "patterns_seen": []},
        )
        if room.get("status") == "ok":
            bucket["status"] = "ok"
            bucket["method"] = room.get("method") or bucket["method"]
        for pattern in room.get("title_patterns") or []:
            if pattern not in bucket["patterns_seen"]:
                bucket["patterns_seen"].append(pattern)
        for vote in room.get("votes") or []:
            vkey = vote.get("title_pattern")
            existing = bucket["votes_by_pattern"].get(vkey)
            if existing is None or int(vote.get("url_count") or 0) > int(
                existing.get("url_count") or 0
            ):
                bucket["votes_by_pattern"][vkey] = vote

    out: Dict[str, dict] = {}
    for name, bucket in buckets.items():
        votes = list(bucket["votes_by_pattern"].values())
        out[name] = {
            "name": name,
            "status": bucket["status"],
            "method": bucket["method"],
            "url_count": sum(int(v.get("url_count") or 0) for v in votes),
            "votes": votes,
            "title_patterns": bucket["patterns_seen"],
        }
    return out


def load_prior_room_results(output_path: Optional[Path]) -> Dict[str, dict]:
    """
    이전 실행에서 저장된 결과 파일을 읽어 방 이름 → 결과(dict) 매핑을 만든다.
    파일이 없거나 읽기 실패하면 빈 dict (처음부터 시작).
    """
    # exists()도 read_text와 함께 보호한다(2026-07-11 실사용자 실측 —
    # OneDrive 등 클라우드 동기화 폴더 일시적 접근 실패로 다른 설정
    # 파일들에서도 같은 OSError 확인). 실패하면 "파일 없음"과 동일하게
    # 빈 dict로 폴백 — 이번 실행이 모든 방을 새로 하는 것뿐, 이후 저장은
    # _merge_with_prior_rooms가 실제 파일 내용과 다시 병합하므로 안전하다.
    if not output_path:
        return {}
    try:
        if not output_path.exists():
            return {}
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return _merge_duplicate_room_dicts(data.get("rooms") or [])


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


def _room_fully_covered_for_today(room: RoomRecord, prior: Optional[dict], *, today: str) -> bool:
    """
    end_times가 있는 방을 채팅창을 열기 전에 "오늘 전부 이미 끝났는지" 판단
    (2026-07-10 사용자 요청 — "완료 판단을 투표상세 화면까지 간 다음에 하지
    말고, 대화창 자체를 열기 전에 판단하게 해줘"). 등록된 패턴마다
    `_find_prior_vote`로 저장된 결과를 찾아, 그 결과의 마지막 추출이 해당
    종료시간 이후였을 때만(`extract_vote_urls_for_room`의
    already_covered_deadline과 동일 기준) "끝남"으로 인정한다 — 패턴 중
    하나라도 아직이면 False(=채팅창을 열어 이어서 추출해야 함).
    """
    patterns = room.votes.title_patterns
    end_times = list(room.votes.end_times or [])
    if not patterns or not end_times:
        return False
    prior_votes = list((prior or {}).get("votes") or [])
    for idx, pattern in enumerate(patterns):
        end_time_str = end_times[idx] if idx < len(end_times) else None
        if not end_time_str:
            return False
        prior_vote = _find_prior_vote(prior_votes, pattern=pattern, vote_title="")
        if not prior_vote or prior_vote.get("date") not in (None, today):
            return False
        if not prior_vote.get("urls"):
            return False
        last_extracted_at = prior_vote.get("last_extracted_at")
        if not last_extracted_at:
            return False
        try:
            covered = _is_after_end_time(
                end_time_str, now=datetime.fromisoformat(last_extracted_at)
            )
        except Exception:
            return False
        if not covered:
            return False
    return True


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
        # end_times가 없는 방은 예전과 동일하게 한 번 성공하면 방 전체를
        # 건너뛴다. end_times가 있는 방은 종료시간이 지나지 않았으면
        # 이어서 추출해야 하므로(2026-07-10 사용자 요청 — "자동모드에서도
        # 투표완료가 아니면 이어서 하게 해줘") 이 블랭킷 스킵을 건너뛰고
        # `extract_vote_urls_for_room`이 패턴별로 개별 판단하게 한다
        # (수동 모드 `extract_all_rooms_manual`과 동일한 구조).
        if not room.votes.end_times and _room_is_done(prior, today=today):
            print(
                f"\n=== {room.name} (patterns={list(room.votes.title_patterns)}) === "
                f"[스킵 — 이미 완료됨, URL {prior.get('url_count')}개]"
            )
            results.append(RoomExtractResult.from_dict(prior))
            if on_progress:
                on_progress(results)
            continue

        # end_times가 있는 방도, 등록된 패턴 전부가 오늘 이미 종료시간
        # 이후까지 추출을 끝냈다면 채팅창을 열 필요가 없다(2026-07-10
        # 사용자 요청 — "완료 판단을 투표상세 화면까지 간 다음에 하지
        # 말고, 대화창 자체를 열기 전에 판단하게 해줘"). 패턴 중 하나라도
        # 아직이면 False라 기존처럼 채팅창을 열어 이어서 추출한다.
        if room.votes.end_times and _room_fully_covered_for_today(room, prior, today=today):
            print(
                f"\n=== {room.name} (patterns={list(room.votes.title_patterns)}) === "
                f"[스킵 — 채팅창 열기 전에 이미 완료 확인됨, URL {prior.get('url_count')}개]"
            )
            results.append(RoomExtractResult.from_dict(prior))
            if on_progress:
                on_progress(results)
            continue

        if _skip_if_vote_not_started(room):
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

        results.append(extract_room(room, pid, cfg, prior=prior))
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
                f"\n=== {room.name} (patterns={list(room.votes.title_patterns)}) === "
                f"[스킵 — 이미 완료됨, URL {prior.get('url_count')}개]"
            )
            results.append(RoomExtractResult.from_dict(prior))
            if on_progress:
                on_progress(results)
            continue

        if _skip_if_vote_not_started(room):
            continue

        prior_votes = list((prior or {}).get("votes") or [])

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
            vote_title = _manual_vote_title(room.name, pattern)
            end_time_str = end_times[idx - 1] if idx - 1 < len(end_times) else None
            prior_vote = _find_prior_vote(prior_votes, pattern=pattern, vote_title=vote_title)

            # 종료시간(HH:MM)은 "오늘" 기준으로만 비교해서 날짜를 안 본다
            # (_is_after_end_time 참고) — 매일 새로 열리는 투표(예: 매일
            # 14시 마감)에서, 어제 마감된 투표의 URL이 오늘 새로 열린
            # "같은 제목"의 투표와 그대로 합쳐지는 사고가 실측 확인됨
            # (2026-07-09 — 어제치 314개가 오늘 새 투표의 162개와 합쳐져
            # 456개로 저장됨). vote_title에 날짜가 안 들어가는 수동 모드
            # 특성상 저장된 vote_title만으로는 "어제 것"인지 구분이 안 되므로,
            # build_payload가 저장해둔 "date" 필드로 오늘 것이 맞는지 먼저
            # 확인하고, 다르면 이어서 추출하는 게 아니라 오늘 투표를 새로
            # 시작하는 것으로 본다.
            if prior_vote and prior_vote.get("date") not in (None, today):
                print(
                    f"[안내] 저장된 URL {len(prior_vote.get('urls') or [])}개는 "
                    f"{prior_vote.get('date')}(다른 날짜) 투표 결과라 오늘({today}) "
                    f"투표와 합치지 않고 새로 시작합니다."
                )
                prior_vote = None

            prior_urls = list((prior_vote or {}).get("urls") or [])

            # "투표완료"는 지금 시각이 종료시간을 지났는지가 아니라, **마지막
            # 추출이 끝난 시각**이 종료시간을 지났는지로 판단한다(2026-07-09
            # 사용자 지적 — "추출을 시작하는 시간 기준으로 하면 안 되고,
            # 마지막 추출 시간이 종료시간 이전이면 지금이 마감 이후라도
            # 추출을 해야 한다"). 지금 시각만 보면, 예를 들어 13:50에 마지막
            # 추출을 끝낸 뒤 14:00에 마감됐는데 그 사이(13:50~14:00)에 달린
            # 댓글은 영영 못 잡고 그냥 "완료"로 스킵해버리는 사고가 난다 —
            # 마지막 추출 자체가 마감 이후에 끝났을 때만 그 구간까지 이미
            # 다 훑었다고 확신할 수 있다. `last_extracted_at`이 없으면(이
            # 기능 이전 데이터, 또는 아직 한 번도 추출 안 됨) 안전하게
            # "아직 마감 확인 안 됨"으로 보고 한 번 더 추출을 시킨다.
            prior_last_extracted_at = (prior_vote or {}).get("last_extracted_at")
            already_covered_deadline = False
            if end_time_str and prior_last_extracted_at:
                try:
                    last_dt = datetime.fromisoformat(prior_last_extracted_at)
                    already_covered_deadline = _is_after_end_time(end_time_str, now=last_dt)
                except Exception:
                    already_covered_deadline = False

            if end_time_str and already_covered_deadline and prior_urls:
                print(f"\n=== {room.name} ===")
                label = f"{pattern} ({idx}/{len(patterns)})" if (multi and pattern) else (pattern or "")
                print(
                    f"[vote] {label} [투표완료 — 마지막 추출({prior_last_extracted_at})이 "
                    f"종료시간 {end_time_str} 이후에 끝나 URL {len(prior_urls)}개로 마감]"
                )
                merged_votes.append(dict(prior_vote))
                total_url_count += len(prior_urls)
                votes_succeeded += 1
                continue

            # "이어서 추출"할 때만 의미 있는 값 — 병합 자체가 없는(end_time_str
            # 없는) 방에서는 new_urls가 prior_urls를 그대로 대체하므로(아래
            # `combined = ... if end_time_str else new_urls`), 여기서 스킵한
            # 구간이 사라져버리지 않도록 반드시 같은 조건에서만 계산한다
            # (2026-07-09 사용자 요청 — 마지막 확보 순번부터 이어서 추출).
            #
            # url_seqs(OCR로 읽은 실제 댓글 순번)의 최댓값은 쓰지 않는다 —
            # OCR 오독 한 건이 전체 스킵 기준을 망가뜨릴 수 있다(2026-07-09
            # 사용자 실측: 실제 216번인데 "215"(이전 줄 순번)와 "2"(본인글
            # 순번)가 붙어 "2152"로 오인식됨 — 이걸 기준으로 쓰면 이후 진짜
            # 216·217...번까지 전부 "아직 216 미만"으로 착각해 영원히
            # 스킵될 뻔했다). 대신 이미 확보한 URL **개수**(`len(prior_urls)`,
            # 프로그램이 직접 센 값이라 OCR과 무관하게 항상 정확함)를 쓴다 —
            # 방마다 댓글 1개당 URL 1개가 거의 1:1로 대응한다는 전제하에,
            # "개수+1번째부터가 새 구간"이라는 근사치지만 OCR 오독으로 통째로
            # 망가지는 것보다 훨씬 안전하다.
            resume_from_seq = (
                resume_start_seq(prior_vote, prior_urls)
                if (end_time_str and prior_urls)
                else None
            )

            print(f"\n=== {room.name} ===")
            tab_name = (
                "일정 탭"
                if settings.board_tab_for_index(idx - 1) == "schedule"
                else "투표 탭"
            )
            if pattern:
                label = f"{pattern} ({idx}/{len(patterns)})" if multi else pattern
                if end_time_str:
                    label += f" [종료 {end_time_str}]"
                print(f"[vote] 준비할 패턴: {label} ({tab_name})")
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
                    "맨 위로 스크롤할 필요 없이, 이 방을 열고 → 톡게시판 → "
                    f"{tab_name} → "
                    "해당 글 상세로 진입해서 **최근 댓글(맨 아래)**까지만 스크롤한 뒤 "
                    "Enter를 눌러주세요. 새로 달린 댓글만 이어서 추출하고 이미 확보한 "
                    "URL과 합칩니다."
                )
                if resume_from_seq is not None:
                    print(
                        f"[수동 준비] 화면에 댓글 순번 {resume_from_seq}번 미만이 "
                        "보여도 괜찮습니다 — 그 구간은 자동으로 건너뛰고 "
                        f"{resume_from_seq}번부터 실제로 추출합니다."
                    )
            else:
                print(
                    "[수동 준비] 이 방을 열고 → 톡게시판 → "
                    f"{tab_name} → 해당 글 상세로 "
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
                data = harvest_urls_from_current_screen(
                    pid, room.name, resume_from_seq=resume_from_seq, known_urls=prior_urls
                )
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
                # 자동/수동 모드를 오가며 이어서 추출할 때도 같은 투표를
                # 알아볼 수 있도록, 화면 문구가 아니라 rooms.json에 등록된
                # 패턴 문구 자체를 저장해둔다(_find_prior_vote 참고).
                vote["title_pattern"] = pattern
                new_urls = list(vote.get("urls") or [])
                combined = _merge_urls(prior_urls, new_urls) if end_time_str else new_urls
                added = len(combined) - len(prior_urls)
                vote["urls"] = combined
                vote["url_count"] = len(combined)
                # 다음 이어서 추출의 시작점 계산용(vote_merge.resume_start_seq) —
                # 이번에 읽은 최대 순번을 이전 값과 합쳐 저장한다.
                seq_values = [
                    v
                    for v in (
                        vote.get("max_seq_seen"),
                        (prior_vote or {}).get("max_seq_seen") if end_time_str else None,
                    )
                    if isinstance(v, int) and v > 0
                ]
                vote["max_seq_seen"] = max(seq_values) if seq_values else None
                # url_count가 이어서 추출 시 이전 회차분까지 누적하므로
                # (위 combined), 클릭/캐시 통계도 같은 방식으로 누적해야
                # "URL 개수 = 클릭 + 캐시"가 항상 성립한다(2026-07-13
                # 사용자 지적 — 이번 회차분만 남기면 합계가 어긋남).
                vote["cache_hits"] = (
                    int((prior_vote or {}).get("cache_hits") or 0) if end_time_str else 0
                ) + int(vote.get("cache_hits") or 0)
                vote["clicked_new"] = (
                    int((prior_vote or {}).get("clicked_new") or 0) if end_time_str else 0
                ) + int(vote.get("clicked_new") or 0)
                # 이번 추출이 "끝난" 시각을 기록해둔다 — 다음 실행에서 위
                # "투표완료" 판단이 지금 시각이 아니라 이 시각 기준 마감
                # 여부를 보게 하기 위함(2026-07-09 사용자 요청).
                vote["last_extracted_at"] = datetime.now().isoformat()
                print(f"[vote] ▸ {vote_title}")
                if end_time_str:
                    print(
                        f"[vote]   URL {len(combined)}개 "
                        f"(이전 {len(prior_urls)}개 + 신규 {added}개)"
                    )
                else:
                    print(f"[vote]   URL {len(combined)}개")
                print(
                    f"[vote]   추출방법(누적): 클릭 {vote['clicked_new']}개 / "
                    f"캐시(ID+글번호 조합) {vote['cache_hits']}개"
                )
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
