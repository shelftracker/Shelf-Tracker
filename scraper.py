import json
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

BASE_URL = "https://bmstores.co.uk"
SITEMAP_URL = BASE_URL + "/dmnavigation/sitemap"
BASELINE_FILE = "products.json"
VANISHED_FILE = "vanished.json"
TEST_DEALS_FILE = "test_deals.json"

def extract_bm_code(href):
    url_match = re.search(r"-(\d{5,8})(?:[/?#]|$)", href)
    return url_match.group(1) if url_match else "N/A"

def url_to_readable_title(href):
    slug = href.rstrip("/").split("/")[-1]
    slug = re.sub(r"-(\d{5,8})$", "", slug)
    return slug.replace("-", " ").title()

def parse_pence(price_text):
    p_match = re.search(r"\b(\d+)\s*p\b", price_text.lower())
    if p_match:
        return int(p_match.group(1))
    gbp_match = re.search(r"£\s*0\.(\d{2})\b", price_text)
    if gbp_match:
        return int(gbp_match.group(1))
    return None

def fetch_all_bm_products():
    current_products = {}
    under_20p_items = []
    seen_test_codes = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        try:
            page.goto(SITEMAP_URL, timeout=60000)
            page.wait_for_timeout(4000)
            content = page.content()

            sub_sitemaps = re.findall(r"https?://[^<\s\"']*sitemap[^<\s\"']*", content)
            xml_blocks = [content]

            for sub_url in set(sub_sitemaps):
                if sub_url != SITEMAP_URL:
                    try:
                        page.goto(sub_url, timeout=60000)
                        page.wait_for_timeout(2000)
                        xml_blocks.append(page.content())
                    except Exception as sub_err:
                        print(f"Skipping sub-sitemap {sub_url}: {sub_err}")

            for block in xml_blocks:
                urls = re.findall(r"https?://(?:www\.)?bmstores\.co\.uk(/products/[^<\s\"']+)", block)
                for path in urls:
                    code = extract_bm_code(path)
                    if code != "N/A":
                        full_url = BASE_URL + path
                        current_products[path] = {
                            "title": url_to_readable_title(path),
                            "price": "Check B&M App",
                            "image": "",
                            "code": code,
                            "url": full_url,
                        }

            scan_pages = [
                BASE_URL + "/products/latest-deals",
                BASE_URL + "/products/latest-deals?page=2",
                BASE_URL + "/products/latest-deals?page=3",
                BASE_URL,
            ]
            for extra_url in scan_pages:
                try:
                    page.goto(extra_url, timeout=60000)
                    page.wait_for_timeout(4000)
                    soup = BeautifulSoup(page.content(), "html.parser")

                    for link_el in soup.select("a[href*='/products/']"):
                        href = link_el.get("href", "")
                        path = re.sub(r"^https?://(?:www\.)?bmstores\.co\.uk", "", href)
                        code = extract_bm_code(path)
                        if code == "N/A":
                            continue

                        parent = link_el.find_parent(["li", "div", "article"])
                        price_el = parent.select_one("[class*='price'], .price") if parent else None
                        price_str = price_el.get_text(" ", strip=True) if price_el else ""

                        img_el = link_el.select_one("img") or (parent.select_one("img") if parent else None)
                        img = ""
                        if img_el:
                            img = img_el.get("src") or img_el.get("data-src") or ""
                            if img.startswith("//"):
                                img = "https:" + img

                        title = link_el.get_text(" ", strip=True) or url_to_readable_title(path)

                        if path in current_products:
                            if price_str:
                                current_products[path]["price"] = price_str
                            if img:
                                current_products[path]["image"] = img

                        pence = parse_pence(price_str)
                        if pence is not None and pence <= 20 and code not in seen_test_codes:
                            seen_test_codes.add(code)
                            under_20p_items.append({
                                "title": title[:100],
                                "price": price_str,
                                "image": img,
                                "code": code,
                            })
                except Exception as e:
                    print(f"Extra scan note for {extra_url}: {e}")

        except Exception as e:
            print(f"Error reading sitemap: {e}")

        browser.close()
    return current_products, under_20p_items

def main():
    today_str = datetime.now(ZoneInfo("Europe/London")).strftime("%Y-%m-%d")

    baseline_data = {"date": "", "products": {}}
    if os.path.exists(BASELINE_FILE):
        with open(BASELINE_FILE, "r") as f:
            loaded = json.load(f)
            if "products" in loaded:
                baseline_data = loaded
            else:
                baseline_data = {"date": "yesterday", "products": loaded}

    vanished_history = []
    if os.path.exists(VANISHED_FILE):
        with open(VANISHED_FILE, "r") as f:
            vanished_history = json.load(f)

    new_products, under_20p_items = fetch_all_bm_products()
    print(f"Total active B&M products tracked: {len(new_products)}")
    print(f"Test deals <= 20p found: {len(under_20p_items)}")

    with open(TEST_DEALS_FILE, "w") as f:
        json.dump(under_20p_items, f, indent=2)

    if len(new_products) > 100:
        old_products = baseline_data.get("products", {})
        if len(old_products) > 100:
            already_logged_today = {
                (item.get("code"), item.get("vanished_date")) for item in vanished_history
            }

            newly_vanished = []
            for prod_path, info in old_products.items():
                if prod_path not in new_products:
                    if (info.get("code"), today_str) not in already_logged_today:
                        entry = info.copy()
                        entry["vanished_date"] = today_str
                        newly_vanished.append(entry)

            if newly_vanished:
                today_existing = [x for x in vanished_history if x.get("vanished_date") == today_str]
                older_days = [x for x in vanished_history if x.get("vanished_date") != today_str]
                vanished_history = today_existing + newly_vanished + older_days

        if baseline_data.get("date") != today_str or len(old_products) <= 100:
            with open(BASELINE_FILE, "w") as f:
                json.dump({"date": today_str, "products": new_products}, f, indent=2)

        with open(VANISHED_FILE, "w") as f:
            json.dump(vanished_history[:1000], f, indent=2)

if __name__ == "__main__":
    main()
