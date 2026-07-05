"""채팅방 레지스트리 — name + 방별 투표 설정."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional


DEFAULT_REGISTRY = Path("rooms.json")


@dataclass
class VoteSettings:
    """방별 투표창 설정.

    - title_patterns 비어 있으면: 최근 투표 1개만
    - title_patterns 있으면: 패턴 매칭 투표 중 최근 count개
    """

    count: int = 1
    title_patterns: List[str] = field(default_factory=list)

    def effective_count(self) -> int:
        if not self.title_patterns:
            return 1
        return max(1, int(self.count or 1))

    def to_dict(self) -> dict:
        return {
            "count": self.effective_count(),
            "title_patterns": list(self.title_patterns),
        }

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "VoteSettings":
        if not data:
            return cls(count=1, title_patterns=[])
        patterns = data.get("title_patterns") or []
        if isinstance(patterns, str):
            patterns = [patterns] if patterns.strip() else []
        patterns = [str(p).strip() for p in patterns if str(p).strip()]
        count = int(data.get("count") or 1)
        if not patterns:
            count = 1
        return cls(count=max(1, count), title_patterns=patterns)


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
