#!/usr/bin/env python3
"""
Windows RPA 단계 확정 — 프로브 통과 후 해당 단계를 '잠금' 목록에 등록.

사용법:
  python scripts/win_step_probe.py --step 1
  python scripts/win_step_confirm.py --step 1

  python scripts/win_step_confirm.py --status
  python scripts/win_step_confirm.py --step 4 --unconfirm   # 4단계 이상 확정 해제
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kakaotalk_rpa.console import ensure_utf8_stdout  # noqa: E402

ensure_utf8_stdout()

from kakaotalk_rpa.platform.win.steps_lock import (  # noqa: E402
    confirm_step,
    format_status,
    frozen_targets,
    is_step_confirmed,
    step_info,
    unconfirm_from,
)


def main() -> int:
    p = argparse.ArgumentParser(description="Windows RPA 단계 확정/해제")
    p.add_argument("--step", type=int, choices=range(1, 9), help="확정할 단계 번호")
    p.add_argument("--unconfirm", action="store_true", help="해당 단계부터 확정 해제")
    p.add_argument("--status", action="store_true", help="현황만 출력")
    args = p.parse_args()

    if args.status or args.step is None:
        print(format_status())
        return 0

    info = step_info(args.step) or {}
    name = info.get("name", f"단계 {args.step}")

    if args.unconfirm:
        unconfirm_from(args.step)
        print(f"단계 {args.step}({name}) 이상 확정 해제됨.")
        print(format_status())
        return 0

    if is_step_confirmed(args.step):
        print(f"단계 {args.step}({name}) — 이미 확정됨.")
    else:
        confirm_step(args.step)
        print(f"단계 {args.step}({name}) — 확정 등록됨.")

    frozen = frozen_targets(args.step)
    if frozen:
        print("\n[잠금 대상 — 이후 단계 작업 시 변경하지 말 것]")
        for t in frozen:
            print(f"  · {t}")

    if info.get("probe"):
        print(f"\n다음 단계 프로브: {info['probe'].replace('방이름', '클립 1포방')}")
    print(format_status())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
