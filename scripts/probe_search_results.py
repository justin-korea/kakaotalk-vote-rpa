#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import win32gui
import win32process
from kakaotalk_rpa.ax import activate_app, find_kakaotalk_pid, paste_search_query

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


def get_text(hwnd: int) -> str:
    length = win32gui.SendMessage(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    buf = ctypes.create_unicode_buffer(length + 1)
    win32gui.SendMessage(hwnd, WM_GETTEXT, length + 1, buf)
    return buf.value.strip()


def all_eva_texts(pid: int) -> list[tuple[int, str, str]]:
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
        if text:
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


def main() -> int:
    pid = find_kakaotalk_pid()
    lines = [f"pid={pid}"]
    activate_app(pid)

    # 상단 검색창: 첫 Edit 클릭 후 입력
    edits: list[int] = []

    def collect_edits(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p != pid:
            return
        if win32gui.GetClassName(hwnd) == "Edit":
            edits.append(hwnd)

        def cb(child: int, _: object) -> bool:
            collect_edits(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (collect_edits(h), True)[1], None)
    lines.append(f"edit count={len(edits)} unique={len(set(edits))}")

    query = "블로그"
    if edits:
        eh = sorted(set(edits))[0]
        win32gui.SetForegroundWindow(win32gui.GetAncestor(eh, 2) or eh)
        time.sleep(0.2)
        rect = win32gui.GetWindowRect(eh)
        lines.append(f"first edit hwnd={eh} rect={rect} text={get_text(eh)!r}")

    import uiautomation as auto

    auto.SendKeys("{Ctrl}f")
    time.sleep(0.5)
    paste_search_query(query)
    time.sleep(1.2)

    for hwnd, cls, text in all_eva_texts(pid):
        if query in text or "공감" in text or "클립" in text:
            r = win32gui.GetWindowRect(hwnd)
            lines.append(f"match {cls!r} hwnd={hwnd} rect={r} => {text!r}")

    search_hwnd = None
    for hwnd, cls, text in all_eva_texts(pid):
        if "SearchListCtrl" in text:
            search_hwnd = hwnd
            break
    lines.append(f"SearchListCtrl={search_hwnd}")

    for hwnd, cls, text in all_eva_texts(pid):
        if cls.startswith("EVA") and len(text) > 8 and "Ctrl" not in text and "View" not in text:
            if "카카오톡" not in text and "MOMENT" not in text:
                lines.append(f"candidate {cls!r} hwnd={hwnd} => {text!r}")

    out = ROOT / "probe_search_results.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
