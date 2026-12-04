"""Windows — 톡게시판 패널·드롭다운 메뉴 감지."""

from __future__ import annotations

import difflib
import json
import re
import time
from pathlib import Path
from typing import Optional, Sequence

import win32gui

from kakaotalk_rpa.platform.win.ax import HwndElement
from kakaotalk_rpa.platform.win.win32_ui import _get_text, _process_hwnds

MENU_MARKERS = ("채팅방 URL 복사", "채팅방 서랍", "톡게시판", "채팅방 설정")

# 내부 윈도우 클래스 이름 — 실제 화면 내용이 아니라 Win32 자식 창 순회
# (`_child_texts`)가 클래스명을 텍스트처럼 주워오는 경우가 있다(2026-07-08
# 실사용자 로그로 확인: 수동 모드에서 상세 화면이 뻔히 보이는데도 이
# 문자열들 + 댓글창 placeholder + 방 이름 4개만 잡혀 "충분한 텍스트를
# 찾았다"고 오판, OCR 폴백을 안 타서 실제 내용을 하나도 못 읽음).
_WINDOW_CLASS_MARKERS = ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")

_VOTE_TITLE_SKIP = frozenset(
    {
        "투표",
        "공지",
        "일정",
        "퀴즈",
        "참여",
        "투표하러 가기",
        "상세보기",
        "진행 중인 투표",
        "종료된 투표",
    }
)

_VOTE_DETAIL_MARKERS = (
    "이전 댓글 보기",
    "다시 투표하기",
    "투표 마감",
    "종료된 투표입니다",
)
_VOTE_LIST_MARKERS = (
    "진행 중인 투표",
    "종료된 투표",
    "공개투표로 확인",
)
# 날짜 표기가 "07/06"처럼 슬래시 형태인 방이 대부분이었지만, count>1(투표
# 카드 여러 개) 방 중에는 "7월 7일"처럼 한글 표기를 쓰는 경우가 있다
# (2026-07-07 실사용자 로그로 확인 — 이슈 70에서 `is_vote_list_title`은
# 두 표기를 다 인정하도록 고쳤지만, 정작 날짜 "값"을 뽑아내는 이 정규식은
# 슬래시 전용으로 남아 있어 "7월 7일" 방은 카드는 찾아도 날짜 검증
# (`detail_matches_target_date`)이 항상 실패하는 갭이 있었다). 두 표기
# 모두 인정 — 그룹 1·2는 슬래시 형태, 3·4는 한글 표기 형태.
# 한글 표기는 끝의 "일"을 요구하지 않는다 — OCR이 "11월15일"을 "11월15읟"으로
# 읽어 상세 화면 날짜 검증이 매번 실패한 사례가 있다(2026-11-15 실측).
_VOTE_DATE_IN_TITLE = re.compile(
    r"(\d{1,2})\s*/\s*(\d{1,2})|(\d{1,2})\s*월\s*(\d{1,2})(?!\d)"
)


def _vote_date_from_match(m: "re.Match[str]") -> tuple[int, int]:
    if m.group(1) is not None:
        return int(m.group(1)), int(m.group(2))
    return int(m.group(3)), int(m.group(4))
# 톡게시판 네트워크 오류 알림 — 실측 스크린샷으로 정확한 문구 확인(2026-07-06):
# "네트워크 연결상태를 확인하거나 잠시 후 다시 시도해 주세요. (504)"
_NETWORK_ERROR_MARKERS = (
    "네트워크 연결상태",
    "네트워크 연결",
    "네트워크 상태",
    "일시적인 오류",
    "다시 시도해",
    "불러올 수 없",
    "잠시 후 다시",
)
# 목록 행 구분 (사용자 실측): 댓글 수 → 공지, 참여상태 → 투표
# OCR이 "댓글"을 "덧글"·"닷글"·"댔글"로 읽는 일이 흔하다(ocr.COMMENT_WORD_VARIANTS)
# — "댓글"만 인정하면 공지 목록인데도 댓글 수 표시를 하나도 못 세어 공지로
# 판별하지 못한다(2026-11-15 실측: 4·5번 방이 톡게시판 진입 직후 실패).
_COMMENT_COUNT_RE = re.compile(r"(?:댓글|덧글|닷글|댔글)\s*\d+|\d+\s*(?:댓글|덧글|닷글|댔글)")
_VOTE_PARTICIPATION_MARKERS = (
    "참여완료",
    "참여 미완료",
    "참여미완료",
    "미참여",
    "미완료",
    "종료됨",
    "종료",
    "진행 중",
)


def is_dropdown_menu_open(pid: int, menu_pos: tuple[float, float]) -> bool:
    """드롭다운 메뉴 열림 여부 (UIA/Win32 텍스트)."""
    from kakaotalk_rpa.ax import app_root, iter_static_text_values

    mx, my = menu_pos
    try:
        root = app_root(pid)
        for _el, text in iter_static_text_values(root, max_depth=24):
            if text in MENU_MARKERS:
                return True
            if "톡게시판" in text or "채팅방 서랍" in text:
                return True
    except Exception:
        pass
    # Win32: 팝업 메뉴·EVA 자식 창 텍스트
    for hwnd in _process_hwnds(pid):
        if not win32gui.IsWindowVisible(hwnd):
            continue
        t = _get_text(hwnd)
        if t in MENU_MARKERS:
            return True
        if any(m in t for m in ("톡게시판", "채팅방 서랍", "채팅방 설정")):
            return True
        try:
            cls = win32gui.GetClassName(hwnd)
        except Exception:
            cls = ""
        if cls in ("#32768", "EVA_Window_Dblclk", "EVA_ChildWindow"):
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                continue
            if not (mx - 80 <= (l + r) / 2 <= mx + 120 and my - 30 <= t <= my + 450):
                continue
            for child in _child_texts(hwnd):
                if child in MENU_MARKERS or "톡게시판" in child:
                    return True
    return False


def _child_texts(hwnd: int, depth: int = 4) -> list[str]:
    out: list[str] = []

    def walk(h: int, d: int) -> None:
        if d > depth:
            return
        t = _get_text(h)
        if t:
            out.append(t)
        try:
            win32gui.EnumChildWindows(
                h,
                lambda c, _: (walk(c, d + 1), True)[1],
                None,
            )
        except Exception:
            pass

    walk(hwnd, 0)
    return out


def _panel_texts(panel_hwnd: int) -> list[str]:
    """톡게시판 패널 내 텍스트 (Win32 재귀 + UIA + OCR 폴백).

    MoimFeedView는 커스텀 렌더링이라 Win32/UIA로는 패널 라벨·방 이름 정도만
    잡히고 실제 목록/상세 내용은 전혀 노출되지 않는다(2026-07-06 실측 확인).
    그 경우에만 화면을 캡처해 OCR로 보충한다(항상 OCR 하지 않는 이유는 비용 —
    이 함수는 폴링 루프에서 자주 호출됨).
    """
    seen: set[str] = set()
    out: list[str] = []
    for t in _child_texts(panel_hwnd, depth=10):
        t = t.strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    try:
        import uiautomation as auto
        from kakaotalk_rpa.platform.win.ax import iter_static_text_values

        ctrl = auto.ControlFromHandle(panel_hwnd)
        if ctrl:
            for _el, val in iter_static_text_values(ctrl, max_depth=14):
                val = val.strip()
                if val and val not in seen:
                    seen.add(val)
                    out.append(val)
    except Exception:
        pass

    # "충분한 텍스트를 찾았다"는 판단에서 내부 윈도우 클래스명(실제 화면
    # 내용이 아님)은 세지 않는다 — 이것들만 잡히고도 개수가 넘어가 OCR
    # 폴백을 건너뛰면, 상세 화면이 실제로 떠 있어도 아무 내용도 못 읽는다.
    real_texts = [
        t
        for t in out
        if len(t) > 1 and not any(m in t for m in _WINDOW_CLASS_MARKERS)
    ]
    if len(real_texts) <= 2:
        from kakaotalk_rpa.platform.win.ocr import invalidate, ocr_lines_hwnd

        ocr_lines = ocr_lines_hwnd(panel_hwnd)
        if not ocr_lines:
            # OCR도 아무 텍스트를 못 찾으면 검은 화면(리사이즈 후 커스텀 렌더링이
            # 다시 그려지지 않는 경우)일 가능성이 높다(2026-07-06 실측 확인).
            # 이 복구는 verify_talkboard_notice_screen 하나에만 있었는데, 목록
            # 조회·탭 전환 등 _panel_texts를 쓰는 모든 호출부에서 똑같이 겪는
            # 문제라 여기(공통 진입점)에서 한 번 더 강제 리페인트 후 재시도한다.
            from kakaotalk_rpa.platform.win.win32_ui import _force_repaint

            _force_repaint(panel_hwnd)
            shell = _top_level_eva_hwnd(panel_hwnd)
            if shell and shell != panel_hwnd:
                _force_repaint(shell)
            invalidate(panel_hwnd)
            ocr_lines = ocr_lines_hwnd(panel_hwnd)

        for t in ocr_lines:
            t = t.strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
    return out


def _normalize_mm_dd(month: int, day: int) -> str:
    return f"{month:02d}/{day:02d}"


def _extract_vote_title_dates(texts: Sequence[str]) -> list[str]:
    """
    투표 제목("07/10 금요일 공감&투표 ⋰.˙°⌒" 형태)에서 날짜를 뽑는다.

    winocr이 이 제목 한 줄을 두 줄로 쪼개 인식하는 경우가 있다(2026-07-09
    사용자 스크린샷으로 확인 — 상단 배너 유무에 따라 제목 줄 렌더링이
    달라지고, 뒤에 붙은 장식용 특수문자(⋰.˙°⌒ 등)가 winocr의 줄 구분을
    흔드는 것으로 추정). 날짜와 "공감"/"투표"가 서로 다른 줄로 쪼개지면
    아래 단일 줄 검사만으로는 못 찾으므로, 인접한 두 줄을 이어붙인 것도
    후보로 같이 검사한다 — "이전 댓글 보기" 버튼 인식
    (`find_prev_comment_button_pos`)에서 이미 쓰던 것과 동일한 보정 방식.
    """
    texts_list = list(texts)
    candidates: list[str] = list(texts_list)
    candidates.extend(
        f"{texts_list[i]} {texts_list[i + 1]}" for i in range(len(texts_list) - 1)
    )

    dates: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        t = raw.strip()
        if not _VOTE_DATE_IN_TITLE.search(t):
            continue
        if "공감" not in t and "투표" not in t:
            continue
        if len(t) > 90:
            continue
        m = _VOTE_DATE_IN_TITLE.search(t)
        if not m:
            continue
        label = _normalize_mm_dd(*_vote_date_from_match(m))
        if label not in seen:
            seen.add(label)
            dates.append(label)
    return dates


def _count_board_list_titles(texts: Sequence[str]) -> int:
    """
    한 화면에 나란히 있는 일정·투표 카드 제목 수.

    일정 목록은 '11/20 공감1 링크 참여'처럼 날짜가 제목에 있고, 그 아래
    '2026년 11월 19일 오전 1:00' 같은 기간이 따로 있다. 제목이 두 개 이상이면
    상세가 아니다. 기간 줄(년·오전·오후)은 제목으로 세지 않는다.
    """
    hits = 0
    for raw in texts:
        t = raw.strip()
        if len(t) < 4 or len(t) > 80:
            continue
        if any(marker in t for marker in ("오전", "오후", "년", "상세보기", "톡게시판")):
            continue
        # 일정 왼쪽 칸은 '11.19'처럼 점으로 찍힌다(2026-11-20 하트방).
        # 슬래시 제목만 세면 한 줄로 보여 목록이 아니라고 판단하고 클릭을 멈춘다.
        if _VOTE_TITLE_DATE_RE.search(t) or _BOARD_DOT_DATE_RE.search(t):
            hits += 1
    return hits


