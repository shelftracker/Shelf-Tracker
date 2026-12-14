import hashlib
import hmac
import json
import os
import time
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

# Check for the saved cookie
saved_token = cookies.get(cookie_name)

# Give the browser a split second to hand over cookies if needed
if saved_token is None and not st.session_state.unlocked:
    time.sleep(0.5)
    saved_token = cookies.get(cookie_name)

if saved_token and hmac.compare_digest(str(saved_token), expected_token):
    st.session_state.unlocked = True

if not st.session_state.unlocked:
    st.title("📦 Shelf Tracker")
    
    # Using a form gives you a clickable button AND supports pressing Enter
    with st.form("login_form"):
        pwd = st.text_input("Enter password", type="password")
        submitted = st.form_submit_button("Submit")
        
    if submitted:
        if pwd and hmac.compare_digest(pwd, st.secrets["APP_PASSWORD"]):
            # Save cookie for 365 days (1 year)
            cookies.set(cookie_name, expected_token, max_age=60 * 60 * 24 * 365)
            st.session_state.unlocked = True
            st.success("Device remembered! Loading Shelf Tracker...")
            # Pause so the browser finishes saving the cookie before reloading
            time.sleep(1)
            st.rerun()
        else:
            st.error("Wrong password")
    st.stop()

# ==========================================
# SHELF TRACKER DASHBOARD
# ==========================================
header_col1, header_col2 = st.columns([4, 1])
with header_col1:
    st.title("📦 Shelf Tracker")
with header_col2:
    st.write("")  # Adds slight top spacing to align with the title
    if st.button("Log Out"):
        cookies.remove(cookie_name)
        st.session_state.unlocked = False
        st.info("Logging out...")
        time.sleep(1)
        st.rerun()

st.write("Items removed from the online catalog since yesterday.")

if os.path.exists("vanished.json"):
    with open("vanished.json", "r") as f:
        vanished = json.load(f)
else:
    vanished = []

if not vanished:
    st.info("No vanished items detected yet! Check back after the next automated scan.")
else:
    for item in vanished:
        col1, col2 = st.columns([1, 3])
        with col1:
            if item.get("image"):
                st.image(item["image"], width=100)
        with col2:
            st.subheader(item["title"])
            st.write(f"**Yesterday's Price:** {item['price']}")
            st.caption(f"Removed on: {item.get('vanished_date', 'Today')}")
        st.divider()
