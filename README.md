# 카카오톡 투표 댓글 URL 추출

Windows **EDB 복호화**(권장) 또는 macOS Accessibility RPA 방식으로 카카오톡 메시지에서 URL을 추출합니다.

## 방식 비교

| 방식 | 플랫폼 | 장점 | 단점 |
|------|--------|------|------|
| **EDB / DB** (`db_run.py`) | **Windows** | 마우스 불필요, 여러 방 일괄 처리 | EvaSQLite 복호화 필요, PC에 동기화된 메시지만 |
| RPA (`run.py`) | macOS | UI 그대로 제어 | 불안정, 손쉬운 사용 권한 |
| Mac SQLCipher | macOS | 로컬 DB 직접 읽기 | 키 유도 복잡, 캐시 메시지 적음 ([kakaocli](https://github.com/silver-flight-group/kakaocli) 참고) |

---

## Windows EDB 방식 (권장)

카카오톡 Windows는 채팅별 `chatLogs_{chatId}.edb` 파일에 메시지를 **EvaSQLite(AES-128-CBC, 4096B 페이지)** 로 암호화해 저장합니다.

```
%LocalAppData%\Kakao\KakaoTalk\users\{userDir}\
  chat_data\chatLogs_{chatId}.edb   ← 채팅 메시지
  chatListInfo.edb                  ← 채팅방 목록/이름
  ActionLogDB.edb                   ← userId (Passphrase: SIMON_IS_FREE)
```

### 설치 (Windows)

```bash
pip install -r requirements.txt
```

### 설정 (`config.db.yaml`)

```yaml
platform: windows
# user_dir: "해시디렉터리명"   # 계정 여러 개일 때
# user_id: "123456789"        # 자동 탐색 실패 시

device:                        # 자동 수집 실패 시 수동
  uuid: ""
  model_name: ""
  serial_number: ""

room_name_contains: "네이버클립"
vote_title_contains: "7월 4일"
```

### 실행

```bash
# 채팅방 목록
python db_run.py list-rooms

# 특정 방 + 투표 키워드로 URL 추출
python db_run.py extract-urls --room "네이버클립" --vote "7월 4일"

python db_run.py extract-urls --room "네이버클립" --vote "참여 1 공감" -o result.json
```

### 복호화 흐름

```
1. 기기 정보(UUID, 디스크 모델/시리얼) → Pragma 생성
2. ActionLogDB.edb → userId 획득
3. Pragma + userId → chatLogs_*.edb 복호화
4. chatListInfo.edb → 방 이름 → chatId 매칭
5. chatLogs.message / attachment 에서 URL 추출
```

### 주의

- **본인 PC·본인 계정** 데이터만 사용하세요.
- PC에 열어본 적 없는 오래된 메시지는 DB에 없을 수 있습니다.
- 카카오톡 25.7.2+ 일부 DB는 SQLCipher 등 다른 암호화를 쓸 수 있습니다.

---

## 1단계: 방 검색 진입 (`rooms.json`)

`rooms.json`에 방 이름을 등록합니다. `chat_id`가 없으면 **상단 검색**으로 진입하고, 성공 시 `window_title`·`verified`를 저장합니다.

```bash
python open_rooms.py --list
python open_rooms.py
```

등록 예 (`rooms.json`):

```json
{
  "name": "🌿블로그, 클립 1포방🌿",
  "search_query": "🌿블로그, 클립 1포방🌿",
  "chat_id": null,
  "window_title": null,
  "verified": false
}
```

`chat_id`가 확인되면 JSON에 저장 후, 이후 검색 없이 직접 참조할 수 있습니다 (2단계 이후).

## macOS RPA 방식

```bash
pip install -r requirements-mac.txt
python ax_inspect.py
python extract_votes.py -o vote_urls.json
```

`config.yaml` — Accessibility API 기반.

## Windows RPA 방식 (구현 중)

```bash
pip install -r requirements-win.txt
# UI 트리 매핑 후
python extract_votes.py -o vote_urls.json
```

가이드: [docs/windows/RPA.md](docs/windows/RPA.md)

---

## 프로젝트 구조

```
KakaoTalk/
├── db_run.py                 # Windows EDB CLI
├── extract_votes.py          # 투표 URL 추출 (mac/win RPA)
├── config.db.yaml            # EDB 설정
├── requirements.txt          # 공통
├── requirements-mac.txt      # pyobjc (macOS RPA)
├── requirements-win.txt      # pywin32 (Windows RPA)
├── kakaotalk_db/windows/     # EDB 복호화·조회
└── kakaotalk_rpa/
    ├── platform/
    │   ├── base.py           # 공통 타입
    │   ├── loader.py         # OS → mac|win
    │   ├── mac/ax.py         # macOS AX (완료)
    │   └── win/ax.py         # Windows UIA (스켈레톤)
    ├── ax.py                 # 호환 re-export
    ├── chat_harvest.py       # 톡게시판·투표·URL (공통)
    ├── room_finder.py
    └── vote_extractor.py
```
