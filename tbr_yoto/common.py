"""Settings, logging, downloads and tool lookup shared by every command.

Works the same on macOS, Windows, Linux and Raspberry Pi OS. Only the Python
standard library is used; the one outside program needed is ffmpeg (with ffprobe).
"""

import json
import os
import platform
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent      # the project folder
DATA_DIR = APP_DIR / "data"

# Everything private (settings, sign-in, logs, upload records) lives here,
# outside the project folder, so it can never be committed to git by accident.
STATE_DIR = Path(os.environ.get("TBR_YOTO_HOME", Path.home() / ".yoto_daily"))
CONFIG = STATE_DIR / "config.json"
TOKENS = STATE_DIR / "tokens.json"
CACHE = STATE_DIR / "uploads.json"
LOG = STATE_DIR / "run.log"

DEFAULT_FEED = "https://feed.podbean.com/thebiblerecapkids/feed.xml"
USER_AGENT = "Mozilla/5.0 (compatible; tbr-yoto-cards)"

DEFAULT_CONFIG = {
    # --- Yoto
    "client_id": "",                 # from https://dashboard.yoto.dev (public client)
    "start_date": "2026-01-01",      # Day 1. A January 1 follows TBR's calendar + leap-year rule
    "days_on_card": 4,               # today + the previous 3
    "order": "today_first",          # or "oldest_first"
    "resume_timeout": 600,           # seconds a card remembers its place; 0 = always start over
    # --- folders (filled in by `setup`)
    "bible_dir": "",                 # your Bible audiobook files (one file per chapter, or one with chapter markers)
    "work_dir": "",                  # downloaded TBR Kids episodes, feed copy, reports
    "full_dir": "",                  # built day files with every reading
    "sensitive_dir": "",             # built day files with difficult-topic passages left out
    # --- building
    "feed_url": DEFAULT_FEED,
    "roundups": "append",            # weekly Seven-Day Roundups: append (to day 7, 14, ...), separate, skip
    "gap_seconds": 1.5,              # pause between the reading and the recap
    "bitrate": "128k",
    "difficult_topics_file": "",     # blank = data/difficult_topics.json
    "ffmpeg": "",                    # blank = find ffmpeg / ffprobe on PATH
    "ffprobe": "",
    # --- alerts
    "healthcheck_url": "",           # optional https://hc-ping.com/... check-in URL
    "cards": [
        {"title": "Bible + TBR Kids", "version": "full",
         "cover_image": "", "track_icon": "", "card_id": ""},
        {"title": "Bible + TBR Kids (Sensitive left out)", "version": "sensitive",
         "cover_image": "", "track_icon": "", "card_id": ""},
    ],
}


# --------------------------------------------------------------------------
# console + logging
# --------------------------------------------------------------------------
def fix_console():
    """Windows consoles can't always print characters like '…' or '—'."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def log_tail(n=20):
    try:
        return "\n".join(LOG.read_text(encoding="utf-8").splitlines()[-n:])
    except FileNotFoundError:
        return ""


# --------------------------------------------------------------------------
# JSON files
# --------------------------------------------------------------------------
def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data, private=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    if private:
        try:
            os.chmod(tmp, 0o600)        # no effect on Windows; harmless
        except OSError:
            pass
    tmp.replace(path)


def load_config(required=True):
    cfg = load_json(CONFIG, None)
    if cfg is None:
        if required:
            sys.exit("No settings yet. Run:  python3 biblecards.py setup")
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    # fill in any settings added in newer versions
    for k, v in DEFAULT_CONFIG.items():
        if k != "cards":
            cfg.setdefault(k, v)
    cfg.setdefault("cards", json.loads(json.dumps(DEFAULT_CONFIG["cards"])))
    for i, card in enumerate(cfg["cards"]):
        card.setdefault("version", "full" if i == 0 else "sensitive")
        for k in ("cover_image", "track_icon", "card_id"):
            card.setdefault(k, "")
    return cfg


def save_config(cfg):
    save_json(CONFIG, cfg)


def card_folder(cfg, card):
    """Older settings stored a folder per card; newer ones use full_dir / sensitive_dir."""
    if card.get("folder"):
        return Path(card["folder"]).expanduser()
    key = "sensitive_dir" if card.get("version") == "sensitive" else "full_dir"
    return Path(cfg[key]).expanduser() if cfg.get(key) else None


def data_file(cfg_value, default_name):
    return Path(cfg_value).expanduser() if cfg_value else DATA_DIR / default_name


# --------------------------------------------------------------------------
# downloads (no curl needed)
# --------------------------------------------------------------------------
class DownloadError(RuntimeError):
    pass


def download(url, dest, tries=5, timeout=60):
    """Download url to dest, retrying dropped connections, timeouts and server errors."""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as fh:
                shutil.copyfileobj(r, fh, 1024 * 256)
            tmp.replace(dest)
            return dest
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code not in (408, 429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = str(getattr(e, "reason", e))
        if attempt < tries:
            time.sleep(10 * attempt)
    try:
        tmp.unlink()
    except FileNotFoundError:
        pass
    raise DownloadError(f"couldn't download {url} ({last})")


# --------------------------------------------------------------------------
# ffmpeg / ffprobe
# --------------------------------------------------------------------------
def install_hint():
    system = platform.system()
    if system == "Darwin":
        return ("Install it with Homebrew (brew install ffmpeg), or download ffmpeg and "
                "ffprobe from https://evermeet.cx/ffmpeg/ and put them on your PATH.")
    if system == "Windows":
        return ("Install it with:  winget install Gyan.FFmpeg   (then open a new terminal), "
                "or set \"ffmpeg\" and \"ffprobe\" in the settings to the full paths.")
    return "Install it with:  sudo apt install ffmpeg   (or your distribution's package manager)."


def find_tool(cfg, name):
    configured = (cfg or {}).get(name)
    if configured:
        p = Path(configured).expanduser()
        if p.is_file():
            return str(p)
        sys.exit(f"The {name} path in your settings doesn't exist: {p}")
    found = shutil.which(name)
    if not found:
        sys.exit(f"'{name}' was not found. {install_hint()}")
    return found
