"""자동 모드 시작 전 — 열려 있는 대화창 확인."""

import unittest
from unittest.mock import patch

import extract_votes as ev


class ConfirmChatWindowsClosedTest(unittest.TestCase):
    def test_no_open_windows_passes_without_prompt(self):
        with patch.object(ev, "_open_chat_window_titles", return_value=[]), \
             patch("builtins.input") as ask:
            self.assertTrue(ev.confirm_chat_windows_closed())
        ask.assert_not_called()

    def test_waits_until_user_closes_them(self):
        states = [["제주항공"], ["제주항공"], []]
        with patch.object(ev, "_open_chat_window_titles", side_effect=lambda: states.pop(0)), \
             patch("builtins.input", return_value="") as ask:
            self.assertTrue(ev.confirm_chat_windows_closed())
        self.assertEqual(ask.call_count, 2)

    def test_gives_up_when_still_open(self):
        with patch.object(ev, "_open_chat_window_titles", return_value=["제주항공"]), \
             patch("builtins.input", return_value=""):
            self.assertFalse(ev.confirm_chat_windows_closed(max_rounds=2))

    def test_no_console_input_available(self):
        with patch.object(ev, "_open_chat_window_titles", return_value=["제주항공"]), \
             patch("builtins.input", side_effect=EOFError):
            self.assertFalse(ev.confirm_chat_windows_closed())


if __name__ == "__main__":
    unittest.main()
