import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import project_deep_dive as pdd


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def review(text, *, voted_up, votes, hours):
    return {
        "review": text,
        "voted_up": voted_up,
        "votes_up": votes,
        "author": {"playtime_at_review": hours * 60},
    }


def make_router(routes):
    def fake_get(url, params=None, headers=None, timeout=25):
        for prefix, payload in routes:
            if url.startswith(prefix):
                if isinstance(payload, Exception):
                    raise payload
                return payload(params) if callable(payload) else payload
        raise pdd.FetchError(f"未 mock 的请求: {url}")
    return fake_get


class ConfigTest(unittest.TestCase):
    def test_repository_config_declares_direction_and_decisions(self):
        configs = pdd.load_configs()
        self.assertEqual(len(configs), 1)
        config = configs[0]
        self.assertEqual(config["project_code"], "STRAT-02")
        self.assertIn("桌面陪伴", config["title"])
        self.assertEqual([row["appid"] for row in config["steam_benchmarks"]],
                         [2113850, 2666510, 3167550, 2366060, 3419430, 1920960])
        self.assertTrue(1 <= len(config["github_queries"]) <= 3)
        for spec in config["github_queries"]:
            self.assertLessEqual(spec["query"].count(" OR "), 2)
        decisions = config["product_decisions"]
        for key in ("target_user", "pricing_anchor", "core_wedge", "do_list", "dont_list",
                    "perf_redlines", "validation_ledger"):
            self.assertIn(key, decisions)
        self.assertEqual(len(decisions["dont_list"]), 4)
        self.assertTrue(all(row["status"] == "待回填" for row in decisions["validation_ledger"]))


class SteamParsingTest(unittest.TestCase):
    def test_paid_app_details_expose_price_dlc_and_release(self):
        payload = {"2113850": {"success": True, "data": {
            "name": "Spirit City: Lofi Sessions",
            "is_free": False,
            "price_overview": {"final": 4000, "final_formatted": "¥ 40.00"},
            "dlc": [1, 2, 3],
            "release_date": {"date": "2024 年 4 月 8 日"},
            "recommendations": {"total": 15771},
            "developers": ["Mooncube Games"],
        }}}
        details = pdd.parse_app_details(payload, 2113850)
        self.assertEqual(details["name"], "Spirit City: Lofi Sessions")
        self.assertFalse(details["is_free"])
        self.assertEqual(details["price_text"], "¥ 40.00")
        self.assertEqual(details["price_cny"], 40.0)
        self.assertEqual(details["dlc_count"], 3)
        self.assertEqual(details["release_date"], "2024 年 4 月 8 日")

    def test_free_app_details_have_no_price(self):
        payload = {"1920960": {"success": True, "data": {
            "name": "虚拟桌宠模拟器", "is_free": True, "dlc": [1],
            "release_date": {"date": "2023 年 8 月 13 日"},
        }}}
        details = pdd.parse_app_details(payload, 1920960)
        self.assertTrue(details["is_free"])
        self.assertEqual(details["price_text"], "免费")
        self.assertEqual(details["price_cny"], 0.0)

    def test_review_summary_and_chinese_quote_selection(self):
        payload = {"response": {
            "query_summary": {"total_reviews": 500, "total_positive": 480, "total_negative": 20,
                              "review_score_desc": "Very Positive"},
            "reviews": [
                review("打开之后风扇狂转，CPU 直接跑满，太占资源了", voted_up=False, votes=12, hours=3),
                review("关掉之后进程还在，任务管理器里根本找不到", voted_up=False, votes=30, hours=8),
                review("卸载之后还会开机自启，太离谱了", voted_up=False, votes=5, hours=1),
                review("小东西很安静，放在屏幕角落不打扰我写代码", voted_up=True, votes=21, hours=40),
                review("Great little companion, works offline", voted_up=False, votes=99, hours=100),
            ],
        }}
        summary, reviews = pdd.parse_review_response(payload)
        self.assertEqual(summary["total_reviews"], 500)
        negative, positive = pdd.pick_quotes(reviews)
        self.assertEqual([item["votes"] for item in negative], [30, 12, 5])
        self.assertEqual(len(positive), 1)
        self.assertEqual(positive[0]["hours"], 40.0)
        self.assertTrue(all(item["source"] == "steam_live" for item in negative + positive))

    def test_free_app_falls_back_to_non_steam_purchase_reviews(self):
        config = {
            "quote_max_chars": 400,
            "steam_benchmarks": [{"appid": 999, "note": "测试", "business_model": "免费", "takeaway": "测试"}],
        }
        routes = [
            (pdd.STEAM_DETAILS_URL, {"999": {"success": True, "data": {
                "name": "测试桌宠", "is_free": True, "dlc": [1, 2],
                "release_date": {"date": "2025 年 1 月 1 日"},
            }}}),
            (pdd.STEAM_REVIEWS_URL, lambda params: {
                "response": {
                    "query_summary": {"total_reviews": 0, "total_positive": 0, "total_negative": 0,
                                      "review_score_desc": "No user reviews"},
                    "reviews": [],
                } if params["purchase_type"] == 0 else {
                    "query_summary": {"total_reviews": 500, "total_positive": 480, "total_negative": 20,
                                      "review_score_desc": "Very Positive"},
                    "reviews": [review("免费产品的好评：安静不打扰", voted_up=True, votes=9, hours=12)],
                }
            }),
        ]
        log = []
        with patch.object(pdd, "http_get_json", make_router(routes)):
            benchmark = pdd.collect_benchmark(config["steam_benchmarks"][0], config, {}, {}, log)
        self.assertTrue(benchmark["is_free"])
        self.assertEqual(benchmark["price_text"], "免费")
        self.assertEqual(benchmark["total_reviews"], 500)
        self.assertEqual(benchmark["positive_rate"], 96.0)
        self.assertEqual(benchmark["review_scope"], "non_steam_purchase")
        self.assertEqual(benchmark["review_counts"], {"steam_purchase": 0, "non_steam_purchase": 500})
        self.assertEqual(benchmark["quote_source"], "steam_live")
        self.assertFalse(benchmark["stale"])
        self.assertTrue(all(item["ok"] for item in log))


