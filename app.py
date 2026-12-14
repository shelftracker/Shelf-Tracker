import hashlib
import hmac
import json
import os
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
if saved_token and hmac.compare_digest(str(saved_token), expected_token):
    st.session_state.unlocked = True

if not st.session_state.unlocked:
    st.title("📦 Shelf Tracker")
    pwd = st.text_input("Enter password", type="password")
    if pwd:
        if hmac.compare_digest(pwd, st.secrets["APP_PASSWORD"]):
            cookies.set(cookie_name, expected_token, max_age=60 * 60 * 24 * 30)
            st.session_state.unlocked = True
            st.rerun()
        else:
            st.error("Wrong password")
    st.stop()

st.title("📦 Shelf Tracker")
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
