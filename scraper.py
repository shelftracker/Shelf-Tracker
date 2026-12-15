"""
Shelf Tracker - scraper.py
Runs on GitHub several times a day. Each run it:
  1. reads the B&M catalogue,
  2. compares it with the PREVIOUS scan and logs what has vanished
     (with the time window: last seen -> gone by),
  3. collects photo + price for live items in small batches (so it is already
     saved by the time an item vanishes),
  4. saves everything for the website.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from shared import GROUP_PRIORITY, classify, format_pence

# ===========================================================================
# SETTINGS - safe to change
# ===========================================================================
LOW_PRICE_PENCE = 50            # "Low price" section: live items at or under this
RUN_SLOTS = ["23:17", "00:17", "08:17", "10:17", "13:17", "16:17", "19:17"]  # UK time
HEAVY_SLOTS = ["23:17", "10:17"]  # these runs also collect photos and prices
HEAVY_BATCH = 150               # products checked on a heavy run
MANUAL_BATCH = 40               # products checked when you press Run by hand
ENRICH_MAX_SECONDS = 7 * 60     # never spend longer than this collecting photos/prices
REFRESH_DAYS = 14               # re-check an item's price after this many days
VERIFY_VANISHED = True          # double-check a missing item's page before logging it
VERIFY_MAX = 60                 # most pages double-checked per run
MIN_KEEP_RATIO = 0.85           # a scan with fewer than 85% of the last scan's items is ignored
MAX_HISTORY = 5000              # how many vanished items to remember

BASE_URL = "https://bmstores.co.uk"
SITEMAP_URL = BASE_URL + "/dmnavigation/sitemap"
BASELINE_FILE = "products.json"
VANISHED_FILE = "vanished.json"
TEST_DEALS_FILE = "test_deals.json"   # the "low price" list
STATUS_FILE = "status.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
UK = ZoneInfo("Europe/London")


# ===========================================================================
# SMALL HELPERS
# ===========================================================================
def extract_bm_code(href):
    match = re.search(r"-(\d{5,8})(?:[/?#]|$)", href)
    return match.group(1) if match else "N/A"


def url_to_readable_title(href):
    slug = href.rstrip("/").split("/")[-1]
    slug = re.sub(r"-(\d{5,8})$", "", slug)
    return slug.replace("-", " ").title()


def abs_url(src):
    if not src:
        return ""
    src = src.strip()
    if src.startswith("data:"):
        return ""
    if src.startswith("//"):
        return "https:" + src
    if src.startswith("/"):
        return BASE_URL + src
    return src


def parse_prices(text):
    """Return (now_pence, was_pence) from text like 'WAS £10.00 NOW £5.00', '£5.00' or '20p'."""
    t = (text or "").lower().replace(",", "")
    if re.search(r"\d\s*for\s*£", t):          # "2 for £20" is not a single price
        return None, None
    t = re.sub(r"save\s*(?:up to\s*)?(?:£\s*\d+(?:\.\d+)?|\d+\s*p\b)", " ", t)
    t = re.sub(r"(?:£\s*\d+(?:\.\d+)?|\d+\s*p\b)\s*(?:/|per)\s*\d*\s*[a-z]+", " ", t)
    amounts = []
    for m in re.finditer(r"£\s*(\d+(?:\.\d{1,2})?)", t):
        amounts.append(int(round(float(m.group(1)) * 100)))
    for m in re.finditer(r"(?<![\d.£])(\d{1,3})\s*p\b", t):
        amounts.append(int(m.group(1)))
    amounts = [a for a in amounts if a > 0]
    if not amounts:
        return None, None
    now, was = min(amounts), max(amounts)
    return now, (was if was > now else None)


def to_pence(value):
    try:
        return int(round(float(str(value).strip()) * 100))
    except (TypeError, ValueError):
        return None


def read_meta(html):
    """Read the <meta> tags of a page into a dictionary."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {}
    for tag in soup.find_all("meta"):
        key = tag.get("property") or tag.get("name")
        val = tag.get("content")
        if key and val is not None and key not in meta:
            meta[key] = val
    return meta


def detect_run(now):
    """Work out which scheduled run this is. Returns (number, 'HH:MM') or (0, 'manual')."""
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return 0, "manual"
    best, best_diff = None, None
    for i, slot in enumerate(RUN_SLOTS):
        hour, minute = map(int, slot.split(":"))
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        gap = (now - target).total_seconds()
        diff = min(abs(gap), abs(gap + 86400), abs(gap - 86400))
        if best_diff is None or diff < best_diff:
            best, best_diff = i, diff
    if best_diff is not None and best_diff <= 90 * 60:
        return best + 1, RUN_SLOTS[best]
    return 0, "manual"


