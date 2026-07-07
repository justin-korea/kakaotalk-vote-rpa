#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import win32con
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


def all_texts(pid: int) -> list[tuple[int, str, str]]:
    rows: list[tuple[int, str, str]] = []

    def walk(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p != pid:
            return
        cls = win32gui.GetClassName(hwnd) or ""
        text = get_text(hwnd)
        if text and len(text) >= 4:
            rows.append((hwnd, cls, text))

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (walk(h), True)[1], None)
    return rows


def find_largest_edit(pid: int) -> int | None:
    best = None
    best_area = 0

    def walk(hwnd: int) -> None:
        nonlocal best, best_area
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p != pid:
            return
        if win32gui.GetClassName(hwnd) != "Edit":
            return
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        area = max(0, r - l) * max(0, b - t)
        if area > best_area:
            best_area = area
            best = hwnd

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (walk(h), True)[1], None)
    return best


def main() -> int:
    pid = find_kakaotalk_pid()
    query = "블로그"
    lines = [f"pid={pid}"]
    activate_app(pid)
    time.sleep(0.3)

    edit = find_largest_edit(pid)
    lines.append(f"largest edit={edit}")
    if not edit:
        return 1

    rect = win32gui.GetWindowRect(edit)
    cx = (rect[0] + rect[2]) / 2
    cy = (rect[1] + rect[3]) / 2
    lines.append(f"rect={rect} center=({cx:.0f},{cy:.0f})")

    click_at(cx, cy)
    time.sleep(0.2)
    win32gui.SendMessage(edit, win32con.WM_SETTEXT, 0, query)
    time.sleep(0.1)
    lines.append(f"after WM_SETTEXT edit text={get_text(edit)!r}")

    # Enter to search
    import uiautomation as auto

    auto.SendKeys("{Enter}")
    time.sleep(1.5)

    lines.append("\n=== texts after search ===")
    for hwnd, cls, text in all_texts(pid):
        if query in text or "공감" in text or "클립" in text or "🌿" in text or "💟" in text:
            lines.append(f"{cls} hwnd={hwnd} rect={win32gui.GetWindowRect(hwnd)} => {text!r}")

    for hwnd, cls, text in all_texts(pid):
        if cls == "EVA_Window_Dblclk" and text != "카카오톡":
            lines.append(f"dblclk {text!r} rect={win32gui.GetWindowRect(hwnd)}")

    out = ROOT / "probe_search_wm.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
