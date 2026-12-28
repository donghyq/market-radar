from collections import Counter
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from collectors import wechat_markdown as archive, wechat_author as author


URL = "https://mp.weixin.qq.com/s/writtenByExample"
TITLE = "开源插件升级文件同步功能"
TEXT = "新版浏览器插件支持一键备份文件，解决了多台电脑自动同步时的版本冲突。"
DAY = "2026-05-11"
TIME = int(datetime.fromisoformat(DAY + "T00:01:00+08:00").timestamp())


class AuthorArchives(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = dict(name="作者", format="timestamp")
        self.path = self.root / (DAY + "-browser.md")
        self.raw = (f"---\ntitle: {TITLE}\nmp_name: 作者\nurl: {URL}\npublish_date: '{DAY}'\n"
                    f"publish_timestamp: {TIME}\n---\n{TEXT}\n")

    def entries(self):
        self.spec["sha256"] = archive.digest(archive.documents(self.root, self.spec["format"]))
        return list(archive.entries(self.root, self.spec, Counter()))

    def test_beijing_day_url_and_immutable_snapshot(self):
        self.path.write_text(self.raw, encoding="utf-8")
        self.assertEqual(self.entries(), [(URL, TITLE, DAY, TEXT)])
        self.path.write_text(self.raw + "a", encoding="utf-8")
        with self.assertRaises(ValueError):
            list(archive.entries(self.root, self.spec, Counter()))
        self.path.rename(self.root / "2026-05-10-browser.md")
        self.assertEqual(self.entries(), [])

    def test_soft_wrapped_actions_are_complete_but_separate_blocks_never_join(self):
        intro = "这个插件可以读取"
        detail = "表格里的两列发票编号和本地文件路径。"
        self.assertEqual(author.markdown_excerpt(intro + "\n" + detail, TITLE, URL), intro + " " + detail)
        for boundary in ("\n\n", "  \n", "\n- ", "\n> 文档\n", "\n![](logo)\n",
                         "\n~~~~\n~~~\n", "\n    example\n", "\n| 一 | 二 |\n", "\n# 示例\n"):
            with self.subTest(boundary=boundary):
                self.assertEqual(author.markdown_excerpt(intro + boundary + detail, TITLE, URL), "")

    def test_author_feature_needs_an_operation_and_its_object_in_the_same_sentence(self):
        title = "开源设计插件的工作流体验记录"
        for text in ("这款插件把描述交给绘图软件，调用本地程序建模并输出图像。",
                     "导入表格以后，它会帮你生成一份检查报告。",
                     "设置完成后，调整网页的配色时就会自动调用设计脚本。"):
            self.assertEqual(author.markdown_excerpt(text, title, URL), text)
        self.assertEqual(author.markdown_excerpt("用户界面颜色很鲜艳，视觉体验非常精致。", title, URL), "")

    def test_prompts_and_promotions_do_not_become_workflow_evidence(self):
        for prefix in ("请将", "帮我", "扫码关注后", "私聊", "角色设定"):
            self.assertEqual(author.markdown_excerpt(prefix + "\n" + TEXT, TITLE, URL), "")
        self.assertEqual(author.markdown_excerpt("~~~~\n~~~\n" + TEXT + "\n~~~~", TITLE, URL), "")

    def test_bad_metadata_marketing_and_code_cannot_supply_a_passage(self):
        for wrong in (self.raw.replace(str(TIME), str(TIME - 120)), self.raw.replace("作者", "另一作者"),
                      self.raw.replace(URL, URL + "\nurl: " + URL), self.raw.replace("qq.com", "example.com"),
                      self.raw.replace(TITLE, "扫码领取" + TITLE), self.raw.replace(TEXT, "> " + TEXT),
                      self.raw.replace(TEXT, "~~~\n" + TEXT + "\n~~~"),
                      self.raw.replace(TEXT, "联系我 " + TEXT), self.raw.replace(TEXT, TEXT + "abc@example.org")):
            with self.subTest(wrong=wrong):
                self.path.write_text(wrong, encoding="utf-8")
                self.assertEqual(self.entries(), [])

    def test_mixed_archive_requires_matching_csv_and_product_headline(self):
        self.spec.update(format="index", product_title=True)
        folder = self.root / "2026"
        folder.mkdir()
        index = self.root / "_archive/index.csv"
        index.parent.mkdir()
        page = folder / self.path.name
        raw = f'---\ntitle: "{TITLE}"\nauthor: 作者\nurl: {URL}\ndate: {DAY} 08:01\n---\n{TEXT}'
        csv = f"链接,标题,日期\n{URL},{TITLE},{DAY} 08:01\n"
        page.write_text(raw, encoding="utf-8")
        index.write_text(csv, encoding="utf-8-sig")
        self.assertEqual(self.entries(), [(URL, TITLE, DAY, TEXT)])
        index.write_text(csv.replace("08:01", "08:02"), encoding="utf-8")
        self.assertEqual(self.entries(), [])
        for path, data in ((index, csv), (page, raw)):
            path.write_text(data.replace(TITLE, "我家的周末休闲日常"), encoding="utf-8")
        self.assertEqual(self.entries(), [])
