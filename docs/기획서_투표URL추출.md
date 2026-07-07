# 카카오톡 오픈채팅 투표 URL 추출 — 기획서 (현재 구현 기준)

> 이 문서는 **2026-07-06 기준 실제 코드 동작**을 분석해 정리한 것입니다. `docs/windows/RPA.md`(개발 가이드), `win_steps_lock.json`(단계 잠금 상태)와 함께 보세요.
> 목적: 버그 수정 전 "현재 프로그램이 실제로 어떻게 동작하는지"를 정확히 파악하기 위한 기준 문서. 11절(알려진 이슈)이 버그 후보 목록입니다.

---

## 1. 목표

| 항목 | 내용 |
|------|------|
| 입력 | `rooms.json`(방 목록 + 방별 투표 지정 규칙), `config.yaml`(타이밍) |
| 처리 | 방 순차 접속 → 카카오톡 UI를 직접 조작(RPA)해 지정된 투표(들)만 열기 → 댓글 전체 로드 → URL 수집 |
| 출력 | `vote_urls.json` + 날짜별 `vote_urls/YYYY-MM-DD.json`·`.txt` |
| 방식 | **화면 자동화(RPA)** — Windows는 UI Automation(UIA) + Win32 API, macOS는 Accessibility Framework(AX). DB 직접 조회 방식(EDB 복호화)은 이전에 존재했으나 현재 코드베이스에서 제거됨(`db_run.py`, `kakaotalk_db/` 등 삭제 — git status 기준). |

---

## 2. 실행 파이프라인 — 단일 경로로 정리됨

> 2026-07-06: 과거에 존재하던 구형 단순 경로(`run.py` → `kakaotalk_rpa/vote_rpa.py`, `rooms.json` 설정을 무시하고 "첫 번째 행 클릭"만 하던 레거시)는 혼선을 없애기 위해 **삭제**했습니다. 이제 실행 경로는 아래 하나뿐입니다.

```
extract_votes.py
  └─ RoomRegistry.load(rooms.json)
  └─ VoteConfig.load(config.yaml)
  └─ vote_extractor.extract_all_rooms(rooms, config)
       └─ 방마다: focus_main_chat_list → vote_extractor.extract_room
            └─ chat_harvest.extract_vote_urls_for_room (핵심 로직)
```
- `rooms.json`에 등록된 방을 순회하며 **방별로 다른 투표 선택 규칙**(패턴/개수/날짜)을 적용.
- 방별 투표 선택에 `select_vote_cards()` (`kakaotalk_rpa/chat_harvest.py:2204`)의 정교한 패턴·날짜 매칭 로직을 사용.
- 결과를 날짜별로 그룹핑해 `vote_urls/YYYY-MM-DD.json|.txt`로 저장(`extract_votes.py:49-125`).

---

## 3. 설정 파일

### 3-1. `rooms.json` — 방 목록 + 방별 투표 설정

```json
{
  "rooms": [
    {
      "name": "🌿블로그, 클립 1포방🌿",
      "votes": { "count": 1, "title_patterns": ["공감&투표"], "target_date": "today" },
      "verified": true,
      "matched_label": "🌿블로그, 클립 1포방🌿",
      "method": "ui_search",
      "last_found_at": "2026-07-05T11:36:37+00:00"
    }
  ]
}
```

`VoteSettings` 필드 (`kakaotalk_rpa/room_registry.py:44`):

| 필드 | 설명 |
|------|------|
| `title_patterns` | 제목에 포함되어야 할 고정 문자열 목록. **비어 있으면 최근 투표 1개만** (`effective_count()`가 강제로 1) |
| `count` | 열 투표 개수 (`title_patterns` 있을 때만 유효) |
| `row_index` | (Windows) 텍스트를 못 읽을 때 N번째 행(0=맨 위) 강제 지정 |
| `target_date` | `"07/06"` 또는 `"today"`/`"오늘"` — 지정 시 날짜로 행을 역산 |
| `list_anchor_date` | 목록 맨 위 행의 날짜 수동 지정. 미지정 시 **`오늘+1일`로 자동 추정**(`infer_vote_list_top_date`, `room_registry.py:37`) |

`target_date`가 있으면 `effective_row_index()`(`room_registry.py:77`)가 `(anchor - target).days`로 행 인덱스를 계산합니다. 즉 **"목록 맨 위는 항상 내일 투표"라는 가정**이 기본값입니다.

### 3-2. `config.yaml` — 공통 타이밍

