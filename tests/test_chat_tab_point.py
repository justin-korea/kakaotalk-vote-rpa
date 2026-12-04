"""보정 파일(win_layout.json)이 없을 때 채팅 탭 클릭 위치 — 왼쪽 아이콘 줄."""

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 전용")


def test_fallback_is_left_icon_bar(monkeypatch):
    from kakaotalk_rpa.platform.win import layout, win32_ui

    monkeypatch.setattr(layout, "screen_point", lambda name, main, path=None: None)
    # 대시보드 배치와 같은 우측 1/3 창 (1920×1080, 작업 영역 1032)
    assert win32_ui._chat_tab_point((1280, 0, 1920, 1032)) == (1315.0, 116.0)
    # 아이콘은 창 크기와 무관한 고정 px
    assert win32_ui._chat_tab_point((854, 0, 1280, 752)) == (889.0, 116.0)


def test_calibrated_point_wins(monkeypatch):
    from kakaotalk_rpa.platform.win import layout, win32_ui

    monkeypatch.setattr(layout, "screen_point", lambda name, main, path=None: (10.0, 20.0))
    assert win32_ui._chat_tab_point((1280, 0, 1920, 1032)) == (10.0, 20.0)


def test_ensure_chat_tab_clicks_fallback(monkeypatch):
    from kakaotalk_rpa import ax
    from kakaotalk_rpa.platform.win import layout, win32_ui

    clicks = []
    monkeypatch.setattr(layout, "screen_point", lambda name, main, path=None: None)
    monkeypatch.setattr(win32_ui, "_main_rect", lambda pid: (1280, 0, 1920, 1032))
    monkeypatch.setattr(ax, "click_at", lambda x, y: clicks.append((x, y)))
    monkeypatch.setattr(win32_ui.time, "sleep", lambda s: None)

    win32_ui.ensure_chat_tab(1234)
    assert clicks == [(1315.0, 116.0)]
