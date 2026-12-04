"""추출용 브라우저는 사용자가 쓰는 Chrome·Edge 프로필에 붙지 않는다."""

import unittest

from kakaotalk_rpa.platform.win import link_resolver


class DedicatedBrowserCommandTest(unittest.TestCase):
    def test_new_window_uses_separate_profile(self):
        args = link_resolver.browser_launch_command(
            r"C:\chrome.exe", "about:blank", new_window=True
        )
        data_dir = next(arg.split("=", 1)[1] for arg in args if arg.startswith("--user-data-dir="))
        self.assertIn("KakaoVoteExtractor", data_dir)
        self.assertNotIn("Google\\Chrome\\User Data", data_dir)
        self.assertIn("--new-window", args)
        self.assertEqual(args[-1], "about:blank")

    def test_follow_up_url_stays_in_the_same_window(self):
        args = link_resolver.browser_launch_command(
            r"C:\chrome.exe", "https://naver.me/abc", new_window=False
        )
        self.assertTrue(any(arg.startswith("--user-data-dir=") for arg in args))
        self.assertNotIn("--new-window", args)
        self.assertEqual(args[-1], "https://naver.me/abc")


if __name__ == "__main__":
    unittest.main()
