"""링크를 클릭해 열리는 브라우저 탭의 주소창에서 정확한 URL을 읽어온다.

댓글의 URL을 OCR로 직접 읽으면 글자 하나(l/I/1, blog/bloq 등)가 틀릴 수 있다
(2026-07-06 실측 확인). 링크를 실제로 클릭한 뒤 그 결과로 열리는 브라우저 탭의
주소창(일반 브라우저는 UIA로 100% 정확하게 읽힘)에서 URL을 가져오면 문자 오류가
없다 — 이 모듈은 그 경로를 구현한다.

주의: 카카오톡이 링크를 열 때 새 창을 만들지 않고 "가장 최근에 사용된" 브라우저
창을 재사용한다(2026-07-06 실측: 일반 클릭·Ctrl+클릭 모두 새 탭이 아니라 같은
창을 재사용해 다른 페이지로 이동시킴). `chrome.exe --new-window`만으로는 이미
켜 둔 Chrome·Edge 프로세스에 붙어 쓰던 창에 탭이 열린다. 그래서 추출용
프로필(`--user-data-dir`)을 따로 두고, 주소는 그 창에서만 연다.
"""

from __future__ import annotations

import os
import subprocess
import time
import urllib.parse
import urllib.request
from typing import Callable, Optional, Set

import win32api
import win32con
import win32gui

_BROWSER_CLASS = "Chrome_WidgetWin_1"  # Chrome·Edge(Chromium) 공통 최상위 창 클래스
_VK_CONTROL = 0x11
_VK_W = 0x57

# "chrome"/"msedge"는 PATH에 없는 경우가 많아 Popen이 못 찾는다 — 흔한 설치
# 경로를 직접 찾고, 안 되면 레지스트리(App Paths)에서 찾는다.
_BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def dedicated_browser_profile_dir() -> str:
    """사용자가 쓰는 Chrome·Edge 프로필과 겹치지 않는 추출 전용 폴더."""
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or "."
    path = os.path.join(root, "KakaoVoteExtractor", "browser-profile")
    os.makedirs(path, exist_ok=True)
    return path


def browser_launch_command(exe: str, url: str, *, new_window: bool) -> list[str]:
    """전용 프로필로만 브라우저를 띄우는 인자.

    new_window=True는 처음 창을 만들 때. 이어서 여는 주소는 그 창의 탭으로
    들어가게 new_window를 끄면, 보고 있는 창의 주소창이 바뀐다.
    """
    args = [
        exe,
        f"--user-data-dir={dedicated_browser_profile_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-extensions",
    ]
    if new_window:
        args.append("--new-window")
    args.append(url)
    return args


def _find_browser_exe() -> Optional[str]:
    for path in _BROWSER_CANDIDATES:
        if os.path.isfile(path):
            return path
    for name in ("chrome.exe", "msedge.exe"):
        try:
            import winreg

            key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                value, _ = winreg.QueryValueEx(key, None)
                if value and os.path.isfile(value):
                    return value
        except Exception:
            continue
    return None


def _all_top_level_hwnds() -> Set[int]:
    out: Set[int] = set()
    win32gui.EnumWindows(lambda h, _: out.add(h), None)
    return out


def _find_new_browser_window(before: Set[int], *, timeout: float = 6.0) -> Optional[int]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        found = []

        def cb(hwnd: int, _: object) -> None:
            if hwnd in before:
                return
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                if win32gui.GetClassName(hwnd) == _BROWSER_CLASS:
                    found.append(hwnd)
            except Exception:
                pass

        win32gui.EnumWindows(cb, None)
        if found:
            return found[0]
        time.sleep(0.15)
    return None


# 카카오톡 메인 창·채팅창·톡게시판은 모두 화면 오른쪽에 정렬된다
# (win32_ui.prepare_kakaotalk_window 등) — 전용 브라우저 창이 그 위로 올라와
# 화면 인식(OCR 등)이 막히는 문제가 있어(2026-07-06 사용자 관찰), 왼쪽 위의
# 작은 영역에 겹치지 않게 둔다.
_DEDICATED_WINDOW_RECT = (0, 0, 480, 360)