def _count_notice_list_markers(texts: Sequence[str]) -> int:
    """공지 목록 — 행마다 댓글 수가 보이면 히트."""
    hits = 0
    for raw in texts:
        t = raw.strip()
        if not t or len(t) > 40:
            continue
        if _COMMENT_COUNT_RE.search(t):
            hits += 1
            continue
        # Win32/UIA가 "댓글" "3" 으로 쪼개는 경우
        if t == "댓글":
            hits += 1
    return hits


def _count_vote_list_markers(texts: Sequence[str]) -> int:
    """
    투표 목록 — 참여완료·미완료·종료 배지.
    OCR이 "참여완료"를 "참여 완료"처럼 중간에 공백을 넣어 인식하는 경우가
    있어(2026-07-06 실측) 공백을 제거한 문자열로도 매칭한다.
    """
    hits = 0
    for raw in texts:
        t = raw.strip()
        if not t or len(t) > 24:
            continue
        t_nospace = re.sub(r"\s+", "", t)
        if any(m in t or m in t_nospace for m in _VOTE_PARTICIPATION_MARKERS):
            hits += 1
    return hits


def infer_feed_list_kind(texts: Sequence[str]) -> Optional[str]:
    """
    MoimFeedView 목록이 공지 탭인지 투표 탭인지.
    - 댓글 수 표시 → notice
    - 참여완료/미완료/종료 표시 → vote_list
    """
    comment_hits = _count_notice_list_markers(texts)
    vote_hits = _count_vote_list_markers(texts)
    if vote_hits > 0 and vote_hits >= comment_hits:
        return "vote_list"
    if comment_hits > 0 and comment_hits > vote_hits:
        return "notice"
    if vote_hits > 0:
        return "vote_list"
    if comment_hits > 0:
        return "notice"
    return None


def _content_score_from_texts(joined: str) -> float:
    """joined 텍스트만으로 계산하는 '본문이 실제로 보이는 패널인지' 점수."""
    from kakaotalk_rpa.platform.win.ocr import COMMENT_WORD_VARIANTS

    score = 0.0
    if "진행 중인 투표" in joined:
        score += 12.0
    if "상세보기" in joined:
        score += 10.0
    if any(f"이전 {v} 보기" in joined for v in COMMENT_WORD_VARIANTS):
        score += 8.0
    if "다시 투표하기" in joined:
        score += 6.0
    if "공감&투표" in joined:
        score += 4.0
    if "공개투표로 확인" in joined:
        score += 2.0
    if "명 읽음" in joined or "📢" in joined:
        score += 2.0
    return score


def _panel_content_score(panel_hwnd: int) -> float:
    """톡게시판 본문이 실제로 보이는 패널인지 점수."""
    texts = _panel_texts(panel_hwnd)
    joined = " ".join(texts)
    return _content_score_from_texts(joined)


def talkboard_screen_state_win(panel_hwnd: int) -> dict:
    """
    톡게시판 화면 상태 (Win32+UIA 텍스트 기반).
    screen: notice | vote_list | vote_detail | unknown
    """
    texts = _panel_texts(panel_hwnd)
    joined = " ".join(texts)
    vote_dates = _extract_vote_title_dates(texts)
    primary_date: Optional[str] = None
    for t in texts:
        if "공감&투표" in t or (
            len(t) < 80 and _VOTE_DATE_IN_TITLE.search(t) and "공감" in t
        ):
            m = _VOTE_DATE_IN_TITLE.search(t)
            if m:
                primary_date = _normalize_mm_dd(*_vote_date_from_match(m))
                break
    if primary_date is None and vote_dates:
        primary_date = vote_dates[0]

    screen = "unknown"
    comment_hits = _count_notice_list_markers(texts)
    vote_status_hits = _count_vote_list_markers(texts)
    feed_kind = infer_feed_list_kind(texts)

    # 아래 세 판별 함수(원래는 각자 panel_hwnd로 _panel_texts를 다시 조회했음)를
    # 전부 texts 기반 버전으로 바꿔, 이미 위에서 가져온 texts를 그대로 재사용
    # 한다 — 예전엔 이 함수 하나 안에서 OCR 캡처가 최대 4번(texts 자체 +
    # vote_detail_open_win + vote_list_visible_win + _panel_content_score)
    # 중복 실행돼 호출 하나가 크게 느려졌을 뿐 아니라, 서로 다른 시점에 캡처된
    # 스냅샷이 어긋나 "화면엔 상세 문구가 분명히 보이는데 screen은
    # vote_detail이 아님"으로 판정되는 불일치까지 만들었다(2026-07-07 실측 —
    # 로그의 텍스트샘플엔 "이전 덧글 보기"가 뻔히 보이는데 상세 미확인 처리).
    # 일정 목록은 참여 배지·'진행 중인 투표'가 없고 제목마다 날짜가 있다.
    # 제목이 여러 개면 상세가 아닌데, 날짜 하나만 보고 상세로 보면 클릭을
    # 건너뛴다(2026-11-20 달달방: 목록인 채로 '이미 상세'로 처리됨).
    # 공지 목록도 제목에 날짜가 있다(하트방 '11/19 하트만 링크는 최대 2개').
    # 댓글 수가 보이면 공지이므로 여기서 목록(vote_list)으로 바꾸지 않는다.
    multi_list = (
        _count_board_list_titles(texts) >= 2
        and not _texts_have_detail_signal(texts)
        and feed_kind != "notice"
    )
    if multi_list:
        screen = "vote_list"
    elif _vote_detail_signal_from_texts(texts):
        screen = "vote_detail"
    elif feed_kind == "vote_list":
        screen = "vote_list"
    elif feed_kind == "notice":
        screen = "notice"
    elif _vote_list_signal_from_texts(texts):
        screen = "vote_list"
    elif "진행 중인 투표" in joined or (
        "종료된 투표" in joined and "상세보기" not in joined
    ):
        screen = "vote_list"
    elif any(k in joined for k in ("📢", "명 읽음")) or (
        "공지" in joined and "진행 중인 투표" not in joined
    ):
        screen = "notice"
    elif (
        primary_date
        and _count_board_list_titles(texts) <= 1
        and vote_status_hits == 0
        and not any(m in joined for m in _VOTE_LIST_MARKERS)
    ):
        # "이전 댓글 보기" 등 상세 전용 문구를 OCR이 못 읽어 위 분기에 전부
        # 걸리지 않았더라도(2026-07-06 실측: 실제로는 상세 화면에 이미
        # 진입했는데 인식하지 못해 남은 후보를 계속 잘못 클릭한 사례),
        # 목록 마커·참여 배지 없이 투표 제목(날짜) 하나만 보이면 목록이
        # 아니라 상세 화면일 가능성이 훨씬 높다 — 마지막 보루로 상세로 간주.
        screen = "vote_detail"

    try:
        panel_rect = win32gui.GetWindowRect(panel_hwnd)
    except Exception:
        panel_rect = None

    return {
        "screen": screen,
        "primary_date": primary_date,
        "vote_dates": vote_dates,
        "comment_hits": comment_hits,
        "vote_status_hits": vote_status_hits,
        "feed_kind": feed_kind,
        "text_sample": texts[:12],
        "panel_rect": panel_rect,
        "content_score": _content_score_from_texts(joined),
        "has_panel": True,
    }


def has_network_error_win(panel_hwnd: int) -> bool:
    """
    톡게시판 위에 네트워크 오류 알림("네트워크 연결상태를 확인하거나 잠시
    후 다시 시도해 주세요. (504)" 등, 2026-07-06 실측 스크린샷 확인)이 떠
    있는지. 이 알림은 '확인' 버튼 하나짜리 표준 모달 대화상자라 감지만 하고,
    닫는 건 호출부에서 Enter 키로 처리한다.
    """
    texts = _panel_texts(panel_hwnd)
    joined = " ".join(texts)
    return any(m in joined for m in _NETWORK_ERROR_MARKERS)


def _line_matches_target_date(text: str, target_labels: Sequence[str]) -> bool:
    """제목에 공감/투표가 없는 일정 상세의 날짜.

    '11/20 하트만 링크는 최대 2개', '2026년 11월 20일 (금)' 둘 다 11/20이다.
    시간 줄(오전/오후)은 날짜가 아니다.
    """
    t = text.strip()
    if not t or len(t) > 90:
        return False
    if "오전" in t or "오후" in t:
        return False
    header = ("년" in t and "월" in t) or bool(
        re.match(r"\d{1,2}\s*[/.]\s*\d{1,2}", t)
    )
    if not header:
        return False
    m = _VOTE_DATE_IN_TITLE.search(t)
    if not m:
        return False
    label = _normalize_mm_dd(*_vote_date_from_match(m))
    return any(lbl in label or label in lbl for lbl in target_labels)


def detail_matches_target_date(
    panel_hwnd: int,
    target_labels: Sequence[str],
) -> bool:
    if not target_labels:
        return True
    state = talkboard_screen_state_win(panel_hwnd)
    if state.get("screen") != "vote_detail":
        return False
    primary = state.get("primary_date")
    if primary and any(lbl in primary or primary in lbl for lbl in target_labels):
        return True
    for d in state.get("vote_dates") or []:
        if any(lbl in d or d in lbl for lbl in target_labels):
            return True
    # 일정 상세는 제목에 '공감'/'투표'가 없어 primary_date가 비어 있다
    # (2026-11-20 하트방: 상세는 열렸는데 date=None으로 닫힘).
    return any(
        _line_matches_target_date(t, target_labels) for t in _panel_texts(panel_hwnd)
    )


def resolve_detail_back_click_pos(panel_hwnd: int) -> tuple[float, float]:
    """상세 화면 왼쪽 위 뒤로가기(←) 버튼. 좌표 클릭은 제목 줄에 맞는다."""
    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    w, h = max(1, pr - pl), max(1, pb - pt)
    return pl + w * 0.06, pt + h * 0.045


# 댓글 영역에서 Tab을 이 횟수만큼 누르면 ← 로 포커스가 간다(2026-11-16 사용자 확인).
_DETAIL_BACK_TABS = 3
_VK_TAB = 0x09
_VK_SPACE = 0x20


def click_detail_back_win(
    panel_hwnd: int,
    *,
    pid: Optional[int] = None,
    chat_hwnd: Optional[int] = None,
    allow_esc: bool = True,
) -> bool:
    """상세 → 목록. Tab으로 ← 에 포커스를 옮기고 Space로 누른다.

    창 높이의 4.5% 지점 클릭은 제목 줄에 맞아 나가지 못했다(2026-11-16
    16:13 로그, pos=(947,112)). 키 입력은 톡게시판 셸에 포커스가 있어야 한다.
    allow_esc=False 이면 상세 OCR이 남아 있어도 Esc를 누르지 않는다.
    """
    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.win.ax import _ensure_foreground, press_shortcut
    from kakaotalk_rpa.platform.keys import ESCAPE_KEY
    from kakaotalk_rpa.platform.win.ocr import invalidate

    shell = None
    if pid:
        shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
    if not shell:
        shell = _top_level_eva_hwnd(panel_hwnd) or panel_hwnd
    focused = _ensure_foreground(shell)
    trace(
        f"상세 뒤로가기 키 Tab×{_DETAIL_BACK_TABS} Space "
        f"hwnd={shell} focus={focused}"
    )
    for _ in range(_DETAIL_BACK_TABS):
        press_shortcut(_VK_TAB)
        time.sleep(0.06)
    press_shortcut(_VK_SPACE)
    time.sleep(0.45)
    invalidate(panel_hwnd)
    if allow_esc and vote_detail_open_win(panel_hwnd):
        press_shortcut(ESCAPE_KEY)
        time.sleep(0.35)
    return not vote_detail_open_win(panel_hwnd)