def normalise_old(path, info):
    """Tidy a product saved by an older version of the scraper."""
    info = dict(info)
    info.setdefault("title", url_to_readable_title(path))
    info.setdefault("code", extract_bm_code(path))
    info.setdefault("url", BASE_URL + path)
    price = info.get("price") or ""
    if price.strip().lower().startswith("check"):
        price = ""
    info["price"] = price
    if info.get("pence") is None and price:
        now_p, was_p = parse_prices(price)
        if now_p is not None:
            info["pence"] = now_p
            info["price"] = format_pence(now_p)
            if was_p:
                info["was_pence"] = was_p
    info["image"] = info.get("image") or ""
    return info


def tidy(info):
    """Drop empty values so the saved file stays small."""
    return {k: v for k, v in info.items() if v not in (None, "")}


# ===========================================================================
# LOADING AND SAVING
# ===========================================================================
def load_baseline():
    if not os.path.exists(BASELINE_FILE):
        return {}, {}
    with open(BASELINE_FILE, "r", encoding="utf-8") as f:
        loaded = json.load(f)
    if isinstance(loaded, dict) and "products" in loaded:
        meta = {k: v for k, v in loaded.items() if k != "products"}
        products = loaded["products"]
    else:
        meta, products = {}, loaded
    return meta, {path: normalise_old(path, info) for path, info in products.items()}


def load_list(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save_products(path, meta, products):
    """One product per line, so GitHub only has to store the lines that changed."""
    head = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))[:-1]
    lines = [
        json.dumps(k, ensure_ascii=False) + ":" +
        json.dumps(tidy(v), ensure_ascii=False, separators=(",", ":"))
        for k, v in products.items()
    ]
    _write(path, head + ',"products":{\n' + ",\n".join(lines) + "\n}}\n")


def save_list(path, items):
    lines = [json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in items]
    _write(path, "[\n" + ",\n".join(lines) + "\n]\n")


