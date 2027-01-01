"""Build one MP3 per plan day: that day's Bible chapters, a short pause, then the
TBR Kids episode. Two versions are made: everything, and one with the
difficult-topic passages left out (the episode is always kept)."""

import csv
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

from .common import (DownloadError, data_file, download, find_tool,
                     load_json, log, save_json)
from .passages import BOOKS, find_book_and_chapters, parse_passage

AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".aac", ".wav", ".flac", ".ogg", ".opus"}
DAY_RE = re.compile(r"^\s*Day\s+0*(\d{1,3})\s*[\(\-:\u2013]\s*(.*?)\)?\s*$", re.I)
WEEK_RE = re.compile(r"^\s*Week\s+0*(\d{1,2})\b", re.I)
GAP = ("__gap__", None, None)


class BuildError(RuntimeError):
    pass


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def safe_name(s):
    """Keep TBR's title style, minus characters Windows/macOS don't allow in names."""
    s = s.replace(":", ".").replace("/", "-").replace("\\", "-")
    s = re.sub(r'[<>"|?*]', "", s)
    return re.sub(r"\s+", " ", s).strip()


def day_passages(path):
    doc = load_json(path, {})
    return {int(k): v for k, v in (doc.get("days") or {}).items()}


# --------------------------------------------------------------------------
# indexing the Bible audio (results cached, so daily runs are quick)
# --------------------------------------------------------------------------
def ffprobe_json(ffprobe, path):
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json",
             "-show_format", "-show_chapters", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=True).stdout
        info = json.loads(out)
    except Exception:
        return {}
    fmt_tags = ((info.get("format") or {}).get("tags") or {})
    return {
        "title": fmt_tags.get("title") or fmt_tags.get("TITLE") or "",
        "chapters": [{"title": (c.get("tags") or {}).get("title", ""),
                      "start": float(c["start_time"]), "end": float(c["end_time"])}
                     for c in (info.get("chapters") or [])],
    }


def index_bible(bible_dir, work_dir, ffprobe):
    files = sorted((p for p in Path(bible_dir).rglob("*")
                    if p.suffix.lower() in AUDIO_EXT and not p.name.startswith(".")),
                   key=lambda p: natural_key(str(p)))
    cache_path = Path(work_dir) / "bible_index_cache.json"
    cache = load_json(cache_path, {})
    fresh = {}
    index, unmatched, multi_ch = {}, [], {}
    for f in files:
        st = f.stat()
        key = f"{f}|{st.st_size}|{int(st.st_mtime)}"
        info = cache.get(key)
        if info is None:
            info = ffprobe_json(ffprobe, f)
        fresh[key] = info
        chaps = info.get("chapters") or []
        if len(chaps) > 1:                      # one big file with chapter markers
            for c in chaps:
                hit = find_book_and_chapters(c["title"])
                seg = (str(f), c["start"], c["end"])
                if hit and hit[1]:
                    for ch in range(hit[1], hit[2] + 1):
                        index.setdefault((hit[0], ch), []).append(seg)
                        if hit[2] > hit[1]:
                            multi_ch[(hit[0], ch)] = c["title"]
                else:
                    unmatched.append(f"{f.name} :: {c['title']}")
            continue
        hit = find_book_and_chapters(f.stem)
        if not (hit and hit[1]) and info.get("title"):
            hit = find_book_and_chapters(info["title"]) or hit
        if hit and hit[1]:
            for ch in range(hit[1], hit[2] + 1):
                index.setdefault((hit[0], ch), []).append((str(f), None, None))
                if hit[2] > hit[1]:
                    multi_ch[(hit[0], ch)] = f.name
        else:
            unmatched.append(f.name + (f"  (tag title: {info['title']})" if info.get("title") else ""))
    save_json(cache_path, fresh)
    return index, unmatched, multi_ch, len(files)


# --------------------------------------------------------------------------
# the TBR Kids feed
# --------------------------------------------------------------------------
def load_feed(feed_src, work_dir):
    feed_path = Path(work_dir) / "feed.xml"
    feed_ok = True
    if feed_src.startswith(("http://", "https://", "file://")):
        log(f"Fetching podcast feed: {feed_src}")
        try:
            download(feed_src, feed_path)
        except DownloadError as e:
            if not feed_path.exists():
                raise BuildError(str(e))
            feed_ok = False
            log(f"WARNING: {e}; using the last saved copy, so new episodes may be missing")
    else:
        feed_path = Path(feed_src).expanduser()
    root = ET.parse(feed_path).getroot()
    days, weeks = {}, {}
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        enc = item.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        try:
            when = parsedate_to_datetime(item.findtext("pubDate") or "")
        except Exception:
            when = None
        rec = {"title": title, "url": enc.get("url"), "when": when}
        m, w = DAY_RE.match(title), WEEK_RE.match(title)
        if m:
            target, key = days, int(m.group(1))
            rec["passage"] = m.group(2).strip()
        elif w:
            target, key = weeks, int(w.group(1))
        else:
            continue
        old = target.get(key)
        if old is None or (when and old["when"] and when > old["when"]):
            target[key] = rec            # keep the newest if a day appears twice
    return days, weeks, feed_ok


