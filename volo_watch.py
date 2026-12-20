#!/usr/bin/env python3
"""
Volo volleyball drop-in watcher (DMV, excluding Springfield).

Checks a Volo listing page every 30 minutes and sends a phone notification
(via ntfy.sh) when a NEW volleyball drop-in/pickup shows up.

SETUP (one time)
  1. pip install playwright requests && playwright install chromium
  2. On volosports.com: pick Washington DC -> Daily Sports -> Drop-ins -> Volleyball.
     Copy the page URL from your browser into LISTING_URLS below.
     (Add a second URL for Pickups, and one for Baltimore if you want it.)
  3. Install the free "ntfy" app on your phone, subscribe to a topic name that
     only you know, and put that name in NTFY_TOPIC below.
  4. Run:  python volo_watch.py          (loops every 30 min)
           python volo_watch.py --once   (single check, for cron/Task Scheduler)
     Test first with:  python volo_watch.py --once --test

NOTE: Volo renders listings with JavaScript and I could not test this against
the live site. If it finds nothing, run with --debug, which saves page.png and
page.txt so you can see what the script sees, then adjust ITEM_SELECTOR.
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

# ---------------- CONFIG ----------------
import os

# In GitHub Actions these come from repo secrets. Locally, edit the fallbacks.
LISTING_URLS = [u.strip() for u in os.environ.get("VOLO_URLS", "").splitlines() if u.strip()]
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "change-me-to-a-secret-topic")
CHECK_EVERY_MINUTES = 10

MUST_CONTAIN = ["volleyball"]          # item text must include one of these
EXCLUDE = ["springfield"]              # skip anything mentioning these
# Optional: only alert for these areas. Leave empty to allow the whole page.
INCLUDE_AREAS = []                     # e.g. ["arlington", "capitol hill", "bethesda"]

# Elements that look like a listing card. Links are the safest bet.
ITEM_SELECTOR = "a[href*='/event/'], a[href*='/league/'], a[href*='/game/'], a[href*='/pickup'], a[href*='/dropin']"
STATE_FILE = Path(__file__).with_name("volo_seen.json")
# ----------------------------------------


def load_seen():
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text()))
    return set()


def save_seen(seen):
    STATE_FILE.write_text(json.dumps(sorted(seen)))


def notify(title, message, url=None):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("America/New_York"))
    minutes = now.hour * 60 + now.minute
    # Max priority 8:30 AM - 11:30 PM Eastern; normal priority overnight.
    loud = 8 * 60 + 30 <= minutes < 23 * 60 + 30
    headers = {"Title": title, "Priority": "5" if loud else "3"}
    if url:
        headers["Click"] = url
    try:
        requests.post(f"https://ntfy.sh/{NTFY_TOPIC}", data=message.encode("utf-8"),
                      headers=headers, timeout=15)
    except Exception as e:
        print("notify failed:", e)


def scrape(page, url, debug=False):
    page.goto(url, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(3000)
    if debug:
        page.screenshot(path="page.png", full_page=True)
        Path("page.txt").write_text(page.inner_text("body"))
    import re
    # Parse the rendered page text. Each card looks like:
    #   Pickup / Tuesday / Monday - Soccer - Adams Morgan / Venue / 12/22 · 8PM - 10PM
    #   / $20/player / Open / All Skills / 3/20 playing
    lines = [l.strip() for l in page.inner_text("body").splitlines() if l.strip()]
    items, cur = [], None
    for l in lines:
        if l.lower() == "pickup":                         # pickups only, no drop-ins
            cur = [l]
        elif cur is not None:
            m = re.match(r"^(\d+)/(\d+) playing$", l)
            spots = re.search(r"(\d+)\s+spots?\s+left", l, re.I)
            if m:
                if int(m.group(1)) < int(m.group(2)):   # skip full games
                    items.append((" | ".join(cur), url))
                cur = None
            elif spots:
                items.append((" | ".join(cur), url))
                cur = None
            else:
                cur.append(l)
                if len(cur) > 15:                         # not a real card
                    cur = None
    return items


def keep(text):
    t = text.lower()
    if MUST_CONTAIN and not any(k in t for k in MUST_CONTAIN):
        return False
    if any(x in t for x in EXCLUDE):
        return False
    if INCLUDE_AREAS and not any(a in t for a in INCLUDE_AREAS):
        return False
    return True


def check(debug=False, test=False):
    if not LISTING_URLS:
        sys.exit("Add at least one URL to LISTING_URLS first.")
    seen = load_seen()
    new = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        for url in LISTING_URLS:
            try:
                for text, href in scrape(page, url, debug):
                    if not keep(text):
                        continue
                    key = hashlib.sha1((text + href).encode()).hexdigest()
                    if key not in seen:
                        seen.add(key)
                        new.append((text, href))
            except Exception as e:
                print(f"error on {url}: {e}")
        browser.close()
    save_seen(seen)
    print(time.strftime("%H:%M"), f"{len(new)} new listing(s)")
    for text, href in new:
        print(" -", text[:120], href)
        notify("New Volo volleyball spot", text[:300], href)
    if test:
        notify("Volo watcher test", "Notifications are working.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()
    if a.once:
        check(a.debug, a.test)
    else:
        while True:
            check(a.debug, a.test)
            time.sleep(CHECK_EVERY_MINUTES * 60)
