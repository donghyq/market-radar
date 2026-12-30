"""Resolve public product feedback by verified storefront identity."""
import json
import re
from collections import Counter
from urllib.parse import urlencode

from collection_audit import write_collection_coverage, pause_source, source_paused
from collection_schedule import window_targets
from collectors.appstore_pages import scheduled_history
from collectors.public_institutions import fetch
from evidence.user_comments import (
    DAILY_REVIEW_WINDOW_HOURS, sample_daily_reviews, sample_public_reviews,
)
from enterprise_profiles import enterprise_profiles
from institution_rules import default_rules
from signal_time import MARKET_TIMEZONE, source_day


def product_manifest(root):
    path = root / "rules" / "enterprise" / "products.json"
    if not path.is_file():
        return {"products": []}
    rules = json.loads(path.read_text(encoding="utf-8"))
    companies = enterprise_profiles(root)
    products = rules["products"]
    if len({row["id"] for row in products}) != len(products):
        raise ValueError("产品 ID 重复")
    apps = [row for row in products if "app_id" in row]
    if len({row["app_id"] for row in apps}) != len(apps):
        raise ValueError("App Store ID 重复")
    if not 1 <= rules["review_window_pages"] <= 10:
        raise ValueError("应用评价分页范围无效")
    for product in products:
        if product["company"] not in companies or not re.fullmatch(r"[a-z0-9-]+", product["id"]):
            raise ValueError(f"无效的产品主体或 ID {product['id']}")
        if not product["name"].strip() or not product["form"].strip():
            raise ValueError(f"缺少产品名称或形态 {product['id']}")
        for field in ("store_name", "release_title"):
            if field in product:
                re.compile(product[field], re.I)
    return rules


def read_app(product, *, fetch_page=fetch):
    app_id = product["app_id"]
    query = urlencode({"id": app_id, "country": "cn", "entity": "software"})
    result = json.loads(fetch_page("https://itunes.apple.com/lookup?" + query))
    app = next((row for row in result["results"] if row.get("trackId") == app_id), None)
    if not app or not re.search(product["store_name"], app.get("trackName", ""), re.I):
        raise ValueError(f"应用目录的 ID 或名称无法确认 {app_id}")
    return app


def store_release(product, app):
    app_id = product["app_id"]
    version = app.get("version", "").strip()
    published = source_day(app.get("currentVersionReleaseDate", ""))
    if not version or not published:
        return None
    return dict(
        entity=product["company"], region=product["region"], publisher="App Store 应用目录",
        source_id=f"appstore-{app_id}-{version}", source_url=f"https://apps.apple.com/cn/app/id{app_id}",
        title=f"{product['name']} · {version}", source_topic="应用商店版本发布", published_at=published,
        status="版本已发布", summary=(app.get("releaseNotes") or "").strip()[:500],
    )


def listed_app_reviews(page, app_id):
    payload = re.search(r'<script\b[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', page, re.S)
    if not payload:
        raise ValueError(f"应用商店页面缺少公开数据 {app_id}")
    storefront = next((entry["data"] for entry in json.loads(payload[1])["data"] if
                       str(entry.get("intent", {}).get("id")) == str(app_id) and
                       entry["intent"].get("storefront") == "cn"), None)
    if storefront is None:
        raise ValueError(f"应用商店页面与产品不一致 {app_id}")
    parent = f"https://apps.apple.com/cn/app/id{app_id}"
    found = {}
    pending = [storefront]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        if not isinstance(item, dict):
            continue
        review = item.get("review") if item.get("sourceType") == "user" else None
        if not review or review.get("$kind") != "Review":
            pending.extend(item.values())
            continue
        ident, rating, body = str(review.get("id", "")), review.get("rating"), (review.get("contents") or "").strip()
        owner = ((review.get("moreAction") or {}).get("pageData") or {}).get("adamId")
        if not ident.isdecimal() or rating not in range(1, 6) or not body or (owner is not None and str(owner) != str(app_id)):
            continue
        title = (review.get("title") or "").strip()
        found[ident] = dict(channel="App Store", comment_id=ident, parent_url=parent, source_url=parent,
                            thread_id=str(app_id), content=f"{title}\n{body}" if title and title != body else body,
                            author_or_app=review.get("reviewerName") or "", commented_at=review.get("date") or "",
                            comment_time_source="appstore_product_page_review_date", source_metric=f"{rating} 星")
    return list(found.values())


