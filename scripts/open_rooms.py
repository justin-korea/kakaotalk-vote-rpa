#!/usr/bin/env python3
"""rooms.json 기반 — 채팅 목록 직접 읽기 우선, 없을 때만 검색."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kakaotalk_rpa.ax import AccessibilityError, find_kakaotalk_pid
from kakaotalk_rpa.room_finder import (
    CHATLIST_TIMEOUT_SEC,
    METHOD_CHATLIST,
    METHOD_OPEN_WINDOW,
    METHOD_UI_SEARCH,
    SEARCH_TIMEOUT_SEC,
    find_room,
    list_visible_rooms,
    open_room,
)
from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="rooms.json 채팅방 찾기·진입")
    p.add_argument("-r", "--registry", type=Path, default=DEFAULT_REGISTRY)
    p.add_argument("--room", help="특정 방 이름(부분 일치)")
    p.add_argument("--list", action="store_true", help="등록 목록만 출력")
    p.add_argument("--list-visible", action="store_true", help="채팅 탭에 보이는 방 목록 (검색 없음)")
    p.add_argument("--dry-run", action="store_true", help="저장 없이 시뮬레이션")
    p.add_argument("--find-only", action="store_true", help="찾기만 (클릭 없음)")
    p.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=f"목록·검색 각 제한 시간(초). 기본 목록 {CHATLIST_TIMEOUT_SEC}s / 검색 {SEARCH_TIMEOUT_SEC}s",
    )
    return p


_METHOD_LABELS = {
    METHOD_CHATLIST: "채팅목록 직접",
    METHOD_UI_SEARCH: "Cmd+F 검색",
    METHOD_OPEN_WINDOW: "열린 창",
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    registry = RoomRegistry.load(args.registry)

    if args.list:
        print(json.dumps({"rooms": [r.to_dict() for r in registry.rooms]}, ensure_ascii=False, indent=2))
        return 0

    if args.list_visible:
        pid = find_kakaotalk_pid()
        rooms = list_visible_rooms(pid)
        print(json.dumps({"visible_rooms": rooms, "count": len(rooms)}, ensure_ascii=False, indent=2))
        return 0

    timeout_kw = {"timeout_per_strategy": args.timeout} if args.timeout is not None else {}

    targets = registry.rooms
    if args.room:
        room = registry.get_by_name(args.room)
        if not room:
            print(f"등록되지 않은 방: {args.room}", file=sys.stderr)
            return 1
        targets = [room]

    pid = find_kakaotalk_pid()
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import prepare_kakaotalk_window

        prepare_kakaotalk_window(pid)
    results = []

    for room in targets:
        entry: dict = {"name": room.name}
        try:
            if args.find_only:
                found = find_room(pid, room.name, **timeout_kw)
                entry.update(
                    {
                        "status": "found",
                        "method": found.method,
                        "matched_label": found.matched_label,
                        "elapsed_sec": round(found.elapsed_sec, 2),
                    }
                )
                if not args.dry_run:
                    registry.update_after_find(
                        room.name,
                        matched_label=found.matched_label,
                        method=found.method,
                    )
            else:
                result = open_room(pid, room.name, expected_name=room.name, click=True, **timeout_kw)
                status = "opened" if result.opened else "found"
                entry.update(
                    {
                        "status": status,
                        "method": result.method,
                        "matched_label": result.matched_label,
                        "elapsed_sec": round(result.elapsed_sec or 0, 2),
                    }
                )
                if not args.dry_run:
                    registry.update_after_find(
                        room.name,
                        matched_label=result.matched_label,
                        method=result.method,
                        chat_id=result.chat_id,
                    )
        except AccessibilityError as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)

        results.append(entry)

    if not args.dry_run:
        registry.save(args.registry)

    print(json.dumps({"results": results, "registry": str(args.registry)}, ensure_ascii=False, indent=2))
    ok = ("found", "opened")
    return 0 if all(r.get("status") in ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
