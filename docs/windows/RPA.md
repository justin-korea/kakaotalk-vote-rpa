# Windows RPA 이어하기 가이드

Mac에서 검증한 **흐름·규칙**은 `kakaotalk_rpa/chat_harvest.py` 등 공통 모듈에 있습니다.  
Windows에서는 **UI 읽기/클릭만** `kakaotalk_rpa/platform/win/` 에 구현하면 됩니다.

## 구조

```
kakaotalk_rpa/
├── platform/
│   ├── base.py          # AXNode, AccessibilityError, 역할 상수
│   ├── loader.py        # OS 감지 → mac|win ax 로드
│   ├── mac/ax.py        # macOS AXUIElement (완료)
│   └── win/ax.py        # Windows UIA/Win32 (스켈레톤)
├── ax.py                # from kakaotalk_rpa.ax import ... 호환 층
├── chat_harvest.py      # 톡게시판·투표·URL (OS 공통 로직)
├── room_finder.py
└── vote_extractor.py
```

## 설치

```powershell
pip install -r requirements-win.txt
```

## 1단계: UI 트리 탐색

1. PC 카카오톡 실행
2. [Accessibility Insights](https://accessibilityinsights.io/) 로 확인
   - 채팅 목록 방 이름
   - 톡게시판 패널, 투표 탭, 「이전 댓글 보기」
   - 댓글 URL (Hyperlink / Text)
3. 결과를 이 폴더에 `UI_탐색_결과.md` 로 저장

카카오톡 Windows는 클래스 `EVA_ChildWindow`, `EVA_Window`, `Edit`, `RICHEDIT50W` 등 Win32 핸들 기반 사례가 많습니다. UIA가 비어 있으면 `FindWindowEx` 폴백을 고려하세요.

## 2단계: `platform/win/ax.py` 구현 순서

| 우선순위 | 함수 | 용도 |
|---------|------|------|
| 1 | `find_kakaotalk_pid`, `activate_app` | ✅ |
| 2 | `click_at`, `move_mouse`, `mouse_scroll_at`, `press_shortcut` | ✅ |
| 3 | `iter_static_text_values`, `element_center` | ✅ (UIA + Win32 폴백) |
| 4 | `app_root`, `_ax_get`, `read_node` | ✅ (UIA + Win32 폴백) |
| 5 | `fill_kakaotalk_search` | ✅ (Ctrl+F / 클립보드) |

Mac과 **동일한 함수 시그니처**를 유지하면 `chat_harvest.py` 수정 없이 동작합니다.

## Mac에서 검증된 도메인 규칙 (Windows도 동일 적용)

- 이전 댓글: **클릭 직후 AX 스냅샷 누적** (`load_comments_and_harvest_urls`)
- 투표 2개: `title_patterns` 패턴별 최신 1개
- 투표 탭: 클릭 후 화면 검증 필수
- 목록 미로딩: 탭 좌우 이동 새로고침

## 실행 (UI 구현 후)

```powershell
$env:KAKAOTALK_PLATFORM="win"   # 강제 지정 (선택)
python extract_votes.py --room "방이름" -o vote_urls.json
```

## DB 방식 (이미 동작)

UI 자동화 없이 메시지에서 URL을 뽑으려면 `db_run.py` (Windows EDB) 를 사용할 수 있습니다. README 참고.
