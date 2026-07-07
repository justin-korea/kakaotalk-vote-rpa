# 카카오톡 투표 댓글 URL 추출

Accessibility API (RPA) 방식으로 카카오톡 메시지에서 URL을 추출합니다.

- **Windows**: UI Automation + Win32 API
- **macOS**: Accessibility Framework (AX)

## 설치 및 실행

### macOS
```bash
pip install -r requirements-mac.txt
python ax_inspect.py        # 요소 정보 확인
python extract_votes.py -o vote_urls.json
```

### Windows
```bash
pip install -r requirements-win.txt
python ax_inspect.py        # 요소 정보 확인
python extract_votes.py -o vote_urls.json
```

설정 가이드: [docs/windows/RPA.md](docs/windows/RPA.md)

## 프로젝트 구조

```
KakaoTalk-Vote-RPA/
├── extract_votes.py          # RPA 실행 (macOS/Windows)
├── ax_inspect.py             # 요소 정보 확인
├── config.yaml               # RPA 설정
├── requirements.txt          # 공통
├── requirements-mac.txt      # pyobjc (macOS)
├── requirements-win.txt      # pywin32, uiautomation (Windows)
├── kakaotalk_rpa/
│   ├── platform/
│   │   ├── base.py           # 공통 타입/인터페이스
│   │   ├── loader.py         # OS별 플랫폼 로더
│   │   ├── mac/
│   │   │   └── ax.py         # macOS Accessibility Framework
│   │   └── win/
│   │       ├── ax.py         # Windows UI Automation
│   │       ├── chat_window.py # 채팅창 탐색/포커스
│   │       ├── layout.py      # 보정 좌표 관리
│   │       ├── talkboard.py   # 톡게시판 UI 감지
│   │       └── win32_ui.py    # Win32 API (채팅탭, 필터)
│   ├── ax.py                 # 플랫폼 호환성 re-export
│   ├── chat_harvest.py       # 톡게시판·투표·URL 수집
│   ├── room_finder.py        # 채팅방 검색
│   ├── room_registry.py      # rooms.json 관리
│   ├── search.py             # Ctrl+F 검색
│   ├── url_extractor.py      # URL 추출 정규식
│   ├── vote_extractor.py     # 투표 정보 추출
│   └── ax.py                 # 호환성 래퍼
├── docs/
│   ├── 기획서_투표URL추출.md
│   └── windows/
│       └── RPA.md            # Windows RPA 상세 가이드
└── scripts/                  # 개발 테스트 스크립트
    ├── probe_*.py            # UI 요소 탐색
    ├── test_*.py             # 유닛 테스트
    └── win_*.py              # Windows 보정 스크립트
```