class LocalSignalTest(unittest.TestCase):
    def write_signals(self, folder):
        path = pathlib.Path(folder) / "signals.jsonl"
        rows = [
            {"id": 1, "channel": "Steam", "title": "Desktop Pet", "content": "平台目录信息", "source_tier": "公开目录"},
            {"id": 2, "channel": "Notion 模板", "title": "桌宠模板", "content": "静态上架目录"},
            {"id": 3, "channel": "AppStore应用(实时API)", "title": "某桌宠 App", "content": "应用目录"},
            {"id": 4, "channel": "B站视频与评论(实时API)", "title": "开源桌宠实测", "content": "桌面宠物挂机",
             "metric_primary": "36 万播放", "published_at": "2026-12-01", "source_url": "https://example.com/1"},
            {"id": 5, "channel": "闲鱼真实交易(自动抓包)", "title": "[闲鱼在售 ¥1] 桌面宠物代安装", "content": "桌宠",
             "metric_primary": "3人想要", "rating_or_price": "¥1", "published_at": "2026-12-02",
             "source_url": "https://example.com/2"},
            {"id": 6, "channel": "B站视频与评论(实时API)", "title": "噪声桌宠视频", "content": "桌宠", "is_noise": 1},
            {"id": 7, "channel": "V2EX开发者与需求社区(实时API)", "title": "桌面机器人硬件", "content": "桌面宠物机器人"},
        ]
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
        return path

    def test_static_catalog_and_noise_are_excluded(self):
        config = {"local_signal_keywords": ["桌宠", "桌面宠物"], "local_signal_fields": ["title", "content"],
                  "local_signal_exclude_keywords": ["机器人"]}
        with tempfile.TemporaryDirectory() as folder:
            path = self.write_signals(folder)
            log = []
            result = pdd.collect_local_signals(config, {}, log, signals_path=path)
        self.assertEqual(result["total"], 2)
        counts = {row["label"]: row["count"] for row in result["channels"]}
        self.assertEqual(counts, {"B 站": 1, "闲鱼": 1})
        self.assertEqual({row["id"] for row in result["samples"]}, {4, 5})