def position_dedicated_browser_window(hwnd: int) -> None:
    """전용 브라우저 창을 화면 왼쪽 위의 작은 영역으로 옮긴다(카톡과 안 겹치게)."""
    if not hwnd:
        return
    try:
        l, t, r, b = _DEDICATED_WINDOW_RECT
        win32gui.MoveWindow(hwnd, l, t, r - l, b - t, True)
    except Exception:
        pass


def open_dedicated_browser_window(url: str = "about:blank") -> Optional[int]:
    """
    전용 프로필의 브라우저 창을 새로 띄우고 hwnd를 반환한다.
    이미 켜 둔 Chrome·Edge에는 붙지 않는다. 카톡 창들과 겹치지 않도록
    왼쪽 위 작은 영역으로 옮겨둔다.
    """
    before = _all_top_level_hwnds()
    exe = _find_browser_exe()
    if not exe:
        return None
    try:
        subprocess.Popen(browser_launch_command(exe, url, new_window=True), shell=False)
    except Exception:
        return None

    hwnd = _find_new_browser_window(before)
    if hwnd:
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.3)
        except Exception:
            pass
        position_dedicated_browser_window(hwnd)
    return hwnd


def open_url_in_browser(url: str) -> None:
    """전용 프로필 브라우저의 현재 창에 url을 연다.

    댓글 원문을 클립보드로 읽으면 단축 주소(naver.me 등)가 글자 그대로
    들어온다 — 카카오톡에서 링크를 클릭하는 대신 이 함수로 직접 열고
    `click_link_and_resolve_url`의 주소창 대기 로직을 그대로 재사용해 최종
    주소를 얻는다(2026-11-15 사용자 요청). 실행 중인 사용자 브라우저로는
    넘기지 않는다.
    """
    exe = _find_browser_exe()
    if not exe:
        return
    try:
        subprocess.Popen(browser_launch_command(exe, url, new_window=False), shell=False)
    except Exception:
        pass


def open_comment_link_at(x: float, y: float) -> None:
    """댓글 좌표의 주소를 전용 브라우저에서만 연다.

    그 자리를 왼쪽 클릭하면 카카오톡이 기본 브라우저(지금 쓰는 창)로 연다.
    우클릭 복사로 주소를 얻은 뒤 전용 창에만 넣는다.
    """
    from kakaotalk_rpa.platform.win.comment_clipboard import copy_comment_at
    from kakaotalk_rpa.url_extractor import extract_urls

    text = copy_comment_at(int(x), int(y)) or ""
    urls = extract_urls(text)
    if not urls:
        return
    open_url_in_browser(urls[0])


def read_address_bar(hwnd: int) -> Optional[str]:
    """브라우저 창의 주소창 값 (UIA ValuePattern) — 일반 브라우저는 정확히 읽힌다."""
    import uiautomation as auto

    try:
        if not win32gui.IsWindow(hwnd):
            return None
        ctrl = auto.ControlFromHandle(hwnd)
    except Exception:
        return None
    if not ctrl:
        return None

    def find_edit(c: "auto.Control", depth: int = 0, max_depth: int = 8) -> Optional[str]:
        if depth > max_depth:
            return None
        try:
            if c.ControlTypeName == "EditControl":
                try:
                    val = c.GetValuePattern().Value
                except Exception:
                    val = None
                if val:
                    return val
            children = c.GetChildren()
        except Exception:
            return None
        for child in children:
            result = find_edit(child, depth + 1, max_depth)
            if result:
                return result
        return None

    return find_edit(ctrl)


def close_window(hwnd: Optional[int]) -> None:
    if not hwnd:
        return
    try:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass


