#!/usr/bin/env python3
"""Bible + TBR Kids daily Yoto cards.

Builds one MP3 per day (that day's Bible reading, then the TBR Kids episode) and
keeps two private Yoto Make Your Own playlists filled with today and the days
before it. Works on macOS, Windows, Linux and Raspberry Pi OS.

  setup      answer a few questions (folders, Yoto Client ID, pictures, alerts)
  login      sign in to Yoto once
  build      build any day files that don't exist yet
  update     put today + the previous days on both Yoto playlists
  daily      build, then update, then check in with Healthchecks (what the schedule runs)
  schedule   run `daily` automatically every day
  show       print the playlists' settings as Yoto has them
  resume     set how many seconds a card remembers where it stopped

On Windows use `py biblecards.py ...` instead of `python3 biblecards.py ...`.
"""

import argparse
import sys
import urllib.request
from datetime import date
from pathlib import Path

from tbr_yoto import builder, schedule, yoto
from tbr_yoto.common import (CONFIG, STATE_DIR, fix_console, find_tool, install_hint,
                             load_config, log, log_tail, save_config)

AUDIO = builder.AUDIO_EXT
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


# --------------------------------------------------------------------------
# setup
# --------------------------------------------------------------------------
def ask(question, current, show_current=None):
    shown = show_current if show_current is not None else (current or "none")
    ans = input(f"{question} [{shown}]: ").strip()
    return ans if ans else current


def ask_folder(question, current):
    ans = ask(question, current)
    return str(Path(ans).expanduser()) if ans else ""


def count(folder, exts, pattern="*"):
    try:
        return sum(1 for p in Path(folder).rglob(pattern) if p.suffix.lower() in exts)
    except OSError:
        return 0


def guess_bible_dir(base, skip):
    best, most = "", 0
    try:
        subs = [p for p in Path(base).iterdir() if p.is_dir()]
    except OSError:
        return ""
    for p in subs:
        if str(p) in skip:
            continue
        n = count(p, AUDIO)
        if n > most:
            best, most = str(p), n
    return best


def setup():
    fresh = not CONFIG.exists()
    cfg = load_config(required=False)
    print("Press Enter to keep the value in [brackets].\n")

    # Older versions stored one folder per card; carry those over.
    old = {c.get("version"): c.pop("folder") for c in cfg["cards"] if c.get("folder")}
    if old.get("full") and not cfg["full_dir"]:
        cfg["full_dir"] = old["full"]
    if old.get("sensitive") and not cfg["sensitive_dir"]:
        cfg["sensitive_dir"] = old["sensitive"]

    # --- Yoto app
    cid = cfg["client_id"]
    cfg["client_id"] = ask("Yoto Client ID (from dashboard.yoto.dev)", cid,
                           f"saved, ends {cid[-4:]}" if cid else "none")
    while True:
        sd = ask("Date of Day 1 (a January 1 follows TBR's calendar)", cfg["start_date"])
        try:
            date.fromisoformat(sd)
            cfg["start_date"] = sd
            break
        except ValueError:
            print("  Use YYYY-MM-DD, e.g. 2027-01-01")

    # --- folders
    base_guess = str(Path(cfg["full_dir"]).parent) if cfg["full_dir"] else str(Path.home() / "BibleCards")
    print("\nFolders. Built files are about 17 MB per day for each version (about 12 GB for a year).")
    cfg["full_dir"] = ask_folder("Folder for the FULL day files",
                                 cfg["full_dir"] or str(Path(base_guess) / "BibleandTBRKids"))
    cfg["sensitive_dir"] = ask_folder("Folder for the SENSITIVE-LEFT-OUT day files",
                                      cfg["sensitive_dir"] or str(Path(base_guess) / "BibleandTBRKidsSensitive"))
    base = Path(cfg["full_dir"]).parent
    if not cfg["work_dir"]:
        legacy = base / "TBR Kids work"
        cfg["work_dir"] = str(legacy if legacy.exists() else base / "work")
    cfg["work_dir"] = ask_folder("Working folder (downloaded episodes, reports)", cfg["work_dir"])
    if not cfg["bible_dir"]:
        cfg["bible_dir"] = guess_bible_dir(base, {cfg["full_dir"], cfg["sensitive_dir"], cfg["work_dir"]})
    cfg["bible_dir"] = ask_folder("Folder with your Bible audiobook files", cfg["bible_dir"])
    for label, key, exts in (("Bible audio files", "bible_dir", AUDIO),
                             ("full day files", "full_dir", {".mp3"}),
                             ("sensitive day files", "sensitive_dir", {".mp3"})):
        if cfg[key]:
            print(f"  {count(cfg[key], exts)} {label} found in {cfg[key]}")

    # --- playback
    rt = ask("\nSeconds a card remembers where it stopped (0 = always start over, 600 = 10 min)",
             str(cfg["resume_timeout"]))
    if rt.isdigit():
        cfg["resume_timeout"] = int(rt)

    # --- pictures found next to the folders
    images = sorted(p for p in base.iterdir() if p.is_file() and p.suffix.lower() in IMAGES) \
        if base.is_dir() else []
    if images:
        print(f"\nPictures found in {base}:")
        for i, p in enumerate(images, 1):
            print(f"  {i}. {p.name}")

        def pick(question, current):
            now = Path(current).name if current else "none"
            ans = input(f"{question} - number, 0 for none [{now}]: ").strip()
            if not ans:
                return current
            if ans == "0":
                return ""
            if ans.isdigit() and 1 <= int(ans) <= len(images):
                return str(images[int(ans) - 1])
            print("  not on the list; keeping", now)
            return current

        for c in cfg["cards"]:
            print(f"[{c['title']}]")
            c["cover_image"] = pick("  Playlist cover", c["cover_image"])
            c["track_icon"] = pick("  Track icon (16x16)", c["track_icon"])

    # --- alerts
    if not cfg["healthcheck_url"]:
        legacy = base / "healthcheck_url.txt"
        if legacy.exists():
            cfg["healthcheck_url"] = legacy.read_text(encoding="utf-8").strip()
    hc = cfg["healthcheck_url"]
    cfg["healthcheck_url"] = ask("\nHealthchecks.io ping URL for alerts (optional, 0 for none)", hc,
                                 "saved" if hc else "none")
    if cfg["healthcheck_url"] == "0":
        cfg["healthcheck_url"] = ""

    save_config(cfg)
    print(f"\nSaved {CONFIG}")
    for tool in ("ffmpeg", "ffprobe"):
        try:
            find_tool(cfg, tool)
        except SystemExit:
            print(f"Heads-up: {tool} isn't installed yet. {install_hint()}")
            break
    print("\nNext:", "python3 biblecards.py login" if fresh or not (STATE_DIR / "tokens.json").exists()
          else "python3 biblecards.py daily")


