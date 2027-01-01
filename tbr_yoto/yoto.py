"""Yoto side: sign-in, uploads, and keeping the playlists filled with
"today plus the previous days" from the built day files."""

import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import socketserver
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date
from pathlib import Path

from .common import (CACHE, TOKENS, card_folder, load_json, log, save_config,
                     save_json)

AUTH = "https://login.yotoplay.com"
API = "https://api.yotoplay.com"
REDIRECT = "http://127.0.0.1:8787/callback"
SCOPE = "user:content:manage user:content:view family:library:view offline_access"


def api(method, url, *, token=None, json_body=None, form=None, data=None,
         headers=None, timeout=120):
    h = {"Accept": "application/json"}
    if headers:
        h.update(headers)
    if token:
        h["Authorization"] = f"Bearer {token}"
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode()
        h["Content-Type"] = "application/json"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = data
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    # Network hiccups (timeouts, resets, DNS) are retried with a growing pause;
    # real answers from Yoto such as 400/403 are not.
    for attempt in range(1, 7):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw and raw[:1] in b"{[" else {}
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 6:
                wait = 15 * attempt
            else:
                detail = e.read().decode(errors="replace")[:500]
                raise RuntimeError(f"{method} {url.split('?')[0]} -> HTTP {e.code}: {detail}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt == 6:
                raise RuntimeError(f"{method} {url.split('?')[0]} -> network error "
                                   f"after 6 tries: {e}")
            wait = 15 * attempt
        log(f"  network problem talking to {url.split('/')[2]}; retrying in {wait}s "
            f"(try {attempt + 1} of 6)")
        time.sleep(wait)


# --------------------------------------------------------------------------
# sign-in (PKCE with a loopback callback, as in Yoto's CLI auth guide)
# --------------------------------------------------------------------------
TEXT_BROWSERS = ("lynx", "w3m", "links", "elinks", "www-browser", "browsh")


def open_browser(url):
    """Open a real (graphical) browser. Text browsers can't run Yoto's sign-in page."""
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY")
                                                  or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        b = webbrowser.get()
    except webbrowser.Error:
        return False
    name = (getattr(b, "name", "") or type(b).__name__).lower()
    if any(t in name for t in TEXT_BROWSERS):
        return False
    try:
        return b.open(url)
    except Exception:
        return False


def login(cfg):
    if not cfg.get("client_id"):
        sys.exit("No Client ID yet. Run:  python3 biblecards.py setup")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = f"{AUTH}/authorize?" + urllib.parse.urlencode({
        "audience": API, "scope": SCOPE, "response_type": "code",
        "client_id": cfg["client_id"], "code_challenge": challenge,
        "code_challenge_method": "S256", "redirect_uri": REDIRECT, "state": state,
    })
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":          # e.g. a browser asking for /favicon.ico
                self.send_response(404)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(parsed.query)
            if q.get("state", [""])[0] == state and "code" in q:
                got["code"] = q["code"][0]
                msg = "Signed in to Yoto. You can close this tab."
            else:
                got["error"] = q.get("error_description", q.get("error", ["unknown"]))[0]
                msg = "Sign-in failed: " + got["error"]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg.encode())

        def log_message(self, *a):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", 8787), Handler) as srv:
        srv.timeout = 0.5
        print("Sign in to Yoto with the address below. If a browser doesn't open by itself,")
        print("copy it into a browser on THIS computer. (On a Pi or server with no screen,")
        print("connect first with  ssh -L 8787:127.0.0.1:8787 <you>@<host>  and use the")
        print("browser on the computer you connected from.)\n")
        print(url + "\n")
        open_browser(url)
        deadline = time.time() + 600
        while "code" not in got and "error" not in got and time.time() < deadline:
            srv.handle_request()
    if "code" not in got:
        sys.exit(f"Sign-in did not complete: {got.get('error', 'timed out')}")
    tok = api("POST", f"{AUTH}/oauth/token", form={
        "grant_type": "authorization_code", "client_id": cfg["client_id"],
        "code_verifier": verifier, "code": got["code"], "redirect_uri": REDIRECT,
    })
    tok["obtained_at"] = time.time()
    save_json(TOKENS, tok, private=True)
    print("Signed in. Tokens saved to", TOKENS)


