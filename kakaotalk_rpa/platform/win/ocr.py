"""Windows 내장 OCR(Windows.Media.Ocr, winocr 패키지)로 화면 텍스트 판독.

카카오톡 톡게시판(MoimFeedView) 패널은 커스텀 렌더링(EVA 프레임워크)이라
UI Automation·Win32 GetWindowText·클립보드 복사 중 어떤 방법으로도 내용을
읽을 수 없다 (2026-07-06 실측 확인: 자식 요소가 스크롤바 1개뿐, 화면에는
내용이 분명히 보이지만 접근성 트리에는 전혀 노출되지 않음).
이 모듈은 해당 창을 스크린샷으로 캡처해 OCR로 텍스트를 얻는 유일한 대안 경로다.

OCR은 완벽하지 않다 (예: "댓글" → "닷글"로 오인식 사례 확인). 화면 상태 판별
(공지/투표/상세 구분, 탭 라벨 위치 찾기)에는 이 정도 정확도로 충분하지만,
댓글 URL처럼 글자 하나까지 정확해야 하는 값은 별도 검증/필터링이 필요하다.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from typing import List, Optional, Sequence

import win32gui

try:
    import winocr

    _OCR_AVAILABLE = True
except Exception:  # pragma: no cover - winocr 미설치 환경
    winocr = None  # type: ignore[assignment]
    _OCR_AVAILABLE = False

# 같은 hwnd를 짧은 시간 안에 여러 번 조회하는 호출부(폴링 루프)가 많아
# 캡처+OCR을 매번 새로 돌리지 않도록 아주 짧게만 캐시한다.
# 키는 (hwnd, lang) — hwnd만으로 캐시하면, 같은 창을 서로 다른 lang으로
# 부르는 호출부(예: URL 추출은 "en", 화면 상태 판별은 "ko")가 0.35초 안에
# 겹칠 때 엉뚱한 언어로 인식한 결과를 그대로 돌려받는 사고가 날 수 있다
# (2026-07-08, URL 추출 lang="en" 전환을 준비하며 발견).
_CACHE_TTL_SEC = 0.35
_cache: dict[tuple[int, str], tuple[float, dict]] = {}

# 특정 lang의 Windows OCR 언어팩이 이 컴퓨터에 없으면 winocr이 매번
# AssertionError를 던진다(2026-07-09 실사용자 실측 — "en" 언어팩 미설치로
# find_url_rows()의 lang="en" 요청이 매 프레임 조용히 실패해 "ko"로 폴백되고
# 있었는데, 기존엔 broad except로 삼켜져서 로그에 전혀 안 남았음). 한 번
# 확인된 lang은 기억해뒀다가 이후 아예 시도하지 않고 바로 빈 결과를
# 돌려준다 — 매번 반복 실패하는 왕복을 줄이고, 최초 1회만 경고를 남긴다.
_unsupported_langs: set[str] = set()

# "댓글"의 흔한 OCR 오인식 변형(2026-07-06 "닷글", 2026-07-07 "덧글" 실측
# 확인) — "이전 댓글 보기" 버튼을 못 찾는 사고가 반복돼(전체 로드가 0회
# 클릭으로 끝나버림) 인식률을 높이기 위해 알려진 변형을 전부 인정한다.
COMMENT_WORD_VARIANTS = ("댓글", "덧글", "닷글", "댔글")


def ocr_available() -> bool:
    return _OCR_AVAILABLE


@dataclass(frozen=True)
class OcrWord:
    text: str
    x: float  # 화면(스크린) 절대좌표
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.width / 2.0, self.y + self.height / 2.0


# 작은 글씨(댓글 URL 등)는 원본 해상도로 OCR하면 "https://"의 콜론이 빠지거나
# "blog"가 완전히 깨지는 등 오인식이 심하다. 3배 업스케일하면 콜론·전체 구조는
# 거의 정확해진다(2026-07-06 실측: "https//m bⅠ0다 naver" → "https://m.bloq.naver",
# l/I처럼 여전히 헷갈리는 글자는 남지만 구조 손상은 크게 준다).
_OCR_SCALE = 3


def _capture_hwnd(hwnd: int):
    from PIL import Image, ImageGrab

    try:
        rect = win32gui.GetWindowRect(hwnd)
    except Exception:
        return None, None
    if rect[2] - rect[0] < 2 or rect[3] - rect[1] < 2:
        return None, None
    try:
        img = ImageGrab.grab(bbox=rect)
    except Exception:
        return None, None
    if _OCR_SCALE > 1:
        img = img.resize(
            (img.width * _OCR_SCALE, img.height * _OCR_SCALE), Image.LANCZOS
        )
    return img, rect


def _raw_ocr(hwnd: int, *, lang: str = "ko") -> dict:
    """hwnd 캡처 + OCR 원본 결과(dict) — 짧은 TTL 캐시."""
    key = (hwnd, lang)
    now = time.monotonic()
    cached = _cache.get(key)
    if cached and now - cached[0] < _CACHE_TTL_SEC:
        return cached[1]

    empty = {"lines": [], "rect": None, "scale": _OCR_SCALE}
    if not _OCR_AVAILABLE or lang in _unsupported_langs:
        _cache[key] = (now, empty)
        return empty

    img, rect = _capture_hwnd(hwnd)
    if img is None or rect is None:
        _cache[key] = (now, empty)
        return empty

    try:
        result = winocr.recognize_pil_sync(img, lang=lang)
    except AssertionError as exc:
        # winocr이 이 lang의 OCR 언어팩 미설치를 이렇게 알린다 — 위 주석 참고.
        if lang not in _unsupported_langs:
            _unsupported_langs.add(lang)
            print(
                f"[경고] winocr: lang={lang!r} OCR 언어팩이 이 컴퓨터에 없습니다 — "
                f"이후 이 lang은 건너뜁니다. 설치하려면 관리자 PowerShell에서: {exc}",
                file=sys.stderr,
            )
        _cache[key] = (now, empty)
        return empty
    except Exception:
        _cache[key] = (now, empty)
        return empty

    result = dict(result)
    result["rect"] = rect
    result["scale"] = _OCR_SCALE
    _cache[key] = (now, result)
    return result


def ocr_lines_hwnd(hwnd: int, *, lang: str = "ko") -> List[str]:
    """hwnd 영역 OCR → 줄 단위 텍스트 (화면 상태 판별용)."""
    data = _raw_ocr(hwnd, lang=lang)
    out: List[str] = []
    for line in data.get("lines") or []:
        text = (line.get("text") or "").strip()
        if text:
            out.append(text)
    return out


def ocr_words_hwnd(hwnd: int, *, lang: str = "ko") -> List[OcrWord]:
    """hwnd 영역 OCR → 단어 단위 절대좌표 포함 (탭·버튼 위치 탐색용)."""
    data = _raw_ocr(hwnd, lang=lang)
    rect = data.get("rect")
    if not rect:
        return []
    scale = float(data.get("scale") or 1)
    words: List[OcrWord] = []
    for line in data.get("lines") or []:
        for w in line.get("words") or []:
            br = w.get("bounding_rect") or {}
            text = (w.get("text") or "").strip()
            if not text:
                continue
            words.append(
                OcrWord(
                    text=text,
                    x=rect[0] + float(br.get("x", 0.0)) / scale,
                    y=rect[1] + float(br.get("y", 0.0)) / scale,
                    width=float(br.get("width", 0.0)) / scale,
                    height=float(br.get("height", 0.0)) / scale,
                )
            )
    return words


def find_label_pos(
    hwnd: int,
    label: str,
    *,
    y_max_frac: Optional[float] = None,
    lang: str = "ko",
) -> Optional[tuple[float, float]]:
    """hwnd 안에서 정확히 label과 일치하는 단어를 찾아 중심 좌표 반환.

    y_max_frac: hwnd 상단부(예: 0.15 = 위 15%)로 탐색 범위를 좁힐 때 사용(탭 바 등).
    """
    words = ocr_words_hwnd(hwnd, lang=lang)
    if not words:
        return None
    y_limit: Optional[float] = None
    if y_max_frac is not None:
        try:
            _l, t, _r, b = win32gui.GetWindowRect(hwnd)
            y_limit = t + (b - t) * y_max_frac
        except Exception:
            y_limit = None
    for w in words:
        if w.text != label:
            continue
        if y_limit is not None and w.y > y_limit:
            continue
        return w.center
    return None


def find_phrase_pos(
    hwnd: int,
    phrase: str,
    *,
    min_ratio: float = 0.6,
    max_words: int = 6,
    y_tolerance: float = 10.0,
    lang: str = "ko",
) -> Optional[tuple[float, float]]:
    """
    "이전 댓글 보기"처럼 여러 단어로 이뤄진 문구를 OCR 단어들에서 찾는다.

    winocr이 반환하는 단어 순서는 실제 화면상의 좌→우 순서와 다를 수 있다
    (2026-07-06 실측: 같은 줄인데 "이전"과 "댓글 보기 71"이 배열에서 멀리
    떨어져 나옴 — winocr의 줄 인식이 시각적 한 줄을 둘로 쪼갠 것으로 보임).
    그래서 배열 순서로 이어붙이지 않고, y좌표가 비슷한 단어끼리 먼저 "행"으로
    묶은 뒤 x좌표로 정렬해서 비교한다.
    """
    import difflib

    words = ocr_words_hwnd(hwnd, lang=lang)
    if not words:
        return None
    target = re.sub(r"\s+", "", phrase)
    if not target:
        return None

    rows: List[List[OcrWord]] = []
    for w in sorted(words, key=lambda w: w.y):
        for row in rows:
            if abs(row[0].y - w.y) <= y_tolerance:
                row.append(w)
                break
        else:
            rows.append([w])

    best_ratio = 0.0
    best_box: Optional[tuple[float, float, float, float]] = None
    for row in rows:
        row_sorted = sorted(row, key=lambda w: w.x)
        n = len(row_sorted)
        for i in range(n):
            concat = ""
            for j in range(i, min(i + max_words, n)):
                concat += row_sorted[j].text
                ratio = difflib.SequenceMatcher(None, target, concat).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    xs = [row_sorted[k].x for k in range(i, j + 1)]
                    xe = [row_sorted[k].x + row_sorted[k].width for k in range(i, j + 1)]
                    ys = [row_sorted[k].y for k in range(i, j + 1)]
                    ye = [row_sorted[k].y + row_sorted[k].height for k in range(i, j + 1)]
                    best_box = (min(xs), min(ys), max(xe), max(ye))

    if best_ratio < min_ratio or best_box is None:
        return None
    l, t, r, b = best_box
    return (l + r) / 2.0, (t + b) / 2.0


def find_prev_comment_button_pos(
    hwnd: int, *, y_tolerance: float = 14.0, lang: str = "ko"
) -> Optional[tuple[tuple[float, float], Optional[int]]]:
    """
    "이전 댓글 보기 NN" 버튼의 좌표와 남은 개수(NN)를 함께 찾는다.

    find_phrase_pos처럼 문구 전체를 퍼지 매칭하면, winocr이 시각적으로 한
    줄인 텍스트를 두 조각으로 쪼개는 경우(2026-07-06 실측: "이전"과 "댓글
    보기 71"이 별도 줄로 인식됨) 부분 매칭만 되어 클릭 좌표가 어긋날 수
    있다. 이 버튼은 "댓글"·"보기"라는 비교적 특이한 단어가 함께 나타나는 게
    특징이라, 전체 문구 매칭보다 "같은 줄(또는 인접 두 줄)에 댓글과 보기가
    함께 있는지"로 판별하는 편이 더 안정적이다. 같은 줄의 끝에 있는 순수
    숫자를 "남은 댓글 수"로 함께 반환해, 호출부가 버튼을 놓쳤을 때와 정말
    다 로드된 때를 구분할 수 있게 한다.
    """
    words = ocr_words_hwnd(hwnd, lang=lang)
    if not words:
        return None

    rows: List[List[OcrWord]] = []
    for w in sorted(words, key=lambda w: w.y):
        for row in rows:
            if abs(row[0].y - w.y) <= y_tolerance:
                row.append(w)
                break
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w.x)
    rows.sort(key=lambda row: row[0].y)

    # winocr이 한 줄을 두 개로 쪼갤 수 있어(실측 확인), 인접한 두 행을 합친
    # 것도 후보로 같이 검사한다.
    candidates: List[List[OcrWord]] = list(rows)
    for i in range(len(rows) - 1):
        candidates.append(sorted(rows[i] + rows[i + 1], key=lambda w: (w.y, w.x)))

    def _box(row: List[OcrWord]) -> tuple[tuple[float, float], Optional[int]]:
        # 클릭 좌표는 "댓글"·"보기" 단어 자체의 중심으로 잡는다 — 행 전체
        # 바운딩박스 중심을 쓰면, winocr이 옆의 다른 텍스트까지 같은 행으로
        # 묶었을 때 중심이 엉뚱한 곳(버튼 위/옆)으로 밀릴 수 있다(2026-07-07
        # 사용자 관찰: 남은 개수가 적을 때 버튼 윗부분을 클릭해 실패).
        anchor = [
            w for w in row
            if any(v in w.text for v in COMMENT_WORD_VARIANTS) or "보기" in w.text
        ]
        target = anchor or row
        xs = [w.x for w in target]
        xe = [w.x + w.width for w in target]
        ys = [w.y for w in target]
        ye = [w.y + w.height for w in target]
        pos = ((min(xs) + max(xe)) / 2.0, (min(ys) + max(ye)) / 2.0)
        count = None
        for t in reversed([w.text for w in row]):
            if t.isdigit():
                count = int(t)
                break
        return pos, count

    def _has_comment_word(joined: str) -> bool:
        return any(v in joined for v in COMMENT_WORD_VARIANTS)

    # 1순위: "이전"까지 함께 있는 행 — 진짜 '이전 댓글 보기' 버튼일 확률이
    # 가장 높다(다른 곳의 "댓글"/"보기" 조합 오탐 방지).
    for row in candidates:
        joined = "".join(w.text for w in row)
        if "이전" in joined and _has_comment_word(joined) and "보기" in joined:
            return _box(row)
    # 2순위: "댓글"+"보기"만 있는 행(OCR이 "이전"을 놓친 경우).
    for row in candidates:
        joined = "".join(w.text for w in row)
        if _has_comment_word(joined) and "보기" in joined:
            return _box(row)
    return None


def find_comment_seq_numbers(hwnd: int, *, lang: str = "ko") -> List[int]:
    """
    댓글 순번(단독으로 찍힌 작은 숫자, 1~4자리)을 OCR로 찾는다.

    기존 AX 기반 순번 판별(chat_harvest._comment_seq_numbers)은 이 패널에서
    항상 빈 결과만 내고 있었다 — UIA/AX로 이 패널 내용을 읽을 수 없기 때문
    (2026-07-06 실측 확인, 톡게시판 커스텀 렌더링 문제와 동일 원인). 이 함수는
    화면 캡처 OCR로 대체한다.

    참고용 커버리지 확인에만 쓸 것 — "147명" 같은 참여자 수 등도 숫자만 있으면
    같이 잡힐 수 있고, 순번 자체도 OCR 오독으로 틀리거나 중복/누락될 수 있다
    (2026-07-06, 사용자 확인 — 엄격한 검증이 아니라 참고 지표로만 사용).
    """
    words = ocr_words_hwnd(hwnd, lang=lang)
    out: List[int] = []
    for w in words:
        t = w.text.strip()
        if t.isdigit() and 1 <= len(t) <= 4:
            n = int(t)
            if 1 <= n <= 9999:
                out.append(n)
    return out


def find_url_like_positions(
    hwnd: int, *, y_tolerance: float = 10.0, lang: str = "ko"
) -> List[tuple[float, float]]:
    """
    URL처럼 보이는 줄들의 대략적인 클릭 좌표 목록.

    실제 URL 문자를 정확히 읽을 필요는 없다 — 클릭할 대략적 위치만 알면 되고,
    정확한 URL은 클릭 후 열리는 브라우저 주소창에서 읽는다
    (kakaotalk_rpa.platform.win.link_resolver 참고, 2026-07-06).
    """
    words = ocr_words_hwnd(hwnd, lang=lang)
    if not words:
        return []

    rows: List[List[OcrWord]] = []
    for w in sorted(words, key=lambda w: w.y):
        for row in rows:
            if abs(row[0].y - w.y) <= y_tolerance:
                row.append(w)
                break
        else:
            rows.append([w])

    markers = ("http", "naver", ".com", ".kr", "blog", "bloq", "bl0g")
    positions: List[tuple[float, float]] = []
    for row in rows:
        row_sorted = sorted(row, key=lambda w: w.x)
        concat = "".join(w.text for w in row_sorted).lower()
        if not any(m in concat for m in markers):
            continue
        xs = [w.x for w in row_sorted]
        xe = [w.x + w.width for w in row_sorted]
        ys = [w.y for w in row_sorted]
        ye = [w.y + w.height for w in row_sorted]
        positions.append(((min(xs) + max(xe)) / 2.0, (min(ys) + max(ye)) / 2.0))
    return positions


def find_url_rows(
    hwnd: int,
    *,
    y_tolerance: float = 10.0,
    lang: str = "en",
) -> List[dict]:
    """
    URL처럼 보이는 행을 반환한다.

    하이브리드 URL 추출(2026-07-06, 사용자 요청)에 쓰인다: blog_id가
    blogger_cache에 있으면 이 함수가 반환한 텍스트에서 마지막 숫자열(글 번호)만
    뽑아 캐시된 blogId와 조합해 URL을 재구성하고(클릭 불필요), 없으면 pos를
    클릭해 브라우저 주소창에서 정확한 URL을 확인한 뒤 캐시에 저장한다.

    (예전에는 URL 행 바로 위쪽 텍스트를 "작성자 닉네임"으로 추정해 함께
    반환했으나, 실제로는 그 자리가 보통 다른 사람이 쓴 앞 댓글의 마지막
    줄이라 "이 URL을 쓴 사람의 닉네임"과 무관했다(2026-07-08 사용자 지적).
    캐시 매칭에도 원래 쓰이지 않았고(닉네임은 OCR마다 표기가 달라 신뢰 불가
    — 2026-07-07 사용자 정정) 로그에서 혼동만 유발해 완전히 제거함.)

    기본 lang을 "ko"가 아니라 "en"으로 쓴다(2026-07-08 사용자 제안) — URL은
    영문/숫자뿐인데, 한국어 인식 모델로 읽으면 애매한 글자를 한글/한자 쪽으로
    스냅해버리는 경향이 있다("ver.com"이 "貳이TI"처럼 깨지는 사례 다수
    확인). 다만 이 컴퓨터에 영어 OCR 언어팩이 없거나 특정 프레임에서 "en"이
    통째로 실패하면(결과 0건) 전부 놓치는 것보다는, 그 경우에 한해 "ko"로
    한 번 더 시도하는 안전망을 둔다(정상적으로 "en"이 되는 동안에는 추가
    OCR 호출이 없어 비용이 늘지 않음).

    반환 항목: {"text": OCR 원문(공백 없이 이어붙임 — blogId 등 인접 문자열과
    숫자가 붙어버릴 수 있어 게시글 번호 추출에는 쓰지 말 것), "words": 행의
    개별 OCR 단어 목록(게시글 번호처럼 정확도가 중요한 값은 이 목록에서
    "온전히 숫자로만 된 단어"를 찾아 추출할 것 — 2026-07-06 실측: 이어붙인
    문자열에서 숫자만 뽑으면 blogId 속 숫자와 실제 게시글 번호가 합쳐지는
    사례 확인), "pos": 클릭용 대략 좌표, "prefix_words": URL 앞에 오는
    필드(작성자가 직접 적은 댓글 순번 등) 후보 단어 목록 — 같은 줄에서 URL
    시작 단어 앞의 단어들이 있으면 그걸 쓰고, 없으면(순번이 줄바꿈으로 URL
    윗줄에 단독으로 있는 경우) 바로 윗줄이 URL 행이 아닐 때 그 줄의 단어를
    대신 쓴다(2026-07-09 사용자 제보 — 댓글 순번이 URL과 같은 줄에 있을
    때도, 줄바꿈으로 윗줄에 있을 때도 있음).
    """
    words = ocr_words_hwnd(hwnd, lang=lang)
    if not words and lang != "ko":
        words = ocr_words_hwnd(hwnd, lang="ko")
    if not words:
        return []

    rows: List[List[OcrWord]] = []
    for w in sorted(words, key=lambda w: w.y):
        for row in rows:
            if abs(row[0].y - w.y) <= y_tolerance:
                row.append(w)
                break
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w.x)
    rows.sort(key=lambda row: row[0].y)

    markers = ("http", "naver", ".com", ".kr", "blog", "bloq", "bl0g")

    def _is_url_row(row: List[OcrWord]) -> bool:
        concat = "".join(w.text for w in row).lower()
        return any(m in concat for m in markers)

    results: List[dict] = []
    for i, row in enumerate(rows):
        if not _is_url_row(row):
            continue
        concat = "".join(w.text for w in row)

        xs = [w.x for w in row]
        xe = [w.x + w.width for w in row]
        ys = [w.y for w in row]
        ye = [w.y + w.height for w in row]
        pos = ((min(xs) + max(xe)) / 2.0, (min(ys) + max(ye)) / 2.0)

        url_start = next(
            (j for j, w in enumerate(row) if any(m in w.text.lower() for m in markers)),
            0,
        )
        prefix_words = [w.text for w in row[:url_start]]
        if not prefix_words and i > 0 and not _is_url_row(rows[i - 1]):
            prefix_words = [w.text for w in rows[i - 1]]

        results.append(
            {
                "text": concat,
                "words": [w.text for w in row],
                "pos": pos,
                "prefix_words": prefix_words,
            }
        )
    return results


def find_vote_tab_pos_by_interpolation(
    hwnd: int, *, y_max_frac: float = 0.15, lang: str = "ko"
) -> Optional[tuple[float, float]]:
    """
    탭 바 "공지·일정·투표·퀴즈"에서 "투표" 글자가 작아서 OCR이 깨뜨리는 경우가
    있다(2026-07-06 실측: "투표"가 알 수 없는 한 글자로 뭉개짐, "공지"·"퀴즈"는
    정상 인식). 양 끝 "공지"(1번째)·"퀴즈"(4번째)를 찾아 4등분 위치로 "투표"
    (3번째) 좌표를 보간한다.
    """
    words = ocr_words_hwnd(hwnd, lang=lang)
    if not words:
        return None
    y_limit: Optional[float] = None
    try:
        _l, t, _r, b = win32gui.GetWindowRect(hwnd)
        y_limit = t + (b - t) * y_max_frac
    except Exception:
        y_limit = None

    notice = None
    quiz = None
    for w in words:
        if y_limit is not None and w.y > y_limit:
            continue
        if w.text == "공지" and notice is None:
            notice = w
        elif w.text == "퀴즈" and quiz is None:
            quiz = w
    if not notice or not quiz:
        return None
    nx, ny = notice.center
    qx, qy = quiz.center
    if qx <= nx:
        return None
    vx = nx + (qx - nx) * (2.0 / 3.0)
    vy = (ny + qy) / 2.0
    return vx, vy


def invalidate(hwnd: Optional[int] = None) -> None:
    """캐시 무효화 (클릭 등으로 화면이 바뀐 직후 강제 재캡처하고 싶을 때)."""
    if hwnd is None:
        _cache.clear()
    else:
        # 캐시 키가 (hwnd, lang)이라 이 hwnd로 찍힌 모든 lang을 다 지운다.
        for key in [k for k in _cache if k[0] == hwnd]:
            _cache.pop(key, None)
