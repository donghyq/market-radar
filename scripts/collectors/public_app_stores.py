"""Collect catalog details and identified reviews visible on public store pages."""

import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from collection_audit import decode_response, error_code, pause_source, source_paused
from collectors.institution_http import AccessPaused, client, retry_delay
from collectors.consumer_sources import PRODUCT, read_public_page, save_catalog_item
from evidence.user_comments import sample_public_reviews
from radar_cli import strip_html
from signal_time import market_now, source_time


GOOGLE_PLAY = "https://play.google.com/store/apps/details"
TAPTAP = "https://www.taptap.cn"


def catalog_metadata(page, kind):
    for payload in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            item = json.loads(payload)
        except ValueError:
            continue
        nodes = item if isinstance(item, list) else [item]
        if isinstance(item, dict) and isinstance(item.get("@graph"), list):
            nodes = [item, *item["@graph"]]
        for node in nodes:
            if not isinstance(node, dict) or not node.get("name"):
                continue
            types = node.get("@type")
            if types == kind or (isinstance(types, list) and kind in types):
                return node
    raise ValueError("公开商店页没有商品资料")


# Rotate an application's non-US samples without sending more requests for active products.
REGIONS = (("de&gl=DE", "fr&gl=FR", "es&gl=ES"), ("zh_TW&gl=TW", "en_IN&gl=IN", "ja&gl=JP"))
MONTH_NAMES = {name: n for language in (
    "januar februar märz april mai juni juli august september oktober november dezember",
    "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
) for n, name in enumerate(language.split(), 1)}


def regional_pages(package, day):
    offset, group = divmod(day.toordinal() + sum(package.encode("utf-8")), len(REGIONS))
    choices = REGIONS[group]
    first = offset % len(choices)
    return choices[first:] + choices[:first]


def recent_region(conn, package, start, end):
    """Only reuse configured locales that supplied a dated, independently identified review."""
    allowed = {locale for group in REGIONS for locale in group}
    rows = conn.execute(
        "SELECT source_url FROM raw_comments WHERE channel='Google Play' AND parent_url=? "
        "AND commented_at BETWEEN ? AND ? ORDER BY commented_at DESC, comment_id",
        (f"{GOOGLE_PLAY}?id={package}", start, end))
    for url, in rows:
        locale = url.partition("&hl=")[2]
        if locale in allowed:
            return locale
    return ""


def review_day(label):
    match = re.search(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})", label)
    if match:
        day = "-".join(part.zfill(2) for part in match.groups())
        return source_time(day)[0]
    local = re.fullmatch(r"(\d{1,2})\.?\s+(?:de\s+)?([^\W\d_]+)\s+(?:de\s+)?(\d{4})", label.strip().casefold())
    if local and (month := MONTH_NAMES.get(local[2])):
        return source_time(f"{local[3]}-{month:02d}-{local[1].zfill(2)}")[0]
    for date_format in ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(label.strip(), date_format).date().isoformat()
        except ValueError:
            continue
    return ""


def google_play_reviews(page, url, package, metadata=None):
    reviews = (metadata or {}).get("review", [])
    for entry in reviews if isinstance(reviews, list) else [reviews]:
        if not isinstance(entry, dict):
            continue
        link = urlsplit(str(entry.get("url") or ""))
        query = parse_qs(link.query)
        if (link.netloc and link.hostname != "play.google.com") or ("id" in query and query["id"] != [package]):
            continue
        review_id = str(entry.get("reviewId") or query.get("reviewId", [""])[0])
        content = strip_html(str(entry.get("reviewBody") or ""))
        if not content or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", review_id):
            continue
        yield {
            "channel": "Google Play", "comment_id": review_id, "thread_id": package,
            "parent_url": url, "source_url": url + "&reviewId=" + review_id,
            "content": content, "commented_at": review_day(str(entry.get("datePublished") or "")),
            "comment_time_source": "google_play_review_date", "source_metric": "",
        }
    cards = re.finditer(r"""<header\b[^>]*\bdata-review-id=["']([a-z0-9_-]+)["'][^>]*>(.*?)</header>"""
                       r"""\s*<div\b[^>]*class=["'][^"']*\bh3YV2d\b[^"']*["'][^>]*>(.*?)</div>""", page, re.S | re.I)
    for card in cards:
        review_id, header, body = card.groups()
        if not (content := strip_html(body)):
            continue
        date = re.search(r"""<span\b[^>]*class=["'][^"']*\bbp9Aid\b[^"']*["'][^>]*>([^<]+)</span>""", header)
        if not date:
            date = re.search(r"""<time\b[^>]*datetime=["']([^"']+)""", header)
        rating = re.search(r'aria-label="(?:获评|Rated)\s*([1-5])\s*(?:颗星|stars?)', header)
        yield {
            "channel": "Google Play", "comment_id": review_id, "thread_id": package,
            "parent_url": url, "source_url": url + "&reviewId=" + review_id,
            "content": content, "commented_at": review_day(date[1]) if date else "",
            "comment_time_source": "google_play_review_date",
            "source_metric": f"{rating[1]} 星" if rating else "",
        }


