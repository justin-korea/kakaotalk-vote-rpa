#!/usr/bin/env python3
"""배포용 config.yaml 생성 — admin_id만 치환."""

from __future__ import annotations

import re
import sys
from pathlib import Path


def read_template_admin_id(template_path: Path = Path("config.yaml")) -> str:
    """config.yaml 템플릿의 admin_id 값(빈 문자열 가능)."""
    if not template_path.exists():
        return ""
    m = re.search(
        r'^admin_id:\s*"([^"]*)"',
        template_path.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    return m.group(1).strip() if m else ""


def build_config(admin_id: str, template_path: Path, out_path: Path) -> None:
    if not template_path.exists():
        raise FileNotFoundError(f"template not found: {template_path}")
    text = template_path.read_text(encoding="utf-8")
    if not re.search(r"^admin_id:\s*\"", text, re.MULTILINE):
        raise ValueError("config.yaml template must contain admin_id: \"...\"")
    text = re.sub(
        r'^admin_id:\s*"[^"]*"',
        f'admin_id: "{admin_id}"',
        text,
        count=1,
        flags=re.MULTILINE,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print("사용법: python build_config.py <admin_id> <출력경로>", file=sys.stderr)
        return 1
    build_config(args[0], Path("config.yaml"), Path(args[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
