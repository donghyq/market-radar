"""Shared deterministic WeChat rules for live collection, historical imports and display."""
from functools import lru_cache
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from evidence.record_identity import normalized_text, signal_origin
from signal_time import source_day
from evidence_rules import default_rules
from rules.classification import default_classifier


CHANNEL = "微信公众号"
METRIC = "公众号深度拆解"


def title_key(title):
    return re.sub(r"[\W_]+", "", normalized_text(title))


def truncated(key, previous):
    return any(min(len(key), len(other)) >= 16 and
               (key.startswith(other) or key.endswith(other) or other.startswith(key) or other.endswith(key))
               for other in previous)


@lru_cache(maxsize=1)
def article_rules():
    path = Path(__file__).resolve().parents[2] / "rules/wechat_articles.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "exclude": re.compile("|".join(data["exclude"].values()), re.I),
        "excluded_topics": set(data["excluded_topics"]),
        "topics": {k: re.compile(p, re.I) for k, p in data["topics"].items()},
        **{k: re.compile(p, re.I) if isinstance(p, str) else p for k, p in data["live"].items()},
    }


class ArticleText(HTMLParser):
    """Read visible feed paragraphs, or just the marked body of an original article."""
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    ignored = {"script", "style", "svg", "pre", "code", "noscript", "form", "iframe", "template"}
    blocks = {"br", "p", "div", "li", "section", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self, original):
        super().__init__()
        self.original = original
        self.enabled = not original
        self.blocked = False
        self.stack = []
        self.parts = []
        self.roots = 0

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        visible = self.enabled
        if self.original and not self.blocked and tag in ("div", "section", "article") and data.get("id") == "js_content":
            self.roots += 1
            self.enabled = True
        if tag not in self.void:
            self.stack.append((tag, visible, self.blocked))
            if (tag in self.ignored or "hidden" in data or data.get("aria-hidden") == "true"
                    or re.search(r"(?:display:\s*none|visibility:\s*hidden)", data.get("style") or "", re.I)):
                self.enabled = False
                self.blocked = True
        if tag in self.blocks and self.enabled:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            _, self.enabled, self.blocked = self.stack.pop()
            if tag in self.blocks and self.enabled:
                self.parts.append("\n")

    def handle_data(self, data):
        if self.enabled:
            self.parts.append(data)


def select_excerpt(html, title, summary, match=None, *, original=False, author_url=None):
    """Keep at most one short, relevant passage. Never follow embedded links."""
    rules = default_rules().discovery
    live = article_rules()
    headline = title + "\n" + summary
    if (rules["wechat_exclude"].search(headline) or rules["article_exclude"].search(headline)
            or live["excerpt_exclude"].search(headline)):
        return "", ""
    parser = ArticleText(original)
    parser.feed(html[:1_000_000 if original else 250_000])
    parser.close()
    if original and (parser.roots != 1 or parser.enabled):
        return "", ""
    best, score = ("", ""), ()
    normalized_headline = normalized_text(headline)
    for block in "".join(parser.parts).splitlines():
        text = " ".join(block.replace("\u200b", "").split())
        if len(text) < 16:
            continue
        for sentence in re.split(r"(?<=[。！？!?])", text):
            sentence = sentence.strip()
            if len(sentence) < 16 or rules["wechat_boilerplate"].search(sentence):
                continue
            if rules["article_exclude"].search(sentence) or rules["wechat_exclude"].search(sentence):
                continue
            if (live["generic"].search(sentence) or live["excerpt_exclude"].search(sentence)
                    or live["exclude"].search(sentence) or live["weak_passage"].search(sentence)
                    or live["archive_exclude"].search(sentence)):
                continue
            feature = rules["wechat_feature"].search(sentence)
            extra = live["excerpt_feature"].search(sentence)
            if author_url:
                # Require an operation on a concrete object in the same sentence.
                operation = live["author_operation"].search(sentence)
                if not operation or not live["author_object"].search(sentence):
                    continue
                extra = extra or operation
            if not (feature or extra):
                continue
            start = max(0, min((feature or extra).start() - 40, len(sentence) - 112))
            passage = sentence[start:start + 112].strip()
            if normalized_text(passage) in normalized_headline:
                continue
            uses = len(set(rules["wechat_usage"].findall(passage)))
            specific = bool(live["action"].search(passage) and live["detail"].search(passage))
            if author_url:
                if (not live["author_operation"].search(passage) or not live["author_object"].search(passage)
                        or live["author_exclude"].search(passage)
                        or assessment(title, passage, author_url, excerpt=True)[0]):
                    continue
            elif not ((specific and extra and live["excerpt_feature"].search(passage)) or (feature and uses)):
                continue
            query = match(passage) if match else ""
            rank = (int(specific), int(bool(query)), min(uses, 3), min(len(passage), 60))
            if rank > score:
                score = rank
                best = (("…" if start else "") + passage + ("…" if len(sentence) > start + 112 else ""), query)
    return best


