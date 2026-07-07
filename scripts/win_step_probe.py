#!/usr/bin/env python3
"""
Windows RPA 단계별 UI 점검 도구.

사용법:
  python scripts/win_step_probe.py --step 1
  python scripts/win_step_probe.py --step 2 -o step2.txt

결과는 UTF-8 파일로 저장 (콘솔 cp949 깨짐 방지).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STEPS = {
    1: "카카오톡 실행·메인 창·채팅 탭",
    2: "채팅방 목록 / 채팅방 필터 검색",
    3: "채팅방 메뉴 → ↓×3 톡게시판 선택",
    4: "톡게시판 창 + 공지 목록(첫 화면) 확인",
    5: "투표 탭 진입",
    6: "투표 카드 선택",
    7: "투표 상세 · 이전 댓글 보기",
    8: "댓글 URL 수집",
}


def _ensure_chat_room_open(
    pid: int,
    room: str,
    lines: list[str],
    *,
    do_open: bool,
) -> bool:
    """2단계 이후 전제: 채팅방 별도 창이 열려 있어야 3단계 가능."""
    from kakaotalk_rpa.platform.win.chat_window import find_chat_window_element
    from kakaotalk_rpa.platform.win.win32_ui import open_room_via_chat_filter
    from kakaotalk_rpa.search import find_chat_window_title

    el, title = find_chat_window_element(pid, room)
    if el:
        lines.append(f"[OK] 채팅방 이미 열림: {title!r}")
        return True
    if not do_open:
        lines.append("[INFO] 채팅방 미열림 — --click 시 검색·더블클릭으로 자동 오픈")
        lines.append(
            "  (선행) python scripts/win_calibrate.py --only filtered_room_row --room \"방이름\""
        )
        return False
    lines.append("[실행] 검색 + 더블클릭으로 채팅방 열기 …")
    open_room_via_chat_filter(pid, room)
    time.sleep(0.8)
    title = find_chat_window_title(pid, room)
    if title:
        lines.append(f"[OK] 채팅방 열림: {title!r}")
        return True
    lines.append("[FAIL] 채팅방 열기 실패 — filtered_room_row 재보정")
    return False


def probe_step1(lines: list[str]) -> None:
    import win32gui
    import win32process

    from kakaotalk_rpa.ax import (
        activate_app,
        app_root,
        collect_text_nodes,
        dump_tree,
        find_kakaotalk_pid,
        read_node,
    )
    from kakaotalk_rpa.platform.win.win32_ui import (
        _chat_tab_point,
        _collect_edits,
        _main_rect,
        _process_hwnds,
        _virtual_filter_rect,
        describe_layout_point,
        find_main_hwnd,
        is_chat_tab_active,
        layout_calibration_points,
        prepare_kakaotalk_window,
    )

    lines.append("=== 1단계: 카카오톡 실행·메인 창·채팅 탭 ===\n")

    try:
        pid = find_kakaotalk_pid()
    except Exception as exc:
        lines.append(f"[FAIL] 카카오톡 미실행: {exc}")
        lines.append("\n→ 카카오톡을 실행한 뒤 다시 실행하세요.")
        return

    lines.append(f"[OK] PID: {pid}")
    lines.append("\n[창 배치] 우측 1/3 너비 · 세로 최대 …")
    rect = prepare_kakaotalk_window(pid)
    lines.append(f"     적용 후 rect: {rect}")

    main_hwnd = find_main_hwnd(pid)
    try:
        mrect = win32gui.GetWindowRect(main_hwnd)
        cls = win32gui.GetClassName(main_hwnd)
        title = win32gui.GetWindowText(main_hwnd)
        lines.append(f"[OK] 메인 HWND: {main_hwnd}")
        lines.append(f"     class={cls!r} title={title!r}")
        lines.append(f"     rect (l,t,r,b)= {mrect}")
    except Exception as exc:
        lines.append(f"[FAIL] 메인 HWND: {exc}")

    filt_rect = _virtual_filter_rect(_main_rect(pid))
    lines.append("")
    for key, pt in layout_calibration_points(pid).items():
        name = {"chat_tab": "채팅 탭", "first_room_row": "첫 방 행"}.get(key, key)
        lines.append(describe_layout_point(rect, pt, name))
    lines.append(f"\n[필터 영역 rect] {filt_rect}")
    lines.append("\n→ 좌표 보정: python scripts/win_calibrate.py")
    lines.append("→ 보정 확인: python scripts/win_calibrate.py --show")

    edits = _collect_edits(pid)
    lines.append(f"\n[Win32 Edit 컨트롤] {len(edits)}개")
    for e in edits[:12]:
        lines.append(f"  hwnd={e.hwnd} rect={e.rect} text={e.text!r}")

    lines.append(f"\n[is_chat_tab_active] {is_chat_tab_active(pid)}")

    views: list[str] = []
    for hwnd in _process_hwnds(pid):
        t = win32gui.GetWindowText(hwnd)
        if "View" in t or "Ctrl" in t:
            views.append(f"  {win32gui.GetClassName(hwnd)} => {t}")
    lines.append("\n[EVA View/Ctrl 목록]")
    for v in sorted(set(views))[:20]:
        lines.append(v)

    root = app_root(pid)
    node = read_node(root)
    lines.append(f"\n[UIA 루트] role={node.role!r} title={node.title!r}")

    lines.append("\n[UIA 트리 depth≤4 (필터: Chat|Contact|Online)]")
    tree = dump_tree(root, max_depth=4, filter_text="Chat") or "(없음)"
    lines.append(tree[:3000])

    lines.append("\n[UIA 텍스트 샘플 (채팅방 이름 노출 여부)]")
    texts = collect_text_nodes(root, min_length=4)
    room_like = [
        t
        for t in texts
        if not any(
            x in t
            for x in (
                "http",
                "MOMENT",
                "Chrome",
                "카카오",
                "Ctrl_",
                "View_",
                "Online",
                "Contact",
                "ChatRoomList",
            )
        )
    ]
    for t in room_like[:15]:
        lines.append(f"  {t!r}")
    if not room_like:
        lines.append("  (채팅방 이름 텍스트 없음 — Win32/좌표 방식 필요 가능)")

    lines.append("\n--- 1단계 체크리스트 ---")
    lines.append("[ ] win_show_coords.py 실행 시 ①이 채팅 탭 위인가?")
    lines.append("[ ] ②가 채팅방 검색창(친구 검색 X)인가?")
    lines.append("[ ] ③이 목록 첫 번째 방 행 근처인가?")
    lines.append("[ ] 채팅/친구 탭 전환이 필요하면 알려주세요 (좌표 수정)")


def probe_step2(lines: list[str], room_query: str | None = None) -> None:
    import json

    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.platform.win.layout import is_step1_complete
    from kakaotalk_rpa.platform.win.win32_ui import (
        describe_layout_point,
        find_visible_chat_search_edit,
        is_chat_list_search_open,
        iter_win32_room_labels,
        layout_calibration_points,
        prepare_kakaotalk_window,
        probe_filter_search,
        _main_rect,
    )

    lines.append("=== 2단계: 채팅방 필터 검색 ===\n")

    if not is_step1_complete():
        lines.append("[FAIL] win_layout.json 1단계 보정 미완료")
        lines.append("→ python scripts/win_calibrate.py")
        return

    try:
        pid = find_kakaotalk_pid()
    except Exception as exc:
        lines.append(f"[FAIL] {exc}")
        return

    lines.append(f"[OK] PID: {pid}")
    rect = prepare_kakaotalk_window(pid)
    lines.append(f"[OK] 창 rect: {rect}")

    pts = layout_calibration_points(pid)
    lines.append("\n[보정 좌표]")
    for key, pt in pts.items():
        label = {"chat_tab": "채팅 탭", "first_room_row": "첫 방 행"}.get(key, key)
        lines.append(describe_layout_point(rect, pt, label))

    lines.append("\n[Win32 방 이름 — 필터 전 (열린 창 등)]")
    before = list(iter_win32_room_labels(pid))
    if before:
        for hwnd, text in before[:15]:
            lines.append(f"  hwnd={hwnd} => {text!r}")
    else:
        lines.append("  (없음)")

    query = room_query or "블로그"
    lines.append(f"\n[필터 검색 테스트] query={query!r} (채팅 탭 → Ctrl+F)")
    try:
        lines.append(f"  검색창 열림(검색 전): {is_chat_list_search_open(pid)}")
        before_edit = find_visible_chat_search_edit(pid)
        if before_edit:
            lines.append(f"  검색 Edit(전): text={before_edit.text!r} rect={before_edit.rect}")
        result = probe_filter_search(pid, query)
        lines.append(f"  검색창 열림(검색 후): {is_chat_list_search_open(pid)}")
        after_edit = find_visible_chat_search_edit(pid)
        if after_edit:
            lines.append(f"  검색 Edit(후): text={after_edit.text!r}")
    except Exception as exc:
        lines.append(f"[FAIL] 필터 입력: {exc}")
        return

    lines.append(f"  입력어(접두): {result['input_query']!r}")
    cx, cy = result["click_point"]
    lines.append(f"  필터 후 클릭 후보(첫 행): ({cx:.0f}, {cy:.0f})")

    lines.append("\n  Win32 매칭:")
    if result["win32_matches"]:
        for hwnd, text in result["win32_matches"]:
            lines.append(f"    hwnd={hwnd} => {text!r}")
    else:
        lines.append("    (없음 — 목록 텍스트는 HWND로 안 읽힘)")

    lines.append("\n  UIA 매칭:")
    if result["uia_matches"]:
        for t in result["uia_matches"]:
            lines.append(f"    {t!r}")
    else:
        lines.append("    (없음)")

    lines.append("\n--- 2단계 판정 ---")
    if result["win32_matches"]:
        lines.append("[OK] Win32로 방 이름 읽기 가능 → HWND 클릭 경로")
    else:
        lines.append("[INFO] 방 이름 텍스트 미노출 → 필터 후 방 행 더블클릭(3단계 전 준비)")
        lines.append("       필터에 검색어 넣은 뒤 목록에 1개만 남는지 눈으로 확인하세요.")

    lines.append("\n--- 2단계 체크리스트 ---")
    lines.append("[ ] 채팅 탭 선택 후 Ctrl+F 로 검색창이 열렸는가?")
    lines.append("[ ] 친구 추가 창이 아닌, 채팅방 목록 검색인가?")
    lines.append("[ ] 검색어가 입력됐고 목록이 줄었는가?")


def probe_step3(lines: list[str], room_query: str | None = None, *, do_click: bool = False) -> None:
    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.chat_harvest import enter_talkboard_via_menu
    from kakaotalk_rpa.platform.win.chat_window import (
        chat_window_rect,
        find_chat_window_element,
        resolve_header_menu_pos,
    )
    from kakaotalk_rpa.platform.win.layout import POINT_CHAT_HEADER_MENU, get_top_right_point
    from kakaotalk_rpa.platform.win.win32_ui import normalize_chat_window, prepare_kakaotalk_window
    from kakaotalk_rpa.room_registry import RoomRegistry

    lines.append("=== 3단계: 채팅방 메뉴 → ↓×3 톡게시판 선택 ===\n")

    registry = RoomRegistry.load(ROOT / "rooms.json")
    room = room_query or (registry.rooms[0].name if registry.rooms else None)
    if not room:
        lines.append("[FAIL] rooms.json 비어 있음")
        return

    try:
        pid = find_kakaotalk_pid()
    except Exception as exc:
        lines.append(f"[FAIL] {exc}")
        return

    lines.append(f"[OK] PID: {pid}")
    lines.append(f"[방] {room!r}")
    prepare_kakaotalk_window(pid)

    if not _ensure_chat_room_open(pid, room, lines, do_open=do_click):
        if not do_click:
            lines.append(
                f'\n  python scripts/win_step_probe.py --step 3 --room "{room}" --click'
            )
        lines.append("\n--- 3단계 체크리스트 ---")
        lines.append("[ ] 채팅방 별도 창이 열려 있는가?")
        lines.append("[ ] 삼선 메뉴 클릭 후 ↓×3 + Enter 로 톡게시판을 선택했는가?")
        return

    el, title = find_chat_window_element(pid, room)
    if el:
        normalize_chat_window(el.hwnd)
        rect = chat_window_rect(el.hwnd)
        lines.append(f"[OK] 채팅창 rect: {rect}")
        if get_top_right_point(POINT_CHAT_HEADER_MENU):
            lines.append("[보정] chat_header_menu (우상단 삼선)")
        mx, my, src = resolve_header_menu_pos(rect)
        lines.append(f"[메뉴 클릭 후보] ({mx:.0f}, {my:.0f}) source={src}")

    if do_click:
        result = enter_talkboard_via_menu(pid, room)
        lines.append(f"[결과] status={result.get('status')}")
        if result.get("error"):
            lines.append(f"  error: {result.get('error')}")
        if result.get("vote_detail_ready"):
            vd = result.get("vote_detail") or {}
            lines.append(
                f"  [지정 투표 상세] date={vd.get('primary_date')!r} "
                f"→ 메뉴 경로 생략, 7단계(댓글)로 진행 가능"
            )
        elif any(
            s.get("step") == "잘못된_투표상세_닫기"
            for s in (result.get("steps") or [])
        ):
            lines.append("  [잘못된 투표 상세] 닫음 → 삼선 메뉴·↓×3 경로 계속")
        lines.append(f"  menu_open={result.get('menu_open')} keyboard={result.get('keyboard_entered')}")
        lines.append(f"  skipped_menu={result.get('skipped_menu')}")
        menu = result.get("menu") or {}
        if menu.get("method"):
            lines.append(f"  menu_method={menu.get('method')} pos={menu.get('pos')}")
    else:
        lines.append("\n[INFO] 메뉴·키보드 실행: --click")
        lines.append(f'  python scripts/win_step_probe.py --step 3 --room "{room}" --click')

    lines.append("\n--- 3단계 체크리스트 ---")
    lines.append("[ ] 삼선(≡) 메뉴가 열렸는가?")
    lines.append("[ ] 커서 이탈 후 ↓×3 + Enter 로 톡게시판을 선택했는가?")


def probe_step4(lines: list[str], room_query: str | None = None, *, do_run: bool = False) -> None:
    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.chat_harvest import (
        enter_talkboard_via_menu,
        verify_talkboard_notice_screen,
    )
    from kakaotalk_rpa.platform.win.talkboard import find_talkboard_panel, is_talkboard_open
    from kakaotalk_rpa.platform.win.win32_ui import prepare_kakaotalk_window
    from kakaotalk_rpa.room_registry import RoomRegistry

    lines.append("=== 4단계: 톡게시판 창 + 공지 목록 확인 ===\n")

    registry = RoomRegistry.load(ROOT / "rooms.json")
    room = room_query or (registry.rooms[0].name if registry.rooms else None)
    if not room:
        lines.append("[FAIL] rooms.json 비어 있음")
        return

    try:
        pid = find_kakaotalk_pid()
    except Exception as exc:
        lines.append(f"[FAIL] {exc}")
        return

    lines.append(f"[OK] PID: {pid}")
    lines.append(f"[방] {room!r}")
    prepare_kakaotalk_window(pid)

    panel = find_talkboard_panel(pid)
    if panel:
        lines.append(f"[INFO] 톡게시판 패널 이미 감지: {panel._label}")
    elif do_run:
        if not _ensure_chat_room_open(pid, room, lines, do_open=True):
            return
        s3 = enter_talkboard_via_menu(pid, room)
        lines.append(f"[3단계 선행] status={s3.get('status')}")
        if s3.get("status") != "ok":
            if s3.get("error"):
                lines.append(f"  error: {s3.get('error')}")
            return
    else:
        lines.append("[INFO] 톡게시판 미열림 — --click 시 3단계 후 확인")
        lines.append(f'  python scripts/win_step_probe.py --step 4 --room "{room}" --click')
        lines.append("\n--- 4단계 체크리스트 ---")
        lines.append("[ ] MoimFeedView 톡게시판 창이 보이는가?")
        lines.append("[ ] 첫 화면이 **공지 목록**(댓글 수 표시)인가?")
        return

    if do_run and not is_talkboard_open(pid):
        lines.append("[WARN] 패널 미감지 — 3단계 재시도 후 확인")
        s3 = enter_talkboard_via_menu(pid, room)
        verify = verify_talkboard_notice_screen(
            pid,
            chat_hwnd=s3.get("chat_hwnd"),
            menu_info=s3.get("menu"),
            menu_pos=s3.get("menu_pos"),
            skipped_menu=bool(s3.get("skipped_menu")),
        )
    else:
        verify = verify_talkboard_notice_screen(pid)

    lines.append(f"[결과] status={verify.get('status')}")
    if verify.get("error"):
        lines.append(f"  error: {verify.get('error')}")
    lines.append(f"  panel={verify.get('panel_found')} screen={verify.get('screen')!r}")
    lines.append(
        f"  on_notice_tab={verify.get('on_notice_tab')} "
        f"댓글수={verify.get('comment_hits')} "
        f"참여상태={verify.get('vote_status_hits')}"
    )
    if verify.get("panel_label"):
        lines.append(f"  panel_label={verify.get('panel_label')!r}")

    lines.append("\n--- 4단계 체크리스트 ---")
    lines.append("[ ] 톡게시판(MoimFeedView) 창이 열렸는가?")
    lines.append("[ ] 공지 탭 · 공지 목록(댓글 N)이 첫 화면인가? (투표 탭 X)")


def probe_step5(lines: list[str], room_query: str | None = None, *, do_run: bool = False) -> None:
    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.chat_harvest import (
        _click_talkboard_vote_tab,
        _panel_tab_signature,
        open_talkboard,
    )
    from kakaotalk_rpa.room_registry import RoomRegistry

    lines.append("=== 5단계: 투표 탭 진입 ===\n")
    registry = RoomRegistry.load(ROOT / "rooms.json")
    room = room_query or (registry.rooms[0].name if registry.rooms else None)
    if not room:
        lines.append("[FAIL] rooms.json 비어 있음")
        return

    try:
        pid = find_kakaotalk_pid()
    except Exception as exc:
        lines.append(f"[FAIL] {exc}")
        return

    lines.append(f"[방] {room!r}")

    if do_run:
        board = open_talkboard(pid, room)
        if board.get("status") != "ok":
            lines.append(f"[4단계] status={board.get('status')} error={board.get('error')}")
            return
        lines.append(
            f"[4단계] OK screen={board.get('screen')!r} "
            f"댓글수={board.get('comment_hits')}"
        )
        tab = _click_talkboard_vote_tab(pid)
        lines.append(
            f"[5단계] verified={tab.get('verified')} method={tab.get('method')} pos={tab.get('pos')}"
        )
        after = tab.get("after") or {}
        lines.append(
            f"  screen={after.get('screen')} "
            f"참여상태={after.get('vote_status_hits')} "
            f"투표제목={after.get('vote_count', 0)}"
        )
    else:
        sig = _panel_tab_signature(pid)
        lines.append(f"[현재 패널] has_panel={sig.get('has_panel')}")
        lines.append(f"  댓글수(공지)={sig.get('notice_hits')} 참여상태(투표)={sig.get('vote_status_hits')} screen={sig.get('screen')}")
        lines.append("\n[INFO] 전체 흐름 실행: --click")
        lines.append(f'  python scripts/win_step_probe.py --step 5 --room "{room}" --click')
        lines.append("  또는: python test_talkboard.py")

    lines.append("\n--- 5단계 체크리스트 ---")
    lines.append("[ ] 공지 목록에서 **투표 탭**으로 전환되는가?")
    lines.append("[ ] 목록에 참여완료/미완료/종료 등 투표 상태가 보이는가?")


def probe_step6(lines: list[str], room_query: str | None = None, *, do_run: bool = False) -> None:
    from kakaotalk_rpa.ax import find_kakaotalk_pid
    from kakaotalk_rpa.chat_harvest import (
        _click_talkboard_vote_tab,
        _click_talkboard_vote_title,
        list_talkboard_votes,
        open_talkboard_vote_tab,
        select_vote_cards,
    )
    from kakaotalk_rpa.room_registry import RoomRegistry

    lines.append("=== 6단계: 투표 카드 선택 ===\n")
    registry = RoomRegistry.load(ROOT / "rooms.json")
    room_rec = None
    if room_query:
        room_rec = registry.get_by_name(room_query)
    if not room_rec and registry.rooms:
        room_rec = registry.rooms[0]
    if not room_rec:
        lines.append("[FAIL] rooms.json 비어 있음")
        return

    room = room_rec.name
    settings = room_rec.votes
    lines.append(f"[방] {room!r}")
    lines.append(
        f"[설정] count={settings.effective_count()} patterns={settings.title_patterns} "
        f"target_date={settings.target_date!r} row_index={settings.effective_row_index()}"
    )

    try:
        pid = find_kakaotalk_pid()
    except Exception as exc:
        lines.append(f"[FAIL] {exc}")
        return

    if do_run:
        result = open_talkboard_vote_tab(pid, room)
        lines.append(f"[톡게시판] status={result.get('status')}")
        if result.get("error"):
            lines.append(f"  note: {result.get('error')}")
        if result.get("status") != "ok":
            tab_retry = _click_talkboard_vote_tab(pid)
            lines.append(
                f"[투표탭 재시도] verified={tab_retry.get('verified')} "
                f"pos={tab_retry.get('pos')}"
            )
            if not tab_retry.get("verified"):
                tab_retry2 = _click_talkboard_vote_tab(pid)
                lines.append(
                    f"[투표탭 재시도2] verified={tab_retry2.get('verified')} "
                    f"pos={tab_retry2.get('pos')}"
                )

        cards = list_talkboard_votes(pid, title_patterns=settings.title_patterns)
        titles = [t for _e, t, _y in cards]
        lines.append(f"[목록] {len(cards)}개: {titles[:6]}")
        selected = select_vote_cards(cards, settings)
        if not selected:
            lines.append("[FAIL] 조건에 맞는 투표 없음")
            return

        for el, vote_title in selected:
            row_i = settings.effective_row_index()
            lines.append(f"[선택] row_index={row_i} → {vote_title!r}")
            from kakaotalk_rpa.platform.win.talkboard import (
                find_talkboard_panel,
                resolve_vote_row_click_pos,
                talkboard_screen_state_win,
            )
            from kakaotalk_rpa.chat_harvest import _session_chat_hwnd

            panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
            if panel:
                st = talkboard_screen_state_win(panel.hwnd)
                lines.append(
                    f"[화면] {st.get('screen')} date={st.get('primary_date')!r} "
                    f"댓글={st.get('comment_hits')} 참여={st.get('vote_status_hits')} "
                    f"rect={st.get('panel_rect')}"
                )
                pos = resolve_vote_row_click_pos(panel.hwnd, row_i)
                if pos:
                    lines.append(f"[좌표] row {row_i} → {pos}")
            info = _click_talkboard_vote_title(
                pid,
                vote_title,
                title_element=el,
                target_date_labels=settings.target_date_labels(),
                row_index=row_i,
            )
            if info.get("screen"):
                sc = info["screen"]
                lines.append(
                    f"[결과화면] {sc.get('screen')} date={sc.get('primary_date')!r}"
                )
            lines.append(
                f"[클릭] {vote_title[:50]!r} ok={info.get('ok')} "
                f"method={info.get('method')} detail={info.get('detail')}"
            )
    else:
        lines.append("\n[INFO] 실행: --click")
        lines.append(f'  python scripts/win_step_probe.py --step 6 --room "{room}" --click')

    lines.append("\n--- 6단계 체크리스트 ---")
    lines.append("[ ] title_patterns에 맞는 투표가 목록에 보이는가?")
    lines.append("[ ] 클릭 후 투표 상세(댓글) 화면으로 들어가는가?")


def main() -> int:
    p = argparse.ArgumentParser(description="Windows RPA 단계별 UI 점검")
    p.add_argument("--step", type=int, default=1, choices=sorted(STEPS))
    p.add_argument("--room", help="2~6단계 테스트용 방 이름")
    p.add_argument("--click", action="store_true", help="3~6단계: 실제 클릭/실행")
    p.add_argument(
        "--force",
        action="store_true",
        help="선행 단계 미확정이어도 프로브 실행",
    )
    p.add_argument(
        "--confirm",
        action="store_true",
        help="프로브 성공 후 해당 단계를 확정 등록",
    )
    p.add_argument("-o", "--output", type=Path, help="결과 파일 (기본: win_step_N.txt)")
    args = p.parse_args()

    from kakaotalk_rpa.platform.win.steps_lock import check_prerequisites, confirm_step

    ok_pre, pre_msg = check_prerequisites(args.step, force=args.force)
    if not ok_pre:
        print(pre_msg)
        return 2

    lines: list[str] = [f"단계 {args.step}: {STEPS[args.step]}\n"]
    if args.step == 1:
        probe_step1(lines)
    elif args.step == 2:
        probe_step2(lines, room_query=args.room)
    elif args.step == 3:
        probe_step3(lines, room_query=args.room, do_click=args.click)
    elif args.step == 4:
        probe_step4(lines, room_query=args.room, do_run=args.click)
    elif args.step == 5:
        probe_step5(lines, room_query=args.room, do_run=args.click)
    elif args.step == 6:
        probe_step6(lines, room_query=args.room, do_run=args.click)
    else:
        lines.append(f"단계 {args.step} 프로브는 아직 준비 중입니다.")
        lines.append("이전 단계 확인 후 요청해 주세요.")

    out = args.output or ROOT / f"win_step_{args.step}.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"저장: {out}")

    if args.confirm:
        confirm_step(args.step)
        print(f"단계 {args.step} 확정 등록됨. (win_steps_lock.json)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
