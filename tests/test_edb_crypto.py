"""EDB 복호화 단위 테스트 (오프라인)."""

import base64
import hashlib
import unittest

from kakaotalk_db.windows.crypto import (
    SQLITE_MAGIC,
    chatlogs_key_iv,
    decrypt_pages,
    eva_key_iv,
    generate_pragma,
    is_sqlite,
)


class CryptoTest(unittest.TestCase):
    def test_eva_key_iv_deterministic(self):
        k1, i1 = eva_key_iv("SIMON_IS_FREE")
        k2, i2 = eva_key_iv("SIMON_IS_FREE")
        self.assertEqual(k1, k2)
        self.assertEqual(i1, i2)
        self.assertEqual(len(k1), 16)
        self.assertEqual(len(i1), 16)

    def test_chatlogs_key_iv(self):
        key, iv = chatlogs_key_iv("testpragma", "12345")
        self.assertEqual(len(key), 16)
        self.assertEqual(len(iv), 16)

    def test_generate_pragma(self):
        p = generate_pragma("uuid", "model", "serial")
        self.assertTrue(len(p) > 20)
        # base64
        base64.b64decode(p)

    def test_roundtrip_encrypt_decrypt_pages(self):
        # SQLite 헤더가 있는 가짜 DB로 페이지 암호화/복호화
        plain = SQLITE_MAGIC + b"x" * (4096 - len(SQLITE_MAGIC))
        key, iv = chatlogs_key_iv("pragma", "99")
        from Crypto.Cipher import AES

        cipher = AES.new(key, AES.MODE_CBC, iv)
        enc = cipher.encrypt(plain)
        dec = decrypt_pages(enc, key, iv)
        self.assertTrue(is_sqlite(dec))


if __name__ == "__main__":
    unittest.main()
