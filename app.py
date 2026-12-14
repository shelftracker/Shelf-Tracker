import hashlib
import hmac
import json
import os
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo
import streamlit as st
from streamlit_cookies_controller import CookieController

st.set_page_config(page_title="Shelf Tracker", page_icon="📦")

cookies = CookieController()
cookie_name = "shelf_tracker_auth"
secret_key = st.secrets["COOKIE_SECRET"].encode("utf-8")
expected_token = hmac.new(
    secret_key,
    st.secrets["APP_PASSWORD"].encode("utf-8"),
    hashlib.sha256,
).hexdigest()

if "unlocked" not in st.session_state:
    st.session_state.unlocked = False

saved_token = cookies.get(cookie_name)

if saved_token is None and not st.session_state.unlocked:
    time.sleep(0.5)
    saved_token = cookies.get(cookie_name)

if saved_token and hmac.compare_digest(str(saved_token), expected_token):
    st.session_state.unlocked = True

if not st.session_state.unlocked:
    st.title("📦 Shelf Tracker")

    with st.form("login_form"):
        pwd = st.text_input("Enter password", type="password")
        submitted = st.form_submit_button("Submit")

    if submitted:
        if pwd and hmac.compare_digest(pwd, st.secrets["APP_PASSWORD"]):
            cookies.set(cookie_name, expected_token, max_age=60 * 60 * 24 * 365)
            st.session_state.unlocked = True
            st.success("Device remembered! Loading Shelf Tracker...")
            time.sleep(1)
            st.rerun()
        else:
            st.error("Wrong password")
    st.stop()

def render_product_image(img_url):
    if not img_url or not isinstance(img_url, str):
        return
    clean_url = img_url.strip()
    if clean_url.startswith("//"):
        clean_url = "https:" + clean_url
    elif clean_url.startswith("/"):
        clean_url = "https://bmstores.co.uk" + clean_url
    if clean_url.startswith("http"):
        try:
            st.image(clean_url, width=110)
        except Exception:
            pass

# ==========================================
# SHELF TRACKER DASHBOARD
# ==========================================
header_col1, header_col2 = st.columns([4, 1])
with header_col1:
    st.title("📦 Shelf Tracker")
with header_col2:
    st.write("")
    if st.button("Log Out"):
        cookies.remove(cookie_name)
        st.session_state.unlocked = False
        st.info("Logging out...")
        time.sleep(1)
        st.rerun()

if os.path.exists("products.json"):
    with open("products.json", "r") as f:
        base_info = json.load(f)
        total_tracked = len(base_info.get("products", {}))
        st.caption(f"✅ Active B&M Catalog Baseline: **{total_tracked:,}** products tracked")

st.write("Day-by-day record of B&M catalog removals.")

if os.path.exists("vanished.json"):
    with open("vanished.json", "r") as f:
        vanished = json.load(f)
else:
    vanished = []

if not vanished:
    st.info("No vanished items detected yet! Check back after the next automated scan.")
else:
    today_uk = datetime.now(ZoneInfo("Europe/London")).date()
    parsed_dates = []
    for item in vanished:
        d_str = item.get("vanished_date", "")
        try:
            parsed_dates.append(date.fromisoformat(d_str))
        except ValueError:
            pass

    min_date = min(parsed_dates) if parsed_dates else today_uk
    max_date = max(max(parsed_dates), today_uk) if parsed_dates else today_uk

    date_range = st.date_input(
        "Filter by Date Range (From → To):",
        value=(min_date, max_date),
        min_value=min_date,
        max_value=max_date,
    )

    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_date, end_date = date_range
    elif isinstance(date_range, tuple) and len(date_range) == 1:
        start_date = end_date = date_range[0]
    else:
        start_date = end_date = date_range

    filtered_items = []
    for item in vanished:
        d_str = item.get("vanished_date", "")
        try:
            item_date = date.fromisoformat(d_str)
            if start_date <= item_date <= end_date:
                filtered_items.append(item)
        except ValueError:
            filtered_items.append(item)

    if not filtered_items:
        st.warning("No vanished items found between those dates.")
    else:
        st.caption(f"Showing **{len(filtered_items)}** vanished item(s)")

        grouped = {}
        for item in filtered_items:
            d_key = item.get("vanished_date", "Unknown Date")
            grouped.setdefault(d_key, []).append(item)

        for d_key in sorted(grouped.keys(), reverse=True):
            try:
                pretty_date = date.fromisoformat(d_key).strftime("%A, %d %b %Y")
            except ValueError:
                pretty_date = d_key

            st.markdown(f"### 📅 {pretty_date}")

            for item in grouped[d_key]:
                col1, col2 = st.columns([1, 3])
                with col1:
                    render_product_image(item.get("image"))
                    st.caption("B&M Code:")
                    st.code(item.get("code", "N/A"), language=None)
                with col2:
                    st.subheader(item["title"])
                    st.write(f"**Yesterday's Price:** {item['price']}")
                st.divider()

# ==========================================
# TEMPORARY TEST SECTION: LIVE ITEMS <= 20p
# ==========================================
if os.path.exists("test_deals.json"):
    with open("test_deals.json", "r") as f:
        test_deals = json.load(f)
    if test_deals:
        st.markdown("---")
        st.markdown("### 🧪 Live Test: B&M Deals 20p or Under")
        st.caption(f"Found **{len(test_deals)}** live item(s) ≤ 20p during the test scan:")
        for item in test_deals:
            col1, col2 = st.columns([1, 3])
            with col1:
                render_product_image(item.get("image"))
                st.caption("B&M Code:")
                st.code(item.get("code", "N/A"), language=None)
            with col2:
                st.subheader(item["title"])
                st.write(f"**Price:** {item['price']}")
            st.divider()