def _close_current_tab(hwnd: int) -> None:
    """
    지금 활성 탭을 Ctrl+W로 닫는다.

    카카오톡이 댓글 링크를 열 때마다 매번 새 탭이 쌓여, 방 하나에 링크가
    100개 넘게 있으면 탭도 그만큼 쌓여 메모리를 크게 소모하고 전체 속도가
    느려지는 문제가 있었다(2026-07-06 사용자 관찰). 주소를 다 읽은 직후 그
    탭을 바로 닫아, 이 창에 열려 있는 탭 수를 항상 1개 안팎으로 유지한다.
    이 탭이 창의 마지막 탭이면 Ctrl+W로 창 자체가 닫힐 수 있는데, 그건
    호출부(chat_harvest.ensure_browser)가 다음 클릭 때 죽은 hwnd를 감지해
    새 창을 다시 띄우는 것으로 자연스럽게 복구된다.
    """
    try:
        if not win32gui.IsWindow(hwnd):
            return
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.05)
        win32api.keybd_event(_VK_CONTROL, 0, 0, 0)
        win32api.keybd_event(_VK_W, 0, 0, 0)
        time.sleep(0.03)
        win32api.keybd_event(_VK_W, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32api.keybd_event(_VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


# naver.me 단축 URL은 clip.naver.com에 곧장 도착하지 않고 중간에
# m.site.naver.com 같은 또 다른 단축/중계 도메인을 한 번 더 거치는 경우가
# 있다(2026-07-07 실사용자 검수로 확인 — 10% 오류 샘플의 대다수가 이 중간
# 도메인에서 캡처된 것으로 드러남). link.naver.com/bridge?url=...도 같은
# 패턴 — 그 자체가 최종 콘텐츠가 아니라 실제 목적지(clip.naver.com 등)로
# 한 번 더 넘어가는 중계 주소다(2026-07-07 실사용자 지적, 실측 예시:
# link.naver.com/bridge?url=...%2Fclip.naver.com%2F... → clip.naver.com/
# contents?...). 이 도메인들에 머물러 있는 동안은 "안정화(2회 연속 무변화)"를
# 최종 확정 신호로 믿지 않는다 — 그냥 다음 홉 응답이 느린 것뿐일 수 있다.
_TRANSIENT_REDIRECT_MARKERS = ("naver.me", "m.site.naver.com", "link.naver.com")
# naver.me 등 다단계 리다이렉트는 6초로는 부족한 경우가 있다(2026-09-03
# 사용자 실측 — 11번은 수집됐는데 바로 다음 12번 naver.me는 타임아웃).
_TRANSIENT_REDIRECT_MIN_SEC = 12.0
# naver.me 등 다단계 리다이렉트는 6초로는 부족한 경우가 있다(2026-09-03
# 사용자 실측 — 11번은 수집됐는데 바로 다음 12번 naver.me는 타임아웃).
_TRANSIENT_REDIRECT_MIN_SEC = 12.0


def _is_transient_redirect(url: str) -> bool:
    low = url.lower()
    return any(m in low for m in _TRANSIENT_REDIRECT_MARKERS)


class _Redirect(Exception):
    def __init__(self, url: str) -> None:
        self.url = url


class _StopRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        raise _Redirect(newurl)


_redirect_opener = urllib.request.build_opener(_StopRedirect)
_redirect_cache: dict[str, str] = {}
_REDIRECT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _unwrap_bridge(url: str) -> Optional[str]:
    """link.naver.com/bridge?url=최종주소 는 HTTP 없이 바로 꺼낸다."""
    parsed = urllib.parse.urlparse(url)
    if "link.naver.com" not in (parsed.netloc or "").lower():
        return None
    dest = (urllib.parse.parse_qs(parsed.query).get("url") or [None])[0]
    if dest and dest.startswith("http") and not _is_transient_redirect(dest):
        return dest
    return None


def resolve_redirect_url(
    url: str,
    *,
    timeout: float = 3.0,
    max_hops: int = 6,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> Optional[str]:
    """
    단축 주소를 HTTP 리다이렉트로 따라간다. 최종 주소가 아니면 None.
    호출부는 None이면 브라우저로 넘긴다.
    """
    cached = _redirect_cache.get(url)
    if cached:
        return cached
    bridged = _unwrap_bridge(url)
    if bridged:
        _redirect_cache[url] = bridged
        return bridged

    client = opener or _redirect_opener
    current = url
    for _ in range(max_hops):
        if not current.lower().startswith("http"):
            return None
        request = urllib.request.Request(
            current,
            headers={"User-Agent": _REDIRECT_UA, "Accept": "text/html"},
            method="GET",
        )
        try:
            with client.open(request, timeout=timeout) as response:
                final = response.geturl()
        except _Redirect as exc:
            nxt = urllib.parse.urljoin(current, exc.url.strip())
            if not nxt or nxt == current:
                return None
            current = nxt
            continue
        except Exception:
            return None
        if final and not _is_transient_redirect(final):
            _redirect_cache[url] = final
            return final
        return None
    if current and not _is_transient_redirect(current) and current != url:
        _redirect_cache[url] = current
        return current
    return None


def click_link_and_resolve_url(
    click_pos: "tuple[float, float]",
    browser_hwnd: int,
    *,
    click_fn: Callable[[float, float], None],
    timeout: float = 4.0,
    settle_sec: float = 0.3,
    close_tab_after: bool = True,
    expect_transient_redirect: bool = False,
) -> Optional[str]:
    """
    click_fn(x, y)로 댓글의 링크를 클릭한 뒤, browser_hwnd의 주소창이 바뀔
    때까지 기다렸다가 정확한 URL을 반환한다. 시간 안에 바뀌지 않으면 None.

    close_tab_after=True(기본)면 URL을 다 읽은 직후 방금 열린 탭을 닫아
    탭이 계속 쌓이는 것을 막는다(2026-07-06 사용자 요청).

    naver.me 같은 단축 URL은 클릭 직후 곧바로 다른 주소로 한 번 더
    리다이렉트된다(2026-07-07 사용자 지적: naver.me → clip.naver.com/
    contents?... 최종 주소를 원함) — 주소창이 "바뀐" 첫 순간의 값은 아직
    리다이렉트 중간 단계일 수 있어, 몇 차례 더 읽어 더 이상 안 바뀔 때까지
    확인한 뒤에야 최종 값으로 확정한다.

    expect_transient_redirect=True(단축 URL 클릭)면 첫 주소 변경 대기·중계
    도메인 폴링 상한을 더 길게 잡는다.

    **2026-07-07 실사용자 검수로 드러난 추가 문제**: naver.me → clip.naver.com
    한 번이 아니라, naver.me → m.site.naver.com → clip.naver.com처럼 중간
    도메인을 한 번 더 거치는 리다이렉트 체인이 있다 — 이 경우 기존 안정화
    확인(최대 1.2초)이 끝나기 전에 두 번째 홉이 아직 안 끝나 있으면, 중간
    주소(naver.me/m.site.naver.com)가 "안정된 값"으로 오인되어 그대로
    반환됐다(검수 대조 결과 10% 오류의 대다수가 이 패턴). 그래서 현재
    주소가 이런 임시 중계 도메인(`_TRANSIENT_REDIRECT_MARKERS`)에 머물러
    있는 동안은 안정화 판정을 쓰지 않고, 도메인이 바뀌거나 넉넉한 상한
    (`max(timeout, _TRANSIENT_REDIRECT_MIN_SEC)`초)에 도달할 때까지 계속
    폴링한다.
    """
    initial_timeout = max(timeout, _TRANSIENT_REDIRECT_MIN_SEC) if expect_transient_redirect else timeout
    before_url = read_address_bar(browser_hwnd) or ""
    click_fn(click_pos[0], click_pos[1])

    deadline = time.time() + initial_timeout
    changed_url: Optional[str] = None
    while time.time() < deadline:
        time.sleep(0.15)
        cur = read_address_bar(browser_hwnd)
        if cur and cur != before_url:
            changed_url = cur
            break

    if changed_url is None:
        return None

    result = changed_url
    stable_rounds = 0
    normal_deadline = time.time() + max(settle_sec * 4, 1.2)
    transient_deadline = time.time() + max(
        timeout, _TRANSIENT_REDIRECT_MIN_SEC if expect_transient_redirect else 6.0
    )
    while True:
        limit = transient_deadline if _is_transient_redirect(result) else normal_deadline
        if time.time() >= limit:
            break
        time.sleep(settle_sec)
        cur = read_address_bar(browser_hwnd)
        if cur and cur != result:
            result = cur
            stable_rounds = 0
            continue
        stable_rounds += 1
        if stable_rounds >= 2 and not _is_transient_redirect(result):
            break

    if close_tab_after:
        _close_current_tab(browser_hwnd)
    return result