def ensure_episode(rec, dest):
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    log(f"  downloading {rec['title']}")
    return download(rec["url"], dest)


# --------------------------------------------------------------------------
# ffmpeg
# --------------------------------------------------------------------------
def build_mp3(ffmpeg, segments, out_path, meta, gap, bitrate):
    """segments: list of (path, start, end) or GAP."""
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    labels, filters = [], []
    for i, (path, s, e) in enumerate(segments):
        if path == "__gap__":
            args += ["-f", "lavfi", "-t", str(gap), "-i", "anullsrc=r=44100:cl=stereo"]
        else:
            if s is not None:
                args += ["-ss", f"{s:.3f}", "-to", f"{e:.3f}"]
            args += ["-i", str(path)]
        filters.append(f"[{i}:a:0]aresample=44100,"
                       f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
        labels.append(f"[a{i}]")
    fc = ";".join(filters) + ";" + "".join(labels) + f"concat=n={len(segments)}:v=0:a=1[out]"
    args += ["-filter_complex", fc, "-map", "[out]",
             "-c:a", "libmp3lame", "-b:a", bitrate, "-id3v2_version", "3"]
    for k, v in meta.items():
        args += ["-metadata", f"{k}={v}"]
    tmp = out_path.with_name(out_path.stem + ".tmp.mp3")
    args.append(str(tmp))
    subprocess.run(args, check=True)
    tmp.replace(out_path)


def parse_days(spec):
    days = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            days.update(range(int(a), int(b) + 1))
        elif part:
            days.add(int(part))
    return days


# --------------------------------------------------------------------------
# the build
# --------------------------------------------------------------------------
def build(cfg, days_spec=None, dry_run=False, force=False):
    """Build any missing day files. Returns (files_built, problems)."""
    ffmpeg, ffprobe = find_tool(cfg, "ffmpeg"), find_tool(cfg, "ffprobe")
    for key in ("bible_dir", "work_dir", "full_dir", "sensitive_dir"):
        if not cfg.get(key):
            raise BuildError(f"'{key}' isn't set yet. Run:  python3 biblecards.py setup")
    bible_dir = Path(cfg["bible_dir"]).expanduser()
    if not bible_dir.is_dir():
        raise BuildError(f"Bible folder not found: {bible_dir}")
    work = Path(cfg["work_dir"]).expanduser()
    eps_dir = work / "episodes"
    full_dir = Path(cfg["full_dir"]).expanduser()
    clean_dir = Path(cfg["sensitive_dir"]).expanduser()
    for d in (eps_dir, full_dir, clean_dir):
        d.mkdir(parents=True, exist_ok=True)

    sensitive = day_passages(data_file(cfg.get("difficult_topics_file"), "difficult_topics.json"))
    fixes = day_passages(data_file("", "title_fixes.json"))
    gap, bitrate, roundups = float(cfg["gap_seconds"]), cfg["bitrate"], cfg["roundups"]

    log(f"Scanning Bible audio in {bible_dir}")
    index, unmatched, multi_ch, nfiles = index_bible(bible_dir, work, ffprobe)
    total = sum(n for _, n in BOOKS)
    missing = [(b, c) for b, n in BOOKS for c in range(1, n + 1) if (b, c) not in index]
    log(f"  {nfiles} audio files, matched {total - len(missing)} of {total} chapters")
    with open(work / "bible_index.txt", "w", encoding="utf-8") as fh:
        for b, n in BOOKS:
            got = [c for c in range(1, n + 1) if (b, c) in index]
            fh.write(f"{b}: {len(got)}/{n}\n")
        fh.write("\nUNMATCHED FILES / CHAPTER TITLES:\n" + "\n".join(unmatched) + "\n")
    n_ok = len({seg for segs in index.values() for seg in segs})
    if n_ok == 0 or len(unmatched) > n_ok:
        examples = "\n    ".join(unmatched[:15])
        raise BuildError("Couldn't recognise book/chapter names in most Bible files. "
                         f"Examples:\n    {examples}\nFull report: {work / 'bible_index.txt'}")

    days, weeks, feed_ok = load_feed(cfg["feed_url"], work)
    log(f"  feed has {len(days)} daily episodes and {len(weeks)} weekly roundups")
    wanted = parse_days(days_spec) if days_spec else set(days)
    problems = [] if feed_ok else ["couldn't fetch the podcast feed (used the saved copy)"]

    def short(segs):
        return " | ".join(
            re.sub(r"^.*\s-\s(\d{3,5}\s-\s)", r"\1", Path(p).name)
            + (f" @{s:.0f}-{e:.0f}s" if s is not None else "")
            for p, s, e in segs) or "(none - recap only)"

    def segs_for(chs):
        out = []
        for bc in chs:
            for seg in index.get(bc, []):
                if seg not in out:
                    out.append(seg)
        return out

    def make(sequence, out, title, track):
        if out.exists() and not force:
            return 0
        log(f"Building {out.parent.name}/{out.name}")
        build_mp3(ffmpeg, sequence, out, {
            "title": title, "album": f"Bible + TBR Kids ({out.parent.name})",
            "artist": "Bible reading + TBR Kids", "track": str(track)}, gap, bitrate)
        return 1

    plan_rows, built = [], 0
    for day in sorted(wanted):
        rec = days.get(day)
        if not rec:
            problems.append(f"Day {day}: no episode in feed yet")
            continue
        if day in fixes:
            rec = dict(rec, passage=fixes[day])
        chapters, partial, bad = parse_passage(rec["passage"])
        if bad:
            problems.append(f"Day {day}: couldn't read '{'; '.join(bad)}' in title '{rec['title']}'")
        miss = [f"{b} {c}" for b, c in chapters if (b, c) not in index]
        drop = set(parse_passage(sensitive[day])[0]) if day in sensitive else set()
        segs_full = segs_for(chapters)
        segs_clean = segs_for([bc for bc in chapters if bc not in drop])
        if drop:        # a file covering several chapters is kept only if none is dropped
            bad_files = {seg[0] for bc in drop for seg in index.get(bc, [])}
            segs_clean = [sg for sg in segs_clean if sg[0] not in bad_files or sg[1] is not None]

        notes = []
        if partial:
            notes.append("partial chapters in plan; whole chapters used")
        if any(bc in multi_ch for bc in chapters):
            notes.append("a Bible file covers several chapters; may include extra")
        if drop:
            notes.append("Sensitive version leaves out: " +
                         ", ".join(f"{b} {c}" for b, c in chapters if (b, c) in drop))
        if miss:
            notes.append("MISSING: " + ", ".join(miss))
            problems.append(f"Day {day}: missing {', '.join(miss)}")
        plan_rows.append([day, rec["passage"], short(segs_full), short(segs_clean), "; ".join(notes)])

        ep = eps_dir / f"TBR Kids Day {day:03d}.mp3"
        extra = None
        if roundups == "append" and day % 7 == 0 and (day // 7) in weeks:
            extra = eps_dir / f"TBR Kids Week {day // 7:02d} Roundup.mp3"
        name = f"Day {day:03d} ({safe_name(rec['passage'])}).mp3"
        need = force or not ((full_dir / name).exists() and (clean_dir / name).exists())
        if miss or bad or not need:
            continue            # nothing to do, or can't build this day correctly
        try:
            ensure_episode(rec, ep)
            if extra:
                ensure_episode(weeks[day // 7], extra)
        except DownloadError as e:
            problems.append(f"Day {day}: {e}")
            continue
        if dry_run:
            continue
        tail = [GAP, (str(extra), None, None)] if extra else []
        episode = [(str(ep), None, None)]
        title = f"Day {day} ({rec['passage']})"
        built += make(segs_full + [GAP] + episode + tail, full_dir / name, title, day)
        built += make((segs_clean + [GAP] if segs_clean else []) + episode + tail,
                      clean_dir / name, title, day)

    if roundups == "separate":
        for wk in sorted(weeks):
            if days_spec and wk * 7 not in wanted:
                continue
            try:
                ep = ensure_episode(weeks[wk], eps_dir / f"TBR Kids Week {wk:02d} Roundup.mp3")
            except DownloadError as e:
                problems.append(f"Week {wk}: {e}")
                continue
            if dry_run:
                continue
            for d in (full_dir, clean_dir):
                built += make([(str(ep), None, None)], d / f"Week {wk:02d} (Seven-Day Roundup).mp3",
                              f"Week {wk} (Seven-Day Roundup)", wk * 7)

    with open(work / "plan.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["day", "passage", "full version audio", "sensitive version audio", "notes"])
        w.writerows(plan_rows)
    log(f"Built {built} file(s). Plan: {work / 'plan.csv'}")
    return built, problems