# ===========================================================================
# TALKING TO THE B&M WEBSITE
# ===========================================================================
class BMSite:
    def __init__(self, page):
        self.page = page

    def fetch_catalogue(self):
        """Every live product from the sitemap, plus prices/photos seen on the deals pages."""
        page = self.page
        products = {}

        page.goto(SITEMAP_URL, timeout=60000)
        page.wait_for_timeout(4000)
        content = page.content()
        blocks = [content]
        sub_sitemaps = set(re.findall(r"https?://[^<\s\"']*sitemap[^<\s\"']*", content))
        for sub_url in sorted(sub_sitemaps):
            if sub_url == SITEMAP_URL:
                continue
            try:
                page.goto(sub_url, timeout=60000)
                page.wait_for_timeout(2000)
                blocks.append(page.content())
            except Exception as err:
                print(f"Skipping sub-sitemap {sub_url}: {err}")

        for block in blocks:
            for path in re.findall(
                r"https?://(?:www\.)?bmstores\.co\.uk(/products/[^<\s\"']+)", block
            ):
                code = extract_bm_code(path)
                if code == "N/A":
                    continue
                products[path] = {
                    "title": url_to_readable_title(path),
                    "price": "",
                    "pence": None,
                    "was_pence": None,
                    "image": "",
                    "code": code,
                    "url": BASE_URL + path,
                }

        # Deals pages show prices and photos for some items
        for extra_url in [
            BASE_URL + "/products/latest-deals",
            BASE_URL + "/products/latest-deals?page=2",
            BASE_URL + "/products/latest-deals?page=3",
            BASE_URL,
        ]:
            try:
                page.goto(extra_url, timeout=60000)
                page.wait_for_timeout(4000)
                soup = BeautifulSoup(page.content(), "html.parser")
                for link_el in soup.select("a[href*='/products/']"):
                    href = link_el.get("href", "")
                    path = re.sub(r"^https?://(?:www\.)?bmstores\.co\.uk", "", href)
                    if path not in products:
                        continue
                    parent = link_el.find_parent(["li", "div", "article"])
                    price_el = parent.select_one("[class*='price'], .price") if parent else None
                    price_text = price_el.get_text(" ", strip=True) if price_el else ""
                    now_p, was_p = parse_prices(price_text)
                    info = products[path]
                    if now_p is not None:
                        info["pence"], info["price"] = now_p, format_pence(now_p)
                        info["was_pence"] = was_p
                    img_el = link_el.select_one("img") or (parent.select_one("img") if parent else None)
                    if img_el:
                        img = abs_url(img_el.get("src") or img_el.get("data-src") or "")
                        if img:
                            info["image"] = img
            except Exception as err:
                print(f"Extra scan note for {extra_url}: {err}")
        return products

    def still_live(self, url):
        """True = page still exists, False = gone, None = could not tell."""
        try:
            resp = self.page.goto(url, timeout=30000, wait_until="domcontentloaded")
            status = resp.status if resp else None
            if status in (404, 410):
                return False
            if status and status >= 500:
                return None
            meta = read_meta(self.page.content()[:120000])
            if meta.get("og:type") == "product" or "og:price:amount" in meta:
                return True
            return False
        except Exception as err:
            print(f"Could not check {url}: {err}")
            return None

    def enrich(self, products, limit, today_str, deadline):
        """Collect real title, photo and price from product pages (small batch per run)."""
        if limit <= 0:
            return 0
        cutoff = (datetime.strptime(today_str, "%Y-%m-%d") - timedelta(days=REFRESH_DAYS)).strftime("%Y-%m-%d")
        todo = []
        for path, info in products.items():
            checked = info.get("checked") or ""
            if not checked and (info.get("tries") or 0) >= 3:
                continue
            priority = GROUP_PRIORITY.get(classify(info["title"]), 9)
            if not checked:
                todo.append((0, priority, path))
            elif checked < cutoff:
                todo.append((1, priority, path))
        todo.sort()

        done, fails_in_a_row = 0, 0
        for _, _, path in todo[:limit]:
            if time.time() > deadline:
                print("Time cap reached - stopping photo/price collection for this run.")
                break
            if fails_in_a_row >= 5:
                print("Five errors in a row - the site may be blocking us. Stopping.")
                break
            info = products[path]
            try:
                resp = self.page.goto(info["url"], timeout=30000, wait_until="domcontentloaded")
                meta = read_meta(self.page.content()[:120000])
                fails_in_a_row = 0
                status = resp.status if resp else None
                is_product = meta.get("og:type") == "product" or "og:price:amount" in meta
                if status in (404, 410) or not is_product:
                    info["tries"] = (info.get("tries") or 0) + 1
                    continue
                amount = to_pence(meta.get("og:price:amount"))
                standard = to_pence(meta.get("og:price:standard_amount"))
                if amount is not None:
                    info["pence"] = amount
                    info["price"] = format_pence(amount)
                    info["was_pence"] = standard if (standard and standard > amount) else None
                img = abs_url(meta.get("og:image") or "")
                if img:
                    info["image"] = img
                title = (meta.get("og:title") or "").strip()
                if title:
                    info["title"] = title
                info["checked"] = today_str
                info.pop("tries", None)
                done += 1
            except Exception as err:
                fails_in_a_row += 1
                print(f"Could not read {info['url']}: {err}")
            self.page.wait_for_timeout(250)
        return done


# ===========================================================================
# THE MAIN LOGIC (kept separate from the browser so it can be tested)
# ===========================================================================
def merge_old_into_new(new_products, old_products):
    """Keep photos/prices already collected for items that are still live."""
    for path, info in new_products.items():
        old = old_products.get(path)
        if not old:
            continue
        if old.get("checked") and old.get("title"):
            info["title"] = old["title"]
        new_p, old_p = info.get("pence"), old.get("pence")
        take_new_price = new_p is not None and (
            not old.get("checked") or old_p is None or new_p < old_p
        )
        if not take_new_price:
            for key in ("price", "pence", "was_pence"):
                if old.get(key) not in (None, ""):
                    info[key] = old[key]
                else:
                    info[key] = None if key != "price" else ""
        if old.get("image") and (old.get("checked") or not info.get("image")):
            info["image"] = old["image"]
        for key in ("checked", "tries"):
            if old.get(key) and not info.get(key):
                info[key] = old[key]


