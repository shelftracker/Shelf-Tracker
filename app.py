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
import io
import re
import textwrap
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
RESULT_OPTIONS = ["Not found", "10p", "£1", "Normal price"]
RESULT_ICON = {"Not found": "🟢", "10p": "🟡", "£1": "🔵", "Normal price": "⚪"}
RESULTS_FILE = "results.json"
REMOVED_FILE = "removed.json"
PHOTO_DIR = "photos"

# ==========================================
# LOOK
# ==========================================
CSS = """<style>
:root{--cd:5;--ct:3;--cp:3}
.block-container, [data-testid="stMainBlockContainer"]{max-width:1250px;padding-top:2rem}
.sx-hero{background:linear-gradient(135deg,#0a3d91 0%,#1f6ae1 65%,#ffc400 170%);color:#fff;border-radius:18px;padding:22px 26px}
.sx-hero-title{font-size:2.1rem;font-weight:800;line-height:1.1}
.sx-hero-sub{opacity:.92;margin-top:6px;font-size:1.02rem}
.sx-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:14px 0}
.sx-stat{border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.07);border-radius:14px;padding:12px 14px}
.sx-stat b{display:block;font-size:1.5rem;line-height:1.25}
.sx-stat span{font-size:.8rem;opacity:.75}
.sx-grid{display:grid;grid-template-columns:repeat(var(--cd),minmax(0,1fr));gap:14px;margin:6px 0 14px}
@media (max-width:1000px){.sx-grid{grid-template-columns:repeat(var(--ct),minmax(0,1fr))}}
@media (max-width:640px){
.sx-grid{grid-template-columns:repeat(var(--cp),minmax(0,1fr));gap:6px}
.sx-stats{grid-template-columns:repeat(2,minmax(0,1fr))}
.sx-hero-title{font-size:1.6rem}
.sx-body{padding:5px 5px 7px;gap:3px}
.sx-title{font-size:.68rem;min-height:2.4em}
.sx-now{font-size:.85rem}.sx-was{font-size:.65rem;margin-left:4px}
.sx-badge{font-size:.55rem;padding:1px 5px}
.sx-code{font-size:.66rem;padding:2px 5px}
.sx-time,.sx-note,.sx-result{font-size:.56rem}
}
.sx-card{border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.07);border-radius:12px;overflow:hidden;display:flex;flex-direction:column;box-shadow:0 1px 4px rgba(0,0,0,.10)}
.sx-img{position:relative;aspect-ratio:1/1;display:flex;align-items:center;justify-content:center;background:rgba(255,255,255,.92);font-size:2rem}
.sx-img img{position:absolute;top:0;left:0;width:100%;height:100%;object-fit:contain;background:#fff}
.sx-body{padding:10px 11px 12px;display:flex;flex-direction:column;gap:6px}
.sx-badge{display:inline-block;align-self:flex-start;background:#ffc400;color:#1a1a1a;font-weight:700;font-size:.72rem;padding:2px 8px;border-radius:999px}
.sx-badge.live{background:#16a34a;color:#fff}
.sx-badge.drop{background:#e11d2e;color:#fff}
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


@st.cache_data(ttl=600, show_spinner=False, max_entries=4000)
def _photo_uri(code, modified):
    with open(os.path.join(PHOTO_DIR, f"{code}.jpg"), "rb") as f:
        return "data:image/jpeg;base64," + base64.b64encode(f.read()).decode("ascii")


def photo_code(item):
    return re.sub(r"\D", "", item.get("code") or "")


def has_saved_photo(item):
    code = photo_code(item)
    return bool(code) and os.path.exists(os.path.join(PHOTO_DIR, f"{code}.jpg"))


def photo_src(item):
    """Our own saved copy first, B&M's address only as a backup."""
    if has_saved_photo(item):
        code = photo_code(item)
        try:
            return _photo_uri(code, os.path.getmtime(os.path.join(PHOTO_DIR, f"{code}.jpg")))
        except OSError:
            pass
    return item["image_url"]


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
    item["key"] = f"{item['code']}|{item['date_text']}"
    return item