# --------------------------------------------------------------------------
# daily
# --------------------------------------------------------------------------
def ping(cfg, ok):
    url = (cfg.get("healthcheck_url") or "").strip()
    if not url:
        return
    if not ok:
        url = url.rstrip("/") + "/fail"
    body = log_tail(25).encode("utf-8", "replace")
    for attempt in range(3):
        try:
            urllib.request.urlopen(urllib.request.Request(url, data=body, method="POST"), timeout=20)
            return
        except Exception as e:
            err = e
    log(f"Couldn't reach Healthchecks ({err}); it will alert for a missed check-in instead.")


def daily(cfg):
    ok = True
    try:
        built, problems = builder.build(cfg)
        for p in problems[:20]:
            if "no episode in feed yet" not in p:
                log(f"  build issue: {p}")
    except Exception as e:
        ok = False
        log(f"BUILD ERROR: {e}")
    try:
        code = yoto.run(cfg)
        ok = ok and code == 0
    except (Exception, SystemExit) as e:
        ok = False
        log(f"UPDATE ERROR: {e}")
    ping(cfg, ok)
    return 0 if ok else 1


# --------------------------------------------------------------------------
def main():
    fix_console()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="answer a few questions")
    sub.add_parser("login", help="sign in to Yoto once")
    b = sub.add_parser("build", help="build any day files that don't exist yet")
    b.add_argument("--days", help="only these days, e.g. 1-7 or 1,5,10-12")
    b.add_argument("--dry-run", action="store_true", help="plan and download only; build nothing")
    b.add_argument("--force", action="store_true", help="rebuild days that already exist")
    u = sub.add_parser("update", help="put today + previous days on the Yoto playlists")
    u.add_argument("--dry-run", action="store_true", help="show what would happen")
    u.add_argument("--date", help="pretend today is YYYY-MM-DD (for testing)")
    sub.add_parser("daily", help="build, update, and check in (what the schedule runs)")
    s = sub.add_parser("schedule", help="run `daily` automatically")
    s.add_argument("--times", default="03:30,07:30", help="24-hour times, default 03:30,07:30")
    s.add_argument("--remove", action="store_true", help="stop running automatically")
    s.add_argument("--show", action="store_true", help="show what's scheduled")
    sub.add_parser("show", help="print the playlists' settings as Yoto has them")
    r = sub.add_parser("resume", help="seconds a card remembers where it stopped")
    r.add_argument("seconds", type=int, help="0 = always start over, 600 = 10 minutes")
    a = ap.parse_args()

    if a.cmd == "setup":
        return setup()
    if a.cmd == "schedule":
        if a.remove:
            return schedule.remove()
        if a.show:
            return schedule.show()
        load_config()                       # make sure setup was done first
        return schedule.install(__file__, a.times)

    cfg = load_config()
    if a.cmd == "login":
        return yoto.login(cfg)
    if a.cmd == "show":
        return yoto.show(cfg)
    if a.cmd == "resume":
        if a.seconds < 0:
            sys.exit("Seconds can't be negative.")
        cfg["resume_timeout"] = a.seconds
        save_config(cfg)
        print(f"resume_timeout = {a.seconds} seconds; used from the next update.")
        return
    if a.cmd == "build":
        try:
            built, problems = builder.build(cfg, a.days, a.dry_run, a.force)
        except builder.BuildError as e:
            sys.exit(f"Build stopped: {e}")
        for p in problems[:40]:
            print("  -", p)
        return
    if a.cmd == "update":
        try:
            code = yoto.run(cfg, dry_run=a.dry_run,
                            on_date=date.fromisoformat(a.date) if a.date else None)
        except Exception as e:
            log(f"ERROR: {e}")
            sys.exit(1)
        sys.exit(code or 0)
    if a.cmd == "daily":
        sys.exit(daily(cfg))


if __name__ == "__main__":
    main()