def run_scan(site, old_products, old_scan_at, history, now, run_no, run_slot, batch):
    today_str = now.strftime("%Y-%m-%d")
    scan_at = now.isoformat(timespec="minutes")

    new_products = site.fetch_catalogue()
    print(f"Products found in this scan: {len(new_products)}")
    if len(new_products) < 100:
        print("Far too few products found - ignoring this scan.")
        return None
    if len(old_products) > 100 and len(new_products) < MIN_KEEP_RATIO * len(old_products):
        print(f"Only {len(new_products)} of {len(old_products)} products found - "
              "looks like a bad scan, so nothing was changed.")
        return None

    merge_old_into_new(new_products, old_products)

    # ----- what has vanished since the previous scan? -----
    newly_vanished = []
    if len(old_products) > 100:
        missing = [p for p in old_products if p not in new_products]
        print(f"Missing since the last scan: {len(missing)}")
        logged = {(i.get("code"), i.get("vanished_date")) for i in history}
        checked_pages = 0
        for path in missing:
            info = old_products[path]
            if VERIFY_VANISHED and checked_pages < VERIFY_MAX:
                checked_pages += 1
                status = site.still_live(info["url"])
                if status is not False:
                    new_products[path] = info      # still there (or unsure) - keep tracking
                    continue
            if (info.get("code"), today_str) in logged:
                continue
            newly_vanished.append({
                "title": info["title"],
                "price": info.get("price") or "Not recorded",
                "pence": info.get("pence"),
                "was": format_pence(info.get("was_pence")),
                "image": info.get("image") or "",
                "code": info["code"],
                "url": info["url"],
                "group": classify(info["title"]),
                "vanished_date": today_str,
                "caught_at": scan_at,
                "caught_time": now.strftime("%H:%M"),
                "last_seen_at": old_scan_at or "",
                "last_seen_time": old_scan_at[11:16] if old_scan_at else "",
                "run": run_no,
                "run_slot": run_slot,
            })
        print(f"Newly vanished: {len(newly_vanished)}")
    history = (newly_vanished + history)[:MAX_HISTORY]

    # ----- collect photos and prices while items are still live -----
    deadline = time.time() + ENRICH_MAX_SECONDS
    enriched = site.enrich(new_products, batch, today_str, deadline)
    print(f"Photos/prices collected this run: {enriched}")

    # ----- live items at or under the low-price limit -----
    low = []
    for path, info in new_products.items():
        pence = info.get("pence")
        if pence is not None and 0 < pence <= LOW_PRICE_PENCE:
            low.append({
                "title": info["title"],
                "price": format_pence(pence),
                "pence": pence,
                "was": format_pence(info.get("was_pence")),
                "image": info.get("image") or "",
                "code": info["code"],
                "url": info["url"],
                "group": classify(info["title"]),
                "checked": info.get("checked") or "",
            })
    low.sort(key=lambda x: (x["pence"], x["title"]))

    return {
        "products": new_products,
        "history": history,
        "low": low,
        "newly_vanished": len(newly_vanished),
        "enriched_this_run": enriched,
        "scan_at": scan_at,
        "today_str": today_str,
    }


def main():
    from playwright.sync_api import sync_playwright

    now = datetime.now(UK)
    run_no, run_slot = detect_run(now)
    if run_slot == "manual":
        batch = MANUAL_BATCH
    elif run_slot in HEAVY_SLOTS:
        batch = HEAVY_BATCH
    else:
        batch = 0
    print(f"Run: {run_slot} (batch of {batch} photos/prices) at {now:%Y-%m-%d %H:%M} UK time")

    old_meta, old_products = load_baseline()
    history = load_list(VANISHED_FILE)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        try:
            result = run_scan(BMSite(page), old_products, old_meta.get("scan_at", ""),
                              history, now, run_no, run_slot, batch)
        finally:
            browser.close()

    if result is None:
        print("Nothing saved this run.")
        sys.exit(0)

    products = result["products"]
    meta = {"date": result["today_str"], "scan_at": result["scan_at"], "run": run_slot}
    save_products(BASELINE_FILE, meta, products)
    save_list(VANISHED_FILE, result["history"])
    save_list(TEST_DEALS_FILE, result["low"])

    vanished_today = sum(1 for i in result["history"] if i.get("vanished_date") == result["today_str"])
    status = {
        "scan_at": result["scan_at"],
        "scan_date": result["today_str"],
        "run": run_no,
        "run_slot": run_slot,
        "total_tracked": len(products),
        "photos_prices_collected": sum(1 for i in products.values() if i.get("checked")),
        "vanished_this_run": result["newly_vanished"],
        "vanished_today": vanished_today,
        "low_price_count": len(result["low"]),
    }
    _write(STATUS_FILE, json.dumps(status, indent=1) + "\n")
    print("Saved. Status:", status)


if __name__ == "__main__":
    main()