class CacheFallbackTest(unittest.TestCase):
    def test_network_failure_keeps_previous_snapshot(self):
        config = {
            "project_code": "TEST-01",
            "title": "测试方向",
            "steam_benchmarks": [{"appid": 111, "note": "测试标杆"}],
            "github_queries": [{"query": "desktop pet stars:>10", "take": 2}],
            "local_signal_keywords": ["桌宠"],
            "redline_rules": [{"id": "r1", "title": "红线", "detail": "说明", "match": ["CPU"]}],
            "pay_rules": [{"id": "p1", "title": "规律", "detail": "说明", "match": ["安静"],
                           "price_anchor_from": "steam_paid_range"}],
        }
        previous = {
            "project_code": "TEST-01",
            "benchmarks": [{
                "appid": 111, "name": "上次成功抓取", "is_free": False, "price_text": "¥ 22.00",
                "price_cny": 22.0, "dlc_count": 4, "release_date": "2025 年 2 月 17 日",
                "total_reviews": 1219, "positive_rate": 93.9, "review_scope": "steam_purchase",
                "score_desc": "Very Positive", "review_counts": {"steam_purchase": 1219, "non_steam_purchase": 136},
                "quotes": {"negative": [{"text": "打开就 CPU 跑满", "votes": 6, "hours": 51.5,
                                         "source": "offline_reference", "voted_up": False}], "positive": []},
                "quote_source": "offline_reference",
            }],
            "github_refs": [{"full_name": "demo/pet", "url": "https://github.com/demo/pet", "stars": 10}],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            path.write_text("", encoding="utf-8")
            with patch.object(pdd, "http_get_json", side_effect=pdd.FetchError("网络不可用")), \
                    patch.object(pdd.time, "sleep"):
                direction = pdd.build_direction(config, {"directions": [previous]}, signals_path=path)

        benchmark = direction["benchmarks"][0]
        self.assertEqual(benchmark["name"], "上次成功抓取")
        self.assertEqual(benchmark["total_reviews"], 1219)
        self.assertEqual(benchmark["review_scope"], "steam_purchase")
        self.assertTrue(benchmark["stale"])
        self.assertEqual(direction["github_refs"], previous["github_refs"])
        self.assertEqual(direction["death_redlines"][0]["evidence"]["text"], "打开就 CPU 跑满")
        self.assertIn("¥22", direction["willingness_to_pay"][0]["price_anchor"])
        self.assertTrue(any(not item["ok"] for item in direction["fetch_log"]))

    def test_run_writes_snapshot_without_clearing_other_directions(self):
        config = {"project_code": "TEST-02", "title": "离线方向", "steam_benchmarks": [],
                  "github_queries": [], "local_signal_keywords": []}
        with tempfile.TemporaryDirectory() as folder:
            config_dir = pathlib.Path(folder) / "configs"
            config_dir.mkdir()
            (config_dir / "demo.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
            output = pathlib.Path(folder) / "out.json"
            with patch.object(pdd, "http_get_json", side_effect=pdd.FetchError("离线")), \
                    patch.object(pdd.time, "sleep"):
                result = pdd.run(config_dir, output, signals_path=pathlib.Path(folder) / "missing.jsonl")
            written = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["directions"][0]["project_code"], "TEST-02")
        self.assertEqual(written["version"], 1)
        self.assertEqual(written["directions"][0]["kpis"]["benchmark_count"], 0)


if __name__ == "__main__":
    unittest.main()