```yaml
app_name: KakaoTalk
room_name: ""            # vote_rpa.py(구형 경로) 전용
comments:
  chat_scroll_rounds: 12
  vote_scroll_rounds: 15
  room_pause_sec: 0.5
```
`VoteConfig.load()`(`vote_extractor.py:24`)가 실제 사용하는 값. **주의**: `room_pause_sec`의 dataclass 기본값은 `0.5`(코드에서 직접 `VoteConfig()`를 생성할 때)이지만, YAML을 로드할 때 키가 없으면 `1.5`가 기본값으로 적용됩니다(`vote_extractor.py:33`) — 두 기본값이 서로 다릅니다.

### 3-3. 좌표 보정 파일 (Windows)

| 파일 | 용도 |
|------|------|
| `win_layout.json` | `chat_tab`, `first_room_row`, `chat_header_menu`, `vote_tab`, `vote_first_row`, `vote_second_row`, `talkboard_entry` 등 화면 좌표 보정값. `kakaotalk_rpa/platform/win/layout.py` |
| `vote_tab_pos.json` | (구형/Mac) 톡게시판 패널 상대좌표 `y_from_top`/`x_fraction` |
| `win_steps_lock.json` | 아래 10절 참고 — 단계별 개발/검증 상태 잠금 |

좌표는 모두 **"카카오톡 창이 정해진 위치·크기에 있다"는 전제**로 % 또는 px 오프셋을 계산합니다. 전제 조건은 `win32_ui.compute_window_layouts()`가 강제하는 창 배치(4-2절)입니다.

---

## 4. 창 배치 규칙 (Windows)

`extract_all_rooms()`가 시작 시 `prepare_kakaotalk_window(pid)`(`win32_ui.py`)를 호출해 화면을 강제 배치합니다.

| 창 | 배치 |
|----|------|
| 카카오톡 메인 창 | 작업 영역 너비의 **1/3**(최소 400px), **화면 오른쪽 끝**에 붙임, 세로는 작업 영역 전체 |
| 채팅방 창 | 고정 **500px** 너비, 메인 창과 **우측 정렬**(메인 창 왼쪽 일부를 가림) |
| 톡게시판 셸 | 채팅창보다 **50px 더 좁게** 우측 정렬 (뒤의 채팅창 왼쪽 50px 노출) |

이후 모든 좌표 기반 클릭(헤더 메뉴, 투표 탭, 투표 행)은 이 배치를 전제로 합니다. **사용자가 창을 수동으로 옮기면 좌표 기반 클릭이 전부 어긋납니다.**

---

## 5. 전체 흐름 (8단계 — `win_steps_lock.json` 기준)

Windows 경로는 8단계로 나뉘어 개발/검증되고 있습니다 (각 단계에 `scripts/win_step_probe.py --step N`으로 개별 검증 가능).

| 단계 | 이름 | 핵심 함수 | 확정 여부 |
|----|------|-----------|:---:|
| 1 | 카카오톡 실행·메인 창·채팅 탭 | `win32_ui.prepare_kakaotalk_window` | ✅ 확정 |
| 2 | 채팅방 필터 검색 | `win32_ui.fill_chat_filter` | ✅ 확정 |
| 3 | 채팅방 메뉴 → ↓×3 → 톡게시판 선택 | `chat_harvest.enter_talkboard_via_menu` | ❌ 미확정 |
| 4 | 톡게시판 창 + 공지 목록(첫 화면) 확인 | `chat_harvest.verify_talkboard_notice_screen` | ❌ 미확정 |
| 5 | 투표 탭 진입 | `talkboard.ensure_talkboard_vote_tab_win` | ❌ 미확정 |
| 6 | 투표 카드 선택 | `talkboard.click_talkboard_vote_title_win` | ❌ 미확정 |
| 7 | 투표 상세 · 이전 댓글 보기 | `chat_harvest.load_comments_and_harvest_urls` | ❌ 미확정 (frozen 대상 파일 없음) |
| 8 | 댓글 URL 수집 | `chat_harvest._collect_urls_from_root` | ❌ 미확정 (frozen 대상 파일 없음) |

**→ 즉, 현재 "안정적으로 검증됨"이라고 코드/도구가 보증하는 범위는 1~2단계뿐입니다. 3단계 이후는 실행할 때마다 결과가 달라질 수 있는 개발 중 상태입니다.** (10절에서 상세)

### 5-1. 단계별 상세 로직

