"""Offline, immutable public author archives. Only store short, verified excerpts."""
import csv
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json
import re

from collectors.public_feeds import WECHAT
from collectors.wechat_author import markdown_excerpt
from collectors.wechat_quality import article_rules, excluded_title
from signal_time import MARKET_TIMEZONE


def documents(folder, kind):
    globs = {"timestamp": ("20??-*.md",), "index": ("20??/20??-*.md", "_archive/index.csv")}
    files = {}
    for pattern in globs[kind]:
        for path in folder.glob(pattern):
            if not path.resolve().is_relative_to(folder.resolve()) or path.stat().st_size > 2_000_000:
                raise ValueError("作者归档文件不符合要求")
            name = path.relative_to(folder).as_posix()
            files[name] = path.read_text(encoding="utf-8-sig")
    return files


def digest(files):
    # Include the filename so even a file from another day cannot be substituted.
    h = sha256()
    for name, text in sorted(files.items()):
        h.update(name.encode("utf-8") + b"\0" + sha256(text.encode("utf-8")).digest())
    return h.hexdigest()


def metadata(raw):
    if not raw.startswith("---\n"):
        raise ValueError("缺少元数据")
    header, separator, body = raw[4:].partition("\n---\n")
    if not separator or len(header) > 8192:
        raise ValueError("元数据格式不符")
    fields = {}
    for line in header.splitlines():
        name, _, value = line.partition(": ")
        if not re.fullmatch("[a-z_]+", name):
            continue
        if name in fields:
            raise ValueError("重复字段")
        fields[name] = value.strip()
    return fields, body


def article(path, text, spec, index):
    fields, body = metadata(text)
    url = fields["url"]
    if not WECHAT.fullmatch(url):
        raise ValueError("原文地址不符")
    title = fields["title"]
    if title.startswith('"'):
        title = json.loads(title)
    elif title.startswith("'") and title.endswith("'"):
        title = title[1:-1].replace("''", "'")
    if spec["format"] == "timestamp":
        account = fields["mp_name"]
        stamp = datetime.fromtimestamp(int(fields["publish_timestamp"]), MARKET_TIMEZONE)
        day = stamp.date().isoformat()
        if day != fields["publish_date"].strip("'") or not path.startswith(day + "-"):
            raise ValueError("发布日期不符")
    else:
        account = fields["author"]
        stamp = datetime.strptime(fields["date"], "%Y-%m-%d %H:%M")
        day = stamp.date().isoformat()
        if not path.startswith(day[:4] + "/" + day + "-") or (url, title, fields["date"]) not in index:
            raise ValueError("索引与文章不符")
    if account != spec["name"] or not title.strip() or len(title) > 200:
        raise ValueError("作者或标题不符")
    return url, title.strip(), day, body


def entries(folder, spec, rejected):
    files = documents(folder, spec["format"])
    if digest(files) != spec["sha256"]:
        raise ValueError("作者归档校验失败，请检查版本和文件完整性")
    index = set()
    if spec["format"] == "index":
        for row in csv.DictReader(StringIO(files.pop("_archive/index.csv"))):
            index.add((row["链接"], row["标题"], row["日期"]))
    rules = article_rules()
    for path, raw in sorted(files.items()):
        try:
            url, title, day, body = article(path, raw, spec, index)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            rejected["invalid_metadata"] += 1
            continue
        if day < "2023-01-01" or excluded_title(title) or rules["archive_exclude"].search(title):
            rejected["dated_or_excluded"] += 1
            continue
        # A mixed, personal feed must mention an actual product in its headline.
        if spec.get("product_title") and not rules["product"].search(title):
            rejected["unrelated_title"] += 1
            continue
        excerpt = markdown_excerpt(body, title, url)
        if not excerpt or rules["archive_exclude"].search(excerpt):
            rejected["no_verified_excerpt"] += 1
            continue
        yield url, title, day, excerpt
