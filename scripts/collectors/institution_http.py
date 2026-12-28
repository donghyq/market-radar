"""Conservative HTTP budgets shared by collectors in the same workspace."""

import json
import os
import re
import sqlite3
import time
from contextlib import closing
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[2]
DAY = 24 * 60 * 60
USER_AGENT = "MarketRadar/0.3.3 (+https://github.com/donghyq/market-radar)"
REDIRECTS = {301, 302, 303, 307, 308}


class AccessPaused(OSError):
    """The site is disabled, cooling down, or has reached its request limit."""


class ManualRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Each hop is admitted against the destination site's own budget.
        return None


def retry_delay(value, now):
    if value:
        try:
            return max(1, int(value))
        except ValueError:
            try:
                return max(1, parsedate_to_datetime(value).timestamp() - now)
            except (ValueError, TypeError, OverflowError):
                pass
    return DAY


class InstitutionHttp:
    def __init__(self, state_dir, limits, *, clock=time.time, sleep=time.sleep, send=None):
        self.state_dir = state_dir
        self.limits = limits
        self.clock = clock
        self.sleep = sleep
        self.send = send if send is not None else build_opener(ManualRedirects()).open

    def fetch(self, url, *, data=None, headers=None, follow_redirects=True):
        request = Request(url, data=data, headers={"User-Agent": USER_AGENT, **(headers or {})})
        for _ in range(4):
            try:
                return self.read(request)
            except HTTPError as error:
                location = error.headers.get("Location") if follow_redirects and error.code in REDIRECTS else None
                error.close()
                if not location:
                    raise
                target = urljoin(request.full_url, location)
                request = HTTPRedirectHandler().redirect_request(
                    request, None, error.code, error.reason, error.headers, target)
        raise AccessPaused("超过允许的 3 次重定向")

    def read(self, request):
        url = urlsplit(request.full_url)
        host = url.hostname or ""
        if url.scheme != "https" or url.username or url.port not in (None, 443) or not re.fullmatch(r"[a-z0-9.-]+", host):
            raise ValueError("机构采集仅支持有效的 HTTPS 网站地址")
        allowed_paths = self.limits["allowed_paths"].get(host)
        if host in self.limits["disabled_hosts"] or (allowed_paths is not None and url.path not in allowed_paths):
            raise AccessPaused(f"{host} 已停用自动访问")
        if host == "data.sec.gov" and (contact := os.environ.get("MARKET_RADAR_SEC_CONTACT", "").strip()):
            request.add_unredirected_header("User-Agent", f"MarketRadar/0.3.6 {contact}")
        limit = self.limits["hosts"].get(host, self.limits["default"])
        self.state_dir.mkdir(parents=True, exist_ok=True)
        # One database per site allows other sites to proceed while a request is in flight.
        with closing(sqlite3.connect(self.state_dir / f"{host}.sqlite3", timeout=60)) as state:
            state.execute("""
                CREATE TABLE IF NOT EXISTS budget (
                    id INTEGER PRIMARY KEY CHECK (id = 1), requests TEXT NOT NULL, paused_until REAL NOT NULL
                )
            """)
            state.execute("BEGIN IMMEDIATE")
            row = state.execute("SELECT requests, paused_until FROM budget WHERE id = 1").fetchone()
            history, paused_until = (json.loads(row[0]), row[1]) if row else ([], 0)
            now = self.clock()
            if paused_until > now:
                raise AccessPaused(f"{host} 暂停访问，剩余约 {int(paused_until - now) + 1} 秒")
            history = [started for started in history if started > now - DAY]
            midnight = now // DAY * DAY
            if sum(started >= midnight for started in history) >= limit["requests_per_day"]:
                raise AccessPaused(f"{host} 达到每日（UTC）{limit['requests_per_day']} 次请求上限")
            if history:
                wait = history[-1] + limit["interval_seconds"] - now
                if wait > 0:
                    self.sleep(wait)
            history.append(self.clock())
            try:
                with self.send(request, timeout=20) as response:
                    return response.read()
            except HTTPError as error:
                now = self.clock()
                if error.code in (401, 403):
                    paused_until = now + max(DAY, retry_delay(error.headers.get("Retry-After"), now))
                elif error.code == 429:
                    after = error.headers.get("Retry-After")
                    paused_until = now + (retry_delay(after, now) if after else limit.get("retry_429_seconds", DAY))
                elif 500 <= error.code <= 599:
                    after = error.headers.get("Retry-After")
                    paused_until = now + (retry_delay(after, now) if after else 3600)
                raise
            except (URLError, TimeoutError):
                paused_until = self.clock() + 3600
                raise
            finally:
                state.execute(
                    "INSERT OR REPLACE INTO budget (id, requests, paused_until) VALUES (1, ?, ?)",
                    (json.dumps(history), paused_until),
                )
                state.commit()


client = InstitutionHttp(
    ROOT / ".market-radar" / "institution-http",
    json.loads((ROOT / "config" / "institution_http_limits.json").read_text(encoding="utf-8")),
)
