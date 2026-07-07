#!/usr/bin/env python3
"""
Windows RPA 좌표 보정 — 마우스 위치 + Enter 로 저장.

해상도·창 크기와 무관하게, 카카오톡 **메인 창 안에서의 비율(%)** 로 저장합니다.
실행할 때마다 현재 창 크기에 맞춰 화면 좌표를 다시 계산합니다.

사용법:
  1) 카카오톡 실행
  2) python scripts/win_calibrate.py
  3) 안내에 따라 마우스를 올리고 터미널에서 Enter

재보정:
  python scripts/win_calibrate.py --only chat_tab
  python scripts/win_calibrate.py --only filtered_room_row --room "방이름"
  python scripts/win_calibrate.py --only chat_header_menu --room "방이름"
  python scripts/win_calibrate.py --only talkboard_panel --room "방이름"
  python scripts/win_calibrate.py --only vote_tab --room "방이름"
  python scripts/win_calibrate.py --only vote_first_row --room "방이름"
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kakaotalk_rpa.platform.win.layout import (  # noqa: E402
    DEFAULT_LAYOUT,
    POINT_CHAT_HEADER_MENU,
    POINT_FILTERED_ROOM_ROW,
    POINT_TALKBOARD_PANEL,
    POINT_VOTE_FIRST_ROW,
    POINT_VOTE_SECOND_ROW,
    POINT_VOTE_TAB,
    STEP1_HINTS,
    STEP1_LABELS,
    STEP1_OPTIONAL,
    STEP1_POINTS,
    STEP3_POINTS,
    STEP4_POINTS,
    STEP5_POINTS,
    STEP6_POINTS,
    LayoutPoint,
    LayoutPixelPoint,
    TopRightLayoutPoint,
    all_screen_points,
    get_point,
    get_pixel_point,
    get_top_right_point,
    is_step1_complete,
    is_step3_complete,
    load_layout,
    screen_point,
    screen_point_in_rect,
    set_point,
    set_pixel_point,
    set_top_right_point,
    validate_pixel_point,
    validate_point,
)


def _wait_mouse_capture(prompt: str) -> tuple[float, float]:
    from kakaotalk_rpa.ax import get_mouse_pos

    print()
    print(prompt)
    print("  → 마우스를 목표 위치에 올린 뒤, 이 터미널로 와서 Enter")
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        print("\n중단됨.")
        raise SystemExit(1)
    x, y = get_mouse_pos()
    print(f"  ✓ 캡처: ({x:.0f}, {y:.0f})")
    return x, y


def calibrate(
    *,
    only: str | None = None,
    skip_normalize: bool = False,
    room_query: str | None = None,
) -> None:
    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.platform.win.win32_ui import (
        _main_rect,
        describe_layout_point,
        fill_chat_filter,
        prepare_kakaotalk_window,
    )
    from kakaotalk_rpa.search import _input_query_for_search

    pid = find_kakaotalk_pid()
    print("카카오톡 PID:", pid)

    if skip_normalize:
        from kakaotalk_rpa.ax import activate_app

        activate_app(pid)
    else:
        print("창 배치: 우측 1/3 · 세로 최대 …")
        prepare_kakaotalk_window(pid, switch_chat_tab=False)

    main = _main_rect(pid)
    print(f"메인 창 rect: {main}")

    keys = [only] if only else list(STEP1_POINTS)
    if only and only in STEP1_OPTIONAL:
        print("참고: chat_filter는 더 이상 사용하지 않습니다. Ctrl+F 로 검색합니다.")

    for key in keys:
        if key not in STEP1_LABELS:
            print(f"알 수 없는 키: {key}")
            raise SystemExit(1)
        if key == POINT_FILTERED_ROOM_ROW:
            if not room_query:
                print(
                    "filtered_room_row 보정에는 검색어가 필요합니다.\n"
                    "  예: python scripts/win_calibrate.py --only filtered_room_row --room \"방이름\""
                )
                raise SystemExit(1)
            input_q = _input_query_for_search(room_query)
            print(f"\n[준비] Ctrl+F 검색: {input_q!r}")
            fill_chat_filter(pid, input_q)
            print("  → 목록에 방이 1개만 남았는지 확인한 뒤 좌표를 찍으세요.")
            time.sleep(0.5)

        cal_rect = main
        if key == POINT_CHAT_HEADER_MENU:
            if not room_query:
                print(
                    "chat_header_menu 보정에는 방 이름이 필요합니다.\n"
                    "  예: python scripts/win_calibrate.py --only chat_header_menu --room \"방이름\""
                )
                raise SystemExit(1)
            from kakaotalk_rpa.platform.win.chat_window import (
                ensure_room_open_for_calibration,
            )

            print(f"\n[준비] 채팅방 열기: {room_query!r}")
            _hwnd, cal_rect = ensure_room_open_for_calibration(pid, room_query)
            print(f"  채팅창 rect: {cal_rect}")
            print("  → 우상단 삼선(메뉴) 아이콘에 마우스를 올리세요.")

        if key == POINT_TALKBOARD_PANEL:
            if not room_query:
                print(
                    "talkboard_panel 보정에는 방 이름이 필요합니다.\n"
                    "  예: python scripts/win_calibrate.py --only talkboard_panel --room \"방이름\""
                )
                raise SystemExit(1)
            import win32gui
            from kakaotalk_rpa.chat_harvest import open_talkboard_vote_tab
            from kakaotalk_rpa.platform.win.talkboard import (
                find_talkboard_panel,
                normalize_talkboard_panel,
            )
            from kakaotalk_rpa.platform.win.chat_window import find_chat_hwnd

            print(f"\n[준비] 톡게시판(공지) 열기: {room_query!r}")
            print("  → 투표 탭은 누르지 않습니다. 공지 화면에서 좌표를 찍으세요.")
            result = open_talkboard_vote_tab(pid, room_query, click_vote_tab=False)
            panel = find_talkboard_panel(pid)
            if not panel:
                if result.get("status") == "error":
                    print(f"  톡게시판 진입 실패: {result.get('error')}")
                raise SystemExit(1)
            chat_hwnd = find_chat_hwnd(pid, room_query)
            normalize_talkboard_panel(pid, panel.hwnd, chat_hwnd=chat_hwnd)
            cal_rect = win32gui.GetWindowRect(panel.hwnd)
            print(f"  패널 rect: {cal_rect}")
            print("  → 톡게시판 MoimFeedView **왼쪽 위** 모서리에 마우스를 올리세요.")
            print("  (카카오톡 기본 레이아웃 — 창 위치 강제 이동 없음)")

        if key == POINT_VOTE_TAB:
            if not room_query:
                print(
                    "vote_tab 보정에는 방 이름이 필요합니다.\n"
                    "  예: python scripts/win_calibrate.py --only vote_tab --room \"방이름\""
                )
                raise SystemExit(1)
            import win32gui
            from kakaotalk_rpa.chat_harvest import open_talkboard_vote_tab
            from kakaotalk_rpa.platform.win.talkboard import (
                find_talkboard_panel,
                find_talkboard_shell_hwnd,
                normalize_talkboard_panel,
            )
            from kakaotalk_rpa.platform.win.chat_window import find_chat_hwnd

            print(f"\n[준비] 톡게시판(공지) 열기: {room_query!r}")
            print("  → 투표 탭은 누르지 않습니다. 공지 화면에서 좌표를 찍으세요.")
            result = open_talkboard_vote_tab(pid, room_query, click_vote_tab=False)
            panel = find_talkboard_panel(pid)
            if not panel:
                if result.get("status") == "error":
                    print(f"  톡게시판 진입 실패: {result.get('error')}")
                raise SystemExit(1)
            chat_hwnd = find_chat_hwnd(pid, room_query)
            normalize_talkboard_panel(pid, panel.hwnd, chat_hwnd=chat_hwnd)
            shell = find_talkboard_shell_hwnd(pid, panel.hwnd, chat_hwnd=chat_hwnd)
            cal_rect = win32gui.GetWindowRect(shell if shell else panel.hwnd)
            print(f"  셸 rect: {cal_rect}")
            print("  → 상단 **투표** 탭 글자 중앙에 마우스를 올리세요.")
            print("  (톡게시판 **셸 창** 왼쪽 위 기준 px 로 저장됩니다)")

        if key == POINT_VOTE_FIRST_ROW:
            if not room_query:
                print(
                    "vote_first_row 보정에는 방 이름이 필요합니다.\n"
                    "  예: python scripts/win_calibrate.py --only vote_first_row --room \"방이름\""
                )
                raise SystemExit(1)
            import win32gui
            from kakaotalk_rpa.chat_harvest import _click_talkboard_vote_tab
            from kakaotalk_rpa.chat_harvest import open_talkboard_vote_tab
            from kakaotalk_rpa.platform.win.talkboard import (
                find_talkboard_panel,
                normalize_talkboard_panel,
            )
            from kakaotalk_rpa.platform.win.chat_window import find_chat_hwnd

            print(f"\n[준비] 톡게시판(공지) 열기: {room_query!r}")
            open_talkboard_vote_tab(pid, room_query, click_vote_tab=False)
            chat_hwnd = find_chat_hwnd(pid, room_query)
            panel = find_talkboard_panel(pid, chat_hwnd=chat_hwnd)
            if not panel:
                raise SystemExit(1)
            normalize_talkboard_panel(pid, panel.hwnd, chat_hwnd=chat_hwnd)
            print("  → **투표** 탭으로 직접 전환한 뒤, 목록 **맨 위** 투표 줄 중앙에 마우스")
            _click_talkboard_vote_tab(pid)
            cal_rect = win32gui.GetWindowRect(panel.hwnd)
            print(f"  패널 rect: {cal_rect}")

        if key == POINT_VOTE_SECOND_ROW:
            if not room_query:
                print(
                    "vote_second_row 보정에는 방 이름이 필요합니다.\n"
                    "  예: python scripts/win_calibrate.py --only vote_second_row --room \"방이름\""
                )
                raise SystemExit(1)
            import win32gui
            from kakaotalk_rpa.chat_harvest import _click_talkboard_vote_tab, open_talkboard_vote_tab
            from kakaotalk_rpa.platform.win.talkboard import (
                find_talkboard_panel,
                normalize_talkboard_panel,
            )
            from kakaotalk_rpa.platform.win.chat_window import find_chat_hwnd

            print(f"\n[준비] 톡게시판 열기: {room_query!r}")
            open_talkboard_vote_tab(pid, room_query, click_vote_tab=False)
            chat_hwnd = find_chat_hwnd(pid, room_query)
            panel = find_talkboard_panel(pid, chat_hwnd=chat_hwnd)
            if not panel:
                raise SystemExit(1)
            normalize_talkboard_panel(pid, panel.hwnd, chat_hwnd=chat_hwnd)
            _click_talkboard_vote_tab(pid)
            cal_rect = win32gui.GetWindowRect(panel.hwnd)
            print(f"  패널 rect: {cal_rect}")
            print("  → **두 번째** 투표 줄(07/05 등) **가운데**에 마우스")

        label = STEP1_LABELS[key]
        hint = STEP1_HINTS.get(key, "")
        prompt = f"[{key}] {label}"
        if hint:
            prompt += f"\n  {hint.replace(chr(10), chr(10)+'  ')}"
        x, y = _wait_mouse_capture(prompt)
        if key == POINT_CHAT_HEADER_MENU:
            pt = TopRightLayoutPoint.from_screen(cal_rect, x, y)
            set_top_right_point(key, pt, window_rect=cal_rect)
            print(
                f"  저장 비율: 오른쪽에서 {pt.x_from_right_frac*100:.2f}% 안쪽 · "
                f"위에서 {pt.y_from_top_frac*100:.2f}%"
            )
            for w in validate_point(key, pt, main_rect=cal_rect):
                print(f"  {w}")
        elif key == POINT_VOTE_TAB:
            pt = LayoutPixelPoint.from_screen(cal_rect, x, y)
            set_pixel_point(key, pt, window_rect=cal_rect)
            print(f"  저장 px: 셸 왼쪽 위 기준 {pt.x_px:.0f}px · {pt.y_px:.0f}px")
            for w in validate_pixel_point(key, pt):
                print(f"  {w}")
        else:
            pt = LayoutPoint.from_screen(cal_rect, x, y)
            set_point(key, pt, main_rect=cal_rect)
            print(
                f"  저장 비율: 왼쪽 {pt.x_frac*100:.2f}% · 위 {pt.y_frac*100:.2f}%"
            )
            for w in validate_point(key, pt, main_rect=cal_rect):
                print(f"  {w}")

    print(f"\n저장 완료: {DEFAULT_LAYOUT}")
    if is_step1_complete():
        print("1단계 보정(채팅 탭)이 등록되었습니다.")
    if is_step3_complete():
        print("3단계 보정(검색 후 방 행)이 등록되었습니다.")
    if get_top_right_point(POINT_CHAT_HEADER_MENU):
        print("4단계 보정(채팅창 메뉴)이 등록되었습니다.")
    if get_point(POINT_TALKBOARD_PANEL):
        print("톡게시판 패널 위치 보정이 등록되었습니다.")
    if get_pixel_point(POINT_VOTE_TAB):
        print("5단계 보정(투표 탭)이 등록되었습니다.")
    if get_point(POINT_VOTE_FIRST_ROW):
        print("6단계 보정(투표 목록 첫 행)이 등록되었습니다.")
    if get_point(POINT_VOTE_SECOND_ROW):
        print("6단계 보정(투표 목록 행 간격)이 등록되었습니다.")
    print("채팅방 검색은 Ctrl+F (chat_filter 좌표 불필요)")
    print("\n확인: python scripts/win_calibrate.py --show")


def show_points(*, room_query: str | None = None) -> None:
    from kakaotalk_rpa.ax import find_kakaotalk_pid, move_mouse
    from kakaotalk_rpa.platform.win.win32_ui import (
        _main_rect,
        describe_layout_point,
        fill_chat_filter,
        prepare_kakaotalk_window,
    )
    from kakaotalk_rpa.search import _input_query_for_search

    if not DEFAULT_LAYOUT.exists():
        print(f"보정 파일 없음: {DEFAULT_LAYOUT}")
        print("먼저: python scripts/win_calibrate.py")
        raise SystemExit(1)

    pid = find_kakaotalk_pid()
    prepare_kakaotalk_window(pid, switch_chat_tab=False)
    main = _main_rect(pid)
    points = all_screen_points(main)

    filtered_pt = None
    if get_point(POINT_FILTERED_ROOM_ROW):
        if room_query:
            fill_chat_filter(pid, _input_query_for_search(room_query))
            time.sleep(0.4)
        filtered_pt = screen_point(POINT_FILTERED_ROOM_ROW, main)
        if filtered_pt:
            points[POINT_FILTERED_ROOM_ROW] = filtered_pt

    if not points:
        print("저장된 좌표가 없습니다.")
        raise SystemExit(1)

    lines: list[str] = []
    show_keys = list(STEP1_POINTS)
    if get_point(POINT_FILTERED_ROOM_ROW):
        show_keys = list(STEP1_POINTS) + [POINT_FILTERED_ROOM_ROW]

    for key in show_keys:
        if key not in points and key != POINT_FILTERED_ROOM_ROW:
            continue
        label = STEP1_LABELS[key]
        if key == POINT_FILTERED_ROOM_ROW and filtered_pt:
            pt = filtered_pt
        elif key in points:
            pt = points[key]
        else:
            continue
        lines.append(describe_layout_point(main, pt, label))
        print(lines[-1])

    (ROOT / "win_coords_preview.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n3초 간격으로 마우스 이동 (Ctrl+C 중단)…")
    if get_point(POINT_FILTERED_ROOM_ROW) and not room_query:
        print("(filtered_room_row 확인 시 --room 으로 검색 후 위치 확인 권장)\n")
    else:
        print("(채팅방 검색은 Ctrl+F — chat_filter 좌표 미사용)\n")

    for key in show_keys:
        if key == POINT_FILTERED_ROOM_ROW:
            if not filtered_pt:
                continue
            x, y = filtered_pt
        elif key in points:
            x, y = points[key]
        else:
            continue
        print(f"→ {STEP1_LABELS[key]}")
        move_mouse(x, y)
        time.sleep(3)


def main() -> int:
    p = argparse.ArgumentParser(description="Windows RPA 마우스 보정")
    p.add_argument(
        "--only",
        choices=(*STEP1_POINTS, *STEP3_POINTS, *STEP4_POINTS, *STEP5_POINTS, *STEP6_POINTS, *STEP1_OPTIONAL),
        help="한 항목만 재보정",
    )
    p.add_argument("--room", help="filtered_room_row 보정·확인 시 검색어")
    p.add_argument("--show", action="store_true", help="저장된 위치로 마우스 이동")
    p.add_argument(
        "--skip-normalize",
        action="store_true",
        help="창 크기/위치 변경 없이 현재 창 기준으로 보정",
    )
    p.add_argument("--print", action="store_true", help="저장된 JSON 요약 출력")
    args = p.parse_args()

    if args.print:
        print(load_layout())
        return 0
    if args.show:
        show_points(room_query=args.room)
        return 0
    calibrate(only=args.only, skip_normalize=args.skip_normalize, room_query=args.room)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
