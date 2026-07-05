#!/usr/bin/env python3
"""채팅창 → 메뉴(삼선) → 톡게시판 → 투표 탭 접근 테스트."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kakaotalk_rpa.ax import find_kakaotalk_pid
from kakaotalk_rpa.chat_harvest import open_talkboard_vote_tab
from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry


def main() -> int:
    p = argparse.ArgumentParser(description="톡게시판→투표 탭 접근 테스트")
    p.add_argument("--room", default=None, help="방 이름 (기본: rooms.json 첫 방)")
    p.add_argument("-r", "--registry", type=Path, default=DEFAULT_REGISTRY)
    args = p.parse_args()

    registry = RoomRegistry.load(args.registry)
    if args.room:
        room = registry.get_by_name(args.room)
        if not room:
            print(f"등록되지 않은 방: {args.room}", file=sys.stderr)
            return 1
        name = room.name
    else:
        if not registry.rooms:
            print("rooms.json 비어 있음", file=sys.stderr)
            return 1
        name = registry.rooms[0].name

    pid = find_kakaotalk_pid()
    print(f"=== 톡게시판 경로 테스트: {name} ===", flush=True)
    print(
        "로그 형식: [단계] OK|FAIL | 수행방식 | 단계명 | 상세",
        flush=True,
    )
    print(
        "수행방식: AX=카카오톡 UI 내부정보 / 마우스=화면 커서 / "
        "AX조회+마우스클릭=혼합",
        flush=True,
    )
    result = open_talkboard_vote_tab(pid, name)
    # steps 는 [단계] 로그로 이미 출력됨
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)

    if result.get("status") == "ok":
        previews = result.get("vote_previews") or []
        print("\n접근 성공: 채팅창 → 메뉴(삼선) → 톡게시판 → 투표 탭", flush=True)
        print(f"투표 목록 {len(previews)}건:", flush=True)
        for p in previews[:8]:
            print(f"  - {p}", flush=True)
        return 0

    print(f"\n접근 실패: {result.get('error')}", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
