"""Verified overlap for the App Store's newest-first daily review feed."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os

from collection_audit import batch_id, write_json
from collection_schedule import SLOTS
from evidence.user_comments import DAILY_REVIEW_WINDOW_HOURS
from signal_time import source_time


PAGE_SIZE = 50
# Revisit the whole review window regularly, including feeds that look unchanged.
RECHECK = timedelta(hours=36)


def signature(rows):
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def scheduled_history(root, db, now):
    if batch_id() and os.getenv("RADAR_SLOT") in SLOTS:
        return ReviewHistory(root, db, now)
    return None


class ReviewHistory:
    """Persist a public review ID, a check time and fingerprints, never review text."""

    def __init__(self, root, db, now):
        self.db = db
        self.now = now
        self.path = root / "data/coverage/appstore-pages.json"
        self.stats = dict(pages_read=0, overlap_stops=0, cutoff_stops=0)
        self.apps = {}
        if self.path.is_file():
            try:
                entries = json.loads(self.path.read_text(encoding="utf-8"))
                for app, entry in entries.items():
                    age = now - datetime.fromisoformat(entry["checked"])
                    if (timedelta(0) <= age < RECHECK and isinstance(entry.get("first"), str)
                            and isinstance(entry.get("head"), str) and isinstance(entry.get("stored"), str)):
                        self.apps[app] = entry
            except (ValueError, TypeError, KeyError, AttributeError):
                # A damaged hint must never prevent a full read.
                self.apps.clear()

    def save(self):
        write_json(self.path, self.apps)

    def start(self, app):
        return ReviewFeed(self, str(app))


class ReviewFeed:
    def __init__(self, history, app):
        self.history = history
        self.app = app
        self.previous = history.apps.pop(app, None)
        self.rows = []
        self.seen = set()
        self.last = history.now
        self.cutoff = history.now - timedelta(hours=DAILY_REVIEW_WINDOW_HOURS)
        self.valid = True
        self.reused = False

    def stored(self):
        # A different runner may have restored an older or incomplete comment archive.
        url = f"https://apps.apple.com/cn/app/id{self.app}"
        return {tuple(row) for row in self.history.db.execute(
            "SELECT comment_id,source_updated_at FROM raw_comments WHERE channel='App Store' AND parent_url=?",
            (url,))}

    def page(self, rows, total):
        """Only an unbroken, correctly ordered page can establish an overlap."""
        self.history.stats["pages_read"] += 1
        if not self.valid or len(rows) != total:
            self.valid = False
            return False
        for row in rows:
            stamp, precision = source_time(row["source_updated_at"])
            ident = row["comment_id"]
            if precision != "timestamp" or ident in self.seen or datetime.fromisoformat(stamp) > self.last:
                self.valid = False
                return False
            self.last = datetime.fromisoformat(stamp)
            self.seen.add(ident)
            if self.last >= self.cutoff:
                self.rows.append((ident, stamp))
        if total < PAGE_SIZE:
            return False
        if self.last < self.cutoff:
            self.history.stats["cutoff_stops"] += 1
            return True
        if self.previous and self.previous.get("first") in self.seen:
            first = next(i for i, row in enumerate(self.rows) if row[0] == self.previous["first"])
            head = self.rows[first:first + PAGE_SIZE]
            if (len(head) == PAGE_SIZE and signature(head) == self.previous.get("head")
                    and signature(sorted(self.stored())) == self.previous.get("stored")):
                self.history.stats["overlap_stops"] += 1
                self.reused = True
                return True
        return False

    def committed(self):
        """Publish a hint only after the associated review writes have committed."""
        if self.valid and len(self.rows) >= PAGE_SIZE:
            stored = self.stored()
            if stored.issuperset(self.rows):
                # Advance the overlap, never the full-read deadline, on a cache hit.
                checked = self.previous["checked"] if self.reused else self.history.now.isoformat()
                self.history.apps[self.app] = dict(checked=checked, first=self.rows[0][0],
                                                   head=signature(self.rows[:PAGE_SIZE]), stored=signature(sorted(stored)))
