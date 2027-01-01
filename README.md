# Bible + TBR Kids daily Yoto cards

Builds one audio file per day of [The Bible Recap](https://www.thebiblerecap.com/kids)'s
365-day chronological plan: **that day's Bible reading, a short pause, then that
day's _TBR Kids_ podcast episode**. It then keeps two private Yoto *Make Your Own*
playlists filled with **today and the previous few days**, updated automatically
every morning.

- **Two versions:** one with every reading, and one that leaves out passages on a
  "difficult topics" list (the recap episode is always kept).
- **Runs anywhere:** macOS, Windows, Linux and Raspberry Pi OS.
- **Stays private:** audio goes only to *your own* Yoto account through Yoto's
  official API. Nothing is published or shared.

> **Not affiliated** with The Bible Recap, TBR Kids, Yoto, or any audiobook
> publisher. This project contains **no audio, artwork or text from any of them**.
> You supply your own legally obtained Bible audiobook, and the tool downloads the
> free public TBR Kids podcast episodes for your personal use. Please respect the
> rights of the creators, and don't use this to distribute their work.

---

## What you need

| | |
|---|---|
| **Python 3.9+** | macOS: built in (`python3`). Windows: [python.org](https://www.python.org/downloads/) or the Microsoft Store (`py`). Linux/Pi: built in. |
| **ffmpeg** (with ffprobe) | see below |
| **A Bible audiobook** | One file per chapter (names like `... - Genesis 1.mp3`), or one big file with chapter markers. |
| **A Yoto account** and a free **developer app** | see [Yoto setup](#yoto-setup) |
| **About 12 GB of disk** | for a year of both versions |

### Installing ffmpeg

| System | Command |
|---|---|
| Raspberry Pi OS / Debian / Ubuntu | `sudo apt install ffmpeg` |
| macOS | `brew install ffmpeg` (or download `ffmpeg` and `ffprobe` from [evermeet.cx](https://evermeet.cx/ffmpeg/) and put them on your PATH) |
| Windows | `winget install Gyan.FFmpeg`, then open a new terminal |

If ffmpeg isn't on your PATH, set `"ffmpeg"` and `"ffprobe"` to full paths in the settings file.

> On **Windows**, type `py biblecards.py ...` wherever this guide says `python3 biblecards.py ...`.

---

## Yoto setup

1. Sign in at **<https://dashboard.yoto.dev>** and create an app/client.
2. Set it up as a **Public** client (no secret).
3. Add this **redirect / callback URL**, exactly: `http://127.0.0.1:8787/callback`
4. If it asks for scopes, allow `user:content:manage`, `user:content:view`,
   `family:library:view` and `offline_access`.
5. Copy the **Client ID**.

---

## Getting started

```bash
git clone <this repo> && cd <repo>
python3 biblecards.py setup     # folders, Client ID, Day 1 date, pictures, alerts
python3 biblecards.py login     # sign in to Yoto once (opens your browser)
python3 biblecards.py build     # builds every day whose episode is out (takes a while the first time)
python3 biblecards.py update    # creates the two playlists
```

Then, in the Yoto app, **link a Make Your Own card to each new playlist**. From
then on the same playlists are updated and the cards follow.

Finally, run it every day automatically:

```bash
python3 biblecards.py schedule              # 03:30 and 07:30 daily
python3 biblecards.py schedule --times 05:00
python3 biblecards.py schedule --show
python3 biblecards.py schedule --remove
```

This uses **cron** on Linux/Pi, **launchd** on macOS (runs on wake if the Mac was
asleep), and **Task Scheduler** on Windows. The second daily run is a catch-up in
case the first hit a network problem; running twice is harmless.

---

## Commands

| Command | What it does |
|---|---|
| `setup` | Ask for (or change) settings. Press Enter to keep a value. |
| `login` | Sign in to Yoto. |
| `build [--days 1-7] [--dry-run] [--force]` | Build missing day files. `--dry-run` writes `plan.csv` showing which files each day would use. |
| `update [--dry-run] [--date YYYY-MM-DD]` | Put today + the previous days on both playlists. |
| `daily` | `build`, then `update`, then check in with Healthchecks. This is what the schedule runs. |
| `schedule` | Run `daily` automatically. |
| `show` | Print the playlists' settings as Yoto has them. |
| `resume SECONDS` | How long a card remembers where it stopped. `0` = always start at the beginning. |

---

## How the days work

- The day number comes from the **date of Day 1** you choose in `setup`.
- If Day 1 is a **January 1**, it follows TBR's calendar exactly, including their
  leap-year rule (a bonus day on **September 30** with no reading).
- Any other start date simply counts Day 1, 2, … 365 and repeats.
- Each day's chapters are read from the **episode title** (e.g. `Day 103 (1 Samuel 18-20; Psalm 11, 59)`).
  Known typos in titles are corrected in `data/title_fixes.json`.
- Weekly *Seven-Day Roundup* episodes are added to the end of days 7, 14, 21 …
  (change `"roundups"` to `separate` or `skip` in the settings).
- A day is built only once its episode has been published.

## The "difficult topics" list

`data/difficult_topics.json` lists passages left out of the sensitive version.
It starts from TBR's own *Scripture with Difficult Topics* list for TBR Kids.
Every family is different, so **edit it freely**. Narrow an entry (e.g.
`"18": "Genesis 19"`) to leave out less, add days, or point
`"difficult_topics_file"` in the settings at your own copy. Rebuild changed days
with `python3 biblecards.py build --days 18 --force`.

## Alerts (optional)

Create a free check at [healthchecks.io](https://healthchecks.io) with the
schedule `30 3 * * *`, your time zone, and a grace time of about an hour. Then
paste its ping URL into `setup`. Every run checks in (with the last log lines),
and a failure or a missing check-in alerts you by email, ntfy, Telegram, etc.
You're alerted if the job didn't run, if the Yoto update failed, or if today's
file is missing (usually because the episode wasn't out yet).

---

## Where things are kept

| What | Where |
|---|---|
| Settings | `~/.yoto_daily/config.json` (Windows: `C:\Users\<you>\.yoto_daily\`) |
| Yoto sign-in | `~/.yoto_daily/tokens.json`. **Keep private.** Delete it to sign out. |
| Log | `~/.yoto_daily/run.log` |
| Built days, episodes | the folders you chose in `setup` |

Set the `TBR_YOTO_HOME` environment variable to keep these somewhere else.
Nothing private is stored in the project folder.

### Settings reference (`config.json`)

| Setting | Default | Meaning |
|---|---|---|
| `start_date` | `2026-01-01` | Date of Day 1 |
| `days_on_card` | `4` | Today plus the previous 3 |
| `order` | `today_first` | or `oldest_first` |
| `resume_timeout` | `600` | Seconds a card remembers its place; `0` = always start over |
| `roundups` | `append` | `append`, `separate` or `skip` |
| `gap_seconds` | `1.5` | Pause between reading and recap |
| `bitrate` | `128k` | MP3 quality |
| `cards[].cover_image` / `track_icon` | blank | Optional pictures (icon is shown at 16×16) |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Sign-in page shows a **redirect/callback error** | The app's redirect URL must be exactly `http://127.0.0.1:8787/callback`. |
| Sign-in opens a **text browser** in the terminal, or "security challenge" errors | Copy the printed address into a normal browser on the same computer. |
| Using a **Pi or server with no screen** | `ssh -L 8787:127.0.0.1:8787 you@host`, run `login` there, open the address in your own computer's browser. |
| `HTTP 403 … required scope(s)` | Delete `~/.yoto_daily/tokens.json` and run `login` again. |
| "Couldn't recognise book/chapter names" | Check `bible_index.txt` in the working folder. File names need the book and chapter, like `Genesis 1`. |
| Cards not changing | The player updates when online and idle, e.g. on its charger. Check `run.log`. |
| Network errors | Downloads and Yoto calls retry automatically; the 07:30 run catches up. |

## Notes
| Claude was used while creating this tool.
| This does create an internet call to access the TBR Kids Podcast.
| A Raspberry Pi works really well for this.
| I pushed this out quickly for the new year, I haven't tested the Mac and Windows.

## License

MIT. See [LICENSE](LICENSE). This covers the code only.