**STEP 1~2 (방 진입)**
1. 채팅 탭 활성화 확인 (`is_chat_tab_active`)
2. Ctrl+F로 채팅방 필터 검색창 열기 → 방 이름(쉼표 앞 짧은 토큰) 입력
3. 필터 결과에서 Win32 창 텍스트로 방을 찾으면 더블클릭, 못 찾으면 좌표 기반 폴백(`open_room_via_chat_filter`, 4단계 폴백 체인)

**STEP 3 (톡게시판 진입, `enter_talkboard_via_menu`)**
1. 채팅창 hwnd 확보 → 포커스
2. **이미 열려있는 투표 상세가 지정 투표와 일치하면** 메뉴 진입을 생략하고 그대로 재사용 (`_reconcile_wrong_vote_detail_before_menu`)
3. 기존에 열린(다른) 톡게시판이 있으면 Esc로 닫기
4. (Windows 지름길) 캘리브레이션된 "톡게시판 바로가기" 좌표를 먼저 클릭 시도 → 성공하면 메뉴 생략
5. 실패 시 채팅창 오른쪽 위 삼선(≡) 메뉴 클릭 → 커서를 메뉴 밖으로 이동 → **↓×3 + Enter**로 "톡게시판" 선택 (드롭다운 순서: URL 복사 → 채팅방 서랍 → **톡게시판** → …)

**STEP 4 (공지 목록 확인, `verify_talkboard_notice_screen`)**
- 톡게시판 패널(`MoimFeedView` 등 Win32 창) 탐지 → 화면에 공지 마커(댓글수/읽음 등) 또는 투표 마커(참여완료/미완료)가 나타날 때까지 폴링 → "공지 탭 첫 화면"인지 판별.

**STEP 5 (투표 탭 진입, `_click_talkboard_vote_tab` → Windows: `ensure_talkboard_vote_tab_win`)**
- 톡게시판 상단 탭 순서: 공지(1) · 일정(2) · **투표(3)** · 퀴즈(4)
- 캘리브레이션 좌표 클릭 → 검증(공지 마커 감소 + 투표 제목 등장) → 실패 시 좌우 탭 이동으로 새로고침 재시도.
- **클릭 시도 자체가 실패해도(`verified=False`) 함수는 에러로 중단하지 않고 다음 단계로 계속 진행**합니다(로그만 남김) — 11절 참고.

**STEP 6 (투표 카드 선택)**
- 텍스트를 읽을 수 있으면 제목/날짜/패턴으로 매칭(`select_vote_cards`).
- 텍스트를 못 읽으면(`__row_N` placeholder) `row_index`(또는 날짜 역산 인덱스)로 좌표 클릭. 예상 행이 틀렸을 가능성에 대비해 **인접 행(±1, ±2, +3)까지 최대 5개 후보 × 3가지 클릭 방식**을 시도하고, 상세 화면의 날짜가 `target_date`와 다르면 뒤로가기 후 다음 후보를 시도.

**STEP 7~8 (이전 댓글 로드 + URL 수집, `load_comments_and_harvest_urls`)**
- 투표 상세 화면 상단의 **「이전 댓글 보기」** 버튼을 반복 클릭 (최대 `MAX_PREV_COMMENT_CLICKS=30`회).
- 카카오톡 AX/UIA는 **가상 스크롤**이라 클릭마다 새로 불러온 배치만 트리에 노출되므로, **클릭 직후 즉시 여러 번(0.3s/0.12s/0.1s 간격) 스냅샷을 찍어 누적**해야 전체 URL을 놓치지 않음.
- 종료 조건: **(a) 버튼이 4회 연속 안 보이거나, (b) 댓글 순번 `1`이 보이고 동시에 버튼도 사라짐** — 둘 중 하나만 만족하면 계속 진행.
- URL은 `AXLink`/`AXURL` 요소와 일반 텍스트 정규식 매칭을 합쳐 수집 후, 소문자 기준 중복 제거·트래킹 도메인 제외·말줄임 URL 제외 필터링(`_filter_urls`).

**투표 간 이동**: 상세 → Esc로 목록 복귀 → 다음 투표 클릭. 목록 복귀가 실패하면 `open_talkboard_vote_tab()`을 통째로 재호출(톡게시판 재진입).

**방 간 이동**: `extract_all_rooms()`가 매 방마다 `focus_main_chat_list()` 호출 후 다음 방 처리. 톡게시판 창을 명시적으로 닫는 코드는 없고, 다음 방 진입 시 `enter_talkboard_via_menu`의 "기존 톡게시판 닫기" 로직이 대신 처리.

