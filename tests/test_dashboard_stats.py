"""대시보드 집계와 예약 시각."""

import unittest
from datetime import datetime

from kakaotalk_rpa.dashboard_stats import (
    count_my_urls,
    count_urls_by_blog,
    due_hour,
    format_extracted_at,
    latest_extracted_at,
    parse_blog_ids,
    room_rows,
    summarize_scan,
)


class BlogIdParseTest(unittest.TestCase):
    def test_splits_and_drops_duplicates(self):
        self.assertEqual(parse_blog_ids(" curationj, Other \ncurationj "), ["curationj", "Other"])


class CountMyUrlsTest(unittest.TestCase):
    def test_counts_only_my_blog_posts(self):
        urls = [
            "https://m.blog.naver.com/curationj/224400000001",
            "https://blog.naver.com/curationj/224400000001?photoView=0",
            "https://m.blog.naver.com/someone/224400000002",
            "https://m.blog.naver.com/myother/clip/17000001",
            "https://clip.naver.com/contents?seedMediaId=abc&serviceType=CLIP",
        ]
        self.assertEqual(count_my_urls(urls, ["curationj", "myother"]), 2)
        self.assertEqual(
            count_urls_by_blog(urls, ["curationj", "myother"]),
            {"curationj": 1, "myother": 1},
        )


class RoomRowsTest(unittest.TestCase):
    def test_matches_today_file_by_room_and_pattern(self):
        rooms = {
            "rooms": [
                {
                    "name": "1포",
                    "label": "1포방",
                    "seq": 1,
                    "votes": {"title_patterns": ["공감&투표"]},
                },
                {
                    "name": "달달",
                    "label": "달달",
                    "seq": 5,
                    "votes": {"title_patterns": ["공감1", "공감2"]},
                },
            ]
        }
        day = {
            "rooms": [
                {
                    "name": "1포",
                    "title_pattern": "공감&투표",
                    "urls": [
                        "https://m.blog.naver.com/mine/1",
                        "https://m.blog.naver.com/other/2",
                    ],
                },
                {
                    "name": "달달",
                    "title_pattern": "공감2",
                    "urls": ["https://m.blog.naver.com/mine/3"],
                },
            ]
        }
        rows = room_rows(rooms, day, ["mine"])
        by_id = {row["vote_id"]: row for row in rows}
        self.assertEqual(by_id[11]["extracted"], 2)
        self.assertEqual(by_id[11]["mine"], 1)
        self.assertEqual(by_id[51]["extracted"], 0)
        self.assertEqual(by_id[52]["extracted"], 1)
        self.assertEqual(by_id[52]["mine"], 1)
        self.assertIn("공감2", by_id[52]["label"])


class ServerScanTest(unittest.TestCase):
    def test_server_counts_replace_local_file(self):
        rooms = {
            "rooms": [
                {
                    "name": "1포",
                    "label": "1포방",
                    "seq": 1,
                    "votes": {"title_patterns": ["공감&투표"], "room_ids": [4]},
                }
            ]
        }
        day = {
            "rooms": [
                {
                    "name": "1포",
                    "title_pattern": "공감&투표",
                    "urls": ["https://m.blog.naver.com/other/1"],
                }
            ]
        }
        scan = summarize_scan(
            {
                "admin_ids": ["mine", "todayroi"],
                "last_scanned_at": "2026-12-01 11:40:12",
                "entries": [
                    {"url": "https://m.blog.naver.com/mine/9", "author_id": "mine"},
                    {"url": "https://m.blog.naver.com/other/8", "author_id": "other"},
                    {"url": "https://m.blog.naver.com/todayroi/7", "author_id": "todayroi"},
                    {"url": "https://m.blog.naver.com/mine/9", "author_id": "mine"},
                ],
            },
            ["mine"],
        )
        times = {("1포", "공감&투표"): "2026-12-01T09:01:00"}
        rows = room_rows(rooms, day, [], scans={4: scan}, times=times)
        self.assertEqual(rows[0]["extracted"], 3)
        self.assertEqual(rows[0]["mine"], 1)
        self.assertEqual(rows[0]["by_blog"], {"mine": 1})
        both = summarize_scan(
            {
                "entries": [
                    {"url": "https://m.blog.naver.com/mine/9", "author_id": "mine"},
                    {"url": "https://m.blog.naver.com/todayroi/7", "author_id": "todayroi"},
                ],
            },
            ["mine", "todayroi"],
        )
        self.assertEqual(both["by_blog"], {"mine": 1, "todayroi": 1})
        self.assertEqual(both["mine"], 2)
        self.assertEqual(rows[0]["extracted_at"], "12-01 11:40")
        self.assertEqual(latest_extracted_at(rows), "12-01 11:40")
        self.assertEqual(format_extracted_at(""), "")

    def test_scan_without_time_keeps_local_time(self):
        # 서버 get_saved_scan_input 에 last_scanned_at 이 없을 때
        rooms = {
            "rooms": [
                {"name": "1포", "seq": 1, "votes": {"title_patterns": ["공감&투표"], "room_ids": [4]}}
            ]
        }
        scan = summarize_scan({"entries": [{"url": "https://m.blog.naver.com/a/1"}]}, [])
        times = {("1포", "공감&투표"): "2026-12-04T12:10:00"}
        rows = room_rows(rooms, {}, [], scans={4: scan}, times=times)
        self.assertEqual(rows[0]["extracted"], 1)
        self.assertEqual(rows[0]["extracted_at"], "12-04 12:10")


class DueHourTest(unittest.TestCase):
    def test_fires_checked_hour_once(self):
        now = datetime(2026, 12, 1, 13, 5)
        self.assertEqual(due_hour(now, [9, 13], []), 13)
        self.assertIsNone(due_hour(now, [9, 13], [13]))
        self.assertIsNone(due_hour(now, [9], []))
        self.assertIsNone(due_hour(datetime(2026, 12, 1, 8, 0), [9], []))


if __name__ == "__main__":
    unittest.main()