def access_token(cfg):
    tok = load_json(TOKENS, None)
    if not tok or "refresh_token" not in tok:
        sys.exit("Not signed in. Run:  python3 biblecards.py login")
    fresh_until = tok.get("obtained_at", 0) + tok.get("expires_in", 0) - 300
    if time.time() < fresh_until:
        return tok["access_token"]
    new = api("POST", f"{AUTH}/oauth/token", form={
        "grant_type": "refresh_token", "client_id": cfg["client_id"],
        "refresh_token": tok["refresh_token"],
    })
    # refresh tokens are single-use: always keep the new one
    tok.update(new)
    tok["obtained_at"] = time.time()
    save_json(TOKENS, tok, private=True)
    return tok["access_token"]


# --------------------------------------------------------------------------
# uploading
# --------------------------------------------------------------------------
def upload(token, path, cache):
    st = path.stat()
    key = f"{path}|{st.st_size}|{int(st.st_mtime)}"
    if key in cache:
        return cache[key]
    log(f"  uploading {path.name} ({st.st_size / 1e6:.1f} MB)")
    up = api("GET", f"{API}/media/transcode/audio/uploadUrl", token=token)["upload"]
    if up.get("uploadUrl"):
        api("PUT", up["uploadUrl"], data=path.read_bytes(),
             headers={"Content-Type": "audio/mpeg"}, timeout=900)
    info = None
    for _ in range(300):                       # up to ~10 minutes
        r = api("GET", f"{API}/media/upload/{up['uploadId']}/transcoded?loudnorm=false",
                 token=token)
        tc = (r or {}).get("transcode") or {}
        if tc.get("transcodedSha256"):
            info = tc
            break
        time.sleep(2)
    if not info:
        raise RuntimeError(f"Yoto never finished processing {path.name}")
    ti = info.get("transcodedInfo") or {}
    media = {
        "trackUrl": "yoto:#" + info["transcodedSha256"],
        "duration": ti.get("duration"),
        "fileSize": ti.get("fileSize"),
        "channels": ti.get("channels"),
        "format": ti.get("format"),
    }
    cache[key] = media
    save_json(CACHE, cache)
    return media


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}


def upload_image(token, path, kind, cache):
    """kind = 'cover' (playlist cover art) or 'icon' (16x16 track icon).
    Uploaded once; the result is cached and reused on later runs."""
    path = Path(path).expanduser()
    if not path.is_file():
        log(f"  {kind} image not found: {path} (skipped)")
        return None
    st = path.stat()
    key = f"{kind}|{path}|{st.st_size}|{int(st.st_mtime)}"
    if key in cache:
        return cache[key]
    ctype = IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream")
    q = urllib.parse.urlencode({"filename": path.stem})
    log(f"  uploading {kind} image {path.name}")
    if kind == "cover":
        r = api("POST", f"{API}/media/coverImage/user/me/upload?autoconvert=true&coverType=default&{q}",
                token=token, data=path.read_bytes(), headers={"Content-Type": ctype})
        value = (r.get("coverImage") or {}).get("mediaUrl")
    else:
        r = api("POST", f"{API}/media/displayIcons/user/me/upload?autoConvert=true&{q}",
                token=token, data=path.read_bytes(), headers={"Content-Type": ctype})
        mid = (r.get("displayIcon") or {}).get("mediaId")
        value = f"yoto:#{mid}" if mid else None
    if not value:
        log(f"  Yoto didn't return an id for {path.name} (skipped): {str(r)[:200]}")
        return None
    cache[key] = value
    save_json(CACHE, cache)
    return value


# --------------------------------------------------------------------------
# picking today's files
# --------------------------------------------------------------------------
DAY_FILE = re.compile(r"^Day (\d{3}) \((.+)\)\.mp3$")


def plan_day(d, start):
    """Plan day for date d, or None if d is a bonus day.

    If Day 1 (start) is a January 1, follow TBR's calendar plan, including its
    leap-year rule. Otherwise count from Day 1 in 365-day cycles."""
    if (start.month, start.day) != (1, 1):
        return (d - start).days % 365 + 1
    return calendar_plan_day(d)


def calendar_plan_day(d):
    """TBR's 365-day plan follows the calendar: Day 1 is January 1.
    In leap years TBR adds a bonus day on September 30 (between Day 273 and
    Day 274) with no reading and no recap, so that date has no plan day."""
    doy = d.timetuple().tm_yday
    leap = d.year % 4 == 0 and (d.year % 100 != 0 or d.year % 400 == 0)
    if leap and doy == 274:
        return None                     # Sept 30 bonus day
    if leap and doy > 274:
        return doy - 1
    return doy