---

## 6. URL 추출 규칙

| 계층 | 파일 | 역할 |
|------|------|------|
| 범용 정규식 | `kakaotalk_rpa/url_extractor.py` | `http(s)://` 또는 `www.` 패턴, 트레일링 구두점 제거, 소문자 기준 중복 제거 |
| 카카오 특화 필터 | `kakaotalk_rpa/chat_harvest.py:_filter_urls`, `SKIP_URL_PARTS` | 네이버/티스토리 도메인만 프로토콜 보정, 카카오 트래킹 도메인(`cloudfront.net/contract/track` 등) 제외, 말줄임(`…`/`...`) URL 제외 |

두 필터링 로직이 서로 다른 모듈에 나뉘어 있고 일부 기능(구두점/말줄임 제거)이 중복 구현되어 있습니다.

---

## 7. 방 찾기 로직 — 두 가지 매칭 정책이 공존

| 모듈 | 매칭 방식 |
|------|-----------|
| `room_finder.py` (채팅 목록 직접 탐색) | **완전 일치만** 허용 (`label.strip() == room_name`) |
| `search.py` (Ctrl+F 검색 폴백) | **느슨한 부분 문자열 매칭** (`_query_match` — 양방향 포함, 이모지 제거 후 재시도) |

즉 같은 "방 찾기" 기능인데 **1차 경로(목록)는 엄격, 2차 폴백(검색)은 느슨**합니다. 검색 폴백으로 넘어가는 상황(목록에 없거나 스크롤로 못 찾음)에서 이름이 비슷한 여러 방이 있으면 잘못된 방을 열 가능성이 있습니다.

---

## 8. 출력 형식

### `vote_urls.json`
```json
{
  "extracted_at": "2026-07-06T...Z",
  "room_count": 4,
  "total_urls": 84,
  "dates": ["2026-07-06", "2026-07-05"],
  "by_date": { "2026-07-06": { "url_count": 40, "urls": ["..."] } },
  "rooms": [
    {
      "name": "🌿블로그, 클립 1포방🌿",
      "status": "ok",
      "method": "talkboard",
      "url_count": 21,
      "votes": [
        { "vote_title": "Q. 07/06 일요일 공감&투표", "url_count": 21, "urls": ["..."],
          "prev_comment_clicks": 3, "min_seq_seen": 1, "date": "2026-07-06" }
      ],
      "steps": [ { "step": "...", "ok": true, "channel": "ax", "detail": "..." } ]
    }
  ]
}
```
### 날짜별 파일 (`extract_votes.py:101`)
`-o vote_urls.json` 지정 시 `vote_urls/2026-07-06.json`, `vote_urls/2026-07-06.txt`로 날짜별 분리 저장. 투표 제목의 `MM/DD`를 파싱해 날짜를 결정하고(`vote_date_key`), 날짜가 없거나 파싱 실패 시 실행일로 대체. 같은 URL은 같은 날짜 버킷 안에서만 중복 제거.

### 단계 로그 (`steps`)
모든 단계는 `StepLog`(`chat_harvest.py:125`)를 통해 `[단계] OK|FAIL | 수행방식 | 단계명 | 상세` 형식으로 콘솔 출력되고 결과 JSON의 `steps`에도 동일 구조로 저장됩니다.

| channel | 의미 |
|---------|------|
| `ax` | Accessibility/UIA로 UI 트리·속성 조회, Press |
| `mouse` | 화면 좌표로 마우스 이동·클릭·휠 |
| `ax+mouse` | AX/UIA로 위치 파악 후 마우스 클릭 |
| `applescript` | (Mac) System Events |
| `keyboard` | 방향키/Enter/Esc 등 |
| `logic` | 설정·패턴 매칭 (화면 조작 없음) |

---

## 9. 플랫폼 추상화 구조

