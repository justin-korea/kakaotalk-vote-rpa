"""generate_rpa_bats.py bat 파일 생성 테스트."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from generate_rpa_bats import _remove_old_rpa_bats, write_rpa_bats


class GenerateRpaBatsTest(unittest.TestCase):
    def test_write_and_replace_bats(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_rpa_bats(out, [11, 52])
            self.assertTrue((out / "rpa11.bat").exists())
            self.assertTrue((out / "rpa52.bat").exists())
            text = (out / "rpa52.bat").read_text(encoding="ascii")
            self.assertIn('"KakaoVoteExtractor.exe" 52 --manual', text)
            _remove_old_rpa_bats(out)
            write_rpa_bats(out, [11])
            self.assertTrue((out / "rpa11.bat").exists())
            self.assertFalse((out / "rpa52.bat").exists())


if __name__ == "__main__":
    unittest.main()
