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
import io
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

try:
    from PIL import Image
except ImportError:          # photos are then saved as they come, without shrinking
    Image = None

from shared import GROUP_PRIORITY, classify, format_pence, guess_image

# ===========================================================================
# SETTINGS - safe to change
# ===========================================================================
LOW_PRICE_PENCE = 50            # "Low price" section: live items at or under this
RUN_SLOTS = ["23:17", "00:17", "08:17", "10:17", "13:17", "16:17", "19:17"]  # UK time
# How much photo/price collecting each run may do: (max seconds, max products)
BUDGETS = {"23:17": (20 * 60, 6000), "10:17": (8 * 60, 2000), "manual": (5 * 60, 300)}
DEFAULT_BUDGET = (3 * 60, 400)  # every other run: mostly just new items
THREADS = 8                     # downloads at the same time
PHOTO_DIR = "photos"            # our own saved photo copies
PHOTO_KEEP_DAYS = 7             # keep a photo this long after its item vanishes
PHOTO_SIZE = 320                # longest side in pixels
PHOTO_QUALITY = 72
REFRESH_DAYS = 14               # re-check an item's price after this many days
VERIFY_VANISHED = True          # double-check a missing item's page before logging it
VERIFY_MAX = 60                 # most pages double-checked per run
MIN_KEEP_RATIO = 0.85           # a scan with fewer than 85% of the last scan's items is ignored
MAX_HISTORY = 5000              # how many vanished items to remember
MAX_DROPS = 3000                # how many price drops to remember

BASE_URL = "https://bmstores.co.uk"
SITEMAP_URL = BASE_URL + "/dmnavigation/sitemap"
BASELINE_FILE = "products.json"
VANISHED_FILE = "vanished.json"
TEST_DEALS_FILE = "test_deals.json"   # the "low price" list
STATUS_FILE = "status.json"
DROPS_FILE = "price_drops.json"
REMOVED_FILE = "removed.json"   # items you cleared from the website
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "en-GB,en;q=0.9",
    "Referer": "https://www.bmstores.co.uk/",
}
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
    return {k: v for k, v in info.items() if v not in (None, "") and k != "deal"}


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


def load_dict(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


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
# PHOTOS
# ===========================================================================
def photo_path(code):
    return os.path.join(PHOTO_DIR, f"{code}.jpg")


def list_photos():
    if not os.path.isdir(PHOTO_DIR):
        return set()
    return {n[:-4] for n in os.listdir(PHOTO_DIR) if n.endswith(".jpg")}


def make_thumbnail(data):
    """Shrink a photo to a small JPEG. Returns None if the data is not a picture."""
    if not data:
        return None
    if Image is None:
        return data if data[:3] == b"\xff\xd8\xff" else None
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((PHOTO_SIZE, PHOTO_SIZE))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=PHOTO_QUALITY, optimize=True)
        return out.getvalue()
    except Exception:
        return None


def save_photo(code, data):
    os.makedirs(PHOTO_DIR, exist_ok=True)
    with open(photo_path(code), "wb") as f:
        f.write(data)


def clean_photos(live_codes, history, today_str):
    """Delete photos of items that vanished more than PHOTO_KEEP_DAYS days ago."""
    if not os.path.isdir(PHOTO_DIR):
        return 0
    cutoff = (datetime.strptime(today_str, "%Y-%m-%d") - timedelta(days=PHOTO_KEEP_DAYS)).strftime("%Y-%m-%d")
    keep = set(live_codes) | {h.get("code") for h in history if (h.get("vanished_date") or "") >= cutoff}
    removed = 0
    for name in os.listdir(PHOTO_DIR):
        if name.endswith(".jpg") and name[:-4] not in keep:
            try:
                os.remove(os.path.join(PHOTO_DIR, name))
                removed += 1
            except OSError:
                pass
    return removed


# ===========================================================================
# PRICE DROPS
# ===========================================================================
class DropLog:
    """Remembers every time an item's price went down."""

    def __init__(self, existing, scan_at, today_str, run_no, run_slot):
        self.items = list(existing)
        self.seen = {(d.get("code"), d.get("new_pence"), d.get("date")) for d in self.items}
        self.scan_at, self.today, self.run_no, self.run_slot = scan_at, today_str, run_no, run_slot

    def add(self, info, old, new):
        if old is None or new is None or new >= old:
            return
        key = (info["code"], new, self.today)
        if key in self.seen:
            return
        self.seen.add(key)
        self.items.insert(0, {
            "title": info["title"], "code": info["code"], "url": info["url"],
            "group": classify(info["title"]),
            "old_pence": old, "new_pence": new,
            "old": format_pence(old), "new": format_pence(new),
            "was": format_pence(info.get("was_pence")),
            "image": info.get("image") or "",
            "date": self.today, "at": self.scan_at, "time": self.scan_at[11:16],
            "run": self.run_no, "run_slot": self.run_slot,
        })