```
kakaotalk_rpa/
├── platform/
│   ├── base.py        # AXNode, AccessibilityError, 역할 상수 (플랫폼 공통 타입)
│   ├── loader.py       # KAKAOTALK_PLATFORM 환경변수 또는 sys.platform으로 mac|win 결정 (lru_cache, 런타임 전환 불가)
│   ├── keys.py         # OS별 가상 키코드 매핑
│   ├── mac/ax.py        # macOS Accessibility Framework 구현
│   └── win/
│       ├── ax.py         # UIA 우선 + Win32(HWND) 폴백 하이브리드
│       ├── chat_window.py # 채팅창 HWND 탐색·포커스·헤더 메뉴
│       ├── layout.py      # win_layout.json 좌표 보정 관리
│       ├── talkboard.py   # 톡게시판 패널·탭·투표 행 선택 (최대 규모, ~1200줄)
│       ├── ocr.py         # Windows 내장 OCR 캡처·판독 (2026-07-06 추가 — 아래 0번 이슈 참고)
│       ├── steps_lock.py  # win_steps_lock.json 단계 잠금 게이트
│       └── win32_ui.py    # 창 배치·필터 검색·EVA 라벨 열거
├── ax.py                # get_ax_module() 재바인딩 파사드 (mac/win 함수를 동일 이름으로 re-export)
├── chat_harvest.py       # 톡게시판·투표·URL 핵심 로직 (OS 공통, 3120줄)
├── room_finder.py / search.py  # 방 찾기 (목록/검색)
├── room_registry.py      # rooms.json 스키마
├── url_extractor.py      # URL 정규식
└── vote_extractor.py     # rooms.json 순회 → chat_harvest 호출 (유일한 실행 경로)
```

`ax.py`는 mac/win 양쪽 구현이 **동일한 함수 시그니처**를 가진다는 전제로 60개 이상의 함수를 그대로 재노출합니다. 한쪽 구현만 시그니처가 바뀌면 호출부가 조용히 깨질 수 있는 구조입니다.

---

## 10. 개발/검증 상태 — `win_steps_lock.json`

Windows 경로는 단계별로 "확정(frozen)" 여부를 `win_steps_lock.json`에 기록하며, `steps_lock.check_prerequisites()`가 이전 단계 미확정 시 다음 단계 실행을 막는 게이트 역할을 합니다(`--force`로 우회 가능).

```json
{ "version": 2, "confirmed": [1, 2], ... }
```

**현재 1·2단계만 확정, 3~8단계는 미확정.** 7·8단계는 `frozen: []`로 아직 어떤 파일도 "이 로직 건드리지 마세요" 대상으로 지정되지 않아, 이전 댓글 로드·URL 수집 로직 전체가 여전히 실험 중임을 시사합니다.

**주의**: `chat_harvest.py`의 3·4단계 함수(`enter_talkboard_via_menu`, `verify_talkboard_notice_screen`)에는 이미 "win_steps_lock.json 확정 후 변경하지 마세요"라는 코드 주석이 붙어 있는데, 정작 lock 파일의 `confirmed`에는 3·4가 없습니다. **코드 주석과 lock 파일 상태가 어긋나 있음** — 실제로 확정 절차(`win_step_confirm.py --step 3`)를 아직 안 밟았거나, 밟았다가 재작업을 위해 해제(`unconfirm_from`)했을 가능성.

### 수동 검증 로그로 확인되는 현재 실패 지점
`win_step_4.txt`, `win_step_5.txt` (2026-07 초 실행 기록):
- **4단계 실패 사례**: 톡게시판 패널(`MoimFeedView`)은 감지했지만 화면 판별 결과 `screen='unknown'`, `on_notice_tab=False`, 댓글수=0, 참여상태=0 → `공지 목록(첫 화면)이 아님 — 투표 탭이거나 미로딩` 에러.
- **5단계 실패 사례**: 4단계가 `채팅창 HWND 갱신 실패`로 에러를 반환해 5단계 자체가 시작도 못 하고 중단.
- `step2_probe.txt`는 `win_step_2.txt`와 달리 같은 2단계에서 "Win32 매칭 없음 → 좌표 클릭 폴백"으로 다른 결과가 남아 있어, **동일 단계의 재현성이 실행마다 다를 수 있음**을 보여줍니다.
- `talkboard_test_run.txt`: 참조하는 `test_talkboard.py`가 실제로는 존재하지 않아(삭제됨) 스크립트 실행 자체가 실패한 기록.
- `open_tb_run.txt`: 콘솔 인코딩 불일치로 로그 전체가 mojibake(깨진 텍스트)로 저장됨 — 최소 1개 스텝이 `FAIL`(본문 읽기 관련으로 추정)이었던 것만 판독 가능.

---

## 11. 알려진 이슈 / 버그 후보 (우선순위 순)

버그 수정 작업 시작점으로 삼을 수 있는 목록입니다. "확인 필요"는 실제 실행으로 재현 확인이 필요한 항목입니다.

