import streamlit as st
import json
import os

st.set_page_config(page_title="Shelf Tracker", page_icon="📦")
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
