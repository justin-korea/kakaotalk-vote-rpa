"""대시보드용 집계. 화면과 분리해 둔다."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

from kakaotalk_rpa.blogger_cache import parse_naver_url

SCHEDULE_HOURS = tuple(range(9, 22))
DEFAULT_HOURS = (9, 13, 14, 15, 17, 21)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def parse_blog_ids(text: str) -> list[str]:
    """쉼표·공백·줄바꿈으로 나눈 블로그 아이디. 빈 칸은 버린다."""
    parts = re.split(r"[\s,]+", (text or "").strip())
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        key = part.strip()
        if not key:
            continue
        folded = key.lower()
        if folded in seen:
            continue
        seen.add(folded)
        out.append(key)
    return out


def ordered_blog_ids(blog_ids: Iterable[str]) -> list[str]:
    """입력 순서를 유지하고, 대소문자만 다른 아이디는 한 번만 둔다."""
    seen: set[str] = set()
    out: list[str] = []
    for item in blog_ids:
        key = str(item).strip()
        if not key:
            continue
        folded = key.lower()
        if folded in seen:
            continue
        seen.add(folded)
        out.append(key)
    return out


def count_urls_by_blog(urls: Iterable[str], blog_ids: Iterable[str]) -> dict[str, int]:
    """아이디별 글 수. 같은 글의 주소 변형은 그 아이디에서 한 번만 센다."""
    ordered = ordered_blog_ids(blog_ids)
    folded = {item.lower(): item for item in ordered}
    posts: dict[str, set[tuple[str, str]]] = {item.lower(): set() for item in ordered}
    for url in urls:
        parsed = parse_naver_url(url or "")
        if not parsed:
            continue
        blog_id = parsed[1].lower()
        if blog_id in ("contents", "postview.naver") or blog_id not in posts:
            continue
        posts[blog_id].add((blog_id, parsed[2]))
    return {folded[key]: len(found) for key, found in posts.items()}


def count_my_urls(urls: Iterable[str], blog_ids: Iterable[str]) -> int:
    """내 블로그 아이디로 올라온 글 수. 아이디가 여러 개면 그 합이다."""
    return sum(count_urls_by_blog(urls, blog_ids).values())


def iter_vote_slots(rooms_doc: dict) -> list[tuple[int, dict, Optional[str], Optional[int]]]:
    """rooms.json → (투표번호, 방, 패턴, 서버 room_id)."""
    rooms = list(rooms_doc.get("rooms") or [])
    if rooms and all(room.get("seq") is not None for room in rooms):
        rooms.sort(key=lambda room: room["seq"])
    slots: list[tuple[int, dict, Optional[str], Optional[int]]] = []
    for index, room in enumerate(rooms, start=1):
        room_seq = int(room["seq"]) if room.get("seq") is not None else index
        votes = room.get("votes") or {}
        patterns = list(votes.get("title_patterns") or [])
        room_ids = list(votes.get("room_ids") or [])
        if not patterns:
            rid = int(room_ids[0]) if room_ids else None
            slots.append((room_seq * 10 + 1, room, None, rid))
            continue
        for vote_seq, pattern in enumerate(patterns, start=1):
            rid = int(room_ids[vote_seq - 1]) if vote_seq - 1 < len(room_ids) else None
            slots.append((room_seq * 10 + vote_seq, room, str(pattern), rid))
    return slots


def format_extracted_at(value: str) -> str:
    """'2026-12-01T11:04:08' → '12-01 11:04'."""
    text = (value or "").strip()
    if not text:
        return ""
    try:
        return datetime.fromisoformat(text.replace(" ", "T", 1)).strftime("%m-%d %H:%M")
    except ValueError:
        return text[:16].replace("T", " ")


def extraction_times(vote_doc: dict) -> dict[tuple[str, str], str]:
    """vote_urls.json 의 투표별 last_extracted_at."""
    found: dict[tuple[str, str], str] = {}
    for room in vote_doc.get("rooms") or []:
        if not isinstance(room, dict):
            continue
        name = _norm(str(room.get("name") or ""))
        for vote in room.get("votes") or []:
            if not isinstance(vote, dict):
                continue
            when = str(vote.get("last_extracted_at") or "").strip()
            if not when:
                continue
            found[(name, _norm(str(vote.get("title_pattern") or "")))] = when
    return found


def summarize_scan(data: dict, blog_ids: Iterable[str] = ()) -> dict:
    """서버 get_saved_scan_input 한 방. 주소 수와 내 블로그 글 수.

    서버 admin_ids 는 이 방의 운영 아이디 전체라 여기 넣지 않는다.
    blog_ids 에 적힌 아이디의 글만 센다.
    """
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        entries = []
    ordered = ordered_blog_ids(blog_ids)
    folded = {item.lower(): item for item in ordered}
    seen: set[str] = set()
    mine_posts: dict[str, set[tuple[str, str]]] = {item.lower(): set() for item in ordered}
    extracted = 0
    for item in entries:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        extracted += 1
        parsed = parse_naver_url(url)
        blog = parsed[1].lower() if parsed else ""
        post = parsed[2] if parsed else ""
        if blog in ("contents", "postview.naver"):
            blog = ""
        author = str(item.get("author_id") or "").strip().lower()
        matched = author if author in mine_posts else blog if blog in mine_posts else ""
        if not matched:
            continue
        if blog and post:
            mine_posts[matched].add((blog, post))
        else:
            mine_posts[matched].add(("url", key))
    by_blog = {folded[key]: len(found) for key, found in mine_posts.items()}
    when = str(data.get("last_scanned_at") or "").strip()
    return {
        "extracted": extracted,
        "mine": sum(by_blog.values()),
        "by_blog": by_blog,
        "extracted_at": when,
    }


def _day_index(day_doc: dict) -> dict[tuple[str, str], dict]:
    index: dict[tuple[str, str], dict] = {}
    for item in day_doc.get("rooms") or []:
        if not isinstance(item, dict):
            continue
        key = (_norm(str(item.get("name") or "")), _norm(str(item.get("title_pattern") or "")))
        index[key] = item
    return index


def room_rows(
    rooms_doc: dict,
    day_doc: dict,
    blog_ids: Iterable[str],
    *,
    scans: Optional[dict[int, dict]] = None,
    times: Optional[dict[tuple[str, str], str]] = None,
) -> list[dict]:
    """방(투표)마다 주소 수, 내 블로그 수, 마지막 추출 시각.

    scans 에 서버 room_id 결과가 있으면 그 수치를 쓰고, 없으면 로컬 날짜 파일을 쓴다.
    """
    ids = list(blog_ids)
    index = _day_index(day_doc or {})
    scans = scans or {}
    times = times or {}
    rows: list[dict] = []
    for vote_id, room, pattern, room_id in iter_vote_slots(rooms_doc):
        name = str(room.get("name") or "")
        hit = index.get((_norm(name), _norm(pattern or "")))
        urls = list((hit or {}).get("urls") or [])
        by_blog = {item: 0 for item in ordered_blog_ids(ids)}
        if hit and "url_count" in hit and not urls:
            extracted = int(hit.get("url_count") or 0)
        else:
            extracted = len({(u or "").strip().lower() for u in urls if (u or "").strip()})
            if urls:
                by_blog = count_urls_by_blog(urls, ids)
        scan = scans.get(room_id) if room_id is not None else None
        when = times.get((_norm(name), _norm(pattern or "")), "")
        if scan:
            extracted = int(scan.get("extracted") or 0)
            scanned = scan.get("by_blog") if isinstance(scan.get("by_blog"), dict) else {}
            folded = {str(key).lower(): int(value or 0) for key, value in scanned.items()}
            labels = ordered_blog_ids(ids) or ordered_blog_ids(scanned)
            by_blog = {item: folded.get(item.lower(), 0) for item in labels}
            # 서버 get_saved_scan_input 은 last_scanned_at 을 주지 않는다(2026-12-04 확인)
            # — 비어 있으면 로컬 vote_urls.json 의 시각을 그대로 둔다.
            when = str(scan.get("extracted_at") or "").strip() or when
        mine = sum(by_blog.values())
        label = str(room.get("label") or name)
        if pattern and len((room.get("votes") or {}).get("title_patterns") or []) > 1:
            label = f"{label} · {pattern}"
        rows.append(
            {
                "vote_id": vote_id,
                "room_id": room_id,
                "label": label,
                "extracted": extracted,
                "mine": mine,
                "by_blog": by_blog,
                "extracted_at": format_extracted_at(when),
                "extracted_at_raw": when,
            }
        )
    return rows


def latest_extracted_at(rows: Iterable[dict]) -> str:
    best: Optional[datetime] = None
    for row in rows:
        raw = str(row.get("extracted_at_raw") or "").strip()
        if not raw:
            continue
        try:
            parsed = datetime.fromisoformat(raw.replace(" ", "T", 1))
        except ValueError:
            continue
        if best is None or parsed > best:
            best = parsed
    if best is None:
        return ""
    return best.strftime("%m-%d %H:%M")


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def due_hour(now: datetime, hours: Iterable[int], fired_today: Iterable[int]) -> Optional[int]:
    """이 시각에 켜야 하면 그 시. 같은 시는 하루에 한 번."""
    hour = now.hour
    allowed = {int(item) for item in hours}
    done = {int(item) for item in fired_today}
    if hour not in SCHEDULE_HOURS or hour not in allowed or hour in done:
        return None
    return hour


def prune_fired(fired: dict, *, today: date) -> dict:
    keep: dict[str, list[int]] = {}
    for key, hours in (fired or {}).items():
        try:
            day = date.fromisoformat(str(key))
        except ValueError:
            continue
        if (today - day).days > 2:
            continue
        keep[str(key)] = [int(h) for h in hours if int(h) in SCHEDULE_HOURS]
    return keep