0. **[✅ 2026-07-06 수정 완료] 톡게시판 패널 내용이 Windows에서 구조적으로 읽히지 않음** — 실제 실행 중인 카카오톡(PID 2340)에 대해 라이브로 재현·검증했습니다.
   - `talkboard_screen_state_win`/`_panel_texts`(`talkboard.py:118`)가 톡게시판 패널(`MoimFeedView`, hwnd)에서 텍스트를 하나도 못 읽어 `screen='unknown'`, `comment_hits=0`이 나오는 것을 라이브로 재현.
   - 원인 조사: UIA 컨트롤 뷰·raw 뷰 모두 자식 요소가 스크롤바(`_EVA_CustomScrollCtrl`) 1개뿐이고, Win32 `EnumChildWindows`도 동일하게 자식이 없으며, 패널 위에서 Ctrl+A/Ctrl+C를 보내도 클립보드에 아무 텍스트도 잡히지 않고, KakaoTalk·Python 프로세스의 무결성 수준(integrity level)도 동일(권한 문제 아님)함을 모두 확인.
   - 동시에 화면 스크린샷을 찍어보면 "07/06 월요일 공감&투표", "댓글 92" 등 내용이 **화면에는 명확히 보임** — 즉 카카오톡이 이 화면(톡게시판 공지/투표 피드)을 **접근성 API를 전혀 구현하지 않는 커스텀 렌더링(자체 EVA 프레임워크의 GDI/Direct2D 그리기)** 으로 그리고 있어서, UI Automation·Win32 텍스트·클립보드 중 **어떤 방법으로도 텍스트를 읽어낼 수 없는 구조적 한계**입니다.
   - **영향 범위**: `verify_talkboard_notice_screen`(4단계), `_click_talkboard_vote_tab`/탭 검증(5단계), `list_talkboard_votes`/`select_vote_cards`(6단계 텍스트 매칭 경로), `talkboard_screen_state_win` 기반 날짜 검증(6단계), 그리고 최종 목표인 댓글 URL 수집(`_collect_urls_from_root`, 7~8단계)까지 — **텍스트 판독에 의존하는 모든 단계가 근본적으로 막혀 있습니다.** `win_steps_lock.json`에서 3~8단계가 한 번도 확정되지 못한 이유가 바로 이것으로 보입니다.
   - **부수적으로 발견한 별도 버그**: 현재 투표 탭 클릭 좌표(`VOTE_TAB_X_FRACTION=0.625`, `win_layout.json`의 `vote_tab.x_px=312`)는 패널 폭의 62.5% 지점을 클릭하는데, 실제 화면을 보면 공지/일정/투표/퀴즈 탭은 패널 **왼쪽에 좁게 모여** 있어(스크린샷 기준 대략 패널 폭의 5~35% 구간) 이 좌표로는 투표 탭이 아니라 빈 콘텐츠 영역을 클릭하게 됩니다. 좌표 재보정이 필요하지만, 위 구조적 문제가 해결되지 않으면 탭 전환에 성공해도 결과를 검증/판독할 수 없습니다.
   - **수정 내용 (OCR 도입, 사용자 결정)**: `kakaotalk_rpa/platform/win/ocr.py` 신규 — Windows 내장 OCR(`winocr` 패키지, `Windows.Media.Ocr` 래퍼)로 hwnd 영역을 캡처해 줄/단어 단위 텍스트+좌표를 얻는다. `talkboard.py`의 `_panel_texts()`가 Win32/UIA로 읽은 텍스트가 2개 이하(=패널 라벨·방 이름뿐, 즉 "내용 없음")일 때만 OCR로 보충하도록 연결 — 이 함수 하나에 `talkboard_screen_state_win`, `is_on_notice_tab_win`, `is_on_vote_tab_win`, `vote_detail_open_win`, `panel_tab_signature_win`, `list_talkboard_votes` 등이 전부 의존하므로 한 번에 복구됨. 탭 클릭 좌표(`resolve_vote_tab_click_pos`/`resolve_notice_tab_click_pos`)도 정적 좌표 대신 **OCR로 "투표"/"공지" 라벨을 직접 찾아 클릭**하도록 변경(정적 캘리브레이션은 폴백으로만 유지) — 이걸로 부수 발견한 좌표 불일치 문제도 같이 해결됨.
   - **라이브 검증 결과**: `scripts/win_step_probe.py --step 4 --click`이 처음으로 `screen='notice'`, `on_notice_tab=True`로 성공. 이전에는 `screen='unknown'`으로 항상 실패했음.
   - **남은 제약**: OCR은 완벽하지 않음(실측: "댓글"→"닷글" 오인식). 화면 상태 판별용 마커 매칭(`_count_notice_list_markers` 등)은 오탐에 비교적 강하지만, 7~8단계(댓글 URL 자체를 문자 단위로 정확히 읽어야 함)에는 별도의 정확도 검증/보정 작업이 추가로 필요 — 이번 수정은 3~6단계(화면 판별·탭 전환·투표 선택) 범위이고, 댓글 URL 추출(7~8단계)에 OCR을 연결하는 작업은 아직 하지 않음. 성능 측면에서 OCR은 Win32/UIA 텍스트 읽기보다 느려(수백 ms) 짧은 TTL 캐시(`ocr.py`의 `_CACHE_TTL_SEC=0.35`)를 뒀다.