def taptap_reviews(page, url, app_id):
    cards = re.split(r'<div\b[^>]*class="[^"<>]*\breview-item\s+review-item--in-app-tab"[^>]*>', page)[1:]
    for card in cards:
        review = re.search(r'<a\b[^>]*href="/review/(\d+)"[^>]*>(.*?)</a>', card, re.S)
        if not review or not (content := strip_html(review[2])):
            continue
        date = re.search(r'<span\b[^>]*class="[^"]*review-item__updated-time"[^>]*title="([^"]+)"', card)
        if not date:
            date = re.search(r'<span\b[^>]*class="review-item__modified-tip"[^>]*>([^<]+)</span>', card)
        day = review_day(date[1]) if date else ""
        yield {
            "channel": "TapTap", "comment_id": review[1], "thread_id": app_id,
            "parent_url": url, "source_url": f"{TAPTAP}/review/{review[1]}",
            "content": content, "commented_at": day,
            "comment_time_source": "taptap_review_update_date", "source_updated_at": day,
        }


def save_store_app(conn, channel, category, term, url, item, reviews, *, released="", release_source="",
                   review_sample=sample_public_reviews):
    rating = item.get("aggregateRating") or {}
    count = str(rating.get("ratingCount") or "")
    offers = item.get("offers") or []
    offer = offers[0] if isinstance(offers, list) and offers else offers
    price = str(offer.get("price") or "") if isinstance(offer, dict) else ""
    currency = offer.get("priceCurrency") if isinstance(offer, dict) else ""
    purchase = f"{currency} {price}" if currency and re.fullmatch(r"(?:[1-9]\d*(?:\.\d+)?|0\.\d*[1-9]\d*)", price) else ""
    title = strip_html(item["name"])
    return save_catalog_item(
        conn, channel, f"{PRODUCT} / {category}", term, url, title,
        strip_html(item.get("description") or "") or title,
        price=purchase, reviews=reviews, released=released, release_source=release_source, review_sample=review_sample,
        metric=f"平台总评 {count} 条" if count.isdecimal() else "平台目录信息",
    )


def read_play_page(url):
    """Keep discovery and product feedback on one host budget, without following redirects."""
    page = decode_response(client.fetch(url, follow_redirects=False, headers={"Accept": "text/html"}),
                           limit=3_000_000)
    if re.search(r'(?i)<title[^>]*>[^<]*(?:captcha|unusual traffic|before you continue|访问验证)', page[:30000]):
        raise PermissionError("Google Play 要求确认，暂停访问")
    return page


