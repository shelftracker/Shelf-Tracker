import json
import os
from datetime import datetime
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

URL = "https://bmstores.co.uk"
DATA_FILE = "products.json"
VANISHED_FILE = "vanished.json"

def scrape_bm():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        page.goto(URL, timeout=60000)
        page.wait_for_timeout(5000)
        
        html = page.content()
        browser.close()

    soup = BeautifulSoup(html, "html.parser")
    current_products = {}

    for item in soup.select("[data-product-id], .product-item, .product-card"):
        title_el = item.select_one("h2, h3, .product-title, .title")
        price_el = item.select_one(".price, .product-price")
        img_el = item.select_one("img")
        link_el = item.select_one("a")

        if title_el:
            title = title_el.get_text(strip=True)
            price = price_el.get_text(strip=True) if price_el else "N/A"
            img = img_el.get("src") or img_el.get("data-src") if img_el else ""
            link = link_el.get("href") if link_el else ""
            
            prod_id = link if link else title
            current_products[prod_id] = {
                "title": title,
                "price": price,
                "image": img,
                "last_seen": datetime.now().strftime("%Y-%m-%d")
            }
    return current_products

def main():
    old_products = {}
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as f:
            old_products = json.load(f)

    vanished_history = []
    if os.path.exists(VANISHED_FILE):
        with open(VANISHED_FILE, "r") as f:
            vanished_history = json.load(f)

    new_products = scrape_bm()

    if len(new_products) > 0:
        for prod_id, info in old_products.items():
            if prod_id not in new_products:
                info["vanished_date"] = datetime.now().strftime("%Y-%m-%d")
                vanished_history.insert(0, info)

        with open(DATA_FILE, "w") as f:
            json.dump(new_products, f, indent=2)
        with open(VANISHED_FILE, "w") as f:
            json.dump(vanished_history[:100], f, indent=2)

if __name__ == "__main__":
    main()
