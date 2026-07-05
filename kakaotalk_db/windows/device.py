"""Windows 기기 정보(UUID, 디스크 모델/시리얼) 수집."""

from __future__ import annotations

import platform
import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class DeviceInfo:
    uuid: str
    model_name: str
    serial_number: str


def _wmic(query: str) -> str:
    proc = subprocess.run(
        ["wmic", *query.split()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if len(lines) >= 2:
        return lines[1]
    return ""


def read_device_info_windows() -> DeviceInfo:
    if platform.system() != "Windows":
        raise RuntimeError("기기 정보 자동 수집은 Windows에서만 가능합니다.")

    uuid = _wmic("csproduct get uuid")
    model = _wmic("diskdrive get model")
    serial = _wmic("diskdrive get serialnumber")

    if not uuid:
        raise RuntimeError("Mainboard UUID를 읽지 못했습니다.")
    if not model:
        model = "UNKNOWN"
    if not serial:
        serial = "UNKNOWN"

    return DeviceInfo(uuid=uuid, model_name=model, serial_number=serial)


def load_device_info(
    *,
    uuid: Optional[str] = None,
    model_name: Optional[str] = None,
    serial_number: Optional[str] = None,
) -> DeviceInfo:
    if uuid and model_name and serial_number:
        return DeviceInfo(uuid=uuid, model_name=model_name, serial_number=serial_number)
    return read_device_info_windows()