def collect_google_play(conn, targets, *, fetch=read_play_page, review_sample=sample_public_reviews,
                        audit=None, supplement=False, root=None):
    def backoff(exc):
        if isinstance(exc, AccessPaused):
            return "cooldown"
        if isinstance(exc, PermissionError):
            if root is not None:
                pause_source(root, "Google Play", "restricted", retry_seconds=86400)
            return "restricted"
        if root is not None and getattr(exc, "code", None) in (401, 403, 429):
            header = (getattr(exc, "headers", None) or {}).get("Retry-After")
            delay = retry_delay(header, time.time()) if header else 24 * 3600
            pause_source(root, "Google Play", error_code(exc), retry_seconds=delay)
        return error_code(exc)

    if root is not None and source_paused(root, "Google Play", check_backoff=True):
        if audit is not None:
            audit.append(dict(status="cooldown"))
        return
    for category, package in targets:
        check = dict(target=package, status="skipped")
        if audit is not None:
            audit.append(check)
        if not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", package):
            continue
        url = f"{GOOGLE_PLAY}?id={package}"
        chinese = url + "&hl=zh_CN&gl=US"
        try:
            check.update(pages=1, successful_pages=0)
            page = fetch(chinese)
            item = catalog_metadata(page, "SoftwareApplication")
            published_url = urlsplit(item.get("url") or "")
            if published_url.hostname != "play.google.com" or parse_qs(published_url.query).get("id") != [package]:
                raise ValueError("公开商店页没有对应应用")
            reviews = {row["comment_id"]: row for row in google_play_reviews(page, url, package, item)}
            check["successful_pages"] = 1
            locales = ["en_US&gl=US", "en_GB&gl=GB"] if supplement else ["en_US&gl=US"]
            now = market_now()
            start = (now - timedelta(hours=72)).date().isoformat()
            end = now.date().isoformat()
            if supplement:
                rotation = list(regional_pages(package, now.date()))
                previous = recent_region(conn, package, start, end)
                if previous:
                    # Keep two places for exploration and never repeat a locale in this run.
                    rotation = [previous] + [region for region in rotation if region != previous][:2]
                    check["recent_region"] = previous.split("&gl=")[1]
                locales.extend(rotation)
                check["supplemental_regions"] = []
            for index, locale in enumerate(locales):
                # Even if US/GB are stale, check one independent region before stopping.
                if index > 2 and not any(start <= row["commented_at"] <= end for row in reviews.values()):
                    break
                try:
                    check["pages"] += 1
                    localized = fetch(url + "&hl=" + locale)
                    metadata = None
                    if "application/ld+json" in localized:
                        metadata = catalog_metadata(localized, "SoftwareApplication")
                        target = urlsplit(metadata.get("url") or "")
                        if target.hostname != "play.google.com" or parse_qs(target.query).get("id") != [package]:
                            raise ValueError("公开商店页没有对应应用")
                    for row in google_play_reviews(localized, url, package, metadata):
                        row["source_url"] += "&hl=" + locale
                        if row["comment_id"] not in reviews or not reviews[row["comment_id"]]["commented_at"]:
                            reviews[row["comment_id"]] = row
                    check["successful_pages"] += 1
                    if index >= 2:
                        check["supplemental_pages"] = index - 1
                        check["supplemental_regions"].append(locale.split("&gl=")[1])
                except (OSError, ValueError) as exc:
                    check["status"] = backoff(exc)
                    if isinstance(exc, AccessPaused):
                        check["pages"] -= 1
                    print(f"[WARN] Google Play 地区页未获取 ({package}): {exc}")
                    break
            check["newest_visible_day"] = max((row["commented_at"] for row in reviews.values()), default="")
            check["undated"] = sum(not row["commented_at"] for row in reviews.values())
            counts = save_store_app(conn, "Google Play", category, package, url, item, reviews.values(), review_sample=review_sample)
            if check["status"] == "skipped":
                check["status"] = "read" if reviews else "empty"
            check.update(parsed=len(reviews), added=counts[1])
            yield counts
            if check["status"] in ("http_401", "http_403", "http_429", "cooldown", "restricted"):
                break
        except (OSError, ValueError, TypeError) as exc:
            check["status"] = backoff(exc)
            if isinstance(exc, AccessPaused):
                check["pages"] = 0
            print(f"[WARN] Google Play 公开页未获取 ({package}): {exc}")
            if check["status"] in ("http_401", "http_403", "http_429", "cooldown", "restricted"):
                break


def collect_taptap(conn, targets, *, fetch=read_public_page, review_sample=sample_public_reviews, audit=None):
    paused = False
    for category, app_id in targets:
        result = {"target": app_id, "status": "skipped"}
        if audit is not None:
            audit.append(result)
        if paused:
            result["status"] = "cooldown"
            continue
        if not re.fullmatch(r"[1-9]\d*", app_id):
            continue
        url = f"{TAPTAP}/app/{app_id}"
        try:
            page = fetch(url + "/review")
            item = catalog_metadata(page, "VideoGame")
            if str(item.get("@id", "")).rstrip("/") != url:
                raise ValueError("公开评价页没有对应商品")
            reviews = list(taptap_reviews(page, url, app_id))
            if not reviews and "/review/" in page:
                raise ValueError("评价页面结构变化")
            counts = save_store_app(conn, "TapTap", category, app_id, url, item, reviews,
                                    released=item.get("datePublished") or "", release_source="taptap_store_release",
                                    review_sample=review_sample)
            result.update(status="read" if reviews else "empty", parsed=len(reviews), added=counts[1])
            yield counts
        except (OSError, ValueError, TypeError) as exc:
            result["status"] = error_code(exc)
            paused = getattr(exc, "code", None) in (401, 403, 429)
            print(f"[WARN] TapTap 公开评价页未获取 ({app_id}): {exc}")
