#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uiautomation as auto
import win32gui
import win32process
from kakaotalk_rpa.ax import activate_app, click_at, find_kakaotalk_pid

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


def get_text(hwnd: int) -> str:
    length = win32gui.SendMessage(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    buf = ctypes.create_unicode_buffer(length + 1)
    win32gui.SendMessage(hwnd, WM_GETTEXT, length + 1, buf)
    return buf.value.strip()


def edits_with_rect(pid: int) -> list[tuple[int, tuple[int, int, int, int], str]]:
    rows: list[tuple[int, tuple[int, int, int, int], str]] = []

    def walk(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p != pid:
            return
        if win32gui.GetClassName(hwnd) == "Edit":
            rect = win32gui.GetWindowRect(hwnd)
            rows.append((hwnd, rect, get_text(hwnd)))
        try:

            def cb(child: int, _: object) -> bool:
                walk(child)
                return True

            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (walk(h), True)[1], None)
    return rows


def main() -> int:
    pid = find_kakaotalk_pid()
    lines = [f"pid={pid}"]
    activate_app(pid)
    time.sleep(0.3)

    main_hwnd = None
    for hwnd, _, _ in edits_with_rect(pid):
        pass
    for hwnd in _enum_pid_hwnds(pid):
        if get_text(hwnd) == "카카오톡":
            main_hwnd = hwnd
            break
    if main_hwnd:
        lines.append(f"main rect={win32gui.GetWindowRect(main_hwnd)}")

    lines.append("\n=== edits before ===")
    for hwnd, rect, text in edits_with_rect(pid):
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        if w > 0 or h > 0 or text:
            lines.append(f"hwnd={hwnd} rect={rect} w={w} h={h} text={text!r}")

    # 상단 검색 영역 클릭 (메인 창 왼쪽 상단)
    if main_hwnd:
        l, t, r, b = win32gui.GetWindowRect(main_hwnd)
        cx = l + min(200, (r - l) * 0.35)
        cy = t + 55
        lines.append(f"\nclick search area ({cx:.0f},{cy:.0f})")
        click_at(cx, cy)
        time.sleep(0.4)

    auto.SendKeys("{Ctrl}f")
    time.sleep(0.5)

    lines.append("\n=== edits after Ctrl+F ===")
    for hwnd, rect, text in edits_with_rect(pid):
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        lines.append(f"hwnd={hwnd} rect={rect} w={w} h={h} text={text!r}")

    auto.SetClipboardText("블로그")
    auto.SendKeys("{Ctrl}a")
    time.sleep(0.1)
    auto.SendKeys("{Ctrl}v")
    time.sleep(1.5)

    lines.append("\n=== edits after paste ===")
    for hwnd, rect, text in edits_with_rect(pid):
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        if text or w > 20:
            lines.append(f"hwnd={hwnd} rect={rect} w={w} h={h} text={text!r}")

    out = ROOT / "probe_edits.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


def _enum_pid_hwnds(pid: int) -> list[int]:
    found: list[int] = []

    def walk(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p == pid:
            found.append(hwnd)

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (walk(h), True)[1], None)
    return found


if __name__ == "__main__":
    raise SystemExit(main())
