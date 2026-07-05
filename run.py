#!/usr/bin/env python3
"""카카오톡 투표 댓글 URL 추출 RPA 실행."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kakaotalk_rpa.ax import AccessibilityError
from kakaotalk_rpa.vote_rpa import RPAConfig, run_from_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Accessibility API로 카카오톡 투표 댓글 URL을 추출합니다.",
    )
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("config.yaml"),
        help="설정 파일 경로 (기본: config.yaml)",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="결과 JSON 저장 경로",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="설정만 출력하고 실행하지 않음",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if not args.config.exists():
        print(f"설정 파일이 없습니다: {args.config}", file=sys.stderr)
        return 1

    if args.dry_run:
        config = RPAConfig.load(args.config)
        print(json.dumps(config.__dict__, ensure_ascii=False, indent=2))
        return 0

    try:
        result = run_from_config(args.config)
    except AccessibilityError as exc:
        print(f"RPA 오류: {exc}", file=sys.stderr)
        print(
            "\n도움말: 먼저 python ax_inspect.py 로 UI 구조를 확인하고 "
            "config.yaml 의 room_name / labels 를 맞춰 주세요.",
            file=sys.stderr,
        )
        return 1

    payload = result.to_dict()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)

    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"\n저장됨: {args.output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
