"""naver.me 다단계 리다이렉트 대기 로직 테스트."""

import unittest
from unittest.mock import patch

from kakaotalk_rpa.platform.win import link_resolver


class TransientRedirectTest(unittest.TestCase):
    def test_is_transient_redirect(self):
        self.assertTrue(link_resolver._is_transient_redirect("https://naver.me/FZo67OQz"))
        self.assertTrue(
            link_resolver._is_transient_redirect("https://m.site.naver.com/abc")
        )
        self.assertFalse(
            link_resolver._is_transient_redirect(
                "https://blog.naver.com/user/223456789012"
            )
        )

    @patch("kakaotalk_rpa.platform.win.link_resolver._close_current_tab")
    @patch("kakaotalk_rpa.platform.win.link_resolver.read_address_bar")
    def test_waits_through_transient_chain(self, read_bar, _close_tab):
        """naver.me → m.site → blog 순으로 바뀔 때 중간 주소에서 조기 종료하지 않는다."""
        sequence = [
            "about:blank",
            "https://naver.me/FZo67OQz",
            "https://naver.me/FZo67OQz",
            "https://m.site.naver.com/x",
            "https://m.site.naver.com/x",
            "https://blog.naver.com/user/223456789012",
            "https://blog.naver.com/user/223456789012",
            "https://blog.naver.com/user/223456789012",
        ]
        state = {"i": 0}

        def _read(_hwnd: int):
            i = min(state["i"], len(sequence) - 1)
            state["i"] += 1
            return sequence[i]

        read_bar.side_effect = _read
        result = link_resolver.click_link_and_resolve_url(
            (100.0, 200.0),
            12345,
            click_fn=lambda _x, _y: None,
            timeout=12.0,
            settle_sec=0.01,
            close_tab_after=False,
            expect_transient_redirect=True,
        )
        self.assertEqual(result, "https://blog.naver.com/user/223456789012")


if __name__ == "__main__":
    unittest.main()
