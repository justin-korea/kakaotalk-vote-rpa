"""Windows 카카오톡 EvaSQLite / EDB 복호화."""

from __future__ import annotations

import base64
import hashlib
from typing import Iterable, List, Optional, Sequence, Tuple

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

SQLITE_MAGIC = b"SQLite format 3\x00"
PAGE_SIZE = 4096

# decDB.py / 레지스트리 Tcpip\Parameters\Interfaces 하위 키 목록
DEFAULT_DEVICE_KEYS: Sequence[str] = (
    "1070fe58019a4d488a6ce02d9286aabb",
    "4a8c14e149954920b2ca88ea23f6f029",
    "60f533f580aa4a668f8a4a03fbaab3a5",
    "80714702d5cc49deb65ff5ff0ab048ac",
    "97b83a40292f4f54a2204b5cec7da166",
    "aa85c9df01f34ad6a909a6870ab80312",
    "b04f14d2ae334dcba785d40b51f70cf7",
    "b9c307637fbd4fd78e81aaa5e90e4fd6",
    "bf60d3f1089c4c6f829076e4c68617de",
    "c37150d489e147889dd2caa2dacde7c7",
    "c4def0e5d3ee4e8aadf9df1ba48a4f5a",
    "ce35ab8752b811eaa0ef806e6f6e6963",
    "d82c75b5c999406fa2235103ab900a07",
    "dec8c9b560b7474fb4f00ea7f7737764",
    "e15caf15e5c94e538804c755151840bc",
)

PRAGMA_AES_KEY = bytes.fromhex("1070fe58019a4d488a6ce02d9286aabb")


def eva_key_iv(passphrase: str) -> Tuple[bytes, bytes]:
    """EvaSQLite Passphrase -> AES key/iv (MD5 체인)."""
    material = passphrase
    while len(material) < 512:
        material += material
    material = material[:512]
    key = hashlib.md5(material.encode()).digest()
    iv = hashlib.md5(base64.b64encode(key)).digest()
    return key, iv


def generate_pragma(
    uuid: str,
    model_name: str,
    serial_number: str,
    *,
    device_key: bytes = PRAGMA_AES_KEY,
) -> str:
    """Pragma 문자열 생성 (Base64(SHA512(AES(uuid|model|serial))))."""
    payload = f"{uuid}|{model_name}|{serial_number}"
    iv = bytes(16)
    cipher = AES.new(device_key, AES.MODE_CBC, iv)
    encrypted = cipher.encrypt(pad(payload.encode(), AES.block_size))
    hashed = hashlib.sha512(encrypted).digest()
    return base64.b64encode(hashed).decode()


def chatlogs_key_iv(pragma: str, user_id: str) -> Tuple[bytes, bytes]:
    """chatLogs_*.edb (Type 1) key/iv — pragma + userId."""
    material = f"{pragma}{user_id}"
    while len(material) < 512:
        material += material
    material = material[:512]
    key = hashlib.md5(material.encode()).digest()
    iv = hashlib.md5(base64.b64encode(key)).digest()
    return key, iv


def decrypt_pages(encrypted: bytes, key: bytes, iv: bytes) -> bytes:
    """EDB 파일을 4096바이트 페이지 단위 AES-CBC 복호화."""
    out = bytearray()
    for offset in range(0, len(encrypted), PAGE_SIZE):
        chunk = encrypted[offset : offset + PAGE_SIZE]
        if len(chunk) < PAGE_SIZE:
            break
        cipher = AES.new(key, AES.MODE_CBC, iv)
        out.extend(cipher.decrypt(chunk))
    return bytes(out)


def is_sqlite(data: bytes) -> bool:
    return data.startswith(SQLITE_MAGIC)


def decrypt_edb_with_passphrase(path: str, passphrase: str) -> bytes:
    with open(path, "rb") as f:
        raw = f.read()
    key, iv = eva_key_iv(passphrase)
    return decrypt_pages(raw, key, iv)


def decrypt_chatlogs_edb(path: str, pragma: str, user_id: str) -> bytes:
    with open(path, "rb") as f:
        raw = f.read()
    key, iv = chatlogs_key_iv(pragma, user_id)
    return decrypt_pages(raw, key, iv)


def try_decrypt_chatlogs(
    path: str,
    pragma: str,
    user_id: str,
) -> Optional[bytes]:
    data = decrypt_chatlogs_edb(path, pragma, user_id)
    return data if is_sqlite(data) else None


def generate_pragmas(
    uuid: str,
    model_name: str,
    serial_number: str,
    device_keys: Iterable[bytes] = None,
) -> List[str]:
    keys = device_keys or [bytes.fromhex(k) for k in DEFAULT_DEVICE_KEYS]
    seen = set()
    pragmas: List[str] = []
    for dk in keys:
        p = generate_pragma(uuid, model_name, serial_number, device_key=dk)
        if p not in seen:
            seen.add(p)
            pragmas.append(p)
    return pragmas
