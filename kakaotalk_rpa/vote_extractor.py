"""rooms.json 방 순차 진입 → 투표 URL 추출."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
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
    room_pause_sec: float = 0.5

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

    def to_dict(self) -> dict:
        out = {
            "name": self.name,
            "status": self.status,
            "method": self.method,
            "url_count": self.url_count,
            "votes": self.votes,
            "title_patterns": self.title_patterns,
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


def _room_is_done(prior: Optional[dict]) -> bool:
    """이 방이 이전 실행에서 이미 성공적으로 끝났는지(URL 1개 이상 확보)."""
    return bool(prior) and prior.get("status") == "ok" and int(prior.get("url_count") or 0) > 0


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
        if _room_is_done(prior):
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
