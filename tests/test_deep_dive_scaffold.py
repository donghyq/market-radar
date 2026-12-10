import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import deep_dive_scaffold as scaffold


class DeepDiveScaffoldTest(unittest.TestCase):
    def test_create_without_llm_writes_valid_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, cfg = scaffold.scaffold_direction(
                {
                    "title": "AI 论文速读助手",
                    "project_code": "STRAT-03",
                    "conclusion": "帮研究生 3 分钟定位论文核心实验与代码复现坑",
                    "keywords": "论文阅读，PDF 翻译、文献管理",
                    "steam_apps": "https://store.steampowered.com/app/2113850/Spirit_City/ 3167550",
                },
                config_dir=tmp,
                use_llm=False,
            )
            self.assertTrue(path.is_file())
            self.assertEqual(path.name, "strat-03.json")
            self.assertEqual(cfg["project_code"], "STRAT-03")
            self.assertEqual(cfg["local_signal_keywords"], ["论文阅读", "PDF 翻译", "文献管理"])
            self.assertEqual([b["appid"] for b in cfg["steam_benchmarks"]], [2113850, 3167550])
            self.assertTrue(len(cfg["github_queries"]) >= 1)
            self.assertTrue(len(cfg["redline_rules"]) >= 3)
            self.assertTrue(len(cfg["pay_rules"]) >= 2)
            self.assertEqual(cfg["pay_rules"][0].get("price_anchor_from"), "steam_paid_range")

    def test_update_existing_preserves_validation_ledger_and_offline_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing_path = pathlib.Path(tmp) / "desktop-companion.json"
            existing_path.write_text(
                json.dumps(
                    {
                        "slug": "desktop-companion",
                        "project_code": "STRAT-02",
                        "title": "旧标题",
                        "offline_reference": "config/project_deep_dives/reference/steam_pet_benchmarks.json",
                        "product_decisions": {
                            "validation_ledger": [
                                {"stage": "付费", "target": "10单", "metric": "10单", "status": "已完成", "current": "12单"}
                            ]
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            path, cfg = scaffold.scaffold_direction(
                {"project_code": "STRAT-02", "title": "桌面陪伴升级版", "keywords": ["桌宠", "番茄钟"]},
                config_dir=tmp,
                use_llm=False,
            )
            self.assertEqual(path, existing_path)
            self.assertEqual(cfg["title"], "桌面陪伴升级版")
            self.assertEqual(cfg["offline_reference"], "config/project_deep_dives/reference/steam_pet_benchmarks.json")
            self.assertEqual(cfg["product_decisions"]["validation_ledger"][0]["current"], "12单")

    def test_deepseek_enrichment_merges_queries_and_rules(self):
        fake_llm = {
            "conclusion": "面向论文阅读场景的轻量离线 PDF 批注工具。",
            "github_queries": [{"query": "pdf paper reader llm stars:>50", "intent": "论文阅读开源参考", "take": 3}],
            "redline_rules": [
                {"id": "hallucination", "title": "不能编造原文引用", "detail": "每条结论必须对应页码。", "match": ["编造", "胡说"]}
            ],
            "pay_rules": [
                {"id": "speed", "title": "为省时买单", "detail": "十分钟看懂长论文。", "match": ["省时", "高效"]}
            ],
            "product_decisions": {
                "target_user": "理工科硕博研究生",
                "pricing_anchor": "39 元买断",
                "core_wedge": ["PDF 页码定位", "一键复现清单"],
                "do_list": ["首版只做 PDF 拆解"],
                "dont_list": ["不做在线网盘同步"],
                "perf_redlines": ["百页 PDF 解析低于 3 秒"],
            },
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(scaffold, "enrich_with_deepseek", return_value=fake_llm):
            _, cfg = scaffold.scaffold_direction(
                {"title": "论文速读工具", "keywords": ["论文", "PDF"]},
                config_dir=tmp,
                use_llm=True,
            )
            self.assertEqual(cfg["github_queries"][0]["query"], "pdf paper reader llm stars:>50")
            self.assertEqual(cfg["redline_rules"][0]["id"], "hallucination")
            self.assertEqual(cfg["product_decisions"]["pricing_anchor"], "39 元买断")
            self.assertTrue(cfg["project_code"].startswith("DEEP-"))

    def test_cli_refresh_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = scaffold.main(["--action", "refresh", "--config-dir", tmp])
            self.assertEqual(code, 0)
            self.assertEqual(list(pathlib.Path(tmp).glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