def apply_meta(info, meta, today_str, droplog=None):
    """Copy price, title and photo link from a product page's <meta> tags."""
    old = info.get("pence")
    amount = to_pence(meta.get("og:price:amount"))
    standard = to_pence(meta.get("og:price:standard_amount"))
    if amount is not None:
        if droplog and old is not None:
            droplog.add(info, old, amount)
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


# ===========================================================================
# FAST COLLECTION OF PHOTOS AND PRICES (many at the same time)
# ===========================================================================
_local = threading.local()


def _session():
    sess = getattr(_local, "sess", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(HEADERS)
        _local.sess = sess
    return sess


def collect_one(info, need_page, need_photo):
    """Read one product page (price, photo address) and/or download its photo."""
    out = {"status": None, "meta": None, "photo": None, "photo_url": ""}
    sess = _session()
    if need_page:
        try:
            r = sess.get(info["url"], timeout=20)
            out["status"] = r.status_code
            if r.status_code == 200:
                meta = read_meta(r.text[:150000])
                if meta.get("og:type") == "product" or "og:price:amount" in meta:
                    out["meta"] = meta
        except Exception as err:
            out["error"] = str(err)
    if need_photo:
        urls = []
        for u in ((out["meta"] or {}).get("og:image"), info.get("image"), guess_image(info["url"])):
            u = abs_url(u or "")
            if u and u not in urls:
                urls.append(u)
        for u in urls:
            try:
                r = sess.get(u, timeout=20)
                if r.status_code == 200 and "image" in r.headers.get("content-type", ""):
                    data = make_thumbnail(r.content)
                    if data:
                        out["photo"], out["photo_url"] = data, u
                        break
            except Exception:
                pass
    return out


def collect_all(products, have, today_str, deadline, max_items, droplog):
    """Collect photos/prices for as many items as the budget allows. Returns stats."""
    cutoff = (datetime.strptime(today_str, "%Y-%m-%d") - timedelta(days=REFRESH_DAYS)).strftime("%Y-%m-%d")
    queue = []
    for path, info in products.items():
        checked = info.get("checked") or ""
        need_page = bool((not checked and (info.get("tries") or 0) < 3) or (checked and checked < cutoff))
        need_photo = info["code"] not in have and (info.get("ptries") or 0) < 3
        if need_page or need_photo:
            queue.append((
                0 if info.get("deal") else 1,                       # deals pages first
                GROUP_PRIORITY.get(classify(info["title"]), 9),     # then toys, stationery...
                1 if checked else 0,
                path, need_page, need_photo,
            ))
    queue.sort()
    queue = queue[:max_items]
    stats = {"queued": len(queue), "pages": 0, "photos": 0, "blocked": False}
    stop = threading.Event()

    def work(item):
        if stop.is_set() or time.time() > deadline:
            return item, None
        return item, collect_one(products[item[3]], item[4], item[5])

    bad_in_a_row = 0
    with ThreadPoolExecutor(THREADS) as pool:
        for item, res in pool.map(work, queue):
            if res is None:
                continue
            _, _, _, path, need_page, need_photo = item
            info = products[path]
            if need_page:
                if res["meta"]:
                    bad_in_a_row = 0
                    stats["pages"] += 1
                    apply_meta(info, res["meta"], today_str, droplog)
                elif res["status"] is not None and not stop.is_set():
                    info["tries"] = (info.get("tries") or 0) + 1     # page exists but is not a product
                    bad_in_a_row = 0
                else:
                    bad_in_a_row += 1                                # error or blocked
                    if bad_in_a_row >= 25 and not stop.is_set():
                        stop.set()
                        stats["blocked"] = True
                        print("25 errors in a row - the site may be blocking quick downloads.")
            if need_photo:
                if res["photo"]:
                    save_photo(info["code"], res["photo"])
                    have.add(info["code"])
                    stats["photos"] += 1
                elif not stop.is_set():
                    info["ptries"] = (info.get("ptries") or 0) + 1
    return stats


# ===========================================================================
# TALKING TO THE B&M WEBSITE (browser)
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

        # Deals pages show prices and photos for some items (these tend to vanish soon)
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
                    if "latest-deals" in extra_url:
                        info["deal"] = True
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

    def enrich(self, products, limit, today_str, deadline, have, droplog):
        """Slow backup (browser): used only if the fast downloads get blocked."""
        if limit <= 0:
            return 0
        todo = []
        for path, info in products.items():
            if not info.get("checked") and (info.get("tries") or 0) < 3:
                todo.append((GROUP_PRIORITY.get(classify(info["title"]), 9), path))
        todo.sort()
        done, fails = 0, 0
        for _, path in todo[:limit]:
            if time.time() > deadline or fails >= 5:
                break
            info = products[path]
            try:
                resp = self.page.goto(info["url"], timeout=30000, wait_until="domcontentloaded")
                meta = read_meta(self.page.content()[:120000])
                fails = 0
                status = resp.status if resp else None
                if status in (404, 410) or not (meta.get("og:type") == "product" or "og:price:amount" in meta):
                    info["tries"] = (info.get("tries") or 0) + 1
                    continue
                apply_meta(info, meta, today_str, droplog)
                if info["code"] not in have and info.get("image"):
                    try:
                        data = make_thumbnail(self.page.request.get(info["image"]).body())
                        if data:
                            save_photo(info["code"], data)
                            have.add(info["code"])
                    except Exception:
                        pass
                done += 1
            except Exception as err:
                fails += 1
                print(f"Could not read {info['url']}: {err}")
            self.page.wait_for_timeout(250)
        return done


# ===========================================================================
# THE MAIN LOGIC (kept separate from the browser so it can be tested)
# ===========================================================================
def merge_old_into_new(new_products, old_products, droplog=None):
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
        if take_new_price:
            if droplog and old_p is not None:
                droplog.add(info, old_p, new_p)
        else:
            for key in ("price", "pence", "was_pence"):
                if old.get(key) not in (None, ""):
                    info[key] = old[key]
                else:
                    info[key] = None if key != "price" else ""
        if old.get("image") and (old.get("checked") or not info.get("image")):
            info["image"] = old["image"]
        for key in ("checked", "tries", "ptries"):
            if old.get(key) and not info.get(key):
                info[key] = old[key]


def run_scan(site, old_products, old_scan_at, history, drops, have, now, run_no, run_slot, budget):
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

    droplog = DropLog(drops, scan_at, today_str, run_no, run_slot)
    merge_old_into_new(new_products, old_products, droplog)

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
    seconds, max_items = budget
    deadline = time.time() + seconds
    stats = collect_all(new_products, have, today_str, deadline, max_items, droplog)
    if stats["blocked"]:
        stats["backup_pages"] = site.enrich(new_products, 60, today_str, min(deadline, time.time() + 240), have, droplog)
    print(f"Collection: {stats}")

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
        "drops": droplog.items[:MAX_DROPS],
        "newly_vanished": len(newly_vanished),
        "stats": stats,
        "scan_at": scan_at,
        "today_str": today_str,
    }


