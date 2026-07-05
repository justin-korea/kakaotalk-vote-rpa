#!/usr/bin/env python3
"""Windows EDB 기반 카카오톡 메시지 URL 추출."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from kakaotalk_db.windows.reader import KakaoWindowsReader


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Windows 카카오톡 EDB 복호화 + URL 추출")
    p.add_argument("-c", "--config", type=Path, default=Path("config.db.yaml"))
    p.add_argument("-o", "--output", type=Path, help="결과 JSON 저장")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-rooms", help="채팅방 목록")
    ex = sub.add_parser("extract-urls", help="채팅방 메시지에서 URL 추출")
    ex.add_argument("--room", required=True, help="채팅방 이름 (부분 일치)")
    ex.add_argument("--vote", help="투표 제목 필터 (부분 일치)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.config.exists():
        print(f"설정 없음: {args.config}", file=sys.stderr)
        return 1

    cfg = yaml.safe_load(args.config.read_text(encoding="utf-8")) or {}
    try:
        reader = KakaoWindowsReader.from_config(cfg)
    except Exception as exc:
        print(f"초기화 오류: {exc}", file=sys.stderr)
        return 1

    if args.cmd == "list-rooms":
        rooms = reader.list_rooms()
        payload = [{"chat_id": r.chat_id, "title": r.title} for r in rooms]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "extract-urls":
        result = reader.extract_urls(
            room_name_contains=args.room,
            vote_title_contains=args.vote,
        )
        text = json.dumps(result, ensure_ascii=False, indent=2)
        print(text)
        if args.output:
            args.output.write_text(text, encoding="utf-8")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
