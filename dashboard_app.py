"""추출 예약과 오늘 방별 주소 수를 한 창에서 본다."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from kakaotalk_rpa.dashboard_stats import (
    DEFAULT_HOURS,
    SCHEDULE_HOURS,
    due_hour,
    extraction_times,
    iter_vote_slots,
    latest_extracted_at,
    load_json,
    parse_blog_ids,
    prune_fired,
    room_rows,
    summarize_scan,
)

HOUR_LABELS = {
    9: "오전 9시",
    10: "오전 10시",
    11: "오전 11시",
    12: "낮 12시",
    13: "오후 1시",
    14: "오후 2시",
    15: "오후 3시",
    16: "오후 4시",
    17: "오후 5시",
    18: "오후 6시",
    19: "오후 7시",
    20: "오후 8시",
    21: "저녁 9시",
}


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


class Dashboard(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("주소 추출 예약")
        self.geometry("980x640")
        self.minsize(860, 520)
        self.option_add("*Font", ("Malgun Gothic", 10))

        self.base = app_dir()
        os.chdir(self.base)
        self.settings_path = self.base / "dashboard.json"
        self._refreshing = False
        self._scans: dict[int, dict] = {}
        self._raw_scans: dict[int, dict] = {}
        self._proc: subprocess.Popen | None = None
        self._user_stopped = False
        self._hour_vars: dict[int, tk.BooleanVar] = {}
        self._blog_var = tk.StringVar()
        self._status = tk.StringVar(value="대기")

        saved = load_json(self.settings_path)
        hours = saved.get("hours")
        if not isinstance(hours, list):
            hours = list(DEFAULT_HOURS)
        self._saved_hours = {int(h) for h in hours if int(h) in SCHEDULE_HOURS}
        blogs = saved.get("my_blog_ids")
        if isinstance(blogs, list):
            self._blog_var.set(", ".join(str(item) for item in blogs))
        self._fired: dict[str, list[int]] = saved.get("fired") if isinstance(saved.get("fired"), dict) else {}

        self._build()
        self._paint_table()
        self._start_refresh()
        self.after(1000, self._tick)

    def _build(self) -> None:
        pad = {"padx": 12, "pady": 6}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="체크한 시각에 전체 방을 한 번씩 추출합니다.").pack(anchor="w")
        ttk.Label(
            top,
            text="카카오톡은 채팅 목록으로 두고, 화면 잠금은 꺼 두세요. 같은 시각에는 하루에 한 번만 시작합니다.",
        ).pack(anchor="w")

        hours = ttk.LabelFrame(self, text="실행 시각")
        hours.pack(fill="x", **pad)
        grid = ttk.Frame(hours)
        grid.pack(fill="x", padx=8, pady=8)
        for index, hour in enumerate(SCHEDULE_HOURS):
            var = tk.BooleanVar(value=hour in self._saved_hours)
            self._hour_vars[hour] = var
            ttk.Checkbutton(
                grid,
                text=HOUR_LABELS[hour],
                variable=var,
                command=self._save_settings,
            ).grid(row=index // 7, column=index % 7, sticky="w", padx=6, pady=2)

        mine = ttk.LabelFrame(self, text="내 블로그 아이디")
        mine.pack(fill="x", **pad)
        row = ttk.Frame(mine)
        row.pack(fill="x", padx=8, pady=8)
        entry = ttk.Entry(row, textvariable=self._blog_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<FocusOut>", lambda _e: self._save_settings())
        entry.bind("<Return>", lambda _e: self._save_settings())
        ttk.Button(row, text="반영", command=self._save_settings).pack(side="left", padx=(8, 0))
        ttk.Label(
            mine,
            text="쉼표로 여러 아이디를 적으면 아이디마다 따로 셉니다. 비우면 이 폴더 설정의 내 아이디만 셉니다.",
        ).pack(
            anchor="w", padx=8, pady=(0, 8)
        )

        actions = ttk.Frame(self)
        actions.pack(fill="x", **pad)
        ttk.Button(actions, text="지금 실행", command=self._run_now).pack(side="left")
        ttk.Button(actions, text="강제 중지", command=self._stop).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="새로고침", command=self._start_refresh).pack(side="left", padx=8)
        ttk.Label(actions, textvariable=self._status).pack(side="left", padx=8)

        table_frame = ttk.Frame(self)
        table_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        columns = ("vote_id", "label", "extracted", "mine", "extracted_at")
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings", height=16)
        self.table.heading("vote_id", text="번호")
        self.table.heading("label", text="방")
        self.table.heading("extracted", text="추출 주소")
        self.table.heading("mine", text="내 블로그")
        self.table.heading("extracted_at", text="마지막 추출")
        self.table.column("vote_id", width=60, anchor="center")
        self.table.column("label", width=420, anchor="w")
        self.table.column("extracted", width=100, anchor="e")
        self.table.column("mine", width=100, anchor="e")
        self.table.column("extracted_at", width=130, anchor="center")
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _checked_hours(self) -> list[int]:
        return [hour for hour in SCHEDULE_HOURS if self._hour_vars[hour].get()]

    def _blog_ids(self) -> list[str]:
        return parse_blog_ids(self._blog_var.get())

    def _mine_ids(self) -> list[str]:
        typed = self._blog_ids()
        if typed:
            return typed
        from kakaotalk_rpa.naverblog_api import _admin_id

        admin = _admin_id().strip()
        return [admin] if admin else []

    def _save_settings(self) -> None:
        today = datetime.now().date()
        self._fired = prune_fired(self._fired, today=today)
        payload = {
            "hours": self._checked_hours(),
            "my_blog_ids": self._blog_ids(),
            "fired": self._fired,
        }
        self.settings_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if self._raw_scans:
            self._scans = {
                room_id: summarize_scan(data, self._mine_ids())
                for room_id, data in self._raw_scans.items()
            }
            self._paint_table()

    def _current_rows(self) -> tuple[list[dict], bool]:
        today = datetime.now().date().isoformat()
        rooms_doc = load_json(self.base / "rooms.json")
        day_doc = load_json(self.base / "vote_urls" / f"{today}.json")
        times = extraction_times(load_json(self.base / "vote_urls.json"))
        rows = room_rows(
            rooms_doc,
            day_doc,
            self._mine_ids(),
            scans=self._scans,
            times=times,
        )
        return rows, bool(rooms_doc.get("rooms"))

    def _configure_table(self, blog_ids: list[str]) -> None:
        blog_cols = [f"blog_{index}" for index in range(len(blog_ids))]
        columns = ("vote_id", "label", "extracted", *blog_cols, "extracted_at")
        self.table.configure(columns=columns)
        headings = {
            "vote_id": ("번호", 60, "center"),
            "label": ("방", 360, "w"),
            "extracted": ("추출 주소", 90, "e"),
            "extracted_at": ("마지막 추출", 120, "center"),
        }
        for name, (title, width, anchor) in headings.items():
            self.table.heading(name, text=title)
            self.table.column(name, width=width, anchor=anchor, stretch=name == "label")
        for name, blog_id in zip(blog_cols, blog_ids):
            self.table.heading(name, text=blog_id)
            self.table.column(name, width=100, anchor="e", stretch=False)

    def _paint_table(self, *, note: str = "") -> None:
        today = datetime.now().date().isoformat()
        blog_ids = self._mine_ids()
        rows, has_rooms = self._current_rows()
        self._configure_table(blog_ids)
        self.table.delete(*self.table.get_children())
        for row in rows:
            counts = row.get("by_blog") or {}
            self.table.insert(
                "",
                "end",
                values=(
                    row["vote_id"],
                    row["label"],
                    row["extracted"],
                    *[counts.get(blog_id, 0) for blog_id in blog_ids],
                    row["extracted_at"],
                ),
            )
        total = sum(row["extracted"] for row in rows)
        parts = []
        for blog_id in blog_ids:
            amount = sum(int((row.get("by_blog") or {}).get(blog_id) or 0) for row in rows)
            parts.append(f"{blog_id} {amount}개")
        mine_bit = " · ".join(parts)
        last = latest_extracted_at(rows)
        last_bit = f" · 마지막 추출 {last}" if last else ""
        if not has_rooms:
            self._status.set("rooms.json 이 없습니다. 추출 프로그램을 한 번 실행한 폴더에서 여세요.")
        elif not self._running():
            prefix = note or f"오늘 {today}"
            mine_text = f" · {mine_bit}" if mine_bit else ""
            self._status.set(f"{prefix} · 추출 {total}개{mine_text}{last_bit}")

    def _room_ids(self) -> list[int]:
        rooms_doc = load_json(self.base / "rooms.json")
        found: list[int] = []
        seen: set[int] = set()
        for _vote_id, _room, _pattern, room_id in iter_vote_slots(rooms_doc):
            if room_id is None or room_id in seen:
                continue
            seen.add(room_id)
            found.append(room_id)
        return found

    def _fetch_scans(self) -> tuple[dict[int, dict], str]:
        from kakaotalk_rpa.naverblog_api import api_call

        today = datetime.now().date().isoformat()
        raw: dict[int, dict] = {}
        failed = 0
        for room_id in self._room_ids():
            try:
                data = api_call(
                    "get_saved_scan_input",
                    {
                        "room_id": room_id,
                        "scan_date": today,
                        "scan_round": 1,
                        "include_missing_rows": False,
                        "include_missing_fallback": False,
                        "include_flags": False,
                        "include_deleted_numbers": False,
                        "include_admin_ids": True,
                        "include_checked_rows": False,
                        "empathy_quick": False,
                    },
                    timeout=30,
                )
            except Exception:
                failed += 1
                continue
            if isinstance(data, dict):
                raw[room_id] = data
        if not raw and failed:
            return {}, "서버에 연결하지 못했습니다. 이 폴더 파일로 표시합니다."
        if failed:
            return raw, f"서버 {len(raw)}개 방, {failed}개 실패"
        return raw, f"서버 {datetime.now().strftime('%H:%M:%S')}"

    def _start_refresh(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        self._status.set("서버에서 가져오는 중…")
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _refresh_worker(self) -> None:
        try:
            scans, note = self._fetch_scans()
        except Exception as exc:
            scans, note = {}, f"서버 조회 실패: {exc}"
        self.after(0, lambda: self._apply_refresh(scans, note))

    def _apply_refresh(self, raw: dict[int, dict], note: str) -> None:
        self._refreshing = False
        if raw:
            self._raw_scans = raw
            self._scans = {
                room_id: summarize_scan(data, self._mine_ids())
                for room_id, data in raw.items()
            }
        self._paint_table(note=note)

    def _extractor(self) -> Path:
        return self.base / "KakaoVoteExtractor.exe"

    def _running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _other_extractor_running(self) -> bool:
        if self._running():
            return True
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq KakaoVoteExtractor.exe", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return "KakaoVoteExtractor.exe" in (out.stdout or "")

    def _launch(self, *, reason: str) -> bool:
        if self._other_extractor_running():
            self._status.set("이미 추출이 돌아가는 중이라 새로 시작하지 않았습니다.")
            return False
        exe = self._extractor()
        if not exe.exists():
            self._status.set("같은 폴더에 KakaoVoteExtractor.exe 가 없습니다.")
            return False
        log_path = self.base / "logs" / "dashboard_launch.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._launch_log_path = log_path
        self._launch_log = open(log_path, "w", encoding="utf-8", errors="replace")
        self._proc = subprocess.Popen(
            [str(exe), "--unattended"],
            cwd=str(self.base),
            stdout=self._launch_log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._exit_noted = False
        self._status.set(f"{reason} 추출을 시작했습니다. 진행 기록은 logs 폴더에 쌓입니다.")
        self.after(5000, self._warn_if_launch_died)
        return True

    def _close_launch_log(self) -> None:
        handle = getattr(self, "_launch_log", None)
        if handle is not None and not handle.closed:
            handle.close()

    def _note_failed_launch(self, code: int) -> None:
        if self._user_stopped or getattr(self, "_exit_noted", False):
            return
        self._exit_noted = True
        self._close_launch_log()
        text = ""
        path = getattr(self, "_launch_log_path", None)
        if path and path.exists():
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        detail = text[-1200:] if text else f"종료 코드 {code}"
        self._status.set("추출이 바로 끝났습니다. 오류 내용을 확인하세요.")
        messagebox.showerror("추출이 바로 끝났습니다", detail)

    def _warn_if_launch_died(self) -> None:
        if self._proc is None or self._proc.poll() is None:
            return
        self._note_failed_launch(self._proc.returncode)

    def _stop(self) -> None:
        if not self._running() and not self._other_extractor_running():
            self._status.set("돌고 있는 추출이 없습니다.")
            return
        if not messagebox.askyesno("강제 중지", "돌아가는 추출을 지금 끝낼까요?"):
            return
        self._user_stopped = True
        self._exit_noted = True
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if self._proc is not None and self._proc.poll() is None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(self._proc.pid)],
                capture_output=True,
                text=True,
                creationflags=flags,
            )
        subprocess.run(
            ["taskkill", "/F", "/T", "/IM", "KakaoVoteExtractor.exe"],
            capture_output=True,
            text=True,
            creationflags=flags,
        )
        self._close_launch_log()
        now = datetime.now()
        fired = self._fired.setdefault(now.date().isoformat(), [])
        if now.hour in self._checked_hours() and now.hour not in fired:
            fired.append(now.hour)
            self._save_settings()
        self._status.set("추출을 중지했습니다.")

    def _run_now(self) -> None:
        self._save_settings()
        self._launch(reason="지금")

    def _tick(self) -> None:
        try:
            self._tick_once()
        finally:
            self.after(15000, self._tick)

    def _tick_once(self) -> None:
        if self._proc is not None and self._proc.poll() is not None:
            code = self._proc.returncode
            self._proc = None
            self._close_launch_log()
            if self._user_stopped:
                self._user_stopped = False
                self._exit_noted = True
                self._status.set("추출을 중지했습니다.")
            elif code == 0:
                self._status.set("추출이 끝났습니다. 서버를 다시 확인합니다.")
                self._start_refresh()
            else:
                self._note_failed_launch(code)
                self._start_refresh()
        now = datetime.now()
        fired_today = list(self._fired.get(now.date().isoformat()) or [])
        hour = due_hour(now, self._checked_hours(), fired_today)
        if hour is None or self._running():
            return
        started = self._launch(reason=HOUR_LABELS.get(hour, f"{hour}시"))
        if not started and not self._running():
            return
        self._fired.setdefault(now.date().isoformat(), []).append(hour)
        self._save_settings()


def main() -> None:
    Dashboard().mainloop()


if __name__ == "__main__":
    main()