def main():
    from playwright.sync_api import sync_playwright

    now = datetime.now(UK)
    run_no, run_slot = detect_run(now)
    budget = BUDGETS.get(run_slot, DEFAULT_BUDGET)
    print(f"Run: {run_slot} (collecting up to {budget[1]} items / {budget[0] // 60} min) "
          f"at {now:%Y-%m-%d %H:%M} UK time")

    old_meta, old_products = load_baseline()
    removed = load_dict(REMOVED_FILE)
    removed_items = removed.get("items") or {}
    history = [h for h in load_list(VANISHED_FILE)
               if f"{h.get('code')}|{h.get('vanished_date')}" not in removed_items]
    drops = load_list(DROPS_FILE)
    have = list_photos()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        try:
            result = run_scan(BMSite(page), old_products, old_meta.get("scan_at", ""),
                              history, drops, have, now, run_no, run_slot, budget)
        finally:
            browser.close()

    if result is None:
        print("Nothing saved this run.")
        sys.exit(0)

    products = result["products"]
    today_str = result["today_str"]
    meta = {"date": today_str, "scan_at": result["scan_at"], "run": run_slot}
    save_products(BASELINE_FILE, meta, products)
    save_list(VANISHED_FILE, result["history"])
    save_list(TEST_DEALS_FILE, result["low"])
    save_list(DROPS_FILE, result["drops"])

    deleted = clean_photos({i["code"] for i in products.values()}, result["history"], today_str)
    have = list_photos()

    keep_after = (now - timedelta(days=14)).isoformat(timespec="minutes")
    pruned = {k: v for k, v in removed_items.items() if str(v) >= keep_after}
    if pruned != removed_items:
        _write(REMOVED_FILE, json.dumps({"items": pruned}, indent=1) + "\n")

    status = {
        "scan_at": result["scan_at"],
        "scan_date": today_str,
        "run": run_no,
        "run_slot": run_slot,
        "total_tracked": len(products),
        "photos_prices_collected": sum(1 for i in products.values() if i.get("checked")),
        "photos_saved": len(have),
        "photos_deleted_this_run": deleted,
        "vanished_this_run": result["newly_vanished"],
        "vanished_today": sum(1 for i in result["history"] if i.get("vanished_date") == today_str),
        "price_drops_today": sum(1 for d in result["drops"] if d.get("date") == today_str),
        "low_price_count": len(result["low"]),
        "collection": result["stats"],
    }
    _write(STATUS_FILE, json.dumps(status, indent=1) + "\n")
    print("Saved. Status:", status)


if __name__ == "__main__":
    main()
