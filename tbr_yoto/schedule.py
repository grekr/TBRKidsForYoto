"""Install, show or remove the daily job on any operating system:
cron (Linux, Raspberry Pi OS), launchd (macOS) or Task Scheduler (Windows)."""

import platform
import plistlib
import re
import subprocess
import sys
from pathlib import Path

from .common import STATE_DIR

MARK = "# tbr-yoto-cards"
LABEL = "com.tbr-yoto-cards.daily"
WIN_TASK = "TBR Yoto Cards"


def parse_times(spec):
    times = []
    for t in spec.split(","):
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", t)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            sys.exit(f"Not a time: {t!r}. Use 24-hour HH:MM, e.g. 03:30,07:30")
        times.append((int(m.group(1)), int(m.group(2))))
    return times


def command(script):
    python = Path(sys.executable)
    if platform.system() == "Windows":
        pyw = python.with_name("pythonw.exe")      # runs without flashing a console window
        if pyw.exists():
            python = pyw
    return [str(python), str(Path(script).resolve()), "daily"]


def _quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


# ----------------------------------------------------------------- cron
def _crontab_lines():
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return r.stdout.splitlines() if r.returncode == 0 else []


def _write_crontab(lines):
    subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)


def cron_install(script, times):
    keep = [l for l in _crontab_lines() if MARK not in l]
    cmd = " ".join(_quote(c) for c in command(script))
    logf = _quote(str(STATE_DIR / "cron.log"))
    new = [f"{m} {h} * * * {cmd} >> {logf} 2>&1 {MARK}" for h, m in times]
    _write_crontab(keep + new)
    old = [l for l in keep if "daily.sh" in l or "yoto_daily_cards" in l]
    if old:
        print("Note: these older lines are still in your crontab. If they run the same job,\n"
              "remove them with  crontab -e  so it doesn't run twice:")
        for l in old:
            print("   ", l)
    return new


def cron_remove():
    lines = _crontab_lines()
    _write_crontab([l for l in lines if MARK not in l])


def cron_show():
    return [l for l in _crontab_lines() if MARK in l]


# ----------------------------------------------------------------- launchd
def _plist_path():
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def launchd_install(script, times):
    path = _plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    plist = {
        "Label": LABEL,
        "ProgramArguments": command(script),
        # If the Mac is asleep at a scheduled time, launchd runs the job when it wakes.
        "StartCalendarInterval": [{"Hour": h, "Minute": m} for h, m in times],
        "StandardOutPath": str(STATE_DIR / "launchd.log"),
        "StandardErrorPath": str(STATE_DIR / "launchd.log"),
    }
    subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
    with open(path, "wb") as fh:
        plistlib.dump(plist, fh)
    subprocess.run(["launchctl", "load", "-w", str(path)], check=True)
    return [str(path)]


def launchd_remove():
    path = _plist_path()
    subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
    if path.exists():
        path.unlink()


def launchd_show():
    path = _plist_path()
    if not path.exists():
        return []
    with open(path, "rb") as fh:
        p = plistlib.load(fh)
    return [f"{path}: " + ", ".join(f"{i['Hour']:02d}:{i['Minute']:02d}"
                                    for i in p.get("StartCalendarInterval", []))]


# ----------------------------------------------------------------- Windows
def _win_names():
    r = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    names = set()
    for line in r.stdout.splitlines():
        name = line.split(",")[0].strip('"').lstrip("\\")
        if name.startswith(WIN_TASK):
            names.add(name)
    return sorted(names)


def windows_install(script, times):
    windows_remove()
    cmd = command(script)
    tr = " ".join(f'"{c}"' for c in cmd)
    made = []
    for i, (h, m) in enumerate(times, 1):
        name = f"{WIN_TASK} {i}"
        subprocess.run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", f"{h:02d}:{m:02d}",
                        "/TN", name, "/TR", tr], check=True, capture_output=True)
        made.append(f"{name} at {h:02d}:{m:02d}")
    return made


def windows_remove():
    for name in _win_names():
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True)


def windows_show():
    return _win_names()


# ----------------------------------------------------------------- dispatch
def _backend():
    system = platform.system()
    if system == "Darwin":
        return launchd_install, launchd_remove, launchd_show, "launchd"
    if system == "Windows":
        return windows_install, windows_remove, windows_show, "Task Scheduler"
    return cron_install, cron_remove, cron_show, "cron"


def install(script, times_spec):
    inst, _, _, kind = _backend()
    made = inst(script, parse_times(times_spec))
    print(f"Scheduled with {kind}:")
    for m in made:
        print("  ", m)
    if kind == "Task Scheduler":
        print("Windows runs these only while you're signed in. If the PC is usually signed out\n"
              "or asleep at those times, open Task Scheduler, find the tasks, and turn on\n"
              "'Run whether user is logged on or not' and 'Wake the computer to run this task'.")


def remove():
    _, rem, _, kind = _backend()
    rem()
    print(f"Removed the daily job from {kind}.")


def show():
    _, _, sh, kind = _backend()
    lines = sh()
    print(f"{kind}: " + ("nothing scheduled" if not lines else ""))
    for l in lines:
        print("  ", l)