def page_reviews(app_id):
    page = fetch(f"https://apps.apple.com/cn/app/id{app_id}").decode("utf-8")
    return listed_app_reviews(page, app_id)


def collect_feedback(conn, root, *, daily=None, read=read_app, reviews=None):
    from radar_cli import APPSTORE_DAILY_REVIEW_PAGES, fetch_appstore_reviews, save_appstore_feedback

    history = scheduled_history(root, conn, daily) if daily and reviews is None else None
    reviews = reviews or fetch_appstore_reviews
    rules = product_manifest(root)
    profiles = enterprise_profiles(root)
    products = [p for p in rules["products"] if p.get("app_id")]
    country_names = default_rules().country_names
    totals = {"products": 0, "signals": 0, "comments": 0, "failures": []}
    if daily:
        products = window_targets(products, "registered-products", daily)
    releases, coverage = [], []
    pages = APPSTORE_DAILY_REVIEW_PAGES if daily else rules.get("review_window_pages", 1)

    def read_product(product):
        app = read(product)
        cursor = history.start(product["app_id"]) if history else None
        try:
            options = {"cursor": cursor} if cursor else {}
            visible = reviews(product["app_id"], page_limit=pages, strict=True, review_sample=list, **options)
            if not daily and not visible:
                visible = page_reviews(product["app_id"])
            return app, visible, None, cursor
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return app, [], exc, None

    for product in products:
        if source_paused(root, "App Store"):
            coverage.append(dict(product=product["id"], catalog_status="cooldown", review_status="not_checked"))
            continue
        try:
            app, visible, review_error, cursor = read_product(product)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if getattr(exc, "code", None) in (401, 403, 429):
                pause_source(root, "App Store", "http_" + str(exc.code))
            totals["failures"].append(product["id"])
            print(f"[产品反响] {product['name']} 应用目录未获取：{exc}", flush=True)
            coverage.append(dict(product=product["id"], catalog_status="failed", review_status="not_checked"))
            continue
        if review_error:
            if getattr(review_error, "code", None) in (401, 403, 429):
                pause_source(root, "App Store", "http_" + str(review_error.code))
            totals["failures"].append(product["id"])
            print(f"[产品反响] {product['name']} 评价未获取：{review_error}", flush=True)
        region = country_names[profiles[product["company"]]["country"]]
        release = store_release({**product, "region": region}, app)
        if release:
            releases.append(release)
        details = {}
        with conn:
            if daily and review_error is None:
                sample, counts = sample_daily_reviews(conn, visible, as_of=daily)
                in_window = counts["review_rows_in_window"]
                after_dedup = counts["review_rows_after_dedup"]
                if after_dedup:
                    status = "sampled"
                elif in_window:
                    status = "already_collected"
                else:
                    status = "no_recent_reviews" if visible else "empty_feed"
                details = dict(visible_reviews=counts["review_rows_seen"], reviews_in_window=in_window,
                               reviews_after_dedup=after_dedup, sampled_reviews=counts["review_rows_sampled"],
                               visible_by_source_day=Counter(source_day(row.get("commented_at", "")) or "unknown"
                                                             for row in visible))
            elif review_error is not None:
                sample, status = [], "failed"
                details = dict(visible_reviews=None, reviews_in_window=None, reviews_after_dedup=None,
                               sampled_reviews=0, visible_by_source_day=None)
            else:
                sample = sample_public_reviews(visible)
                status = "sampled" if sample else "empty_feed"
            added, comments_added = save_appstore_feedback(conn, app, "消费级软件", product["name"], sample,
                                                          include_comment_count=True)
            totals["signals"] += added
            totals["comments"] += comments_added
            totals["products"] += 1
        if cursor:
            cursor.committed()
        coverage.append(dict(product=product["id"], catalog_status="read", review_status=status,
                             added_comments=comments_added, **details))
    if daily:
        if history:
            history.save()
        as_of = daily.astimezone(MARKET_TIMEZONE)
        write_collection_coverage(root, "product-feedback", {
            "source": "App Store", "review_pages": pages, "assigned_targets": len(products),
            "pagination": history.stats if history else {},
            "review_window_hours": DAILY_REVIEW_WINDOW_HOURS,
            "review_window_end": as_of.isoformat(timespec="seconds"),
            "reviews_per_source_day": None, "targets": coverage,
        }, day=as_of.date())
    return releases, totals