1. **[재현됨, 조사 필요] 기존 톡게시판을 닫은 직후 채팅창 HWND를 잃어버림** — `enter_talkboard_via_menu`가 이전에 열려 있던 톡게시판을 `_close_talkboard_if_open()`(Esc 반복)으로 닫은 뒤, `_refresh_chat_hwnd()`(`chat_harvest.py:1669`)의 3단계 폴백(퍼지 매치→`find_chat_root`→`open_room_window` 재오픈)이 모두 실패해 `"채팅창 HWND 갱신 실패"`로 전체가 중단되는 사례를 라이브로 재현(`scripts/win_step_probe.py --step 5 --click`). 다만 이번 재현 도중 카카오톡 프로세스 자체가 재시작되는 현상도 함께 관측되어(반복적인 자동화 클릭/Esc 부하가 원인으로 추정), **이 특정 재현이 순수한 로직 버그인지 프로세스 불안정성 때문인지 명확히 분리하지 못했습니다.** 과거 로그(`win_step_5.txt`)에도 동일 오류가 남아 있어 로직 버그 자체는 존재하는 것으로 보이나, 원인 확정을 위해 좀 더 신중한(간격을 둔) 재현이 필요합니다. **다음 우선순위 후보.**
2. **투표 탭 클릭 검증 실패를 무시하고 계속 진행** — `open_talkboard_vote_tab()`(`chat_harvest.py:2075-2081`)은 탭 전환 검증(`verified`)이 실패해도 에러로 중단하지 않고 다음 단계(목록 조회)로 넘어갑니다. 공지 탭에 남아있는 채로 "투표 목록"을 긁어 잘못된 데이터를 반환할 위험.
3. **"목록 맨 위 = 내일 투표" 하드코딩 가정** — `infer_vote_list_top_date()`(`room_registry.py:37`)이 `target_date` 기반 행 인덱스 계산의 기준입니다. 방 운영자가 투표를 매일 올리지 않거나 순서가 바뀌면 엉뚱한 행을 클릭합니다.
4. **투표 행 높이 등간격 추정** — `_vote_row_geometry`(`talkboard.py:458`)가 첫 두 행 간격으로 행 높이(기본 86px)를 추정해 3번째 행부터 외삽합니다. 제목이 길어 카드가 2줄이 되면 틀어집니다. (부분 완화책으로 인접 행 ±1~+3까지 재시도하는 로직은 있음 — `talkboard.py:813-819`)
5. **부분 성공을 전체 성공으로 보고** — `extract_vote_urls_for_room()`(`chat_harvest.py:3104`)의 `ok` 판정은 "선정된 투표 중 1개라도 URL을 얻었으면" 성공입니다. `count=3`인데 실제로 1개만 성공해도 `status: ok`로 보고되어, 몇 개 중 몇 개가 실패했는지 결과 JSON만으로는 구분이 안 됩니다.
6. **방 찾기 매칭 정책 불일치** — `room_finder.py`(목록, 완전일치)와 `search.py`(검색 폴백, 부분일치)의 기준이 다릅니다. 검색 폴백 경로에서 비슷한 이름의 방이 여럿이면 오검색 가능성.
7. **이름 검증 없는 최종 폴백들** — `find_chat_hwnd_fuzzy()`(`chat_window.py`)와 `open_room_via_chat_filter()`(`win32_ui.py`)의 마지막 폴백 단계는 방 이름을 검증하지 않고 "가장 오른쪽 창" 또는 "보정 좌표" 결과를 그대로 성공 처리합니다.
8. **URL 정규식의 한글 경계 처리 미비** — `URL_PATTERN`(`url_extractor.py:10`)의 문자 클래스가 한글을 배제하지 않아, `https://a.com에서`처럼 URL 뒤에 조사가 바로 붙으면 조사까지 URL에 포함될 수 있습니다. 테스트(`tests/test_url_extractor.py`)에 이 케이스가 없습니다.
9. **`room_pause_sec` 기본값 불일치** — `VoteConfig` dataclass 기본 `0.5`(`vote_extractor.py:22`) vs YAML 로드 시 기본 `1.5`(`vote_extractor.py:33`).
10. **댓글 1개뿐인 투표에서 종료조건 무력화** — `_has_comment_seq_one()`(`chat_harvest.py:2353`)은 순번 `1`과 함께 `2~5` 중 하나가 있어야 인정합니다. 댓글이 정확히 1개뿐이면 이 조건은 영원히 False이고, "버튼 4회 연속 미발견" 조건에만 의존하게 됩니다.
11. **죽은 코드** — `chat_window.py`의 `find_chat_hwnd_fuzzy`와 `talkboard.py`의 `_panel_prefers_chat`에 `return` 이후 도달 불가능한 중복 코드 블록이 남아 있습니다. 실행에는 영향 없지만 유지보수 시 혼동 요소.
12. **로그 인코딩 불일치** — Windows 콘솔 코드페이지에 따라 한글 로그가 mojibake로 남는 사례(`open_tb_run.txt`)가 있어, 실제 실행 시에도 콘솔 출력이 깨질 수 있습니다(UTF-8 강제 필요 여부 확인).
13. ~~`vote_rpa.py`/`run.py` 경로의 로직 이원화~~ — 2026-07-06 `run.py`, `kakaotalk_rpa/vote_rpa.py` 삭제로 해결됨.

