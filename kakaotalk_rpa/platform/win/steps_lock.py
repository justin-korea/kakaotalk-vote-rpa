"""Windows RPA 단계 확정(잠금) — 이전 단계 미확정 시 상위 단계 프로브 차단."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_LOCK = ROOT / "win_steps_lock.json"


def load_lock(path: Path = DEFAULT_LOCK) -> dict:
    if not path.exists():
        return {"version": 1, "confirmed": [], "steps": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_lock(data: dict, path: Path = DEFAULT_LOCK) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def confirmed_steps(path: Path = DEFAULT_LOCK) -> List[int]:
    data = load_lock(path)
    return sorted(int(x) for x in (data.get("confirmed") or []))


def is_step_confirmed(step: int, path: Path = DEFAULT_LOCK) -> bool:
    return step in confirmed_steps(path)


def max_confirmed_step(path: Path = DEFAULT_LOCK) -> int:
    steps = confirmed_steps(path)
    return steps[-1] if steps else 0


def confirm_step(step: int, path: Path = DEFAULT_LOCK) -> None:
    data = load_lock(path)
    confirmed = sorted(set(int(x) for x in (data.get("confirmed") or [])) | {step})
    data["confirmed"] = confirmed
    save_lock(data, path)


def unconfirm_from(step: int, path: Path = DEFAULT_LOCK) -> None:
    """step 이상 확정 해제 (하위 단계 재작업 시)."""
    data = load_lock(path)
    data["confirmed"] = [s for s in (data.get("confirmed") or []) if int(s) < step]
    save_lock(data, path)


def step_info(step: int, path: Path = DEFAULT_LOCK) -> Optional[dict]:
    data = load_lock(path)
    raw = (data.get("steps") or {}).get(str(step))
    return raw if isinstance(raw, dict) else None


def frozen_targets(step: int, path: Path = DEFAULT_LOCK) -> List[str]:
    info = step_info(step, path) or {}
    return list(info.get("frozen") or [])


def check_prerequisites(
    step: int,
    *,
    path: Path = DEFAULT_LOCK,
    force: bool = False,
) -> tuple[bool, str]:
    """
    step N 실행 전 N-1까지 확정됐는지 확인.
    Returns (ok, message).
    """
    if step <= 1 or force:
        return True, ""
    need = step - 1
    if is_step_confirmed(need, path):
        return True, ""
    confirmed = confirmed_steps(path)
    msg = (
        f"단계 {need}({(step_info(need, path) or {}).get('name', '')})이 "
        f"아직 확정되지 않았습니다.\n"
        f"  현재 확정: {confirmed or '(없음)'}\n"
        f"  1) python scripts/win_step_probe.py --step {need}\n"
        f"  2) python scripts/win_step_confirm.py --step {need}\n"
        f"  (긴급) --force 로 선행 확정 없이 실행"
    )
    return False, msg


def format_status(path: Path = DEFAULT_LOCK) -> str:
    data = load_lock(path)
    lines = ["Windows RPA 단계 확정 현황", ""]
    confirmed = set(confirmed_steps(path))
    for key in sorted((data.get("steps") or {}).keys(), key=lambda k: int(k)):
        info = data["steps"][key]
        n = int(key)
        mark = "✓" if n in confirmed else " "
        lines.append(f"  [{mark}] {n}. {info.get('name', '')}")
        if info.get("probe"):
            lines.append(f"      probe: {info['probe']}")
    lines.append("")
    lines.append(f"확정 목록: {sorted(confirmed) or '(없음)'}")
    lines.append("확정: python scripts/win_step_confirm.py --step N")
    lines.append("해제: python scripts/win_step_confirm.py --step N --unconfirm")
    return "\n".join(lines)
