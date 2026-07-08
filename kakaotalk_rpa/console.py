"""엔트리포인트 공통 — Windows 콘솔 코드페이지와 무관하게 UTF-8 출력 보장.

시간 분석용 로그 유틸(`trace`, `elapsed_sec`)도 여기 둔다 — chat_harvest.py와
platform/win/* 양쪽에서 순환 임포트 없이 같이 쓸 수 있는 공용 모듈이라서다.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime

# 프로세스 시작 시각 기준 — 여러 함수·모듈에 걸쳐 찍히는 로그를 하나의
# 타임라인으로 비교할 수 있게, 각 StepLog/함수마다 새로 재는 게 아니라
# 이 값 하나만 기준으로 삼는다(2026-07-06 사용자 요청: 중간 동작에도 로그를
# 남기고 시간도 남겨서 병목을 분석할 수 있게 해달라).
_T0 = time.monotonic()


def elapsed_sec() -> float:
    """프로세스(정확히는 이 모듈이 처음 로드된 시각) 시작 후 경과 초."""
    return time.monotonic() - _T0


def trace(msg: str) -> None:
    """
    시간 분석 전용 상세 로그 — 구조화된 단계 로그(StepLog)보다 더 잘게,
    재시도·대기 한 번 한 번처럼 "중간 동작"을 남길 때 쓴다.

    형식: [추적 HH:MM:SS.mmm +12.345s] message
    - HH:MM:SS.mmm: 벽시계 시각(다른 도구의 타임스탬프와 대조하기 쉽게)
    - +12.345s: 프로세스 시작 후 경과 초(다른 로그 줄과의 시간차 계산용)
    """
    now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    print(f"[추적 {now} +{elapsed_sec():7.3f}s] {msg}", flush=True)


def ensure_utf8_stdout() -> None:
    """sys.stdout/stderr가 UTF-8이 아니면 UTF-8 TextIOWrapper로 교체."""
    import io

    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name)
        encoding = getattr(stream, "encoding", None)
        if encoding and encoding.lower() == "utf-8":
            continue
        buffer = getattr(stream, "buffer", None)
        if buffer is None:
            continue
        setattr(sys, stream_name, io.TextIOWrapper(buffer, encoding="utf-8", errors="replace"))