def files_for(folder, days):
    found = {}
    for p in Path(folder).expanduser().glob("Day *.mp3"):
        m = DAY_FILE.match(p.name)
        if m:
            found[int(m.group(1))] = (p, m.group(2))
    return [(d, *found[d]) for d in days if d in found], [d for d in days if d not in found]


def run(cfg, dry_run=False, on_date=None):
    today = on_date or date.today()
    start = date.fromisoformat(cfg["start_date"])
    if today < start:
        log(f"{today} is before the plan starts ({start}); nothing to do.")
        return
    day = plan_day(today, start)
    # today plus the previous plan days (skipping a leap-year bonus day), never before start
    window, d = [], today
    while len(window) < cfg.get("days_on_card", 4) and d >= start:
        pd = plan_day(d, start)
        if pd is not None:
            window.append(pd)
        d = date.fromordinal(d.toordinal() - 1)
    if cfg.get("order") == "oldest_first":
        window.reverse()
    label = f"plan day {day}" if day else "leap-year bonus day (no new reading)"
    log(f"{today}: {label}; card will hold days {window}")

    token = None if dry_run else access_token(cfg)
    cache = load_json(CACHE, {})
    changed = False
    today_missing = []
    for card in cfg["cards"]:
        folder = card_folder(cfg, card)
        if folder is None:
            log(f"[{card['title']}] no folder set; run setup")
            continue
        picks, missing = files_for(folder, window)
        log(f"[{card['title']}]")
        for d, p, passage in picks:
            log(f"  Day {d}: {p.name}")
        for d in missing:
            log(f"  Day {d}: no file yet in {folder} (skipped)")
        if day is not None and day in missing:
            today_missing.append(card["title"])
        if dry_run or not picks:
            continue
        cover = upload_image(token, card["cover_image"], "cover", cache) if card.get("cover_image") else None
        icon = upload_image(token, card["track_icon"], "icon", cache) if card.get("track_icon") else None
        display = {"display": {"icon16x16": icon}} if icon else {}
        chapters = []
        for i, (d, p, passage) in enumerate(picks, 1):
            media = upload(token, p, cache)
            label = f"Day {d}"
            chapters.append({
                "key": f"{i:02d}", "title": f"{label} ({passage})", "overlayLabel": str(d),
                **display,
                "tracks": [{
                    "key": "01", "title": f"{label} ({passage})", "overlayLabel": str(d),
                    "type": "audio", **media, **display,
                }],
            })
        total = sum(t["fileSize"] or 0 for c in chapters for t in c["tracks"])
        body = {
            "title": card["title"],
            "content": {
                "chapters": chapters,
                "config": {"resumeTimeout": int(cfg.get("resume_timeout", 600)),
                           "onlineOnly": False},
            },
            "metadata": {
                "description": f"Today (Day {window[0] if window else day}) and the days before it. Updated daily.",
                "media": {
                    "duration": sum(t["duration"] or 0 for c in chapters for t in c["tracks"]),
                    "fileSize": total,
                    "readableFileSize": round(total / 1024 / 1024, 1),
                },
            },
        }
        if cover:
            body["metadata"]["cover"] = {"imageL": cover}
        if card.get("card_id"):
            body["cardId"] = card["card_id"]
        r = api("POST", f"{API}/content", token=token, json_body=body)
        new_id = (r.get("card") or {}).get("cardId")
        if new_id and new_id != card.get("card_id"):
            card["card_id"] = new_id
            changed = True
            log(f"  created playlist '{card['title']}' (id {new_id}) - link a MYO card to it in the Yoto app")
        else:
            log(f"  updated playlist '{card['title']}'")
    if changed:
        save_config(cfg)
    if today_missing and not dry_run:
        log(f"WARNING: today's file (Day {day}) is missing for: {', '.join(today_missing)}")
        return 3
    return 0


def show(cfg):
    """Print each playlist's settings as Yoto has them (everything but the track list)."""
    token = access_token(cfg)
    for card in cfg["cards"]:
        if not card.get("card_id"):
            print(f"[{card['title']}] no playlist yet")
            continue
        r = api("GET", f"{API}/content/{card['card_id']}", token=token)
        c = r.get("card", r)
        content = dict(c.get("content") or {})
        content.pop("chapters", None)
        meta = dict(c.get("metadata") or {})
        print(f"[{card['title']}]  id {card['card_id']}")
        print("  content (without chapters):", json.dumps(content, indent=2))
        print("  metadata keys:", sorted(meta))
