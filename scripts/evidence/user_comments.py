"""Local comment records associated with their original posts."""

import gzip
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from collab_utils import atomic_text
from evidence_rules import platform_name
from signal_time import MARKET_TIMEZONE, observed_now, source_day, source_time

from .comment_profiles import profile_evidence
from .evidence_cache import assess_records
from .record_identity import comment_duplicate_rows, comment_number, discard_comments, matching_comments


COMMENT_ARCHIVE = Path(".market-radar/comments.jsonl")
PUBLISHED_COMMENT_ARCHIVE = Path("data/market_comments.jsonl.gz")
PUBLIC_REVIEW_LIMIT = 200
DAILY_REVIEWS_PER_SOURCE_DAY = 6
DAILY_REVIEW_WINDOW_HOURS = 72
CONTEXT_FIELDS = ("thread_id", "reply_to_id", "author_id", "app_version", "source_updated_at")
PUBLISHED_COMMENT_FIELDS = (
    "channel", "comment_id", "parent_url", "source_url", "content", "author_or_app",
    "commented_at", "comment_time_precision", "comment_time_source", "observed_at",
    "source_metric", "thread_id", "reply_to_id", "app_version", "source_updated_at",
)


def sample_public_reviews(reviews, limit=PUBLIC_REVIEW_LIMIT):
    """Take a reproducible sample across the visible rating and publication-date ranges."""
    unique = {row["comment_id"]: row for row in reviews}
    if len(unique) <= limit:
        return list(unique.values())
    ordered = sorted(unique.values(), key=lambda row: (
        row.get("source_metric", ""), source_day(row.get("commented_at", "")), row["comment_id"],
    ))
    if limit == 1:
        return [ordered[len(ordered) // 2]]
    return [ordered[index * (len(ordered) - 1) // (limit - 1)] for index in range(limit)]


def sample_daily_reviews(conn, reviews, *, as_of):
    """Sample unseen reviews per Beijing source day and keep source edits eligible for refresh."""
    end = as_of.astimezone(MARKET_TIMEZONE)
    start = end - timedelta(hours=DAILY_REVIEW_WINDOW_HOURS)
    first_day, last_day = start.date().isoformat(), end.date().isoformat()
    counts = {"review_rows_seen": 0, "review_rows_in_window": 0,
              "review_rows_after_dedup": 0, "review_rows_sampled": 0}
    eligible = {}
    for row in reviews:
        counts["review_rows_seen"] += 1
        value, precision = source_time(row.get("commented_at", ""))
        if precision == "timestamp":
            stamp = datetime.fromisoformat(value).astimezone(MARKET_TIMEZONE)
            if not start <= stamp <= end:
                continue
            day = stamp.date().isoformat()
        else:
            # Date-only sources can only be checked against the days the window touches.
            if precision != "date" or not first_day <= value <= last_day:
                continue
            day = value
        counts["review_rows_in_window"] += 1
        eligible[(platform_name(row), row["comment_id"])] = (day, row)

    days = defaultdict(list)
    refresh = []
    for (platform, comment_id), (day, row) in eligible.items():
        candidates = conn.execute("""SELECT channel, source_url, parent_url, thread_id, reply_to_id,
                                     author_id, app_version, source_updated_at FROM raw_comments WHERE comment_id=?""",
                                  (comment_id,))
        stored = [item for item in map(dict, candidates) if platform_name(item) == platform]
        if stored:
            updated, _ = source_time(row.get("source_updated_at", ""))
            for item in stored:
                if item["channel"] != row["channel"] or item["parent_url"] != row["parent_url"]:
                    continue
                if ((updated and item["source_updated_at"] != updated)
                        or any(row.get(field) and not item[field] for field in CONTEXT_FIELDS[:-1])
                        or (item["source_url"] == item["parent_url"] and row.get("source_url") not in
                            (None, "", item["parent_url"]))):
                    refresh.append(row)
                break
            continue
        days[day].append(row)
        counts["review_rows_after_dedup"] += 1
    selected = [row for day in sorted(days) for row in sample_public_reviews(days[day], DAILY_REVIEWS_PER_SOURCE_DAY)]
    counts["review_rows_sampled"] = len(selected)
    return selected + refresh, counts


def init_comments(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS raw_comments (
            channel TEXT NOT NULL,
            comment_id TEXT NOT NULL,
            parent_url TEXT NOT NULL,
            source_url TEXT NOT NULL,
            content TEXT NOT NULL,
            author_or_app TEXT NOT NULL DEFAULT '',
            author_profile_url TEXT NOT NULL DEFAULT '',
            commented_at TEXT NOT NULL DEFAULT '',
            comment_time_precision TEXT NOT NULL DEFAULT 'unknown',
            comment_time_source TEXT NOT NULL DEFAULT '',
            observed_at TEXT NOT NULL DEFAULT '',
            source_metric TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (channel, comment_id)
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(raw_comments)")}
    if "profile_evidence" not in columns:
        conn.execute("ALTER TABLE raw_comments ADD COLUMN profile_evidence TEXT NOT NULL DEFAULT '{}'")
    if "source_metric" not in columns:
        conn.execute("ALTER TABLE raw_comments ADD COLUMN source_metric TEXT NOT NULL DEFAULT ''")
    for field in CONTEXT_FIELDS:
        if field not in columns:
            conn.execute(f"ALTER TABLE raw_comments ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS raw_comment_thread ON raw_comments(channel, parent_url)")
    conn.execute("CREATE INDEX IF NOT EXISTS raw_comment_native_id ON raw_comments(comment_id)")


def http_url(value):
    value = (value or "").strip()
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname and not url.username:
            return value
    except ValueError:
        pass
    return ""


def save_comment(conn, record, *, refresh=False, imported=False):
    channel = (record.get("channel") or "").strip()
    comment_id = (record.get("comment_id") or "").strip()
    content = record.get("content") or ""
    parent_url = http_url(record.get("parent_url"))
    if not channel or not comment_id or not content.strip() or not parent_url:
        raise ValueError("评论需要 channel、comment_id、content 和有效的 parent_url")

    value, precision = source_time(record.get("commented_at", ""))
    time_source = record.get("comment_time_source") or ""
    profile_url = http_url(record.get("author_profile_url"))
    source_url = http_url(record.get("source_url")) or parent_url
    updated_at, _ = source_time(record.get("source_updated_at", ""))
    thread_id, reply_to_id, author_id, app_version = (str(record.get(field) or "").strip()
                                                     for field in CONTEXT_FIELDS[:-1])
    context = (thread_id, reply_to_id, author_id, app_version)
    evidence = profile_evidence(record)
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    candidate = {
        "channel": channel, "comment_id": comment_id, "parent_url": parent_url, "source_url": source_url,
        "content": content, "thread_id": thread_id, "author_id": author_id,
        "author_or_app": record.get("author_or_app") or "",
    }
    duplicates = matching_comments(conn, candidate)
    if any(comment_number(row) <= comment_number(candidate) for row in duplicates):
        return False
    cursor = conn.execute(
        """INSERT OR IGNORE INTO raw_comments (
               channel, comment_id, parent_url, source_url, content, author_or_app,
               author_profile_url, commented_at, comment_time_precision, comment_time_source, observed_at,
               profile_evidence, source_metric, thread_id, reply_to_id, author_id, app_version, source_updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            channel, comment_id, parent_url, source_url,
            content, record.get("author_or_app") or "", profile_url,
            value, precision, time_source if value else "",
            record.get("observed_at") or observed_now(),
            json.dumps(evidence, ensure_ascii=False),
            record.get("source_metric") or "",
            *context, updated_at,
        ),
    )
    if cursor.rowcount:
        if not imported:
            from collection_audit import record_insert
            record_insert(conn, "comment", comment_id, channel, record.get("observed_at") or observed_now())
        discard_comments(conn, duplicates)
        return True

    if refresh and updated_at:
        conn.execute("""UPDATE raw_comments SET content=?, reply_to_id=?, source_updated_at=?,
              app_version=COALESCE(NULLIF(?,''),app_version),
              source_metric=COALESCE(NULLIF(?,''),source_metric),
              commented_at=COALESCE(NULLIF(?,''),commented_at),
              comment_time_precision=CASE WHEN ?<>'' THEN ? ELSE comment_time_precision END,
              comment_time_source=COALESCE(NULLIF(?,''),comment_time_source)
            WHERE channel=? AND comment_id=? AND parent_url=? AND
              (source_updated_at='' OR julianday(source_updated_at)<julianday(?))""",
            (content, reply_to_id, updated_at, app_version, record.get("source_metric") or "",
             value, value, precision, time_source if value else "", channel, comment_id, parent_url, updated_at),
        )
    conn.execute(
        """UPDATE raw_comments SET
            author_profile_url=COALESCE(NULLIF(author_profile_url,''),?),
            source_url=CASE WHEN source_url=parent_url THEN ? ELSE source_url END,
            thread_id=COALESCE(NULLIF(thread_id,''),?),
            reply_to_id=COALESCE(NULLIF(reply_to_id,''),?),
            author_id=COALESCE(NULLIF(author_id,''),?),
            app_version=COALESCE(NULLIF(app_version,''),?)
           WHERE channel=? AND comment_id=? AND parent_url=? AND (
              (author_profile_url='' AND ?<>'') OR (source_url=parent_url AND ?<>parent_url)
              OR (thread_id='' AND ?<>'') OR (reply_to_id='' AND ?<>'') OR (author_id='' AND ?<>'')
              OR (app_version='' AND ?<>'')
           )""",
        (profile_url, source_url, *context, channel, comment_id, parent_url, profile_url, source_url, *context),
    )
    if evidence:
        row = conn.execute(
            "SELECT profile_evidence FROM raw_comments WHERE channel=? AND comment_id=? AND parent_url=?",
            (channel, comment_id, parent_url),
        ).fetchone()
        if row is not None:
            existing = json.loads(row[0])
            merged = {**evidence, **existing}
            if merged != existing:
                conn.execute(
                    "UPDATE raw_comments SET profile_evidence=? WHERE channel=? AND comment_id=?",
                    (json.dumps(merged, ensure_ascii=False), channel, comment_id),
                )
    return False


def load_comments(conn):
    comments = [dict(row) for row in conn.execute("SELECT * FROM raw_comments ORDER BY channel, comment_id")]
    for comment in comments:
        comment["profile_evidence"] = json.loads(comment["profile_evidence"])
    return comments


def assess_comments(conn, comments):
    if not comments:
        return []
    platforms = {platform_name(comment) for comment in comments}
    rows = conn.execute("""SELECT id, channel, category, title, content, source_url, author_or_app
        FROM raw_signals WHERE source_url <> '' ORDER BY id""")
    posts = [post for row in rows if platform_name(post := dict(row)) in platforms]
    return assess_records(conn, comments, posts=posts)


def restore_comments(conn, base_dir):
    archive = base_dir / COMMENT_ARCHIVE
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        if archive.exists():
            with archive.open(encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        save_comment(conn, json.loads(line), imported=True)
        _, duplicates = comment_duplicate_rows(conn)
        discard_comments(conn, (row for row, _ in duplicates))


def archive_comments(conn, base_dir):
    comments = load_comments(conn)
    if comments:
        with atomic_text(base_dir / COMMENT_ARCHIVE) as stream:
            for comment in comments:
                stream.write(json.dumps(comment, ensure_ascii=False) + "\n")


def load_published_comments(base_dir):
    path = base_dir / PUBLISHED_COMMENT_ARCHIVE
    if not path.is_file():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [
            {**{field: row[field] for field in PUBLISHED_COMMENT_FIELDS},
             "author_id": "", "author_profile_url": "", "profile_evidence": {}}
            for line in stream if line.strip() for row in (json.loads(line),)
        ]


def restore_published_comments(conn, base_dir):
    columns = ", ".join(PUBLISHED_COMMENT_FIELDS)
    placeholders = ", ".join("?" for _ in PUBLISHED_COMMENT_FIELDS)
    rows = load_published_comments(base_dir)
    with conn:
        conn.executemany(f"INSERT OR IGNORE INTO raw_comments ({columns}) VALUES ({placeholders})",
                         (tuple(row[field] for field in PUBLISHED_COMMENT_FIELDS) for row in rows))
    return len(rows)


def archive_published_comments(conn, base_dir):
    path = base_dir / PUBLISHED_COMMENT_ARCHIVE
    columns = ", ".join(PUBLISHED_COMMENT_FIELDS)
    rows = conn.execute(f"SELECT {columns} FROM raw_comments ORDER BY channel, comment_id")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as scratch:
        temporary = Path(scratch.name)
        try:
            with gzip.GzipFile(fileobj=scratch, filename="", mode="wb", mtime=0) as stream:
                for row in rows:
                    data = json.dumps(dict(zip(PUBLISHED_COMMENT_FIELDS, row)), ensure_ascii=False, separators=(",", ":"))
                    stream.write((data + "\n").encode("utf-8"))
            scratch.close()
            temporary.replace(path)
        finally:
            scratch.close()
            temporary.unlink(missing_ok=True)
