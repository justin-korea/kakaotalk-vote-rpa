#!/usr/bin/env python3
"""투표 탭 위치를 마우스로 지정 (패널 상단 기준 상대 좌표 저장).

창 너비가 달라도 상단 높이는 일정하므로 y_from_top + x_fraction 으로 저장합니다.

사용법:
  1) python3 calibrate_vote_tab.py --room "🌿블로그"
  2) 톡게시판(공지)까지 자동 진입
  3) 마우스를 **투표** 탭 위에 올리고 Enter
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from kakaotalk_rpa.ax import (
    _ax_get,
    _parse_ax_point,
    _parse_ax_size,
    find_kakaotalk_pid,
    press_shortcut,
)
from kakaotalk_rpa.chat_harvest import (
    KEY_DOWN,
    KEY_RETURN,
    VOTE_TAB_POS_FILE,
    WAIT_KEY,
    WAIT_MENU,
    WAIT_TALKBOARD,
    _click_header_menu,
    _talkboard_panel,
    get_mouse_pos,
    load_vote_tab_layout,
    open_room_window,
    save_vote_tab_layout,
)
from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry


def _open_talkboard_notice_only(pid: int, room_name: str) -> None:
    chat_root, _scope, title = open_room_window(pid, room_name)
    if not chat_root:
        raise RuntimeError("채팅창을 열지 못했습니다.")
    print(f"채팅창: {title!r}", flush=True)

    menu_info = _click_header_menu(chat_root)
    mx, my = menu_info["pos"]
    print("메뉴 클릭 → 커서 이탈 → ↓×3 + Enter (톡게시판)", flush=True)
    time.sleep(WAIT_MENU)
    # 메뉴 위에 커서가 있으면 1번부터 시작되어 톡게시판 아래가 선택됨
    from kakaotalk_rpa.ax import move_mouse

    move_mouse(mx + 48, my - 40)
    time.sleep(WAIT_KEY)
    for _ in range(3):
        press_shortcut(KEY_DOWN)
        time.sleep(WAIT_KEY)
    press_shortcut(KEY_RETURN)
    time.sleep(WAIT_TALKBOARD)
    print("톡게시판(공지) 화면이어야 합니다.", flush=True)


def main() -> int:
    p = argparse.ArgumentParser(description="투표 탭 마우스 위치 캘리브레이션")
    p.add_argument("--room", default=None)
    p.add_argument("-r", "--registry", type=Path, default=DEFAULT_REGISTRY)
    p.add_argument("-o", "--output", type=Path, default=VOTE_TAB_POS_FILE)
    p.add_argument(
        "--skip-open",
        action="store_true",
        help="이미 톡게시판 공지 화면일 때",
    )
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

    if not args.skip_open:
        print("=== 톡게시판(공지)까지 자동 진입 ===", flush=True)
        try:
            _open_talkboard_notice_only(pid, name)
        except Exception as exc:
            print(f"자동 진입 실패: {exc}", file=sys.stderr)
            print("--skip-open 으로 직접 공지 화면을 연 뒤 다시 실행하세요.", file=sys.stderr)
            return 1
    else:
        print("자동 진입 생략 — 톡게시판 공지 화면이어야 합니다.", flush=True)

    panel = _talkboard_panel(pid)
    if not panel:
        print("톡게시판 패널을 찾지 못했습니다.", file=sys.stderr)
        return 1
    pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    size = _parse_ax_size(_ax_get(panel, "AXSize"))
    if not pos or not size:
        print("패널 위치/크기 없음", file=sys.stderr)
        return 1
    print(f"패널 pos={pos} size={size}", flush=True)

    prev = load_vote_tab_layout(args.output)
    if prev:
        print(
            f"기존: y_from_top={prev['y_from_top']:.1f} "
            f"x_fraction={prev['x_fraction']:.3f}",
            flush=True,
        )

    print(flush=True)
    print("마우스를 상단 **투표** 탭 한가운데에 올려 주세요.", flush=True)
    print("맞춘 뒤 Enter (취소: Ctrl+C)", flush=True)
    try:
        input()
    except KeyboardInterrupt:
        print("\n취소됨", flush=True)
        return 1

    mx, my = get_mouse_pos()
    y_from_top = my - pos[1]
    x_fraction = (mx - pos[0]) / size[0]
    path = save_vote_tab_layout(
        y_from_top=y_from_top,
        x_fraction=x_fraction,
        path=args.output,
        note=f"room={name}",
        abs_pos=(mx, my),
    )
    print(f"저장: {path}", flush=True)
    print(f"절대좌표: ({mx:.1f}, {my:.1f})", flush=True)
    print(f"상대: y_from_top={y_from_top:.1f}px, x_fraction={x_fraction:.3f}", flush=True)
    print("(창 너비가 달라도 이 비율로 투표 탭을 클릭합니다)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
