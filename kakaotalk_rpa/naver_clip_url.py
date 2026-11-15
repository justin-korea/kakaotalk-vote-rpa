"""네이버 클립/숏츠 URL — 쿼리 원문 유지·같은 영상만 병합.

parse_qs/urlencode/urlparse().geturl()로 쿼리를 재조립하지 않는다.
? 뒤는 & 로만 나눠 키를 찾고, clip.naver.com/contents 는 recId·dtm_* 포함
원문을 유지한다(2026-09-03 사용자 규칙).
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

_WHITESPACE_RE = re.compile(r"\s+")


def split_url_base_and_query(url: str) -> Tuple[str, str]:
    q = url.find("?")
    if q < 0:
        return url, ""
    return url[:q], url[q + 1 :]


def split_raw_query(query: str) -> List[Tuple[str, str]]:
    if not query:
        return []
    out: List[Tuple[str, str]] = []
    for piece in query.split("&"):
        if not piece:
            continue
        eq = piece.find("=")
        if eq < 0:
            out.append((piece, ""))
        else:
            out.append((piece[:eq], piece[eq + 1 :]))
    return out


def join_raw_query(base: str, pairs: List[Tuple[str, str]]) -> str:
    if not pairs:
        return base
    return base + "?" + "&".join(f"{k}={v}" for k, v in pairs)


def _param_value(pairs: List[Tuple[str, str]], name: str) -> Optional[str]:
    name_low = name.lower()
    for k, v in pairs:
        if k.lower() == name_low and v:
            return v
    return None


def _reorder_seed_media_id_first(pairs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    for i, (k, v) in enumerate(pairs):
        if k.lower() == "seedmediaid":
            return [(k, v)] + [p for j, p in enumerate(pairs) if j != i]
    return pairs


def is_clip_contents_url(url: str) -> bool:
    return "clip.naver.com/contents" in (url or "").lower()


def is_naver_shorts_url(url: str) -> bool:
    low = (url or "").lower()
    return "naver.com/shorts" in low or "/shorts/?" in low or "/shorts?" in low


def is_blog_shorts_url(url: str) -> bool:
    _, query = split_url_base_and_query(url)
    for k, _ in split_raw_query(query):
        if k.lower() in ("blogid", "docno", "logno"):
            return True
    return False


def has_rec_id(url: str) -> bool:
    _, query = split_url_base_and_query(url)
    return _param_value(split_raw_query(query), "recId") is not None


def clip_video_identity_key(url: str) -> Optional[str]:
    """같은 영상 판별 — seedMediaId 우선, 없으면 mediaId(대소문자 무시)."""
    _, query = split_url_base_and_query(url or "")
    pairs = split_raw_query(query)
    seed = _param_value(pairs, "seedMediaId")
    if seed:
        return seed.upper()
    media = _param_value(pairs, "mediaId")
    if media:
        return media.upper()
    return None


def is_clip_or_shorts_url(url: str) -> bool:
    return is_clip_contents_url(url) or is_naver_shorts_url(url)


def normalize_naver_clip_contents_url(url: str) -> str:
    """clip 공유 주소 — 쿼리 원문 유지, seedMediaId만 맨 앞으로."""
    url = _WHITESPACE_RE.sub("", url or "")
    base, query = split_url_base_and_query(url)
    if not query:
        return url
    pairs = _reorder_seed_media_id_first(split_raw_query(query))
    return join_raw_query(base, pairs)


def to_canonical_shorts_url(url: str) -> str:
    """
    같은 영상의 shorts 변형을 하나로 합칠 때 — seedMediaId+serviceType 형태.
    blogId/docNo 숏츠는 순서만 정리. clip.naver.com 으로 바꾸지 않음.
    """
    url = _WHITESPACE_RE.sub("", url or "")
    if not is_naver_shorts_url(url) or is_blog_shorts_url(url):
        return url
    base, query = split_url_base_and_query(url)
    pairs = split_raw_query(query)
    seed = _param_value(pairs, "seedMediaId") or _param_value(pairs, "mediaId")
    if not seed:
        return join_raw_query(base, _reorder_seed_media_id_first(pairs))
    service = _param_value(pairs, "serviceType") or "CLIP"
    sk = next((k for k, _ in pairs if k.lower() == "seedmediaid"), "seedMediaId")
    tk = next((k for k, _ in pairs if k.lower() == "servicetype"), "serviceType")
    return join_raw_query(base, [(sk, seed), (tk, service)])


def clip_url_richness(url: str) -> int:
    low = (url or "").lower()
    score = len(url or "")
    if is_clip_contents_url(url):
        score += 10_000
    if "recid=" in low:
        score += 5_000
    if "seedmediaid=" in low:
        score += 500
    if is_naver_shorts_url(url):
        score += 100
    return score


def prefer_richer_clip_url(a: str, b: str) -> str:
    """clip.naver.com+recId 공유 주소 > shorts/축약 주소."""
    return a if clip_url_richness(a) >= clip_url_richness(b) else b


def merge_same_video_urls(existing: str, new: str) -> str:
    """같은 seedMediaId/mediaId — 다른 영상은 호출 전에 키로 걸러야 한다."""
    winner = prefer_richer_clip_url(existing, new)
    if is_clip_contents_url(winner):
        return normalize_naver_clip_contents_url(winner)
    if is_naver_shorts_url(winner):
        return to_canonical_shorts_url(winner)
    return winner


def normalize_harvested_url(url: str) -> str:
    url = _WHITESPACE_RE.sub("", url or "")
    if not url:
        return url
    if is_clip_contents_url(url):
        return normalize_naver_clip_contents_url(url)
    if is_naver_shorts_url(url):
        if is_blog_shorts_url(url):
            base, query = split_url_base_and_query(url)
            return join_raw_query(base, _reorder_seed_media_id_first(split_raw_query(query)))
        base, query = split_url_base_and_query(url)
        return join_raw_query(base, _reorder_seed_media_id_first(split_raw_query(query)))
    from kakaotalk_rpa.blogger_cache import normalize_blog_url

    parsed_blog = normalize_blog_url(url)
    if parsed_blog != url:
        return parsed_blog
    return url


def add_url_with_clip_dedup(
    ordered: List[str],
    video_by_key: dict[str, str],
    seen_exact: set[str],
    url: str,
) -> bool:
    """
    URL 목록에 추가. 같은 영상(seedMediaId)이면 병합·교체, 다른 영상은 둘 다 유지.
    반환: ordered에 새 항목이 생겼으면 True.
    """
    url = normalize_harvested_url(url)
    if not url:
        return False

    vid = clip_video_identity_key(url) if is_clip_or_shorts_url(url) else None
    if vid:
        if vid in video_by_key:
            prev = video_by_key[vid]
            merged = merge_same_video_urls(prev, url)
            if merged != prev:
                for i, u in enumerate(ordered):
                    if u == prev:
                        ordered[i] = merged
                        break
                seen_exact.discard(prev.lower())
                seen_exact.add(merged.lower())
                video_by_key[vid] = merged
            return False
        final = normalize_harvested_url(url)
        video_by_key[vid] = final
        low = final.lower()
        if low in seen_exact:
            return False
        seen_exact.add(low)
        ordered.append(final)
        return True

    low = url.lower()
    if low in seen_exact:
        return False
    seen_exact.add(low)
    ordered.append(url)
    return True


def merge_url_lists(prior_urls: List[str], new_urls: List[str]) -> List[str]:
    """이전+신규 URL 병합 — 클립/숏츠는 영상 키 기준, 그 외는 URL 전체 기준."""
    ordered: List[str] = []
    video_by_key: dict[str, str] = {}
    seen_exact: set[str] = set()
    for u in list(prior_urls) + list(new_urls):
        add_url_with_clip_dedup(ordered, video_by_key, seen_exact, u)
    return ordered


def choose_history_url(
    candidates: List[str],
    *,
    seed_media_id: Optional[str] = None,
) -> Optional[str]:
    """
    Chrome 방문/이미 수집한 후보 중 같은 seedMediaId의 clip 공유 주소 우선.
    """
    if not candidates:
        return None
    target = (seed_media_id or "").upper()
    same: List[str] = []
    for u in candidates:
        key = clip_video_identity_key(u)
        if target and key and key.upper() == target:
            same.append(u)
        elif not target:
            same.append(u)
    pool = same or list(candidates)
    best = pool[0]
    for u in pool[1:]:
        best = prefer_richer_clip_url(best, u)
    return normalize_harvested_url(best)