---

## 12. 의도적으로 하지 않는 것

| 항목 | 여부 |
|------|------|
| DB/서버 API 직접 조회 | ❌ (과거 EDB 복호화 방식 코드는 삭제됨) |
| `title_patterns` 없을 때 여러 투표 추출 | ❌ (항상 최근 1개) |
| 패턴에 안 맞는 투표 수집 | ❌ |
| 런타임 중 플랫폼(mac/win) 전환 | ❌ (`get_ax_module()`이 프로세스 생애주기 동안 고정) |

---

## 13. 실행

```bash
# 현재 메인 경로 — 전체 방
python extract_votes.py -o vote_urls.json

# 한 방만
python extract_votes.py --room "🌿블로그" -o vote_urls.json --dry-run

# Windows 단계별 검증
python scripts/win_step_probe.py --step 3 --room "방이름" --click
python scripts/win_step_confirm.py --step 3   # 검증 완료 후 lock 파일에 확정 기록
```

---

## 14. 변경 이력

| 날짜 | 내용 |
|------|------|
| 2026-07-04 | 초안: 방 목록 직접 읽기 + 투표 카드 1개 (Mac 기준) |
| 2026-07-04 | 방별 count / title_patterns, 톡게시판 경로(`talkboard`) 적용 |
| 2026-07-06 | **Windows 구현 반영**: 8단계 개발 프로토콜(`win_steps_lock.json`), 창 배치 규칙, 두 실행 경로(`extract_votes.py` vs `run.py`) 공존 명시, 알려진 이슈 목록 추가 |
| 2026-07-06 | 구형 경로 `run.py`/`kakaotalk_rpa/vote_rpa.py` 삭제(README 업데이트). 실행 중인 카카오톡에 라이브로 재현: **톡게시판 패널 내용이 Windows UIA/Win32/클립보드 어떤 방법으로도 읽히지 않는 구조적 한계**를 확인(0번 이슈) — 이것이 3~8단계가 계속 미확정으로 남아있던 근본 원인으로 보임. 투표 탭 클릭 좌표(`x_fraction=0.625`)가 실제 UI(왼쪽에 좁게 모인 탭)와 맞지 않는 것도 스크린샷으로 확인. |
| 2026-07-06 | **OCR 기반 화면 판독 도입**(`kakaotalk_rpa/platform/win/ocr.py`, `winocr`/`Pillow` 의존성 추가). `talkboard.py`의 `_panel_texts()`가 Win32/UIA로 내용을 못 읽을 때 OCR로 보충하도록 연결, 투표/공지 탭 클릭도 OCR 라벨 탐색 우선으로 변경. 라이브 검증으로 4단계(`screen='notice'` 판별) 최초 성공 확인. 5단계 진입 시 "채팅창 HWND 갱신 실패"(1번 이슈)를 재현했으나 같은 세션에서 카카오톡 프로세스 재시작도 관측되어 원인이 완전히 분리되지 않음 — 다음 조사 대상. |
