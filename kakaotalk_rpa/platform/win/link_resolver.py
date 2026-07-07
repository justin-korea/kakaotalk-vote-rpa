"""링크를 클릭해 열리는 브라우저 탭의 주소창에서 정확한 URL을 읽어온다.

댓글의 URL을 OCR로 직접 읽으면 글자 하나(l/I/1, blog/bloq 등)가 틀릴 수 있다
(2026-07-06 실측 확인). 링크를 실제로 클릭한 뒤 그 결과로 열리는 브라우저 탭의
주소창(일반 브라우저는 UIA로 100% 정확하게 읽힘)에서 URL을 가져오면 문자 오류가
없다 — 이 모듈은 그 경로를 구현한다.

주의: 카카오톡이 링크를 열 때 새 창을 만들지 않고 "가장 최근에 사용된" 브라우저
창을 재사용한다(2026-07-06 실측: 일반 클릭·Ctrl+클릭 모두 새 탭이 아니라 같은
창을 재사용해 다른 페이지로 이동시킴). 사용자의 기존 브라우저 작업(다른 탭)을
건드리지 않기 위해, 이 모듈은 전용 브라우저 창을 새로 띄워 그 창이 "재사용 대상"이
되도록 만든 뒤, 작업이 끝나면 그 창만 닫는다.
"""

from __future__ import annotations

import os
import subprocess
import time
from typing import Callable, Optional, Set

import win32con
import win32gui

_BROWSER_CLASS = "Chrome_WidgetWin_1"  # Chrome·Edge(Chromium) 공통 최상위 창 클래스

# "chrome"/"msedge"는 PATH에 없는 경우가 많아 Popen이 못 찾는다 — 흔한 설치
# 경로를 직접 찾고, 안 되면 레지스트리(App Paths)에서 찾는다.
_BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def _find_browser_exe() -> Optional[str]:
    for path in _BROWSER_CANDIDATES:
        if os.path.isfile(path):
            return path
    for name in ("chrome.exe", "msedge.exe"):
        try:
            import winreg

            key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                value, _ = winreg.QueryValueEx(key, None)
                if value and os.path.isfile(value):
                    return value
        except Exception:
            continue
    return None


def _all_top_level_hwnds() -> Set[int]:
    out: Set[int] = set()
    win32gui.EnumWindows(lambda h, _: out.add(h), None)
    return out


def _find_new_browser_window(before: Set[int], *, timeout: float = 6.0) -> Optional[int]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        found = []

        def cb(hwnd: int, _: object) -> None:
            if hwnd in before:
                return
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                if win32gui.GetClassName(hwnd) == _BROWSER_CLASS:
                    found.append(hwnd)
            except Exception:
                pass

        win32gui.EnumWindows(cb, None)
        if found:
            return found[0]
        time.sleep(0.15)
    return None


def open_dedicated_browser_window(url: str = "about:blank") -> Optional[int]:
    """
    전용 브라우저 창을 새로 띄우고 hwnd를 반환한다.
    사용자가 이미 열어둔 브라우저 창/탭은 건드리지 않는다 — 링크 클릭 시
    재사용 대상이 이 창이 되도록, 띄운 뒤 바로 포그라운드로 올린다.
    """
    before = _all_top_level_hwnds()
    launched = False
    exe = _find_browser_exe()
    if exe:
        try:
            subprocess.Popen([exe, "--new-window", url], shell=False)
            launched = True
        except Exception:
            launched = False
    if not launched:
        try:
            os.startfile(url)  # type: ignore[attr-defined]
        except Exception:
            return None

    hwnd = _find_new_browser_window(before)
    if hwnd:
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.3)
        except Exception:
            pass
    return hwnd


def read_address_bar(hwnd: int) -> Optional[str]:
    """브라우저 창의 주소창 값 (UIA ValuePattern) — 일반 브라우저는 정확히 읽힌다."""
    import uiautomation as auto

    try:
        if not win32gui.IsWindow(hwnd):
            return None
        ctrl = auto.ControlFromHandle(hwnd)
    except Exception:
        return None
    if not ctrl:
        return None

    def find_edit(c: "auto.Control", depth: int = 0, max_depth: int = 8) -> Optional[str]:
        if depth > max_depth:
            return None
        try:
            if c.ControlTypeName == "EditControl":
                try:
                    val = c.GetValuePattern().Value
                except Exception:
                    val = None
                if val:
                    return val
            children = c.GetChildren()
        except Exception:
            return None
        for child in children:
            result = find_edit(child, depth + 1, max_depth)
            if result:
                return result
        return None

    return find_edit(ctrl)


def close_window(hwnd: Optional[int]) -> None:
    if not hwnd:
        return
    try:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass


def click_link_and_resolve_url(
    click_pos: "tuple[float, float]",
    browser_hwnd: int,
    *,
    click_fn: Callable[[float, float], None],
    timeout: float = 4.0,
    settle_sec: float = 0.3,
) -> Optional[str]:
    """
    click_fn(x, y)로 댓글의 링크를 클릭한 뒤, browser_hwnd의 주소창이 바뀔
    때까지 기다렸다가 정확한 URL을 반환한다. 시간 안에 바뀌지 않으면 None.
    """
    before_url = read_address_bar(browser_hwnd) or ""
    click_fn(click_pos[0], click_pos[1])

    deadline = time.time() + timeout
    changed_url: Optional[str] = None
    while time.time() < deadline:
        time.sleep(0.15)
        cur = read_address_bar(browser_hwnd)
        if cur and cur != before_url:
            changed_url = cur
            break

    if changed_url is None:
        return None

    time.sleep(settle_sec)
    return read_address_bar(browser_hwnd) or changed_url
