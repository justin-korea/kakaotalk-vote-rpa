"""rooms.json 방 순차 진입 → 투표 URL 추출."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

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

    def to_dict(self) -> dict:
        out = {
            "name": self.name,
            "status": self.status,
            "method": self.method,
            "url_count": self.url_count,
            "votes": self.votes,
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
    results: List[RoomExtractResult] = []
    for room in rooms:
        focus_main_chat_list(pid)
        results.append(extract_room(room, pid, cfg))
        time.sleep(cfg.room_pause_sec)
    return results