def prepare_drop(raw):
    item = prepare({
        "title": raw.get("title"), "code": raw.get("code"), "url": raw.get("url"),
        "group": raw.get("group"), "image": raw.get("image"),
        "price": raw.get("new"), "pence": raw.get("new_pence"), "was": raw.get("old"),
        "vanished_date": raw.get("date"), "caught_at": raw.get("at"),
    })
    item["drop_time"] = str(raw.get("time") or "")
    item["run"], item["run_slot"] = raw.get("run"), raw.get("run_slot")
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
# SAVING THINGS BACK TO GITHUB (result log, clearing space)
# ==========================================
def logging_is_set_up():
    try:
        return bool(st.secrets.get("GITHUB_TOKEN")) and bool(st.secrets.get("GITHUB_REPO"))
    except Exception:
        return False


def github_edit_json(path, edit):
    """Download a small JSON file from GitHub, change it with edit(data), upload it. Returns (ok, message)."""
    try:
        token = st.secrets["GITHUB_TOKEN"]
        repo = st.secrets["GITHUB_REPO"]
        try:
            branch = st.secrets.get("GITHUB_BRANCH") or "main"
        except Exception:
            branch = "main"
        url = f"https://api.github.com/repos/{repo}/contents/{path}"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        for _ in range(2):
            got = requests.get(url, headers=headers, params={"ref": branch}, timeout=20)
            sha, data = None, {}
            if got.status_code == 200:
                sha = got.json()["sha"]
                data = json.loads(base64.b64decode(got.json()["content"]).decode("utf-8"))
            elif got.status_code != 404:
                return False, f"GitHub said no ({got.status_code}). Check the token settings."
            edit(data)
            body = {
                "message": f"Update {path} from the website",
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


def save_result(code, title, result):
    stamp = datetime.now(UK).isoformat(timespec="minutes")
    return github_edit_json(RESULTS_FILE, lambda d: d.__setitem__(code, {"result": result, "title": title, "at": stamp}))


def save_removed(keys):
    stamp = datetime.now(UK).isoformat(timespec="minutes")

    def edit(data):
        items = data.setdefault("items", {})
        for k in keys:
            items[k] = stamp
    return github_edit_json(REMOVED_FILE, edit)


def get_results():
    saved = load(RESULTS_FILE, {})
    merged = dict(saved) if isinstance(saved, dict) else {}
    merged.update(st.session_state.get("my_results", {}))
    return merged


# ==========================================
# PDF EXPORT
# ==========================================
def pdf_clean(text):
    return str(text).replace("→", "->").replace("·", "-")


def build_pdf(items, heading):
    """A4 pages, 3 x 4 cards per page: photo, name, price, B&M code, times."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    page_w, page_h = A4
    cols, rows = 3, 4
    margin, top = 10 * mm, 18 * mm
    cw = (page_w - 2 * margin) / cols
    ch = (page_h - margin - top) / rows
    for n, it in enumerate(items):
        slot = n % (cols * rows)
        if slot == 0:
            if n:
                pdf.showPage()
            pdf.setFillColorRGB(0, 0, 0)
            pdf.setFont("Helvetica-Bold", 12)
            pdf.drawString(margin, page_h - 12 * mm, pdf_clean(heading))
        r, c = divmod(slot, cols)
        x, y_top = margin + c * cw, page_h - top - r * ch
        pdf.setStrokeColorRGB(0.7, 0.7, 0.7)
        pdf.rect(x + 1 * mm, y_top - ch + 1 * mm, cw - 2 * mm, ch - 2 * mm)
        box_w, box_h = cw - 8 * mm, ch * 0.5
        code = photo_code(it)
        path = os.path.join(PHOTO_DIR, f"{code}.jpg")
        if code and os.path.exists(path):
            try:
                img = ImageReader(path)
                iw, ih = img.getSize()
                scale = min(box_w / iw, box_h / ih)
                w, h = iw * scale, ih * scale
                pdf.drawImage(img, x + 4 * mm + (box_w - w) / 2, y_top - 3 * mm - box_h + (box_h - h) / 2, w, h)
            except Exception:
                pass
        else:
            pdf.setFont("Helvetica-Oblique", 8)
            pdf.setFillColorRGB(0.5, 0.5, 0.5)
            pdf.drawCentredString(x + cw / 2, y_top - 3 * mm - box_h / 2, "(no photo saved)")
        ty = y_top - 3 * mm - box_h - 4 * mm
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica-Bold", 8)
        for line in textwrap.wrap(pdf_clean(it["title"]), 30)[:2]:
            pdf.drawString(x + 3 * mm, ty, line)
            ty -= 3.8 * mm
        pdf.setFillColorRGB(0.78, 0, 0.12)
        pdf.setFont("Helvetica-Bold", 10)
        price = it["price_text"] or "price not recorded"
        if it.get("was"):
            price += f"  (was {it['was']})"
        pdf.drawString(x + 3 * mm, ty - 1 * mm, pdf_clean(price))
        ty -= 5.5 * mm
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica", 8)
        pdf.drawString(x + 3 * mm, ty, "B&M code " + it["code"])
        ty -= 4 * mm
        pdf.setFillColorRGB(0.35, 0.35, 0.35)
        pdf.setFont("Helvetica", 6.5)
        pdf.drawString(x + 3 * mm, ty, pdf_clean(window_text(it))[:62])
        pdf.drawString(x + 3 * mm, ty - 3.2 * mm, pdf_clean(pretty_date(it["date_text"])))
    pdf.save()
    return buf.getvalue()


# ==========================================
# CARDS AND GRIDS
# ==========================================
def card_html(item, kind, results):
    e = html.escape
    img = photo_src(item)
    photo = f'<img src="{e(img, quote=True)}" alt="" loading="lazy" referrerpolicy="no-referrer">' if img else ""
    if item["price_text"]:
        price = f'<span class="sx-now">{e(item["price_text"])}</span>'
        if item.get("was"):
            price += f'<span class="sx-was">{e(str(item["was"]))}</span>'
    else:
        price = '<span class="sx-none">Price not recorded</span>'

    if kind == "low":
        badge, extra = '<span class="sx-badge live">LIVE on website</span>', ""
    elif kind == "drop":
        badge = '<span class="sx-badge drop">📉 Price drop</span>'
        when = f"Dropped at {item['drop_time']}" if item.get("drop_time") else "Time not recorded"
        if item.get("run_slot") == "manual":
            when += " · manual scan"
        elif item.get("run"):
            when += f" · Run {item['run']}"
        extra = f'<div class="sx-time">{e(when)}</div>'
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
removed_file = load(REMOVED_FILE, {})
removed_keys = set((removed_file.get("items") or {}).keys()) if isinstance(removed_file, dict) else set()
removed_keys |= set(st.session_state.get("removed_now", []))
vanished = [i for i in (prepare(x) for x in load("vanished.json", []) if isinstance(x, dict)) if i["key"] not in removed_keys]
low_items = [prepare(x) for x in load("test_deals.json", []) if isinstance(x, dict)]
drop_items = [prepare_drop(x) for x in load("price_drops.json", []) if isinstance(x, dict)]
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
photos_saved = status.get("photos_saved")
if photos_saved is None:
    photos_saved = len([n for n in os.listdir(PHOTO_DIR) if n.endswith(".jpg")]) if os.path.isdir(PHOTO_DIR) else 0

st.markdown(
    '<div class="sx-stats">'
    f'<div class="sx-stat"><b>{gone_today}</b><span>Gone today</span></div>'
    f'<div class="sx-stat"><b>{int(total_tracked):,}</b><span>Products tracked</span></div>'
    f'<div class="sx-stat"><b>{html.escape(last_scan_text)}</b><span>Last scan (UK time)</span></div>'
    f'<div class="sx-stat"><b>{int(photos_saved):,}</b><span>Photos saved</span></div>'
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
for i in vanished + drop_items:
    try:
        parsed_dates.append(date.fromisoformat(i["date_text"]))
    except ValueError:
        pass
min_date = min(parsed_dates) if parsed_dates else today_uk
max_date = max(max(parsed_dates), today_uk) if parsed_dates else today_uk

quick = st.radio("Show", ["Today", "Last 3 days", "All", "Pick dates"], horizontal=True, label_visibility="collapsed")
if quick == "Today":
    start_date = end_date = today_uk
elif quick == "Last 3 days":
    start_date, end_date = today_uk - timedelta(days=2), today_uk
elif quick == "All":
    start_date, end_date = min_date, max_date
else:
    picked = st.date_input("Date range (From → To)", value=(max(min_date, max_date - timedelta(days=2)), max_date),
                           min_value=min_date, max_value=max_date)
    if isinstance(picked, (tuple, list)) and len(picked) == 2:
        start_date, end_date = picked
    elif isinstance(picked, (tuple, list)) and len(picked) == 1:
        start_date = end_date = picked[0]
    else:
        start_date = end_date = picked

col_b, col_c = st.columns([3, 2])
with col_b:
    query = st.text_input("Search name or B&M code", placeholder="e.g. dog, lego, 423603")
with col_c:
    sort_mode = st.selectbox("Sort", ["Newest first", "Oldest first", "Price: low to high", "Price: high to low"])

with st.expander("⚙️ Layout (cards per row)"):
    lay_a, lay_b = st.columns(2)
    with lay_a:
        cols_phone = st.selectbox("Phone", [2, 3, 4], index=1)
    with lay_b:
        cols_desktop = st.selectbox("Computer", [4, 5, 6, 7], index=1)
st.markdown(f"<style>:root{{--cd:{cols_desktop};--ct:{max(3, cols_phone)};--cp:{cols_phone}}}</style>", unsafe_allow_html=True)


def in_range(text):
    try:
        return start_date <= date.fromisoformat(text) <= end_date
    except ValueError:
        return True


def matches(item):
    q = (query or "").strip().lower()
    return not q or q in item["title"].lower() or q in item["code"]


filtered = [i for i in vanished if in_range(i["date_text"]) and matches(i)]
drops_shown = [i for i in drop_items if in_range(i["date_text"]) and matches(i)]
range_text = "today" if quick == "Today" else f"{start_date:%d %b} to {end_date:%d %b %Y}"

tab_gone, tab_drop, tab_low, tab_furn = st.tabs(["🚫 Off the Shelf", "📉 Price Drops", "🪙 Low Price", "🛋️ Furniture"])

with tab_gone:
    with st.expander("📄 Download a PDF and clear space"):
        st.caption(f"This covers the {len(filtered)} item(s) now showing ({range_text}).")
        if not filtered:
            st.info("Nothing showing to export. Change the dates above first.")
        else:
            if st.button("1. Prepare PDF"):
                try:
                    ordered = sort_items(filtered, "Newest first")
                    st.session_state["pdf_bytes"] = build_pdf(ordered, f"Shelf Tracker - items off the shelf, {range_text}")
                    st.session_state["pdf_keys"] = [i["key"] for i in ordered]
                except ImportError:
                    st.error("The PDF tool isn't installed yet. Add a line saying reportlab to requirements.txt.")
            if st.session_state.get("pdf_bytes"):
                n_pdf = len(st.session_state.get("pdf_keys", []))
                st.download_button(f"2. Download PDF ({n_pdf} items)", data=st.session_state["pdf_bytes"],
                                   file_name=f"shelf-tracker-{today_uk.isoformat()}.pdf", mime="application/pdf")
                if logging_is_set_up():
                    sure = st.checkbox("I have saved the PDF and want those items removed from the website")
                    if st.button("3. Remove these items from the website") and sure:
                        ok, message = save_removed(st.session_state["pdf_keys"])
                        if ok:
                            st.session_state["removed_now"] = list(set(st.session_state.get("removed_now", [])) | set(st.session_state["pdf_keys"]))
                            st.session_state["pdf_bytes"], st.session_state["pdf_keys"] = None, []
                            st.rerun()
                        else:
                            st.error(message)
                else:
                    st.info("Removing items needs the optional GitHub token step (Part D).")

    if not vanished:
        st.info("Nothing has gone off the shelf yet. Check back after the next scan.")
    elif not filtered:
        st.warning("Nothing found for those dates or that search. Try **Last 3 days** or **All** above.")
    else:
        st.caption(f"Showing **{len(filtered)}** item(s)")
        by_date(filtered, "gone", "gone", results, sort_mode, with_groups=True)

with tab_drop:
    if not drop_items:
        st.info("No price drops recorded yet. They appear when an item's price goes down between scans.")
    elif not drops_shown:
        st.warning("No price drops for those dates or that search.")
    else:
        st.caption(f"Showing **{len(drops_shown)}** price drop(s)")
        by_date(drops_shown, "drop", "drop", results, sort_mode, with_groups=True)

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
