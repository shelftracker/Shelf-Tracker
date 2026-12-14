import json
import os
from datetime import datetime
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

URLS = [
    "https://bmstores.co.uk",
    "https://bmstores.co.uk"
]
BASELINE_FILE = "products.json"
VANISHED_FILE = "vanished.json"

def scrape_bm():
    current_products = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        for url in URLS:
            try:
                page.goto(url, timeout=60000)
                page.wait_for_timeout(6000)
                soup = BeautifulSoup(page.content(), "html.parser")

                for link_el in soup.select("a[href*='/products/']"):
                    href = link_el.get("href", "")
                    if href.count("/") < 2 or "deals" in href.split("/")[-1]:
                        continue
                    title = link_el.get_text(" ", strip=True)
                    img_el = link_el.select_one("img") or (link_el.find_parent().select_one("img") if link_el.find_parent() else None)
                    if not title and img_el:
                        title = img_el.get("alt", "").strip()
                    if title and len(title) > 3:
                        parent = link_el.find_parent(["li", "div", "article"])
                        price_el = parent.select_one("[class*='price'], .price") if parent else None
                        price = price_el.get_text(strip=True) if price_el else "Check Store"
                        img = (img_el.get("src") or img_el.get("data-src") or "") if img_el else ""
                        if img.startswith("//"):
                            img = "https:" + img
                        current_products[href] = {
                            "title": title[:100],
                            "price": price,
                            "image": img
                        }
            except Exception as e:
                print(f"Error scraping {url}: {e}")

        browser.close()
    return current_products

def main():
    today_str = datetime.now().strftime("%Y-%m-%d")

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

    new_products = scrape_bm()
    print(f"Found {len(new_products)} products")

    if len(new_products) > 0:
        old_products = baseline_data.get("products", {})
        already_logged_today = {
            (item["title"], item.get("vanished_date")) for item in vanished_history
        }

        for prod_id, info in old_products.items():
            if prod_id not in new_products:
                if (info["title"], today_str) not in already_logged_today:
                    entry = info.copy()
                    entry["vanished_date"] = today_str
                    vanished_history.insert(0, entry)

        if baseline_data.get("date") != today_str:
            with open(BASELINE_FILE, "w") as f:
                json.dump({"date": today_str, "products": new_products}, f, indent=2)

        with open(VANISHED_FILE, "w") as f:
            json.dump(vanished_history[:100], f, indent=2)

if __name__ == "__main__":
    main()