def _clamp_to_panel(panel_hwnd: int, x: float, y: float) -> tuple[float, float]:
    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    return max(pl + 8, min(x, pr - 8)), max(pt + 8, min(y, pb - 8))


def is_on_vote_tab_win(
    panel_hwnd: int,
    *,
    pid: int = 0,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """투표 탭(목록·상세) 화면인지."""
    _ = pid
    _ = chat_hwnd
    return talkboard_screen_state_win(panel_hwnd).get("screen") in (
        "vote_list",
        "vote_detail",
    )


def is_on_notice_tab_win(panel_hwnd: int) -> bool:
    """공지 탭 화면인지."""
    return talkboard_screen_state_win(panel_hwnd).get("screen") == "notice"


def panel_tab_signature_win(panel_hwnd: int, *, pid: int = 0) -> dict:
    """공지/투표 탭 구분용 패널 텍스트 요약 (Windows)."""
    _ = pid
    state = talkboard_screen_state_win(panel_hwnd)
    screen = state.get("screen") or "unknown"
    on_vote_tab = screen in ("vote_list", "vote_detail")

    notice_hits = int(state.get("comment_hits") or 0)
    vote_status_hits = int(state.get("vote_status_hits") or 0)
    vote_titles: list[str] = []
    seen: set[str] = set()
    for text in _panel_texts(panel_hwnd):
        if text in seen or len(text) < 2:
            continue
        seen.add(text)
        # 구버전 폴백 마커
        if notice_hits == 0 and any(k in text for k in ("📢", "명 읽음", "읽음")):
            notice_hits += 1
        if notice_hits == 0 and "공지" in text and "공감&투표" not in text:
            notice_hits += 1
        if screen in ("vote_list", "vote_detail") and is_vote_list_title(text):
            vote_titles.append(text[:60])

    return {
        "notice_hits": notice_hits,
        "vote_status_hits": vote_status_hits,
        "vote_titles": vote_titles,
        "vote_count": len(vote_titles),
        "has_panel": True,
        "screen": screen,
        "on_vote_tab": on_vote_tab,
        "feed_kind": state.get("feed_kind"),
        "primary_date": state.get("primary_date"),
        "vote_dates": state.get("vote_dates"),
        "panel_rect": state.get("panel_rect"),
    }


_VOTE_TITLE_DATE_RE = re.compile(
    r"\d{1,2}/\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일|(?<!\d)\d{1,2}\.\d{1,2}(?!\d)"
)
_BOARD_DOT_DATE_RE = re.compile(r"(?<!\d)\d{1,2}\.\d{1,2}(?!\d)")
_BARE_DATE_RE = re.compile(r"^\d{1,2}\s*[./]\s*\d{1,2}$")
_SCHEDULE_INHERIT_SKIP = ("하루 종일", "오전", "오후", "년", "~", "상세보기", "톡게시판", "안내", "삭제")

# OCR이 "★"(별표)를 "*"·"十"·"☆" 등 비슷하게 생긴 다른 글자로 읽는 경우가
# 흔하다(2026-07-07 실사용자 로그 확인 — 같은 방인데 행마다 "*"로도, "十"로도
# 찍힘). 비교 전에 같은 기호로 정규화한다.
_STAR_CONFUSION_MAP = str.maketrans({"★": "*", "☆": "*", "✻": "*", "✳": "*", "十": "*"})


def _normalize_stars(text: str) -> str:
    return text.translate(_STAR_CONFUSION_MAP)


def _pattern_match_ratio(pattern: str, text: str) -> float:
    """
    패턴이 text 안에 (오독을 감안해) 얼마나 들어있는지 0~1로 반환.

    2026-07-08 실사용자 로그로 회귀 발견: 최초 구현은
    `SequenceMatcher(pattern, text).ratio()` — 두 문자열 **전체**의 유사도라,
    text가 "07/08 수요일 공감&투표"처럼 패턴("공감&투표") 앞에 날짜·요일이
    붙어 길어지기만 해도 비율이 낮아져(실측 0.5) 완전히 정확한 매칭인데도
    임계값(0.55)에 미달해 탈락했다 — 패턴이 하나뿐이고 별표 오독도 없는
    가장 단순한 방에서 오히려 회귀가 난 것. "text가 pattern을 포함하는가"를
    보려는 것이지 "두 문자열이 서로 닮았는가"가 아니므로, **패턴 글자 수
    대비 매칭된 글자 수의 비율**로 바꾼다 — text에 패턴 앞뒤로 다른 텍스트가
    얼마나 붙어있든 영향받지 않고, 패턴 자체의 글자가 얼마나 그대로
    남아있는지만 본다. 완전 포함이면 1.0, 오독으로 몇 글자만 어긋나면 그
    비율만큼만 낮아진다.
    """
    np_ = _normalize_stars(pattern)
    if not np_:
        return 0.0
    nt = _normalize_stars(text)
    matcher = difflib.SequenceMatcher(None, np_, nt)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return matched / len(np_)


# 이 방(count>1, 다중 투표 카드) 화면의 OCR 품질이 유독 나빠(2026-07-07
# 실사용자 로그) "★"뿐 아니라 "체류"→"제류", "댓글"→"덧글", "명"→"영" 등
# 문자 단위 오독이 곳곳에 흩어져 있었다 — 완전 일치(정규화 포함)로는
# 끝이 없어(하나 고치면 다른 글자에서 또 실패), difflib 기반 퍼지 매칭으로
# 전환한다. 위 "패턴 포함 비율" 방식으로 재계산한 결과 정답 후보는
# 0.85~1.0, 오답(다른 투표 카드) 후보는 0.46 안팎으로 이전보다 더 뚜렷이
# 갈려 0.6을 기준으로 삼음("이전 댓글 보기" 문구 찾기에 쓰는
# `find_phrase_pos`의 기존 관례 min_ratio=0.6과 동일).
_TITLE_MATCH_MIN_RATIO = 0.6


def is_vote_list_title(text: str, title_patterns: Sequence[str] = ()) -> bool:
    """
    투표 목록 카드 제목인지 (날짜 + 공감&투표 등).

    날짜 표기가 "07/06"처럼 슬래시 형태인 방이 대부분이었지만, count>1
    (투표 카드 여러 개) 방 중에는 "7월 7일"처럼 한글 표기를 쓰는 경우가
    있다(2026-07-07 실사용자 로그로 확인 — 이 검사가 슬래시 형태만 인정해
    실제 OCR이 6개 투표 제목을 전부 정확히 읽었는데도 전부 탈락 처리돼,
    `list_talkboard_vote_cards_win`이 내용 기반 후보를 하나도 못 만들고
    좌표 추정 폴백(`__row_N`)으로 넘어가 title_patterns를 완전히 무시한 채
    엉뚱한 행을 클릭해버렸다). 두 표기를 모두 인정하도록 수정.

    이후 title_patterns 비교를 "★"/"*" 정규화까지 포함한 정확 일치로
    바꿨는데도 재현 로그에서 같은 증상이 또 나왔다 — "체류"가 "제류"로,
    "★"가 "十"로 찍히는 등 이 방 특유의 잦은 OCR 오독이 계속 다른 글자에서
    걸렸다. 문자 하나씩 예외를 추가하는 대신, difflib 유사도 기반 퍼지
    매칭(`_pattern_match_ratio`)으로 바꿔 이런 산발적 오독을 통째로 흡수한다.
    """
    text = text.strip()
    if len(text) < 4 or len(text) > 80:
        return False
    if text in _VOTE_TITLE_SKIP:
        return False
    if "톡게시판" in text or "공개투표로 확인" in text:
        return False
    if not _VOTE_TITLE_DATE_RE.search(text):
        return False
    # 패턴이 지정된 방은 아래 패턴 매칭이 곧 제목 판별이다 — "공감"/"투표"
    # 글자까지 요구하면 "11월15일 블로그 포스팅 …"처럼 두 단어가 없는 제목은
    # 패턴("블로그 포스팅")이 정확히 맞아도 전부 탈락한다(2026-11-15 실측).
    if not title_patterns and "공감" not in text and "투표" not in text:
        return False
    if title_patterns:
        if not any(
            _pattern_match_ratio(p, text) >= _TITLE_MATCH_MIN_RATIO
            for p in title_patterns
        ):
            return False
    return True


_VOTE_ROW_HEIGHT_DEFAULT = 86.0


def _vote_row_height_px(panel_rect: tuple[int, int, int, int]) -> float:
    from kakaotalk_rpa.platform.win.layout import (
        POINT_VOTE_FIRST_ROW,
        POINT_VOTE_SECOND_ROW,
        screen_point_in_rect,
    )

    p1 = screen_point_in_rect(POINT_VOTE_FIRST_ROW, panel_rect)
    p2 = screen_point_in_rect(POINT_VOTE_SECOND_ROW, panel_rect)
    if p1 and p2 and p2[1] > p1[1]:
        return max(70.0, p2[1] - p1[1])
    return _VOTE_ROW_HEIGHT_DEFAULT


def _vote_row_geometry(
    panel_hwnd: int,
    *,
    max_rows: int = 12,
) -> list[tuple[float, float]]:
    """패널 내 투표 목록 행 클릭 좌표 (x, y)."""
    from kakaotalk_rpa.platform.win.layout import (
        POINT_VOTE_FIRST_ROW,
        POINT_VOTE_SECOND_ROW,
        screen_point_in_rect,
    )

    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    panel_rect = (pl, pt, pr, pb)
    w = max(1, pr - pl)
    row_h = _vote_row_height_px(panel_rect)
    first = screen_point_in_rect(POINT_VOTE_FIRST_ROW, panel_rect)
    second = screen_point_in_rect(POINT_VOTE_SECOND_ROW, panel_rect)
    if first:
        x0, y0 = first
    else:
        x0 = pl + w * 0.38
        y0 = pt + 148.0

    rows: list[tuple[float, float]] = []
    for i in range(max_rows):
        if i == 1 and second:
            rows.append(second)
            continue
        if i == 0 and first:
            rows.append(first)
            continue
        cy = y0 + i * row_h
        if cy > pb - 24:
            # 0번째 행만은 패널이 비정상적으로 작게 측정된 순간이라도(예:
            # 리사이즈 중 rect를 읽음) 최소 1개는 후보로 남긴다 — 여기서
            # 완전히 빈 리스트를 반환하면 호출부의 모든 클릭 후보가 사라져
            # "시도 없음"으로 전부 실패하는 사례가 실측 확인됨(2026-07-06).
            if i == 0:
                rows.append((x0, min(cy, pb - 12)))
            break
        rows.append((x0, cy))
    return rows


def _schedule_line_date(text: str) -> Optional[str]:
    """일정 줄의 날짜를 MM/DD로. '11.23'·'11/23'·'11월 23일'. 시간 줄은 제외."""
    t = text.strip()
    if not t or any(marker in t for marker in ("오전", "오후", "~")):
        return None
    m = re.search(
        r"(\d{1,2})\s*[./]\s*(\d{1,2})(?!\d)|(\d{1,2})\s*월\s*(\d{1,2})\s*일",
        t,
    )
    if not m:
        return None
    month, day = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    return f"{int(month):02d}/{int(day):02d}"


def annotate_schedule_list_rows(
    rows: Sequence[str],
    title_patterns: Sequence[str] = (),
) -> list[tuple[int, str]]:
    """일정 목록에서 누를 제목. (행 번호, 제목) — 위→아래.

    달달 일정은 하루의 첫 줄에만 '11.23 공감1 …'처럼 점 날짜가 있고,
    같은 날의 '공감2 …'에는 날짜가 없다. 앞에서 본 날짜를 다음 줄에 붙인다.
    '11.23'만 있는 왼쪽 칸은 제목이 아니다.
    """
    carried: Optional[str] = None
    out: list[tuple[int, str]] = []
    for index, raw in enumerate(rows):
        text = raw.strip()
        if not text:
            continue
        label = _schedule_line_date(text)
        if label and _BARE_DATE_RE.fullmatch(text):
            carried = label
            continue
        passed = is_vote_list_title(text, title_patterns) or is_schedule_date_title(text)
        if passed:
            if label:
                carried = label
            out.append((index, text))
            continue
        if (
            not carried
            or not title_patterns
            or len(text) < 4
            or len(text) > 80
            or any(marker in text for marker in _SCHEDULE_INHERIT_SKIP)
            or not any(
                _pattern_match_ratio(p, text) >= _TITLE_MATCH_MIN_RATIO
                for p in title_patterns
            )
        ):
            continue
        out.append((index, f"{carried} {text}"))
    return out


def is_schedule_date_title(text: str) -> bool:
    """일정 목록에서 투표 이름 없이 날짜만 있는 제목.

    1·2·3포는 '11/23 월요일 공감', '11월 23일 월요일'처럼 날짜만 있다.
    달달·하트는 '11.23 공감1'처럼 점을 찍는다.
    그 아래 '2026년 … 오후 10:00 ~' 기간 줄은 제목이 아니다.
    """
    t = text.strip()
    if len(t) < 4 or len(t) > 40:
        return False
    if any(marker in t for marker in ("오전", "오후", "년", "~", "상세보기", "톡게시판")):
        return False
    if _BARE_DATE_RE.fullmatch(t):
        return False
    return _VOTE_TITLE_DATE_RE.search(t) is not None


def list_talkboard_vote_cards_win(
    panel_hwnd: int,
    title_patterns: Sequence[str] = (),
    *,
    include_date_only: bool = False,
) -> list[tuple[tuple[float, float], str, float]]:
    """
    투표 목록 (click_pos, title, y) — y 작을수록 위(최신).
    UIA 좌표 없으면 패널 높이로 행 위치 추정.
    """
    from kakaotalk_rpa.ax import element_center

    patterns = tuple(title_patterns)
    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    found: list[tuple[str, float, float]] = []

    try:
        import uiautomation as auto
        from kakaotalk_rpa.platform.win.ax import iter_static_text_values

        ctrl = auto.ControlFromHandle(panel_hwnd)
        if ctrl:
            for el, val in iter_static_text_values(ctrl, max_depth=16):
                if not is_vote_list_title(val, patterns) and not (
                    include_date_only and is_schedule_date_title(val)
                ):
                    continue
                center = element_center(el)
                if not center:
                    continue
                cx, cy = center
                if pl <= cx <= pr and pt + 40 <= cy <= pb:
                    found.append((val.strip(), cx, cy))
    except Exception:
        pass

    if not found:
        # UIA로 위치를 못 읽으면(MoimFeedView는 커스텀 렌더링이라 대부분 이 경우)
        # OCR 단어 좌표(ocr_words_hwnd)를 화면에 보이는 줄 단위로 묶어 **실제
        # 측정된 위치**를 그대로 쓴다.
        #
        # 예전에는 OCR 텍스트(문자열만, 위치 정보 없음)만 모은 뒤 "목록은
        # 패널 상단에서 일정 오프셋(start_y)부터 균등한 행높이(row_h)로 나열된다"
        # 고 가정해 y좌표를 계산으로 만들어냈다. 하지만 실제 화면엔 "채팅방
        # 밖의 생각도 궁금하다면?" 배너처럼 **가변적인 높이의 요소**가 목록
        # 위에 나타날 수 있어(2026-07-06 실사용자 스크린샷 확인), 그 가정과
        # 실제 레이아웃이 어긋나면 계산된 좌표가 인접 행(예: 07/06을 찾았다고
        # 인식했는데 실제 클릭은 07/05 위치)으로 밀려버리는 문제가 있었다.
        # OCR 단어는 실측 화면 좌표(x, y, width, height)를 그대로 갖고 있으므로
        # 그 좌표를 직접 쓰면 배너 유무·행 높이 변화와 무관하게 항상 정확하다.
        from kakaotalk_rpa.platform.win.ocr import ocr_words_hwnd

        words = ocr_words_hwnd(panel_hwnd)
        rows: list[list] = []
        for word in sorted(words, key=lambda word: word.y):
            for row in rows:
                if abs(row[0].y - word.y) <= 12.0:
                    row.append(word)
                    break
            else:
                rows.append([word])

        prepared: list[tuple[str, float, float]] = []
        for row in rows:
            row.sort(key=lambda word: word.x)
            # 단어 사이에 공백을 넣어 원래 화면의 띄어쓰기를 보존한다 — 이어
            # 붙이면(예: "07/06월요일공감&투표") 날짜 뒤 텍스트와 경계가 없어져
            # 이후 패턴/날짜 매칭이 실측 화면과 다르게 동작할 위험이 있다
            # (2026-07-06 사용자 지적: 로그가 띄어쓰기 없이 찍힘).
            text = " ".join(word.text for word in row).strip()
            xs = [word.x for word in row]
            xe = [word.x + word.width for word in row]
            ys = [word.y for word in row]
            ye = [word.y + word.height for word in row]
            cx = (min(xs) + max(xe)) / 2.0
            cy = (min(ys) + max(ye)) / 2.0
            prepared.append((text, cx, cy))

        # 이슈 70·71에서 실사용자 로그로만 원인을 추적할 수 있었다 —
        # is_vote_list_title이 왜 이 행을 탈락시켰는지(날짜 형식·별표
        # 문자 혼동 등) 매번 재현 로그를 따로 요청하는 대신, 원본 OCR
        # 텍스트와 통과 여부를 그대로 남겨 다음 실행 로그만으로 바로
        # 확인할 수 있게 한다(2026-07-07 사용자 요청 계열 — trace 진단).
        from kakaotalk_rpa.console import trace

        if include_date_only:
            accepted = dict(
                annotate_schedule_list_rows([text for text, _cx, _cy in prepared], patterns)
            )
        else:
            accepted = {}
        seen: set[str] = set()
        for index, (text, cx, cy) in enumerate(prepared):
            if include_date_only:
                title = accepted.get(index)
                passed = title is not None
            else:
                title = text
                passed = is_vote_list_title(text, patterns)
            extra = f" 제목={title!r}" if passed and title != text else ""
            trace(f"투표목록_행_원문 text={text!r} 통과={passed}{extra}")
            if not passed or not title or title in seen:
                continue
            seen.add(title)
            found.append((title, cx, cy))

    if not found:
        for i, (cx, cy) in enumerate(_vote_row_geometry(panel_hwnd)):
            found.append((f"__row_{i}", cx, cy))

    by_title: dict[str, tuple[str, float, float]] = {}
    for title, cx, cy in found:
        prev = by_title.get(title)
        if prev is None or cy < prev[2]:
            by_title[title] = (title, cx, cy)

    cards: list[tuple[tuple[float, float], str, float]] = []
    for title, cx, cy in sorted(by_title.values(), key=lambda v: v[2]):
        cards.append(((cx, cy), title, cy))
    return cards


def pick_notice_vote_title(
    rows: Sequence[tuple[str, float, float]],
    title_patterns: Sequence[str],
    target_labels: Sequence[str],
) -> Optional[tuple[str, float, float]]:
    """
    공지 목록의 (텍스트, x, y) 줄 중에서 "대상 날짜 + 패턴"이 맞는 투표 제목.

    투표가 하나뿐인 방은 그 투표 글이 공지 목록에도 그대로 올라오므로 투표
    탭을 거치지 않고 여기서 바로 상세로 들어갈 수 있다(2026-11-15 사용자
    제안). 날짜와 패턴이 둘 다 맞는 줄이 정확히 하나일 때만 돌려준다 —
    하나도 없거나 여러 개면 None을 돌려줘 호출부가 기존 투표 탭 경로로 가게
    한다(좌표 추정 같은 폴백은 여기서 쓰지 않는다).
    """
    if not title_patterns or not target_labels:
        return None
    matches: list[tuple[str, float, float]] = []
    for text, cx, cy in rows:
        if not is_vote_list_title(text, title_patterns):
            continue
        m = _VOTE_DATE_IN_TITLE.search(text)
        if not m:
            continue
        if _normalize_mm_dd(*_vote_date_from_match(m)) in target_labels:
            matches.append((text, cx, cy))
    return matches[0] if len(matches) == 1 else None


def find_notice_vote_title_pos(
    panel_hwnd: int,
    title_patterns: Sequence[str],
    target_labels: Sequence[str],
) -> Optional[tuple[str, float, float]]:
    """공지 목록 화면을 읽어 `pick_notice_vote_title`에 넘긴다."""
    from kakaotalk_rpa.platform.win.ocr import ocr_words_hwnd

    grouped: list[list] = []
    for word in sorted(ocr_words_hwnd(panel_hwnd), key=lambda w: w.y):
        for row in grouped:
            if abs(row[0].y - word.y) <= 12.0:
                row.append(word)
                break
        else:
            grouped.append([word])
    rows: list[tuple[str, float, float]] = []
    for row in grouped:
        row.sort(key=lambda w: w.x)
        text = " ".join(w.text for w in row).strip()
        cx = (min(w.x for w in row) + max(w.x + w.width for w in row)) / 2.0
        cy = (min(w.y for w in row) + max(w.y + w.height for w in row)) / 2.0
        rows.append((text, cx, cy))
    return pick_notice_vote_title(rows, title_patterns, target_labels)


def _vote_list_signal_from_texts(texts: Sequence[str]) -> bool:
    """이미 가져온 texts만으로 투표 목록 화면 여부를 판별 — 재조회 없음."""
    if infer_feed_list_kind(texts) == "vote_list":
        return True
    for text in texts:
        if any(m in text for m in _VOTE_LIST_MARKERS):
            return True
        if any(m in text for m in _VOTE_PARTICIPATION_MARKERS) and len(text.strip()) <= 24:
            return True
    return False


def vote_list_visible_win(panel_hwnd: int) -> bool:
    """투표 탭 목록 화면인지."""
    return _vote_list_signal_from_texts(_panel_texts(panel_hwnd))


def notice_list_visible_win(panel_hwnd: int) -> bool:
    """공지 탭 목록 화면인지."""
    texts = _panel_texts(panel_hwnd)
    if infer_feed_list_kind(texts) == "notice":
        return True
    joined = " ".join(texts)
    return any(k in joined for k in ("📢", "명 읽음")) or (
        "공지" in joined and infer_feed_list_kind(texts) != "vote_list"
    )


def _texts_have_detail_signal(texts: Sequence[str]) -> bool:
    """
    OCR 텍스트 집합이 '투표 상세(댓글) 화면' 신호를 갖는지 — 공백·단어 순서에
    관대하게 판별한다.

    예전엔 joined 문자열에 "이전 댓글 보기" 같은 **정확한 문구**가 그대로
    들어있는지만 봤는데, (1) OCR이 "이전 댓글 보기"를 "이전댓글보기"처럼 공백
    없이 읽거나, (2) winocr이 시각적으로 한 줄인 텍스트를 배열상 멀리 떨어진
    두 조각("이전" … "댓글 보기 71")으로 내보내면(2026-07-06 실측), joined에
    정확한 substring이 안 생겨 상세 화면인데도 감지에 실패했다 — 이 때문에
    상세에 이미 진입했는데도 "미확인"으로 판정돼 투표 카드를 계속 잘못 클릭하는
    사고로 이어졌다(2026-07-07 실측). 그래서 (1) 공백을 모두 제거한 문자열에서
    substring을 찾고, (2) 그래도 안 걸리면 상세 화면에만 나오는 **단어 조합**의
    존재로 판별한다.
    """
    from kakaotalk_rpa.platform.win.ocr import COMMENT_WORD_VARIANTS

    joined_nospace = re.sub(r"\s+", "", " ".join(texts))
    # "댓글"의 흔한 OCR 오인식("닷글"/"덧글" 등, 2026-07-07 실측)도 같이
    # 인정해야 "이전 댓글 보기" 계열 문구를 놓치지 않는다.
    detail_nospace_suffixes = ("댓글보기", "덧글보기", "닷글보기", "댔글보기")
    if any(f"이전{sfx}" in joined_nospace for sfx in detail_nospace_suffixes):
        return True
    if any(m in joined_nospace for m in ("다시투표하기", "투표마감", "종료된투표입니다")):
        return True
    # 단어 조합 폴백 — 목록/공지 화면엔 없는 조합만 쓴다.
    #  · "댓글"(오인식 변형 포함)+"보기": 목록엔 "보기"가 없고, 공지의
    #    "댓글 N"엔 "보기"가 없다.
    #  · "다시"+"투표하기": 상세의 '다시 투표하기' 버튼.
    has_daetgeul = any(v in joined_nospace for v in COMMENT_WORD_VARIANTS)
    has_bogi = "보기" in joined_nospace
    if has_daetgeul and has_bogi:
        return True
    if "다시" in joined_nospace and "투표하기" in joined_nospace:
        return True
    # 오늘 막 시작한 투표라 아직 아무도(이 계정도) 투표하지 않은 상태면
    # "다시 투표하기"가 아니라 "투표하기"만 보일 수 있다(2026-07-07 실측
    # 의심 — 상세에 진입했는데 "다시"가 없어 미검출된 사례). 목록 화면의
    # 전용 마커(진행 중인 투표/종료된 투표 헤더)가 없을 때만 인정해 목록의
    # 다른 텍스트와 혼동하지 않게 한다.
    if "투표하기" in joined_nospace and not any(
        m in joined_nospace for m in ("진행중인투표", "종료된투표")
    ):
        return True
    return False


def _vote_detail_signal_from_texts(texts: Sequence[str]) -> bool:
    """이미 가져온 texts만으로 상세(댓글) 화면 여부를 판별 — 재조회 없음."""
    joined = " ".join(texts)
    if _texts_have_detail_signal(texts):
        return True
    if "상세보기" in joined and not any(m in joined for m in _VOTE_LIST_MARKERS):
        return True
    return False


def vote_detail_open_win(
    panel_hwnd: int,
    *,
    pid: int = 0,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """투표 상세(댓글) 화면인지."""
    _ = pid
    _ = chat_hwnd
    return _vote_detail_signal_from_texts(_panel_texts(panel_hwnd))


def ensure_talkboard_vote_tab_win(
    pid: int,
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """투표 탭으로 전환 — 마우스 이동·클릭 우선, 공지/투표 탭 AX 구분 검증."""
    from kakaotalk_rpa.ax import activate_app, click_at, move_mouse, press_shortcut
    from kakaotalk_rpa.platform.keys import ESCAPE_KEY

    # chat_hwnd가 있으면 그 창을 바로 포커스한다. activate_app(pid)는 항상
    # "카카오톡" 메인 창을 우선 포커스하므로, 특정 방의 톡게시판을 다루는
    # 중에 이걸 먼저 부르면 화면이 메인 창으로 튀었다가 다시 돌아오는
    # 불필요한 포커스 이동이 생긴다(2026-07-06 사용자 관찰로 확인). 이미
    # chat_hwnd를 아는 상태에서 그 포커스 시도만 실패했을 때는(2026-07-09
    # 사용자 관찰 — 이 activate_app 폴백이 계속 메인 창으로 튀는 원인 중
    # 하나였음) 더 이상 activate_app로 넘어가지 않는다 — chat_hwnd 자체를
    # 아예 모를 때만(최초 진입 등, 폴백할 다른 정보가 없음) activate_app을 쓴다.
    if chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, chat_hwnd, reposition=False)
        except Exception:
            pass
    else:
        activate_app(pid)

    if vote_detail_open_win(panel_hwnd):
        for _ in range(4):
            if not vote_detail_open_win(panel_hwnd):
                break
            press_shortcut(ESCAPE_KEY)
            time.sleep(0.35)

    if is_on_vote_tab_win(panel_hwnd):
        return True

    from kakaotalk_rpa.platform.win.ocr import invalidate as _ocr_invalidate

    # 투표 탭 클릭은 한 번만 하고, 그 뒤로는 느긋하게 여러 번 "확인만" 한다.
    # 예전에는 클릭 후 곧바로(0.35초) 검증해 실패하면 공지 탭을 다시 클릭했다가
    # →→로 돌아오는 "복구" 동작을 최대 3회 반복했는데, 톡게시판 본문 렌더링이
    # 네트워크 상태에 따라 원래 느릴 수 있는 상황에서 이 복구 동작 자체가 화면을
    # 공지↔투표로 계속 오가게 만들어 오히려 매번 다시 렌더링을 트리거하고, 결과
    # 적으로 검증이 더 어려워지는 역효과를 냈다(2026-07-06 사용자 관찰: 마우스가
    # 공지 탭으로 되돌아가고 내용도 공지 목록으로 보임 — 자동화 스스로가 만든
    # 깜빡임이었음). 클릭은 최소로, 대기는 넉넉하게 — 재확인만 하고 별도
    # 클릭·키 입력은 하지 않는다.
    from kakaotalk_rpa.console import trace

    tx, ty, src = resolve_vote_tab_click_pos(
        panel_hwnd, chat_hwnd=chat_hwnd, pid=pid
    )
    trace(f"투표탭 클릭 시도 pos=({tx:.0f},{ty:.0f}) source={src}")
    move_mouse(tx, ty)
    time.sleep(0.15)
    click_at(tx, ty)
    _ocr_invalidate(panel_hwnd)

    # 재확인 횟수는 낮게 유지한다 — is_on_vote_tab_win 한 번 호출이 화면 판독을
    # 위해 OCR을 새로 돌리는데, 이 OCR 한 번이 실측 수십~수백 ms가 아니라
    # 1초 이상 걸리는 시스템이 있다(2026-07-06 실측: 반복 10회짜리 검증 루프
    # 하나가 15초 가까이 걸림 — 대기 시간이 아니라 OCR 자체가 느린 것이었음).
    # 재확인 횟수를 늘려봐야 "더 기다리는" 효과가 없고 그냥 느린 OCR을 여러 번
    # 반복 실행할 뿐이라, 횟수는 최소로 하고 각 회차의 OCR 자체가 이미 충분한
    # 여유 시간 역할을 하도록 둔다.
    for i in range(3):
        time.sleep(0.1)
        if is_on_vote_tab_win(panel_hwnd):
            trace(f"투표탭 전환 확인됨 ({i + 1}번째 재확인)")
            return True

    # 여기까지 와도 화면이 **분명히 공지 목록**이면(댓글 수 표시가 보임) 클릭이
    # 먹히지 않은 것이다 — 투표 탭을 한 번만 더 누른다(2026-11-16 실사용
    # 로그: 4번 방에서 클릭 후 15초가 지나도 공지 목록 그대로여서 방 전체가
    # 실패). 예전의 "공지 탭을 눌렀다가 돌아오는" 복구와 달리 같은 투표 탭을
    # 다시 누를 뿐이라 화면이 오가지 않는다. 공지로 확인되지 않는 경우
    # (로딩 중 등)는 누르지 않고 기존처럼 마지막 확인만 한다.
    if is_on_notice_tab_win(panel_hwnd):
        trace("투표탭 클릭 후에도 공지 목록 그대로 → 투표 탭 한 번 더 클릭")
        click_at(tx, ty)
        _ocr_invalidate(panel_hwnd)
        for i in range(3):
            time.sleep(0.3)
            if is_on_vote_tab_win(panel_hwnd):
                trace(f"투표탭 전환 확인됨 (재클릭 후 {i + 1}번째 재확인)")
                return True

    ok = is_on_vote_tab_win(panel_hwnd)
    trace(f"투표탭 전환 {'확인됨(마지막 재확인)' if ok else '실패'}")
    return ok


def notice_feed_blocks_schedule_list(texts: Sequence[str]) -> bool:
    """공지 목록의 날짜 제목을 일정 카드로 보지 않는다.

    하트방 공지 제목은 '11/19 하트만 링크는 최대 2개'라 일정 패턴('최대 2개')과
    그대로 맞는다. 덧글 수가 보이면 아직 공지이므로 일정 탭을 눌러야 한다
    (2026-11-20 17:01: 공지만 읽고 '이미 목록'으로 종료).
    """
    if infer_feed_list_kind(texts) == "notice":
        return True
    joined = " ".join(texts)
    return "📢" in joined or "명 읽음" in joined


def _schedule_cards_visible(panel_hwnd: int, title_patterns: Sequence[str]) -> bool:
    """일정 목록에서 날짜+패턴이 맞는 카드가 보이는지. 좌표 추정 행은 제외."""
    if notice_feed_blocks_schedule_list(_panel_texts(panel_hwnd)):
        return False
    cards = list_talkboard_vote_cards_win(
        panel_hwnd, title_patterns, include_date_only=True
    )
    return any(not str(title).startswith("__row_") for _pos, title, _y in cards)


def _feed_texts_look_like_notice(texts: Sequence[str]) -> bool:
    return notice_feed_blocks_schedule_list(texts)


def _feed_texts_look_like_schedule(texts: Sequence[str]) -> bool:
    joined = re.sub(r"\s+", "", " ".join(texts))
    return any(marker in joined for marker in ("참석", "불참", "미정"))


def ensure_talkboard_schedule_tab_win(
    pid: int,
    panel_hwnd: int,
    *,
    title_patterns: Sequence[str] = (),
    chat_hwnd: Optional[int] = None,
) -> bool:
    """일정 탭으로 전환. 댓글 화면 판별은 투표 상세와 같고, 목록 마커만 다르다."""
    from kakaotalk_rpa.ax import activate_app, click_at, move_mouse
    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.win.ocr import invalidate as _ocr_invalidate

    if chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, chat_hwnd, reposition=False)
        except Exception:
            pass
    else:
        activate_app(pid)

    if vote_detail_open_win(panel_hwnd):
        click_detail_back_win(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd, allow_esc=False
        )

    if _schedule_cards_visible(panel_hwnd, title_patterns):
        trace("일정탭 이미 목록")
        return True

    tx, ty, src = resolve_schedule_tab_click_pos(
        panel_hwnd, chat_hwnd=chat_hwnd, pid=pid
    )
    trace(f"일정탭 클릭 시도 pos=({tx:.0f},{ty:.0f}) source={src}")
    move_mouse(tx, ty)
    time.sleep(0.15)
    click_at(tx, ty)
    _ocr_invalidate(panel_hwnd)

    for i in range(3):
        time.sleep(0.1)
        if _schedule_cards_visible(panel_hwnd, title_patterns):
            trace(f"일정탭 전환 확인됨 ({i + 1}번째 재확인)")
            return True

    texts = _panel_texts(panel_hwnd)
    if _feed_texts_look_like_notice(texts) and not _feed_texts_look_like_schedule(texts):
        trace("일정탭 클릭 후에도 공지 목록 그대로 → 일정 탭 한 번 더 클릭")
        click_at(tx, ty)
        _ocr_invalidate(panel_hwnd)
        for i in range(3):
            time.sleep(0.3)
            if _schedule_cards_visible(panel_hwnd, title_patterns):
                trace(f"일정탭 전환 확인됨 (재클릭 후 {i + 1}번째 재확인)")
                return True
        texts = _panel_texts(panel_hwnd)
        if _feed_texts_look_like_notice(texts) and not _feed_texts_look_like_schedule(texts):
            trace("일정탭 전환 실패")
            return False

    trace("일정탭 전환 확인됨(목록 문구는 댓글 수 위주)")
    return True


def is_talkboard_open(pid: int, *, chat_hwnd: Optional[int] = None) -> bool:
    """해당 채팅창에 톡게시판 패널이 열려 있는지."""
    panel = find_talkboard_panel(pid, chat_hwnd=chat_hwnd)
    if not panel:
        return False
    try:
        if not win32gui.IsWindowVisible(panel.hwnd):
            return False
        l, t, r, b = win32gui.GetWindowRect(panel.hwnd)
        return (r - l) >= 120 and (b - t) >= 150
    except Exception:
        return False


def _talkboard_tab_layout_rect(
    panel_hwnd: int,
    *,
    pid: int = 0,
    chat_hwnd: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """탭 행 좌표용 — MoimFeedView 본문이 아닌 톡게시판 **셸** 창 기준."""
    shell = None
    if pid:
        shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
    if not shell:
        shell = _top_level_eva_hwnd(panel_hwnd)
    if shell:
        try:
            return win32gui.GetWindowRect(shell)
        except Exception:
            pass
    return win32gui.GetWindowRect(panel_hwnd)


def _is_valid_hwnd(hwnd: int) -> bool:
    try:
        return bool(hwnd) and win32gui.IsWindow(hwnd)
    except Exception:
        return False


# 탭 바("투표"/"공지" 글자) 위치는 매번 OCR로 다시 찾아야 하는데, 정작 이
# 탭 바 자체는 창 안에서 항상 같은 상대 위치에 있다(2026-07-08 사용자 지적
# — "이 부분은 변하지 않고 항상 고정이 되니까 인식 안 돼도 위치를 기억해서
# 처리해줘"). OCR이 그 글자를 못 읽어도, **이전에 한 번이라도 성공한 위치**를
# 셸 창 비율(가로/세로 %)로 기억해뒀다가 그대로 재사용하면 매번 완전 일치
# OCR에 기대지 않아도 된다. 절대 좌표가 아니라 셸 창 크기 대비 비율로
# 저장해, 창 크기가 살짝 달라져도(리사이즈 등) 그대로 맞는다. 프로세스
# 재시작 후에도 쓸 수 있도록 파일에 저장한다.
_TAB_POS_CACHE_PATH = Path("win_tab_pos_cache.json")
_tab_pos_cache: dict[str, tuple[float, float]] = {}
_tab_pos_cache_loaded = False


def _load_tab_pos_cache() -> None:
    global _tab_pos_cache, _tab_pos_cache_loaded
    if _tab_pos_cache_loaded:
        return
    _tab_pos_cache_loaded = True
    try:
        if _TAB_POS_CACHE_PATH.exists():
            data = json.loads(_TAB_POS_CACHE_PATH.read_text(encoding="utf-8"))
            _tab_pos_cache = {k: (float(v[0]), float(v[1])) for k, v in data.items()}
    except Exception:
        _tab_pos_cache = {}


def _remember_tab_pos(
    label: str, pos: tuple[float, float], shell_rect: tuple[int, int, int, int]
) -> None:
    _load_tab_pos_cache()
    l, t, r, b = shell_rect
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        return
    _tab_pos_cache[label] = ((pos[0] - l) / w, (pos[1] - t) / h)
    try:
        _TAB_POS_CACHE_PATH.write_text(
            json.dumps(_tab_pos_cache, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def _recall_tab_pos(
    label: str, shell_rect: tuple[int, int, int, int]
) -> Optional[tuple[float, float]]:
    _load_tab_pos_cache()
    frac = _tab_pos_cache.get(label)
    if not frac:
        return None
    l, t, r, b = shell_rect
    return (l + frac[0] * (r - l), t + frac[1] * (b - t))


def resolve_notice_tab_click_pos(
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
    pid: int = 0,
) -> tuple[float, float, str]:
    """톡게시판 공지(1번째) 탭 클릭 좌표 — 셸 창 기준 px."""
    layout_rect: Optional[tuple[int, int, int, int]] = None
    try:
        from kakaotalk_rpa.platform.win.ocr import find_label_pos

        layout_rect = _talkboard_tab_layout_rect(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
        shell = None
        if pid:
            shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
        if not shell:
            shell = _top_level_eva_hwnd(panel_hwnd) or panel_hwnd
        ocr_pos = find_label_pos(shell, "공지", y_max_frac=0.15)
        if ocr_pos:
            _remember_tab_pos("공지", ocr_pos, layout_rect)
            return ocr_pos[0], ocr_pos[1], "ocr_label"
    except Exception:
        pass

    if layout_rect:
        recalled = _recall_tab_pos("공지", layout_rect)
        if recalled:
            return recalled[0], recalled[1], "remembered_pos"

    tx, ty, source = resolve_vote_tab_click_pos(
        panel_hwnd, chat_hwnd=chat_hwnd, pid=pid
    )
    try:
        pl, _pt, _pr, _pb = _talkboard_tab_layout_rect(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
        return pl + 60.0, ty, f"notice_from_{source}"
    except Exception:
        pass
    return tx - 250.0, ty, f"notice_offset_{source}"


def resolve_vote_row_click_pos(
    panel_hwnd: int,
    row_index: int,
) -> Optional[tuple[float, float]]:
    """보정된 투표 목록 N번째 행 클릭 좌표 (0=맨 위) — **현재 패널 rect** 기준."""
    from kakaotalk_rpa.platform.win.layout import (
        POINT_VOTE_FIRST_ROW,
        POINT_VOTE_SECOND_ROW,
        screen_point_in_rect,
    )

    if not _is_valid_hwnd(panel_hwnd):
        return None
    try:
        pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    except Exception:
        return None
    panel_rect = (pl, pt, pr, pb)
    first = screen_point_in_rect(POINT_VOTE_FIRST_ROW, panel_rect)
    second = screen_point_in_rect(POINT_VOTE_SECOND_ROW, panel_rect)
    if row_index == 0 and first:
        return _clamp_to_panel(panel_hwnd, *first)
    if row_index == 1 and second:
        return _clamp_to_panel(panel_hwnd, *second)
    rows = _vote_row_geometry(panel_hwnd)
    if 0 <= row_index < len(rows):
        x, y = rows[row_index]
        return _clamp_to_panel(panel_hwnd, x, y)
    return None


def click_talkboard_vote_title_win(
    pid: int,
    vote_title: str,
    *,
    title_patterns: Sequence[str] = (),
    target_date_labels: Sequence[str] = (),
    row_index: Optional[int] = None,
    click_pos: Optional[tuple[float, float]] = None,
    board_tab: str = "vote",
) -> dict:
    """톡게시판 목록에서 투표 클릭 → 상세 진입 (날짜 검증·뒤로가기 재시도)."""
    from kakaotalk_rpa.ax import activate_app, click_at

    try:
        from kakaotalk_rpa.chat_harvest import _session_chat_hwnd
    except Exception:
        _session_chat_hwnd = None  # type: ignore[misc, assignment]

    # 특정 채팅창(chat_hwnd)이 있으면 그 창을 바로 포커스한다. activate_app(pid)를
    # 먼저 부르면 항상 "카카오톡" 메인 창으로 포커스가 튀었다가 다시 돌아오는
    # 불필요한 화면 전환이 생긴다(2026-07-06 사용자 관찰로 확인). chat_hwnd를
    # 이미 아는 상태에서 포커스 시도만 실패하면(2026-07-09 사용자 관찰 — 이
    # activate_app 폴백이 톡게시판 작업 중 메인 창으로 튀는 원인 중
    # 하나였음) 더 이상 activate_app로 넘어가지 않는다.
    if _session_chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
        except Exception:
            pass
    else:
        activate_app(pid)

    panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
    if not panel:
        return {
            "ok": False,
            "channel": "mouse",
            "method": "none",
            "detail": "패널 없음",
            "opened": False,
        }

    # 일정 탭은 이미 목록이다. 여기서 투표 탭을 누르면 방금 연 일정에서 나간다.
    schedule = board_tab == "schedule"
    if not schedule:
        ensure_talkboard_vote_tab_win(
            pid, panel.hwnd, chat_hwnd=_session_chat_hwnd
        )
    time.sleep(0.35)

    panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd) or panel
    if not panel or not _is_valid_hwnd(panel.hwnd):
        return {
            "ok": False,
            "channel": "mouse",
            "method": "none",
            "detail": "패널 없음",
            "opened": False,
        }

    if not schedule and (
        is_on_notice_tab_win(panel.hwnd) or not is_on_vote_tab_win(panel.hwnd)
    ):
        return {
            "ok": False,
            "channel": "mouse",
            "method": "none",
            "detail": "투표 탭 미전환 (공지 탭 상태)",
            "opened": False,
            "screen": talkboard_screen_state_win(panel.hwnd),
        }

    time.sleep(0.15)

    needle = vote_title.strip()
    row_match = re.match(r"__row_(\d+)", needle)
    base_row = int(row_match.group(1)) if row_match else (row_index if row_index is not None else 0)
    row_candidates = [base_row]
    for d in (1, -1, 2, -2, 3):
        alt = base_row + d
        if alt >= 0 and alt not in row_candidates:
            row_candidates.append(alt)

    labels = tuple(target_date_labels)

    # (라벨, 클릭좌표) 후보 목록 — click_pos(목록 텍스트를 실제로 찾아낸
    # 좌표)가 있으면 row_index 기반 추정보다 먼저 시도한다. row_index 추정은
    # "목록 맨 위 행 = 내일 날짜"라는 가정에 의존하는데, 실제 화면이 그 가정과
    # 다르면(2026-07-06 실측: 맨 위 행이 오늘 날짜였는데도 row_index=1로 계산돼
    # 3행 아래 카드를 클릭) 엉뚱한 행을 클릭하게 된다. 텍스트로 이미 제목을
    # 맞춰 찾은 좌표가 있다면 그게 훨씬 신뢰도가 높다.
    pos_candidates: list[tuple[str, tuple[float, float]]] = []
    if click_pos is not None:
        pos_candidates.append(("text_pos", (click_pos[0], click_pos[1])))
    row_resolve_failures = 0
    for row_i in row_candidates[:5]:
        panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd) or panel
        if not panel or not _is_valid_hwnd(panel.hwnd):
            row_resolve_failures += 1
            continue
        row_pos = resolve_vote_row_click_pos(panel.hwnd, row_i)
        if row_pos:
            pos_candidates.append((f"row_{row_i}", row_pos))
        else:
            row_resolve_failures += 1

    # 후보가 하나도 없으면 이후 반복문이 그냥 통과해버려 원인 불명의 "시도
    # 없음"으로만 남는다(2026-07-06 실측) — click_pos 유무·행 후보 실패 수를
    # 남겨 다음번에 원인을 바로 알 수 있게 한다.
    last_detail: dict = {
        "ok": False,
        "channel": "mouse",
        "method": "none",
        "detail": (
            f"시도 없음 (click_pos={'있음' if click_pos is not None else '없음'}, "
            f"행후보 {len(row_candidates[:5])}개 중 {row_resolve_failures}개 실패)"
        ),
        "opened": False,
    }

    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.win.ocr import invalidate as _ocr_invalidate

    trace(f"투표카드 클릭 후보 {len(pos_candidates)}개: {[label for label, _ in pos_candidates]}")

    for label, (cx, cy) in pos_candidates:
        panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd) or panel
        if not panel or not _is_valid_hwnd(panel.hwnd):
            continue

        # 새 후보를 클릭하기 전에 화면이 여전히 목록인지 먼저 확인한다.
        # 이전 후보의 클릭이 실제로는 상세 화면 진입에 성공했는데 그 순간엔
        # 인식하지 못했을 수 있다(2026-07-06 실측: 상세 화면에 이미 들어갔는데
        # "상세화면 미확인"으로 계속 남은 후보들을 목록 좌표 그대로 계속
        # 클릭하다가 결국 카카오톡 창이 전부 닫히는 사고로 이어짐). 목록이
        # 아니면 남은 후보를 계속 클릭하지 않고 여기서 순회를 멈춘다.
        cur_state = talkboard_screen_state_win(panel.hwnd)
        if cur_state.get("screen") == "vote_detail":
            if not labels or detail_matches_target_date(panel.hwnd, labels):
                trace(f"  {label} 시도 전 이미 목표 상세 화면 확인됨 — 이전 클릭이 성공한 것으로 판단")
                return {
                    "ok": True,
                    "channel": "mouse",
                    "method": f"{label}:already_open",
                    "pos": (cx, cy),
                    "opened": True,
                    "screen": cur_state,
                    "detail": f"이전 시도에서 이미 상세 진입 확인 date={cur_state.get('primary_date')!r}",
                }
            trace(f"  {label} 시도 전 확인: 목록이 아닌 다른 상세 화면 감지 → 후보 순회 중단")
            click_detail_back_win(panel.hwnd, pid=pid, chat_hwnd=_session_chat_hwnd)
            last_detail = {
                "ok": False,
                "channel": "mouse",
                "method": "none",
                "pos": (cx, cy),
                "opened": True,
                "screen": cur_state,
                "detail": (
                    f"후보 순회 중단 — 목록을 벗어난 상세 화면 감지 "
                    f"date={cur_state.get('primary_date')!r} want={list(labels)}"
                ),
            }
            break

        try:
            pl, pt, pr, pb = win32gui.GetWindowRect(panel.hwnd)
        except Exception:
            continue
        w = max(1, pr - pl)
        # title_dbl(더블클릭)을 맨 먼저 시도한다 — 예전엔 단일클릭 2번(row_title,
        # card_body)을 먼저 시도한 뒤에야 더블클릭을 했는데, 이 목록이 실제로는
        # "더블클릭해야 상세 진입"하는 커스텀 UI라면 앞선 단일클릭들이 같은
        # 위치 근처에 남아 있다가 더블클릭 타이밍/클릭횟수 판정과 겹쳐(트리플
        # 클릭처럼 인식되는 등) 오히려 더블클릭이 무시될 수 있다(2026-07-07
        # 사용자 관찰: 더블클릭 방식조차 계속 "상세화면 미확인"으로 실패).
        # 후보 위치에 처음 닿는 클릭이 곧바로 더블클릭이 되도록 순서를 바꾼다.
        attempts: list[tuple[str, tuple[float, float], int]] = [
            ("title_dbl", (cx, cy), 2),
            ("row_title", (cx, cy), 1),
            ("card_body", (pl + w * 0.32, cy + 8), 1),
        ]

        wrong_date = False
        method_used = "none"
        last_pos = (cx, cy)
        for method, (x, y), clicks in attempts:
            trace(f"  {label}:{method} 클릭 시도 pos=({x:.0f},{y:.0f})")
            click_at(x, y, clicks=clicks)
            # 클릭 직후 화면이 아직 전환 중일 때 이전(클릭 전) 캐시된 OCR 텍스트를
            # 그대로 읽으면, 실제로는 다른 행이 열렸는데도 캐시에 남아있던 옛
            # 목록/상세 텍스트가 우연히 원하는 날짜와 일치해 검증을 통과시키는
            # 오탐이 생길 수 있다(2026-07-06 실측: 로그는 목표 날짜로 검증됐다고
            # 나왔지만 실제 화면은 인접 행이 열려 있었음). 클릭할 때마다 캐시를
            # 무효화해 항상 새로 캡처하도록 강제한다.
            _ocr_invalidate(panel.hwnd)
            method_used = f"{label}:{method}"
            last_pos = (x, y)
            # talkboard_screen_state_win 한 번이 OCR을 새로 돌리는데, 이게
            # 시스템 상태에 따라 0.3초~1.5초로 편차가 크다(2026-07-06 실측:
            # 어떤 실행은 회당 1.4초, 어떤 실행은 회당 0.3초). 너무 많이
            # 반복하면(과거 10회) 느릴 때 방식 하나에 15초 가까이 걸리고,
            # 너무 적으면(3회) 빠를 때조차 실제 렌더링 여유가 부족해 성공한
            # 클릭도 놓칠 수 있어(2026-07-06 실측: 18번 시도 전부 미확인) 5회로
            # 절충한다.
            saw_detail_screen = False
            for _ in range(5):
                time.sleep(0.1)
                state = talkboard_screen_state_win(panel.hwnd)
                if state.get("screen") != "vote_detail":
                    continue
                saw_detail_screen = True
                if not labels or detail_matches_target_date(panel.hwnd, labels):
                    return {
                        "ok": True,
                        "channel": "mouse",
                        "method": method_used,
                        "pos": last_pos,
                        "opened": True,
                        "screen": state,
                        "detail": (
                            f"상세 OK {label} date={state.get('primary_date')!r} "
                            f"({method_used}) pos={last_pos}"
                        ),
                    }
                # "날짜 불일치"와 "아직 날짜를 못 읽음(렌더링 지연)"은 다르다 —
                # primary_date/vote_dates가 아예 비어 있으면 화면이 아직 다
                # 그려지지 않았을 뿐 확정된 오답이 아닐 수 있다(2026-07-06 실측:
                # got=None으로 매번 "날짜 불일치" 처리돼 불필요하게 뒤로가기 후
                # 재시도를 반복 — 톡게시판 진입~상세 진입까지 2분 이상 소요된
                # 원인). 이 경우 뒤로가지 않고 같은 자리에서 한 번 더 읽는다.
                #
                # screen은 이미 "vote_detail"로 확인된 상태다(2026-07-07 실측:
                # "다시 투표하기"·"이전 덧글 보기" 등이 텍스트샘플에 뻔히
                # 보이는데도 날짜만 못 읽어 이 분기를 계속 타면서 최종
                # 메시지가 "상세화면 미확인"으로 잘못 남아 사용자가 혼란을
                # 겪었다). 예전엔 여기서 "제목이 위로 스크롤돼 화면 밖으로
                # 밀려났을 수 있다"고 보고 위로 스크롤했는데, 실사용자가
                # 스크린샷으로 확인한 결과 상세 화면은 **항상 맨 위로 열려서
                # 제목이 이미 보이는 상태**였다(2026-07-09 사용자 지적 —
                # "이미 최상단으로 열리기 때문에 스크롤은 안 먹혀"). 그 대신
                # 실제 원인은 winocr이 제목 한 줄("07/10 금요일 공감&투표
                # ⋰.˙°⌒" 같은 장식 문자가 붙은 줄)을 두 줄로 쪼개 인식해
                # `_extract_vote_title_dates`의 단일 줄 검사를 통과 못 하던
                # 것이었다 — 인접 두 줄을 이어붙여 같이 검사하도록 그 함수를
                # 고쳤다(위 참고). 이제 여기서는 효과 없는 스크롤 대신
                # OCR 캐시만 무효화해 다음 반복에서 새로 읽게 한다.
                primary = state.get("primary_date")
                vote_dates = state.get("vote_dates") or []
                if not primary and not vote_dates:
                    _ocr_invalidate(panel.hwnd)
                    continue
                # 날짜는 읽혔는데 원하는 날짜가 아님 — 확정된 오답이므로 뒤로가기.
                trace(f"  {label}:{method} 날짜 불일치 got={primary!r} want={list(labels)} → 뒤로가기")
                wrong_date = True
                got = primary
                click_detail_back_win(
                    panel.hwnd, pid=pid, chat_hwnd=_session_chat_hwnd
                )
                if schedule:
                    ensure_talkboard_schedule_tab_win(
                        pid,
                        panel.hwnd,
                        title_patterns=title_patterns,
                        chat_hwnd=_session_chat_hwnd,
                    )
                else:
                    ensure_talkboard_vote_tab_win(
                        pid, panel.hwnd, chat_hwnd=_session_chat_hwnd
                    )
                time.sleep(0.35)
                last_detail = {
                    "ok": False,
                    "channel": "mouse",
                    "method": method_used,
                    "pos": last_pos,
                    "opened": True,
                    "screen": state,
                    "detail": (
                        f"날짜 불일치 {label} got={got!r} want={list(labels)} "
                        f"→ 뒤로가기"
                    ),
                }
                break
            else:
                # 원인 진단용 — 그 순간 OCR이 실제로 뭘 읽었는지 남긴다.
                # 상세 화면 자체는 확인됐는데 날짜만 못 읽어 재시도하다 5회를
                # 다 쓴 경우와, 상세 화면 자체를 아예 못 본 경우를 구분한다
                # (2026-07-07 실측: 전자인데도 "상세화면 미확인"이라고만 남아
                # 사용자가 혼란을 겪음 — 실제로는 상세 화면은 맞았고 날짜
                # 확인만 안 된 상태였음).
                sample = state.get("text_sample") or []
                reason = (
                    "상세화면은 확인됐으나 날짜 미확인" if saw_detail_screen else "상세화면 미확인"
                )
                trace(f"  {label}:{method} {reason} → 다음 방식 (텍스트샘플={sample})")
                # 시도는 분명히 했는데(클릭 + 재확인) 상세 화면이 한 번도
                # 감지되지 않은 경우 — 최종 실패 메시지가 기본값("시도 없음")
                # 그대로 남아 실제로는 여러 번 시도했다는 사실이 로그에서
                # 안 보이는 문제가 있었다(2026-07-06 실측: 18번 다 시도했는데
                # 최종 메시지는 "시도 없음"). 시도 내역을 반영해 갱신한다.
                last_detail = {
                    "ok": False,
                    "channel": "mouse",
                    "method": method_used,
                    "pos": last_pos,
                    "opened": saw_detail_screen,
                    "screen": state,
                    "detail": f"{label}:{method} {reason}(시도함)",
                }
            if wrong_date:
                break

    state = talkboard_screen_state_win(panel.hwnd)
    return {
        **last_detail,
        "ok": False,
        "opened": state.get("screen") == "vote_detail",
        "screen": state,
        "detail": last_detail.get("detail", "상세 진입 실패"),
    }


def resolve_vote_tab_click_pos(
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
    pid: int = 0,
) -> tuple[float, float, str]:
    """투표 탭 클릭 좌표.

    1순위: OCR로 탭 바("투표" 라벨)를 직접 찾음 — 창 크기/레이아웃이 달라져도
    항상 맞는 위치를 찾을 수 있어 정적 좌표 캘리브레이션보다 신뢰도가 높다.
    2순위: "투표" 글자가 작아 OCR이 깨뜨리는 경우가 있어(2026-07-06 실측),
    양 끝 "공지"·"퀴즈" 라벨로 3번째 탭 위치를 보간.
    3순위: 탭 바 위치는 창 안에서 항상 같은 상대 위치라(2026-07-08 사용자
    지적) 이전에 OCR로 한 번이라도 성공했던 위치를 기억해뒀다가 재사용.
    4순위(전부 실패 시): 톡게시판 **셸** 창 왼쪽 위 기준 정적 px 캘리브레이션.
    """
    try:
        layout_rect = _talkboard_tab_layout_rect(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
    except Exception:
        layout_rect = (0, 0, 1, 1)

    shell = None
    try:
        from kakaotalk_rpa.platform.win.ocr import (
            find_label_pos,
            find_vote_tab_pos_by_interpolation,
        )

        if pid:
            shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
        if not shell:
            shell = _top_level_eva_hwnd(panel_hwnd) or panel_hwnd
        ocr_pos = find_label_pos(shell, "투표", y_max_frac=0.15)
        if ocr_pos:
            _remember_tab_pos("투표", ocr_pos, layout_rect)
            return ocr_pos[0], ocr_pos[1], "ocr_label"
        interp_pos = find_vote_tab_pos_by_interpolation(shell, y_max_frac=0.15)
        if interp_pos:
            _remember_tab_pos("투표", interp_pos, layout_rect)
            return interp_pos[0], interp_pos[1], "ocr_interpolated"
    except Exception:
        pass

    recalled = _recall_tab_pos("투표", layout_rect)
    if recalled:
        return recalled[0], recalled[1], "remembered_pos"

    from kakaotalk_rpa.platform.win.layout import (
        DEFAULT_VOTE_TAB_PIXEL,
        POINT_VOTE_TAB,
        get_pixel_point,
        screen_point_pixel,
    )

    pt = get_pixel_point(POINT_VOTE_TAB)
    if pt is None:
        x, y = DEFAULT_VOTE_TAB_PIXEL.to_screen(layout_rect)
        return x, y, "default_shell_px"

    pos = screen_point_pixel(POINT_VOTE_TAB, layout_rect)
    if pos is None:
        x, y = DEFAULT_VOTE_TAB_PIXEL.to_screen(layout_rect)
        return x, y, "default_shell_px"
    return pos[0], pos[1], "calibrated_px"


def resolve_schedule_tab_click_pos(
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
    pid: int = 0,
) -> tuple[float, float, str]:
    """일정 탭(공지 다음, 투표 앞) 클릭 좌표."""
    try:
        layout_rect = _talkboard_tab_layout_rect(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
    except Exception:
        layout_rect = (0, 0, 1, 1)

    shell = None
    try:
        from kakaotalk_rpa.platform.win.ocr import find_label_pos

        if pid:
            shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
        if not shell:
            shell = _top_level_eva_hwnd(panel_hwnd) or panel_hwnd
        ocr_pos = find_label_pos(shell, "일정", y_max_frac=0.15)
        if ocr_pos:
            _remember_tab_pos("일정", ocr_pos, layout_rect)
            return ocr_pos[0], ocr_pos[1], "ocr_label"
        notice = find_label_pos(shell, "공지", y_max_frac=0.15)
        vote = find_label_pos(shell, "투표", y_max_frac=0.15)
        if notice and vote and vote[0] > notice[0]:
            pos = ((notice[0] + vote[0]) / 2.0, (notice[1] + vote[1]) / 2.0)
            _remember_tab_pos("일정", pos, layout_rect)
            return pos[0], pos[1], "between_notice_vote"
        quiz = find_label_pos(shell, "퀴즈", y_max_frac=0.15)
        if notice and quiz and quiz[0] > notice[0]:
            pos = (
                notice[0] + (quiz[0] - notice[0]) / 3.0,
                (notice[1] + quiz[1]) / 2.0,
            )
            _remember_tab_pos("일정", pos, layout_rect)
            return pos[0], pos[1], "ocr_interpolated"
    except Exception:
        pass

    recalled = _recall_tab_pos("일정", layout_rect)
    if recalled:
        return recalled[0], recalled[1], "remembered_pos"

    from kakaotalk_rpa.platform.win.layout import DEFAULT_VOTE_TAB_PIXEL

    # 투표 탭 기본 x(312)에서 탭 한 칸(약 125px) 왼쪽이 일정이다.
    return (
        layout_rect[0] + DEFAULT_VOTE_TAB_PIXEL.x_px - 125.0,
        layout_rect[1] + DEFAULT_VOTE_TAB_PIXEL.y_px,
        "default_shell_px",
    )


def _has_window_ancestor(hwnd: int, ancestor: int, *, depth: int = 12) -> bool:
    cur = hwnd
    for _ in range(depth):
        try:
            parent = win32gui.GetParent(cur)
        except Exception:
            return False
        if not parent:
            return False
        if parent == ancestor:
            return True
        cur = parent
    return False


def _top_level_eva_hwnd(hwnd: int) -> Optional[int]:
    cur = hwnd
    last_dblclk: Optional[int] = None
    for _ in range(16):
        try:
            cls = win32gui.GetClassName(cur)
            if cls == "EVA_Window_Dblclk":
                last_dblclk = cur
            parent = win32gui.GetParent(cur)
        except Exception:
            break
        if not parent:
            break
        cur = parent
    return last_dblclk


def is_talkboard_panel_hwnd(hwnd: int) -> bool:
    try:
        text = _get_text(hwnd)
    except Exception:
        return False
    return any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd"))


def find_talkboard_shell_hwnd(
    pid: int,
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> Optional[int]:
    """
    MoimFeedView를 담는 top-level 톡게시판 창.
    대화창 왼쪽에 붙어 열리는 별도 EVA_Window_Dblclk.
    """
    shell = _top_level_eva_hwnd(panel_hwnd)
    if not shell:
        return None
    if not chat_hwnd or shell != chat_hwnd:
        return shell

    room = (_get_text(chat_hwnd) or "").strip()
    if not room:
        return shell

    from kakaotalk_rpa.platform.win.win32_ui import iter_win32_room_labels

    try:
        chat_left = win32gui.GetWindowRect(chat_hwnd)[0]
    except Exception:
        return shell

    best: Optional[int] = None
    best_right = -1
    for hwnd, text in iter_win32_room_labels(pid):
        if text.strip() != room or hwnd == chat_hwnd:
            continue
        if win32gui.GetClassName(hwnd) != "EVA_Window_Dblclk":
            continue
        if not win32gui.IsWindowVisible(hwnd):
            continue
        try:
            l, _t, r, _b = win32gui.GetWindowRect(hwnd)
        except Exception:
            continue
        if r <= chat_left + 12 and r > best_right:
            best_right = r
            best = hwnd
    # 채팅창과 구분되는 별도 셸을 못 찾으면 채팅창 자신(shell)을 반환하지 않는다 —
    # 호출부가 이를 "셸"로 오인해 채팅창 자신에게 "채팅창 왼쪽에 붙이기" 좌표
    # 계산을 적용하면 호출할 때마다 왼쪽으로 계속 밀려나는 버그가 된다.
    return best


def _panel_prefers_chat(
    pid: int,
    panel_hwnd: int,
    chat_hwnd: int,
) -> bool:
    if _has_window_ancestor(panel_hwnd, chat_hwnd):
        return True
    shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
    if not shell or shell == chat_hwnd:
        return False
    try:
        shell_right = win32gui.GetWindowRect(shell)[2]
        chat_left = win32gui.GetWindowRect(chat_hwnd)[0]
        return shell_right <= chat_left + 12
    except Exception:
        return False

    cur = hwnd
    for _ in range(depth):
        try:
            parent = win32gui.GetParent(cur)
        except Exception:
            return False
        if not parent:
            return False
        if parent == ancestor:
            return True
        cur = parent
    return False


def find_talkboard_panel(
    pid: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> Optional[HwndElement]:
    """
    톡게시판 패널 HWND.
    MoimFeedView / MoimContentWnd / MoimPostWnd 등 EVA 자식 창.
    동일 방 채팅창이 여러 개면 chat_hwnd·전경·우측 창 기준으로 고름.
    """
    preferred_chat = chat_hwnd
    if not preferred_chat:
        try:
            fg = win32gui.GetForegroundWindow()
            if fg and win32gui.GetClassName(fg) == "EVA_Window_Dblclk":
                preferred_chat = fg
        except Exception:
            pass

    candidates: list[tuple[float, int, str]] = []
    for hwnd in _process_hwnds(pid):
        text = _get_text(hwnd)
        if not any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")):
            continue
        if not win32gui.IsWindowVisible(hwnd):
            continue
        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            parent = win32gui.GetParent(hwnd)
        except Exception:
            continue
        w, h = r - l, b - t
        if w < 120 or h < 150:
            continue
        score = float(w * h)
        if "MoimFeedView" in text:
            score *= 1.2
        score += _panel_content_score(hwnd) * 80.0
        if preferred_chat:
            if _panel_prefers_chat(pid, hwnd, preferred_chat):
                score *= 100.0
            else:
                score *= 0.25
        else:
            try:
                pr = win32gui.GetWindowRect(parent)[2]
                score += pr * 0.5
            except Exception:
                pass
        candidates.append((score, hwnd, text))

    if not candidates and preferred_chat:
        try:
            chat_rect = win32gui.GetWindowRect(preferred_chat)
        except Exception:
            chat_rect = None
        for hwnd in _process_hwnds(pid):
            text = _get_text(hwnd)
            if not any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")):
                continue
            if not win32gui.IsWindowVisible(hwnd):
                continue
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                continue
            w, h = r - l, b - t
            if w < 120 or h < 150:
                continue
            if chat_rect:
                cl, ct, cr, cb = chat_rect
                inside_chat = l >= cl - 40 and r <= cr + 40 and t >= ct - 80
                left_docked = r <= cr + 12 and l < cl - 40
                if not (inside_chat or left_docked):
                    continue
            score = float(w * h)
            if "MoimFeedView" in text:
                score *= 1.2
            score += r * 0.5
            candidates.append((score, hwnd, text))

    if not candidates:
        for hwnd in _process_hwnds(pid):
            text = _get_text(hwnd)
            if not any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")):
                continue
            if not win32gui.IsWindowVisible(hwnd):
                continue
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                continue
            w, h = r - l, b - t
            if w < 120 or h < 150:
                continue
            score = float(w * h) + r * 0.5
            if "MoimFeedView" in text:
                score *= 1.2
            candidates.append((score, hwnd, text))

    if not candidates:
        return None
    candidates.sort(key=lambda x: -x[0])
    _score, hwnd, text = candidates[0]
    return HwndElement(hwnd=hwnd, _label=text, _role="AXWindow", _value=text)


def normalize_talkboard_panel(
    pid: int,
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """
    톡게시판 셸: left·top 유지 + 목표 크기 조정.
    패널(MoimFeedView) rect는 클릭 좌표 기준으로 반환.
    """
    from kakaotalk_rpa.platform.win.win32_ui import normalize_talkboard_window

    resolved_chat_hwnd = chat_hwnd
    if not resolved_chat_hwnd:
        from kakaotalk_rpa.platform.win.chat_window import find_open_chat_rect
        from kakaotalk_rpa.platform.win.win32_ui import iter_win32_room_labels

        rect = find_open_chat_rect(pid)
        if rect:
            for hwnd, text in iter_win32_room_labels(pid):
                if text.strip() == "카카오톡":
                    continue
                try:
                    if win32gui.GetWindowRect(hwnd) == rect:
                        resolved_chat_hwnd = hwnd
                        break
                except Exception:
                    continue

    return normalize_talkboard_window(
        panel_hwnd,
        chat_hwnd=resolved_chat_hwnd,
        pid=pid,
    )