def excluded_title(title):
    filters = default_rules().discovery
    rules = article_rules()
    return bool(rules["exclude"].search(title) or rules["generic"].search(title)
                or any(filters[k].search(title) for k in ("article_exclude", "wechat_exclude", "wechat_boilerplate")))


def assessment(title, body, url, *, query="", excerpt=False):
    """Return a rejection reason or a category from the shared classification library."""
    rules = default_rules()
    config = article_rules()
    text = title + "\n" + body
    key = title_key(title)
    if (len(key) < 6 or len(title) > 200 or config["exclude"].search(title)
            or config["archive_exclude"].search(text)
            or any(rules.discovery[k].search(text) for k in ("article_exclude", "wechat_exclude", "wechat_boilerplate"))):
        return "irrelevant", ""
    fallback = next((topic for topic, pattern in config["topics"].items() if pattern.search(text)), "")
    match = any(rules.discovery[k].search(text) for k in ("article", "wechat_article", "wechat_feature"))
    if not (query or excerpt or fallback or match):
        return "irrelevant", ""
    if config["generic"].search(text) or config["weak_passage"].search(body.strip()):
        return "irrelevant", ""
    detail = title_key(body).replace(key, "")
    if (len(detail) < config["min_body_characters"] or detail in key or len(set(detail)) < 5
            or config["pointer_only"].search(body.strip())):
        return "insufficient_detail", ""
    if not (config["product"].search(text) or rules.discovery["wechat_feature"].search(text)):
        return "irrelevant", ""
    if not config["action"].search(text) or not config["detail"].search(body):
        return "no_action", ""
    record = dict(channel=CHANNEL, title=title, source_url=url, content=body, metric_primary=METRIC)
    evidence = rules.evaluate(record)
    if evidence["is_noise"] or evidence["evidence_status"] != "context":
        return "irrelevant", ""
    classifier = default_classifier()
    topic, _ = classifier.category(record)
    if topic in config["excluded_topics"]:
        return "irrelevant", ""
    if topic == "unclassified":
        topic = fallback
    return ("", classifier.topic_labels[topic]) if topic else ("irrelevant", "")


def passage_key(body):
    # The subscription can prepend a teaser to the same syndicated passage.
    return title_key(body.rsplit(" … ", 1)[-1])


def passage_used(conn, ident, passage):
    """Reject syndicated passages even when enriching an old row with a different headline."""
    key = passage_key(passage)
    others = conn.execute("SELECT content FROM raw_signals WHERE channel=? AND content<>'' AND id<>?",
                          (CHANNEL, ident))
    return not key or any(passage_key(body) == key for body, in others)


def verified_articles(rows):
    """Ordered rows, with the first qualifying original, title and passage winning."""
    from collectors.public_feeds import wechat_links

    origins, titles, passages = set(), set(), set()
    for row in rows:
        if row["channel"] != CHANNEL or row["is_noise"] or not row["content"]:
            continue
        title, body, url = row["title"], row["content"], row["source_url"]
        key, passage = title_key(title), passage_key(body)
        origin = signal_origin(CHANNEL, url)
        if (not origin or not key or not passage or not source_day(row["source_published_at"])
                or origin in origins or key in titles or passage in passages
                or next(wechat_links(url), None) != url or assessment(title, body, url, excerpt=True)[0]):
            continue
        origins.add(origin)
        titles.add(key)
        passages.add(passage)
        yield row


def verified_ids(conn):
    rows = conn.execute("SELECT id, channel, title, source_url, content, source_published_at, is_noise "
                        "FROM raw_signals WHERE channel=? ORDER BY id", (CHANNEL,))
    fields = [d[0] for d in rows.description]
    return {r["id"] for r in verified_articles(dict(zip(fields, row)) for row in rows)}


def duplicate_reason(conn, title, account, body):
    key = title_key(title)
    passage = passage_key(body)
    rows = conn.execute("SELECT title, author_or_app, content FROM raw_signals WHERE channel=?", (CHANNEL,))
    for previous, author, old_body in rows:
        other = title_key(previous)
        if key == other or (account and author == account and truncated(key, [other])):
            return "duplicate_title"
        if passage and old_body and passage == passage_key(old_body):
            return "duplicate_passage"
    return ""
