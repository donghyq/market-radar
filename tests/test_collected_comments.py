import io
import json
import pathlib
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from functools import partial
from unittest.mock import patch
from urllib.error import HTTPError


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import radar_cli
import scale_collector
from collectors.product_feedback import collect_feedback
from discovery_scanner import scan_broad_appstore
from export_dashboard import export_all
from evidence.user_comments import archive_comments, load_comments, restore_comments, sample_daily_reviews, sample_public_reviews


class CollectedCommentsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = pathlib.Path(directory.name)
        self.conn = radar_cli.get_conn(self.root / "radar.db")
        self.addCleanup(self.conn.close)
        radar_cli.init_db(self.conn)
        self.published = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(microsecond=0)

    def appstore_responses(self):
        app = {
            "trackId": 123, "trackName": "样本应用", "userRatingCount": 200,
            "averageUserRating": 3.5, "description": "用于验证评论与应用的样本。",
            "releaseDate": "2024-01-01T00:00:00Z",
        }
        review = {
            "id": {"label": "apple-review-1"}, "title": {"label": "扣费问题"},
            "content": {"label": "样本评价原文，购买会员后依然无法使用导出功能。"},
            "im:rating": {"label": "2"}, "updated": {"label": self.published.isoformat()},
            "author": {"name": {"label": "公开昵称"}},
        }

        def responses(request, **_kwargs):
            if "customerreviews" in request.full_url:
                data = {"feed": {"entry": [review, {**review, "id": {"label": "apple-review-2"}}]}}
            else:
                data = {"results": [app]}
            return io.BytesIO(json.dumps(data).encode())

        return app, responses

    def test_daily_appstore_separates_app_reviews_and_public_output(self):
        app, responses = self.appstore_responses()
        with patch("radar_cli.urllib.request.urlopen", side_effect=responses):
            self.assertEqual(radar_cli.collect_appstore(self.conn, [("测试", "测试")]), 1)
            app["trackName"] = "样本应用改名"
            self.assertEqual(radar_cli.collect_appstore(self.conn, [("测试", "测试")]), 0)
        signals = self.conn.execute("SELECT * FROM raw_signals").fetchall()
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["title"], "样本应用")
        self.assertEqual(signals[0]["source_published_at"], "2024-01-01T00:00:00+00:00")
        comments = load_comments(self.conn)
        self.assertEqual([row["comment_id"] for row in comments], ["apple-review-1", "apple-review-2"])
        for comment in comments:
            self.assertEqual(comment["parent_url"], signals[0]["source_url"])
            self.assertEqual(comment["commented_at"], self.published.isoformat())
            self.assertEqual(comment["source_metric"], "2 星")

        archive_comments(self.conn, self.root)
        restored = radar_cli.get_conn(self.root / "restored.db")
        self.addCleanup(restored.close)
        radar_cli.init_db(restored)
        restore_comments(restored, self.root)
        self.assertEqual(load_comments(restored), comments)
        public = export_all(self.conn, self.root)
        local = export_all(self.conn, self.root, with_comments=True)
        self.assertNotIn("样本评价原文", public.read_text(encoding="utf-8"))
        self.assertIn("样本评价原文", local.read_text(encoding="utf-8"))

    def test_scale_appstore_uses_same_review_ids_as_daily_collection(self):
        _, responses = self.appstore_responses()
        with (
            patch("discovery_scanner.consumer_queries", return_value={"appstore": [("测试", "测试")]}),
            patch("radar_cli.urllib.request.urlopen", side_effect=responses),
        ):
            self.assertEqual(scale_collector.scan_broad_appstore(self.conn), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM raw_signals").fetchone()[0], 1)
        self.assertEqual([row["comment_id"] for row in load_comments(self.conn)], ["apple-review-1", "apple-review-2"])

    def test_public_appstore_includes_old_high_ratings_and_unrated_products(self):
        favorite = {
            "id": {"label": "5-star-review"}, "im:rating": {"label": "5"},
            "content": {"label": "Paint colors are useful"},
            "updated": {"label": "2020-01-02T03:04:05+00:00"},
        }
        apps = [
            {"trackId": 51, "trackName": "旅行相册", "userRatingCount": 2},
            {"trackId": 52, "trackName": "手工图案", "userRatingCount": 0},
        ]

        def responses(request, **_kwargs):
            if "customerreviews" not in request.full_url:
                data = {"results": apps}
            else:
                data = {"feed": {"entry": [favorite] if "/id=51/" in request.full_url else []}}
            return io.BytesIO(json.dumps(data).encode())

        with patch("radar_cli.urllib.request.urlopen", side_effect=responses):
            self.assertEqual(radar_cli.collect_appstore(self.conn, [("消费级虚拟产品", "生活")]), 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM raw_signals").fetchone()[0], 2)
        comment, = load_comments(self.conn)
        self.assertEqual(comment["source_metric"], "5 星")
        self.assertEqual(comment["commented_at"], "2020-01-02T03:04:05+00:00")

    def test_review_sampling_spans_ratings_and_dates_with_unique_ids(self):
        records = [
            {"comment_id": str(index), "source_metric": f"{rating} 星", "commented_at": f"2026-09-{day:02d}"}
            for index, (rating, day) in enumerate((rating, day) for rating in range(1, 6) for day in range(1, 11))
        ]
        selected = sample_public_reviews(records + records[:1], 10)
        self.assertEqual(len({row["comment_id"] for row in selected}), 10)
        self.assertEqual({row["source_metric"] for row in selected}, {f"{rating} 星" for rating in range(1, 6)})
        self.assertIn(records[0], selected)
        self.assertIn(records[-1], selected)

    def test_daily_discovery_uses_one_page_and_caps_reviews_to_two_source_days(self):
        today = date(2026, 11, 28)
        _, original_responses = self.appstore_responses()
        dates = ["2026-11-26T15:59:00+00:00", "2026-11-28T16:00:00+00:00"] + [
            "2026-11-26T16:00:00+00:00", "2026-11-28T15:59:00+00:00",
        ] * 25
        pages = []

        def responses(request, **kwargs):
            response = original_responses(request, **kwargs)
            if "customerreviews" not in request.full_url:
                return response
            pages.append(request.full_url)
            review = json.load(response)["feed"]["entry"][0]
            entries = [{**review, "id": {"label": str(index)}, "updated": {"label": timestamp},
                        "content": {"label": f"Distinct review sample {index}"}}
                       for index, timestamp in enumerate(dates)]
            return io.BytesIO(json.dumps({"feed": {"entry": entries}}).encode())

        with (
            patch("discovery_scanner.consumer_queries", return_value={"appstore": [("测试", "测试")]}),
            patch("radar_cli.urllib.request.urlopen", side_effect=responses),
        ):
            scan_broad_appstore(self.conn, review_sample=partial(sample_daily_reviews, as_of=today))
        self.assertEqual(len(pages), 1)
        self.assertIn("/page=1/", pages[0])
        reviews = load_comments(self.conn)
        self.assertEqual(len(reviews), 12)
        self.assertTrue(all(int(row["comment_id"]) >= 2 for row in reviews))

    def test_app_catalog_keeps_listings_after_review_rate_limit(self):
        apps = [dict(trackId=ident, trackName=f"样本 {ident}", userRatingCount=count)
                for ident, count in ((201, 0), (202, 500), (203, 10000))]
        requested = []

        def fetch_reviews(app_id):
            requested.append(app_id)
            raise HTTPError("https://itunes.apple.com/", 429, "Too Many Requests", None, None)

        with patch("radar_cli.urllib.request.urlopen", return_value=io.BytesIO(json.dumps({"results": apps}).encode())):
            self.assertEqual(radar_cli.collect_appstore(self.conn, [("测试", "测试")],
                                                       fetch_reviews=fetch_reviews, exclude_reviews={"201"}), 3)
        self.assertEqual(requested, ["202"])
        self.assertEqual(load_comments(self.conn), [])

    def test_daily_registered_reviews_keep_the_cohort_and_separate_missing_from_quiet(self):
        today = date(2026, 11, 28)
        products = [dict(id=f"app-{i}", app_id=i, name=f"样本 {i}", company="甲公司") for i in range(201, 206)]
        rules = dict(products=products, review_window_pages=2, reviews_per_product=30)

        def catalog(product):
            if product["app_id"] == 205:
                raise OSError("catalog unavailable")
            return dict(trackId=product["app_id"], trackName=product["name"])

        def review(i, day):
            return dict(comment_id=str(i), commented_at=day, channel="App Store", content=f"不同的评价 {i}",
                        parent_url="https://apps.apple.com/cn/app/id201")

        def feed(app_id, *, page_limit, strict, review_sample):
            self.assertEqual(page_limit, 1)
            self.assertTrue(strict)
            if app_id == 204:
                raise OSError("feed unavailable")
            rows = {201: [review(i, "2026-11-27") for i in range(24)] + [review(25, "2026-11-28")],
                    202: [], 203: [review(26, "2026-11-03")]}
            return review_sample(rows[app_id])

        with (
            patch("collectors.product_feedback.product_manifest", return_value=rules),
            patch("collectors.product_feedback.enterprise_profiles", return_value={"甲公司": {"country": "CN"}}),
            patch("collectors.product_feedback.page_reviews") as featured,
        ):
            _, totals = collect_feedback(self.conn, self.root, daily=today, read=catalog, reviews=feed)
            featured.assert_not_called()
        self.assertEqual(totals["signals"], 4)
        self.assertEqual(totals["comments"], 7)
        self.assertEqual([row["commented_at"] for row in load_comments(self.conn)].count("2026-11-28"), 1)
        targets = json.loads((self.root / "data/coverage/2026-11-28/product-feedback.json").read_text("utf-8"))["targets"]
        self.assertEqual([row["review_status"] for row in targets],
                         ["sampled", "empty_feed", "no_recent_reviews", "failed", "not_checked"])
        self.assertEqual(targets[0]["visible_by_source_day"], {"2026-11-27": 24, "2026-11-28": 1})

    def test_bilibili_separates_video_and_reply_with_independent_time(self):
        gone = self.published - timedelta(days=2)
        video = {"title": "测试视频", "description": "样本视频简介", "bvid": "BV1Demo",
                 "aid": 44, "pubdate": int(gone.timestamp())}
        reply = {"rpid_str": "123456", "rpid": 123456, "content": {"message": "评论原文\n仍有段落"},
                 "member": {"uname": "公开昵称"}, "ctime": int(self.published.timestamp()), "like": 9}

        def responses(url, **_kwargs):
            if "/reply?" in url:
                data = {"data": {"replies": [reply]}}
            else:
                data = {"data": {"result": [video]}}
            return io.BytesIO(json.dumps(data).encode())

        with patch("radar_cli.urllib.request.build_opener") as builder:
            builder.return_value.open.side_effect = responses
            self.assertEqual(radar_cli.collect_bilibili(self.conn, [("测试", "测试")]), 1)
            self.assertEqual(radar_cli.collect_bilibili(self.conn, [("测试", "测试")]), 0)
        signal = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertNotIn("评论原文", signal["content"])
        self.assertEqual(signal["source_published_at"], gone.isoformat())
        comment, = load_comments(self.conn)
        self.assertEqual(comment["comment_id"], "123456")
        self.assertEqual(comment["content"], reply["content"]["message"])
        self.assertEqual(comment["commented_at"], self.published.isoformat())
        self.assertEqual(comment["parent_url"], signal["source_url"])
        self.assertEqual(comment["source_metric"], "9 赞")


if __name__ == "__main__":
    unittest.main()
