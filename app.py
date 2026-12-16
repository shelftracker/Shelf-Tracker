"""
Shelf Tracker - app.py
The website. Reads the files the scraper saves (vanished.json, test_deals.json,
status.json, results.json) and shows them as a photo grid.
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
import streamlit as st
from streamlit_cookies_controller import CookieController

from shared import GROUP_EMOJI, GROUP_ORDER, classify, guess_image

st.set_page_config(page_title="Shelf Tracker", page_icon="📦", layout="wide")

# ==========================================
# LOGIN (unchanged)
# ==========================================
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

# ==========================================
# SETTINGS
# ==========================================
UK = ZoneInfo("Europe/London")
LOW_PRICE_LABEL = "50p"        # keep in step with LOW_PRICE_PENCE in scraper.py
PAGE_SIZE = 20                 # items shown per group before "Show more"
DEFAULT_DAYS_SHOWN = 3         # the date filter starts on the last few days
RESULT_OPTIONS = ["Not found", "10p", "£1", "Normal price"]
RESULT_ICON = {"Not found": "🟢", "10p": "🟡", "£1": "🔵", "Normal price": "⚪"}
RESULTS_FILE = "results.json"

# ==========================================
# LOOK
# ==========================================
CSS = """<style>
.block-container, [data-testid="stMainBlockContainer"]{max-width:1250px;padding-top:2rem}
.sx-hero{background:linear-gradient(135deg,#0a3d91 0%,#1f6ae1 65%,#ffc400 170%);color:#fff;border-radius:18px;padding:22px 26px}
.sx-hero-title{font-size:2.1rem;font-weight:800;line-height:1.1}
.sx-hero-sub{opacity:.92;margin-top:6px;font-size:1.02rem}
.sx-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:14px 0}
.sx-stat{border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.07);border-radius:14px;padding:12px 14px}
.sx-stat b{display:block;font-size:1.5rem;line-height:1.25}
.sx-stat span{font-size:.8rem;opacity:.75}
.sx-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:14px;margin:6px 0 14px}
@media (max-width:1000px){.sx-grid{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media (max-width:640px){.sx-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.sx-stats{grid-template-columns:repeat(2,minmax(0,1fr))}.sx-hero-title{font-size:1.6rem}}
.sx-card{border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.07);border-radius:14px;overflow:hidden;display:flex;flex-direction:column;box-shadow:0 1px 4px rgba(0,0,0,.10)}
.sx-img{position:relative;aspect-ratio:1/1;display:flex;align-items:center;justify-content:center;background:rgba(255,255,255,.92);font-size:2rem}
.sx-img img{position:absolute;top:0;left:0;width:100%;height:100%;object-fit:contain;background:#fff}
.sx-body{padding:10px 11px 12px;display:flex;flex-direction:column;gap:6px}
.sx-badge{display:inline-block;align-self:flex-start;background:#ffc400;color:#1a1a1a;font-weight:700;font-size:.72rem;padding:2px 8px;border-radius:999px}
.sx-badge.live{background:#16a34a;color:#fff}
.sx-title{font-weight:700;font-size:.92rem;line-height:1.25;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:2.5em}
.sx-now{color:#e11d2e;font-weight:800;font-size:1.15rem}
.sx-none{opacity:.6;font-size:.85rem}
.sx-was{opacity:.6;text-decoration:line-through;margin-left:8px;font-size:.85rem}
.sx-code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.85rem;background:rgba(128,128,128,.18);border-radius:8px;padding:4px 8px;user-select:all;-webkit-user-select:all;cursor:copy;align-self:flex-start}
.sx-time{font-size:.72rem;opacity:.75;line-height:1.3}
.sx-note{font-size:.74rem;font-weight:600;color:#d97706}
.sx-result{font-size:.76rem;font-weight:700}
</style>"""
st.markdown(CSS, unsafe_allow_html=True)


# ==========================================
# LOADING DATA
# ==========================================
@st.cache_data(ttl=120, show_spinner=False)
def _read_json(path, modified):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load(path, default):
    if not os.path.exists(path):
        return default
    try:
        return _read_json(path, os.path.getmtime(path))
    except Exception:
        return default


def parse_pence(text):
    amounts = [int(round(float(m) * 100)) for m in re.findall(r"£\s*(\d+(?:\.\d+)?)", text or "")]
    amounts += [int(m) for m in re.findall(r"(?<![\d.£])(\d{1,3})\s*p\b", (text or "").lower())]
    amounts = [a for a in amounts if a > 0]
    return min(amounts) if amounts else None


def clean_image(src):
    src = (src or "").strip()
    if src.startswith("//"):
        src = "https:" + src
    elif src.startswith("/"):
        src = "https://bmstores.co.uk" + src
    return src if src.startswith("http") else ""


def prepare(raw):
    """Make every item (old or new) look the same to the rest of the page."""
    item = dict(raw)
    item["title"] = str(item.get("title") or "Unknown item")
    item["code"] = str(item.get("code") or "N/A")
    price = str(item.get("price") or "").strip()
    if not price or price.lower().startswith("check") or price.lower() == "not recorded":
        price = ""
    item["price_text"] = price
    pence = item.get("pence")
    item["pence_val"] = pence if isinstance(pence, int) else (parse_pence(price) if price else None)
    item["image_url"] = clean_image(item.get("image")) or guess_image(item.get("url") or "")
    group = item.get("group")
    item["group_name"] = group if group in GROUP_ORDER else classify(item["title"])
    item["date_text"] = str(item.get("vanished_date") or "Unknown Date")
    item["caught_sort"] = str(item.get("caught_at") or "")
    return item


def parse_iso(text):
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def window_text(item):
    """'Last seen 23:17 Mon -> Gone by 00:21 - Run 2' (or 'Time not recorded')."""
    caught = item.get("caught_time")
    if not caught:
        return "Time not recorded"
    parts = []
    seen = parse_iso(item.get("last_seen_at"))
    if seen:
        label = seen.strftime("%H:%M")
        if seen.date().isoformat() != item.get("vanished_date"):
            label += seen.strftime(" %a")
        parts.append(f"Last seen {label}")
    parts.append(f"Gone by {caught}")
    text = " → ".join(parts)
    if item.get("run_slot") == "manual":
        text += " · manual scan"
    elif item.get("run"):
        text += f" · Run {item['run']}"
    return text


def pretty_date(text):
    try:
        return date.fromisoformat(text).strftime("%A, %d %b %Y")
    except ValueError:
        return text


# ==========================================
# RESULT LOG (what you found in store)
# ==========================================
def get_results():
    saved = load(RESULTS_FILE, {})
    merged = dict(saved) if isinstance(saved, dict) else {}
    merged.update(st.session_state.get("my_results", {}))
    return merged


def logging_is_set_up():
    try:
        return bool(st.secrets.get("GITHUB_TOKEN")) and bool(st.secrets.get("GITHUB_REPO"))
    except Exception:
        return False


def save_result(code, title, result):
    """Add one line to results.json on GitHub. Returns (ok, message)."""
    try:
        token = st.secrets["GITHUB_TOKEN"]
        repo = st.secrets["GITHUB_REPO"]
        try:
            branch = st.secrets.get("GITHUB_BRANCH") or "main"
        except Exception:
            branch = "main"
        url = f"https://api.github.com/repos/{repo}/contents/{RESULTS_FILE}"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        for _ in range(2):
            got = requests.get(url, headers=headers, params={"ref": branch}, timeout=20)
            sha, data = None, {}
            if got.status_code == 200:
                sha = got.json()["sha"]
                data = json.loads(base64.b64decode(got.json()["content"]).decode("utf-8"))
            elif got.status_code != 404:
                return False, f"GitHub said no ({got.status_code}). Check the token settings."
            data[code] = {
                "result": result,
                "title": title,
                "at": datetime.now(UK).isoformat(timespec="minutes"),
            }
            body = {
                "message": f"Result for {code}: {result}",
                "content": base64.b64encode(json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8")).decode("ascii"),
                "branch": branch,
            }
            if sha:
                body["sha"] = sha
            put = requests.put(url, headers=headers, json=body, timeout=20)
            if put.status_code in (200, 201):
                return True, "Saved."
            if put.status_code != 409:
                return False, f"GitHub said no ({put.status_code}). Check the token settings."
        return False, "GitHub was busy. Please try again."
    except Exception as err:
        return False, f"Could not save: {err}"


# ==========================================
# CARDS AND GRIDS
# ==========================================
def card_html(item, kind, results):
    e = html.escape
    img = item["image_url"]
    photo = f'<img src="{e(img, quote=True)}" alt="" loading="lazy" referrerpolicy="no-referrer">' if img else ""
    if item["price_text"]:
        price = f'<span class="sx-now">{e(item["price_text"])}</span>'
        if item.get("was"):
            price += f'<span class="sx-was">{e(str(item["was"]))}</span>'
    else:
        price = '<span class="sx-none">Price not recorded</span>'

    if kind == "low":
        badge = '<span class="sx-badge live">LIVE on website</span>'
        extra = ""
    else:
        badge = f'<span class="sx-badge">Gone by {e(item["caught_time"])}</span>' if item.get("caught_time") else ""
        extra = f'<div class="sx-time">{e(window_text(item))}</div>'
        if kind == "furniture":
            extra += '<div class="sx-note">💷 Scan in store: could be £1</div>'

    chip = ""
    found = results.get(item["code"])
    if found and found.get("result"):
        chip = f'<div class="sx-result">{RESULT_ICON.get(found["result"], "📝")} In store: {e(str(found["result"]))}</div>'

    return (
        '<div class="sx-card">'
        f'<div class="sx-img">📷{photo}</div>'
        '<div class="sx-body">'
        f'{badge}'
        f'<div class="sx-title">{e(item["title"])}</div>'
        f'<div>{price}</div>'
        f'<div class="sx-code" title="Tap to select, then copy">{e(item["code"])}</div>'
        f'{extra}{chip}'
        '</div></div>'
    )


def grid_html(items, kind, results):
    return '<div class="sx-grid">' + "".join(card_html(i, kind, results) for i in items) + "</div>"


def render_grid(items, key, kind, results):
    """Show the first PAGE_SIZE cards, with a 'Show more' button for the rest."""
    limit_key = "limit|" + key
    limit = st.session_state.get(limit_key, PAGE_SIZE)
    st.markdown(grid_html(items[:limit], kind, results), unsafe_allow_html=True)
    if len(items) > limit:
        if st.button(f"Show more ({len(items) - limit} left)", key="btn|" + key):
            st.session_state[limit_key] = limit + PAGE_SIZE
            st.rerun()


def sort_items(items, mode):
    if mode == "Newest first":
        return sorted(items, key=lambda i: (i["date_text"], i["caught_sort"]), reverse=True)
    if mode == "Oldest first":
        return sorted(items, key=lambda i: (i["date_text"], i["caught_sort"]))
    if mode == "Price: low to high":
        return sorted(items, key=lambda i: (i["pence_val"] is None, i["pence_val"] or 0, i["title"]))
    if mode == "Price: high to low":
        return sorted(items, key=lambda i: (i["pence_val"] is None, -(i["pence_val"] or 0), i["title"]))
    if mode == "Name A–Z":
        return sorted(items, key=lambda i: i["title"].lower())
    return items


def in_groups(items, tab_key, kind, results, sort_mode, expanded):
    """Aisle-style groups, each one folds open and shut."""
    for group in GROUP_ORDER:
        members = sort_items([i for i in items if i["group_name"] == group], sort_mode)
        if not members:
            continue
        with st.expander(f"{GROUP_EMOJI.get(group, '📦')} {group} ({len(members)})", expanded=expanded):
            render_grid(members, f"{tab_key}|{group}", kind, results)


def by_date(items, tab_key, kind, results, sort_mode, with_groups):
    dates = sorted({i["date_text"] for i in items}, reverse=(sort_mode != "Oldest first"))
    for n, d in enumerate(dates):
        day_items = [i for i in items if i["date_text"] == d]
        st.markdown(f"### 📅 {pretty_date(d)}  ·  {len(day_items)} item(s)")
        if with_groups:
            in_groups(day_items, f"{tab_key}|{d}", kind, results, sort_mode, expanded=(n == 0))
        else:
            render_grid(sort_items(day_items, sort_mode), f"{tab_key}|{d}", kind, results)


# ==========================================
# PAGE
# ==========================================
now_uk = datetime.now(UK)
today_uk = now_uk.date()

status = load("status.json", {})
vanished = [prepare(x) for x in load("vanished.json", []) if isinstance(x, dict)]
low_items = [prepare(x) for x in load("test_deals.json", []) if isinstance(x, dict)]
results = get_results()

head_left, head_right = st.columns([6, 1])
with head_left:
    st.markdown(
        '<div class="sx-hero"><div class="sx-hero-title">📦 Shelf Tracker</div>'
        '<div class="sx-hero-sub">What has gone off the B&amp;M website, caught run by run.</div></div>',
        unsafe_allow_html=True,
    )
with head_right:
    st.write("")
    if st.button("Log Out"):
        cookies.remove(cookie_name)
        st.session_state.unlocked = False
        st.info("Logging out...")
        time.sleep(1)
        st.rerun()

total_tracked = status.get("total_tracked")
if total_tracked is None:
    total_tracked = len(load("products.json", {}).get("products", {}))
last_scan = parse_iso(status.get("scan_at"))
last_scan_text = last_scan.strftime("%d %b, %H:%M") if last_scan else "–"
gone_today = sum(1 for i in vanished if i["date_text"] == today_uk.isoformat())
collected = status.get("photos_prices_collected")
collected_text = f"{collected:,}" if isinstance(collected, int) else "–"

st.markdown(
    '<div class="sx-stats">'
    f'<div class="sx-stat"><b>{gone_today}</b><span>Gone today</span></div>'
    f'<div class="sx-stat"><b>{int(total_tracked):,}</b><span>Products tracked</span></div>'
    f'<div class="sx-stat"><b>{html.escape(last_scan_text)}</b><span>Last scan (UK time)</span></div>'
    f'<div class="sx-stat"><b>{collected_text}</b><span>Photos &amp; prices saved</span></div>'
    '</div>',
    unsafe_allow_html=True,
)

# ----- log a result -----
with st.expander("📝 Log what you found in store"):
    lookup = {i["code"]: i["title"] for i in vanished + low_items}
    with st.form("result_form", clear_on_submit=True):
        code_in = st.text_input("B&M code", placeholder="e.g. 423603")
        result_in = st.selectbox("What did the B&M app show when you scanned it?", RESULT_OPTIONS)
        go = st.form_submit_button("Save result")
    if go:
        code_clean = re.sub(r"\D", "", code_in or "")
        if not code_clean:
            st.warning("Type the B&M code first.")
        elif not logging_is_set_up():
            st.info("The result log isn't switched on yet. It needs the optional GitHub token step.")
        else:
            title = lookup.get(code_clean, "")
            ok, message = save_result(code_clean, title, result_in)
            if ok:
                st.session_state.setdefault("my_results", {})[code_clean] = {"result": result_in, "title": title}
                st.success(f"{message} {title or code_clean} → {result_in}")
            else:
                st.error(message)
    counts = {}
    for entry in results.values():
        counts[entry.get("result", "?")] = counts.get(entry.get("result", "?"), 0) + 1
    if counts:
        st.caption("Your results so far: " + " · ".join(f"{RESULT_ICON.get(k, '📝')} {k}: {v}" for k, v in counts.items()))

# ----- filters -----
parsed_dates = []
for i in vanished:
    try:
        parsed_dates.append(date.fromisoformat(i["date_text"]))
    except ValueError:
        pass
min_date = min(parsed_dates) if parsed_dates else today_uk
max_date = max(max(parsed_dates), today_uk) if parsed_dates else today_uk
start_default = max(min_date, max_date - timedelta(days=DEFAULT_DAYS_SHOWN - 1))

col_a, col_b, col_c = st.columns([3, 3, 2])
with col_a:
    date_range = st.date_input(
        "Date range (From → To)",
        value=(start_default, max_date),
        min_value=min_date,
        max_value=max_date,
    )
with col_b:
    query = st.text_input("Search name or B&M code", placeholder="e.g. dog, lego, 423603")
with col_c:
    sort_mode = st.selectbox("Sort", ["Newest first", "Oldest first", "Price: low to high", "Price: high to low"])

if isinstance(date_range, (tuple, list)) and len(date_range) == 2:
    start_date, end_date = date_range
elif isinstance(date_range, (tuple, list)) and len(date_range) == 1:
    start_date = end_date = date_range[0]
else:
    start_date = end_date = date_range


def matches(item):
    q = (query or "").strip().lower()
    return not q or q in item["title"].lower() or q in item["code"]


filtered = []
for i in vanished:
    try:
        d = date.fromisoformat(i["date_text"])
        if not (start_date <= d <= end_date):
            continue
    except ValueError:
        pass
    if matches(i):
        filtered.append(i)

tab_gone, tab_low, tab_furn = st.tabs(["🚫 Off the Shelf", "🪙 Low Price", "🛋️ Furniture"])

with tab_gone:
    if not vanished:
        st.info("Nothing has gone off the shelf yet. Check back after the next scan.")
    elif not filtered:
        st.warning("No items found for those dates or that search.")
    else:
        st.caption(f"Showing **{len(filtered)}** item(s)")
        by_date(filtered, "gone", "gone", results, sort_mode, with_groups=True)

with tab_low:
    low = [i for i in low_items if matches(i)]
    low_sort = st.selectbox("Sort", ["Price: low to high", "Price: high to low", "Name A–Z"], key="low_sort")
    st.caption(f"Live items on the B&M website at **{LOW_PRICE_LABEL} or under**: **{len(low)}**")
    if not low:
        st.info("None found yet. This fills in as the scraper collects prices.")
    else:
        in_groups(low, "low", "low", results, low_sort, expanded=True)

with tab_furn:
    furniture = [i for i in filtered if i["group_name"] == "Furniture"]
    st.caption("Furniture that has left the website. Big items sometimes drop to **£1** in store, so scan the code in the B&M app.")
    if not furniture:
        st.info("No furniture has gone off the shelf for those dates.")
    else:
        st.caption(f"Showing **{len(furniture)}** item(s)")
        by_date(furniture, "furn", "furniture", results, sort_mode, with_groups=False)
