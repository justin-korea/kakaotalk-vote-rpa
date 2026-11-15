"""naverblog_api._admin_id()의 우선순위(환경변수 > config.yaml > 빈 값) 테스트."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kakaotalk_rpa.naverblog_api import _admin_id


class AdminIdTest(unittest.TestCase):
    def _run_in_dir(self, tmp: str, config_text: str | None) -> str:
        cwd = os.getcwd()
        os.chdir(tmp)
        try:
            if config_text is not None:
                Path("config.yaml").write_text(config_text, encoding="utf-8")
            return _admin_id()
        finally:
            os.chdir(cwd)

    def test_env_var_wins_over_config(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"GAM_ADMIN_ID": "from_env"}):
                result = self._run_in_dir(tmp, "admin_id: from_config\n")
        self.assertEqual(result, "from_env")

    def test_falls_back_to_config_yaml(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GAM_ADMIN_ID", None)
                result = self._run_in_dir(tmp, "admin_id: from_config\n")
        self.assertEqual(result, "from_config")

    def test_empty_when_neither_set(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GAM_ADMIN_ID", None)
                result = self._run_in_dir(tmp, "app_name: KakaoTalk\n")
        self.assertEqual(result, "")

    def test_empty_when_config_missing(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GAM_ADMIN_ID", None)
                result = self._run_in_dir(tmp, None)
        self.assertEqual(result, "")


if __name__ == "__main__":
    unittest.main()
