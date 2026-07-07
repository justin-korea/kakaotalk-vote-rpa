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

# UTF-8 인코딩 설정
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry
from kakaotalk_rpa.vote_extractor import (
    RoomExtractResult,
    VoteConfig,
    extract_all_rooms_resumable,
)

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


def build_payload(results: List[RoomExtractResult], *, extracted_at: str) -> dict:
    """results → 최종 저장 형식(payload). 진행 중 저장·최종 저장에 공용으로 쓴다."""
    by_date = group_urls_by_date(results, extracted_at=extracted_at)

    rooms_out: List[dict[str, Any]] = []
    for r in results:
        d = r.to_dict()
        for vote in d.get("votes") or []:
            vote["date"] = vote_date_key(str(vote.get("vote_title") or ""))
        rooms_out.append(d)

    return {
        "extracted_at": extracted_at,
        "room_count": len(results),
        "total_urls": sum(r.url_count for r in results),
        "dates": list(by_date.keys()),
        "by_date": {
            day: {"url_count": b["url_count"], "urls": b["urls"]}
            for day, b in by_date.items()
        },
        "rooms": rooms_out,
        "_by_date_full": by_date,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="오픈채팅방 투표 URL 추출 (2단계)")
    p.add_argument("-r", "--registry", type=Path, default=DEFAULT_REGISTRY)
    p.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument("-c", "--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--room", help="특정 방만 처리")
    p.add_argument("--dry-run", action="store_true", help="JSON 저장 없이 stdout만")
    p.add_argument(
        "--restart",
        action="store_true",
        help="이전 결과를 무시하고 모든 방을 처음부터 다시 추출",
    )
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
    output_path = None if args.dry_run else args.output

    def save_progress(current_results: List[RoomExtractResult]) -> None:
        if not output_path:
            return
        extracted_at = datetime.now(timezone.utc).isoformat()
        payload = build_payload(current_results, extracted_at=extracted_at)
        by_date_full = payload.pop("_by_date_full")
        output_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        write_date_url_files(by_date_full, output_path)

    results = extract_all_rooms_resumable(
        rooms,
        config=config,
        output_path=output_path,
        force=args.restart,
        on_progress=save_progress,
    )

    extracted_at = datetime.now(timezone.utc).isoformat()
    payload = build_payload(results, extracted_at=extracted_at)
    by_date_full = payload.pop("_by_date_full")

    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        save_progress(results)
        print(
            f"저장: {args.output} "
            f"({payload['total_urls']} URLs / {payload['room_count']} rooms)"
        )
        for day, bucket in by_date_full.items():
            print(f"  · {day}: {bucket['url_count']} URLs")
        out_dir = args.output.with_suffix("") if args.output.suffix else args.output
        print(f"날짜별: {out_dir}/YYYY-MM-DD.json|.txt")
        print(
            "중간에 멈추면 같은 명령을 다시 실행하세요 — "
            "이미 끝난 방은 건너뛰고 이어서 진행합니다 (전부 다시 하려면 --restart)."
        )

    ok = all(r.status == "ok" and r.url_count > 0 for r in results)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
