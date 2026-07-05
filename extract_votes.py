#!/usr/bin/env python3
"""rooms.json 방 순차 진입 → 투표 URL 추출 → 날짜별 JSON 저장 (2단계)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry
from kakaotalk_rpa.vote_extractor import RoomExtractResult, VoteConfig, extract_all_rooms

DEFAULT_OUTPUT = Path("vote_urls.json")
DEFAULT_CONFIG = Path("config.yaml")

_VOTE_DATE = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})")


def vote_date_key(vote_title: str, *, today: date | None = None) -> str:
    """투표 제목의 MM/DD → YYYY-MM-DD. 날짜 없으면 실행일."""
    today = today or date.today()
    m = _VOTE_DATE.search(vote_title or "")
    if not m:
        return today.isoformat()
    month, day = int(m.group(1)), int(m.group(2))
    year = today.year
    try:
        d = date(year, month, day)
    except ValueError:
        return today.isoformat()
    # 연말/연초: 제목 날짜가 오늘보다 두 달 이상 앞이면 작년
    if (d - today).days > 60:
        try:
            d = date(year - 1, month, day)
        except ValueError:
            return today.isoformat()
    return d.isoformat()


def group_urls_by_date(
    results: List[RoomExtractResult],
    *,
    extracted_at: str,
    today: date | None = None,
) -> Dict[str, dict]:
    """날짜별 URL 목록. 같은 URL은 날짜 안에서 한 번만."""
    by_date: Dict[str, dict] = {}
    today = today or date.today()

    for room in results:
        for vote in room.votes or []:
            title = str(vote.get("vote_title") or "")
            day = vote_date_key(title, today=today)
            urls = [u for u in (vote.get("urls") or []) if u]
            bucket = by_date.setdefault(
                day,
                {
                    "date": day,
                    "extracted_at": extracted_at,
                    "url_count": 0,
                    "urls": [],
                    "rooms": [],
                    "_seen": set(),
                },
            )
            seen: set = bucket["_seen"]
            room_urls: List[str] = []
            for u in urls:
                key = u.lower()
                if key in seen:
                    continue
                seen.add(key)
                bucket["urls"].append(u)
                room_urls.append(u)
            if room_urls or urls:
                bucket["rooms"].append(
                    {
                        "name": room.name,
                        "vote_title": title,
                        "url_count": len(room_urls),
                        "urls": room_urls,
                    }
                )

    for day, bucket in by_date.items():
        bucket["url_count"] = len(bucket["urls"])
        del bucket["_seen"]

    return dict(sorted(by_date.items(), key=lambda kv: kv[0], reverse=True))


def write_date_url_files(
    by_date: Dict[str, dict],
    output: Path,
) -> List[Path]:
    """
    날짜별 파일 저장.
    -o vote_urls.json → vote_urls/2026-07-05.json , vote_urls/2026-07-05.txt
    """
    out_dir = output.with_suffix("") if output.suffix else output
    out_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for day, payload in by_date.items():
        json_path = out_dir / f"{day}.json"
        txt_path = out_dir / f"{day}.txt"
        body = {k: v for k, v in payload.items() if not k.startswith("_")}
        json_path.write_text(
            json.dumps(body, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        txt_path.write_text(
            "\n".join(payload.get("urls") or []) + ("\n" if payload.get("urls") else ""),
            encoding="utf-8",
        )
        written.extend([json_path, txt_path])
    return written


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="오픈채팅방 투표 URL 추출 (2단계)")
    p.add_argument("-r", "--registry", type=Path, default=DEFAULT_REGISTRY)
    p.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument("-c", "--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--room", help="특정 방만 처리")
    p.add_argument("--dry-run", action="store_true", help="JSON 저장 없이 stdout만")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    registry = RoomRegistry.load(args.registry)

    if args.room:
        room = registry.get_by_name(args.room)
        if not room:
            print(f"등록되지 않은 방: {args.room}", file=sys.stderr)
            return 1
        rooms = [room]
    else:
        rooms = list(registry.rooms)

    config = VoteConfig.load(args.config if args.config.exists() else None)
    results = extract_all_rooms(rooms, config=config)

    extracted_at = datetime.now(timezone.utc).isoformat()
    by_date = group_urls_by_date(results, extracted_at=extracted_at)

    # rooms[].votes[] 에 date 필드 부여
    rooms_out: List[dict[str, Any]] = []
    for r in results:
        d = r.to_dict()
        for vote in d.get("votes") or []:
            vote["date"] = vote_date_key(str(vote.get("vote_title") or ""))
        rooms_out.append(d)

    payload = {
        "extracted_at": extracted_at,
        "room_count": len(results),
        "total_urls": sum(r.url_count for r in results),
        "dates": list(by_date.keys()),
        "by_date": {
            day: {"url_count": b["url_count"], "urls": b["urls"]}
            for day, b in by_date.items()
        },
        "rooms": rooms_out,
    }

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.dry_run:
        print(text)
    else:
        args.output.write_text(text + "\n", encoding="utf-8")
        date_files = write_date_url_files(by_date, args.output)
        print(
            f"저장: {args.output} "
            f"({payload['total_urls']} URLs / {payload['room_count']} rooms)"
        )
        for day, bucket in by_date.items():
            print(f"  · {day}: {bucket['url_count']} URLs")
        if date_files:
            out_dir = args.output.with_suffix("") if args.output.suffix else args.output
            print(f"날짜별: {out_dir}/YYYY-MM-DD.json|.txt")

    ok = all(r.status == "ok" and r.url_count > 0 for r in results)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
