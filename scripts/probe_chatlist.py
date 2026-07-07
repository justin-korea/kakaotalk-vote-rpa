#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import win32gui
import win32process
from kakaotalk_rpa.ax import find_kakaotalk_pid

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


def get_text(hwnd: int) -> str:
    length = win32gui.SendMessage(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    buf = ctypes.create_unicode_buffer(length + 1)
    win32gui.SendMessage(hwnd, WM_GETTEXT, length + 1, buf)
    return buf.value.strip()


def find_hwnd_by_text(pid: int, needle: str) -> int | None:
    found: list[int] = []

    def walk(hwnd: int) -> None:
        if hwnd in found:
            return
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p != pid:
            return
        if needle in get_text(hwnd):
            found.append(hwnd)
            return

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    def enum_top(hwnd: int, _: object) -> bool:
        walk(hwnd)
        return True

    win32gui.EnumWindows(enum_top, None)
    return found[0] if found else None


def walk(hwnd: int, depth: int, lines: list[str]) -> None:
    if depth > 22:
        return
    if not win32gui.IsWindow(hwnd):
        return
    try:
        cls = win32gui.GetClassName(hwnd) or ""
    except Exception:
        return
    text = get_text(hwnd)
    if text and len(text) >= 3:
        lines.append(f"{depth:2d} {cls!r:30s} hwnd={hwnd} {text!r}")
    try:

        def cb(child: int, _: object) -> bool:
            walk(child, depth + 1, lines)
            return True

        win32gui.EnumChildWindows(hwnd, cb, None)
    except Exception:
        pass


def main() -> int:
    pid = find_kakaotalk_pid()
    list_hwnd = find_hwnd_by_text(pid, "ChatRoomListCtrl")
    lines = [f"pid={pid}", f"ChatRoomListCtrl hwnd={list_hwnd}"]
    if list_hwnd:
        walk(list_hwnd, 0, lines)
    out = ROOT / "probe_chatlist.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
