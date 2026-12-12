"""
scheduler.py — runs the scanner on a timetable.

Usage:
  python scheduler.py install    # Windows Task Scheduler: run `tick` every 30 minutes
  python scheduler.py remove     # Remove the task
  python scheduler.py status     # Show the task
  python scheduler.py tick       # Run whatever is due now, then exit
  python scheduler.py run        # Stay open and tick every 5 minutes (no Task Scheduler)
  python scheduler.py due        # Show what is due, run nothing
  python scheduler.py pt         # PT-only scrape now
  python scheduler.py eu         # Other-countries scrape now
  python scheduler.py morning    # Check deadlines + carta status now
  python scheduler.py report     # Send weekly report now

Each job's last run is kept in the database (job_runs), so a PC that slept
through a slot catches up on the next tick instead of waiting for the next
slot. The short jobs (deadlines, backup, the closing watch, the weekly report)
share scheduler.lock. A scrape does not: it has scan.lock, and the timetable
keeps running those short jobs while a scan is going.

Timetable (config.json → "schedule"; these are the defaults):
  pt_every_hours       168    PT sources, once a week
  eu_every_hours       336    every other country, once a fortnight
  es_every_hours        24    Spain's court sales (BOE) every day: they run 20 days
  retry_every_hours      2    sources whose last scrape failed
  fotocasa_every_hours 168    fotocasa, all of it, at least once a week
  check_times     ["08:00", "20:00"]   deadline alerts
  weekly_report   "mon 08:00"
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TASK_NAME = "AuctionScanner"
LOCK_PATH = os.path.join(SCRIPT_DIR, "scheduler.lock")
LOG_PATH = os.path.join(SCRIPT_DIR, "scheduler.log")
OUTPUT_PATH = os.path.join(SCRIPT_DIR, "scheduler-output.log")  # print() under pythonw
LOCK_STALE_AFTER = timedelta(hours=3)
# A tick that lands a few minutes early still counts; ticks are 30 min apart.
SLACK = timedelta(minutes=10)

LOG = logging.getLogger("scheduler")

DEFAULT_SCHEDULE = {
    "pt_every_hours": 168,
    "eu_every_hours": 336,
    # Spain's court auctions are open for 20 days and a small claim can be paid
    # off: a fortnightly read found some with days left. Only the BOE source.
    "es_every_hours": 24,
    "retry_every_hours": 2,          # a source that failed, on the next short scan
    # 0: fotocasa is an agency portal, not a forced sale — listings are hidden
    # from ordinary scoring (db._switched_off_sources). Keep the job callable
    # with `scheduler.py run fotocasa` when you want a full private-market pass.
    "fotocasa_every_hours": 0,
    "backup_every_hours": 24,
    "check_times": ["08:00", "20:00"],
    "weekly_report": "mon 08:00",
    "closing_every_minutes": 25,     # every tick (30 min): the e-leilões sales ending now (outcomes.py)
}
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
JOBS = ("pt", "eu", "es", "retry", "fotocasa", "backup", "morning", "report", "closing")
SCAN_JOBS = ("pt", "eu", "es", "retry", "fotocasa")   # long scrapes: their own lock, so a tick is not stuck behind one
_scan_guard = threading.Lock()
_scan_thread: threading.Thread | None = None


def setup_logging():
    if sys.stdout is None:  # pythonw.exe: no console
        sys.stdout = sys.stderr = open(OUTPUT_PATH, "a", encoding="utf-8", buffering=1)
    logging.getLogger("urllib3").setLevel(logging.ERROR)   # one line per retry is noise
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    if getattr(sys.stdout, "name", "") != OUTPUT_PATH:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        root.addHandler(console)


# ─── What is due ─────────────────────────────────────────────────────

def _hhmm(text: str) -> tuple[int, int]:
    h, m = text.strip().split(":")
    return int(h), int(m)


def due_jobs(now: datetime, last_runs: dict, schedule: dict | None = None) -> list[str]:
    """Jobs that should run at `now` (an aware local datetime) given their last runs."""
    sched = {**DEFAULT_SCHEDULE, **(schedule or {})}
    due = []

    for job, key in (("pt", "pt_every_hours"), ("eu", "eu_every_hours"), ("es", "es_every_hours"),
                     ("retry", "retry_every_hours"), ("fotocasa", "fotocasa_every_hours"),
                     ("backup", "backup_every_hours")):
        every = sched.get(key)
        if not every:
            continue
        last = last_runs.get(job)
        if last is None or now - last >= timedelta(hours=float(every)) - SLACK:
            due.append(job)

    every = sched.get("closing_every_minutes")
    last = last_runs.get("closing")
    if every and (last is None or now - last >= timedelta(minutes=float(every))):
        due.append("closing")

    last = last_runs.get("morning")
    for t in sched.get("check_times") or []:
        h, m = _hhmm(t)
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if now >= slot and (last is None or last < slot):
            due.append("morning")
            break

    weekly = (sched.get("weekly_report") or "").strip().lower()
    if weekly:
        day, hhmm = weekly.split()
        h, m = _hhmm(hhmm)
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        slot -= timedelta(days=(now.weekday() - _WEEKDAYS.index(day[:3])) % 7)
        if slot > now:
            slot -= timedelta(days=7)
        last = last_runs.get("report")
        if last is None or last < slot:
            due.append("report")
    return due


# ─── Jobs ────────────────────────────────────────────────────────────

def _scan(countries, label, source_names=None):
    from pipeline import ScanBusy, run_scan_apart
    try:
        run_scan_apart(countries=countries, source_names=source_names, label=label)
    except ScanBusy:
        LOG.info(f"{label}: another scan is running, skipped")
        return False   # still due: the scan that is running will record its own job
    return True


def run_pt_scrape():
    LOG.info("=== PT scan starting ===")
    return _scan(["PT"], "Portugal (scheduled)")


def run_eu_scrape():
    """Every country except Portugal (PT has its own, more frequent job)."""
    LOG.info("=== EU scan starting ===")
    from common import COUNTRY_NAMES
    return _scan([c for c in COUNTRY_NAMES if c != "PT"], "other countries (scheduled)")


SPAIN_DAILY_SOURCES = ["spain"]


def run_es_scrape():
    """Spain's court sales on the BOE, every day (the fortnightly EU scan reads them too)."""
    LOG.info("=== Spain court sales (daily) ===")
    return _scan(None, "Spain court sales (daily)", source_names=SPAIN_DAILY_SOURCES)


# A source whose last read stopped early (refused, time limit) is read again
# once this long has passed: soon enough that Fotocasa's unread provinces do
# not wait a week, not so soon that a site refusing us is asked every 2 hours.
PARTIAL_RETRY_AFTER_H = 12


def retry_names(health, registry, countries, now) -> list[str]:
    """The sources the retry job runs: failed ones, and partial ones after
    PARTIAL_RETRY_AFTER_H, in the countries on Settings ([] is all).

    Only ordinary-scan sources (Source.default / DEFAULT_SOURCES): a failed
    portal left over from an older full scrape must not burn the timetable.
    """
    from common import parse_dt
    wanted = {c.upper() for c in countries or []}
    names = []
    for h in health:
        source = registry.get(h["source"])
        if source is None or not source.default:
            continue
        if wanted and source.country not in wanted:
            continue
        if h["state"] in ("error", "broken", "blocked"):
            names.append(h["source"])
        elif h["state"] == "partial":
            last = parse_dt(h.get("last_run"))
            if last and now - last >= timedelta(hours=PARTIAL_RETRY_AFTER_H):
                names.append(h["source"])
    return names


def run_retry():
    """Sources whose latest scrape failed or stopped early, without waiting for the weekly scan."""
    from common import utcnow
    from config import load_config
    from db import connect, source_health
    from sources import load_all
    LOG.info("=== Retry of failed sources ===")
    countries = (load_config().get("filters") or {}).get("countries")
    db = connect()
    try:
        names = retry_names(source_health(db, load_all()), load_all(), countries, utcnow())
    finally:
        db.close()
    if not names:
        LOG.info("Retry: nothing failed")
        return True
    LOG.info(f"Retry: {', '.join(names)}")
    return _scan(None, "failed sources", source_names=names)


def run_fotocasa():
    """fotocasa in full, once a week. The EU scan is every fortnight."""
    LOG.info("=== Fotocasa weekly scan ===")
    return _scan(None, "fotocasa (weekly)", source_names=["fotocasa"])


def run_morning_checks():
    LOG.info("=== Deadline checks ===")
    from config import load_config
    from db import connect
    from telegram_alert import alert_carta_deadlines, alert_last_calls, alert_quiet_sources, alert_shortlist_reminders
    db = connect()
    try:
        cfg = load_config()
        alert_carta_deadlines(db, cfg)
        alert_shortlist_reminders(db, cfg)
        alert_last_calls(db, cfg)
        alert_quiet_sources(db, cfg)
    finally:
        db.close()


def run_backup():
    """Copy auctions.db to the folder in Settings (a OneDrive folder, another
    drive): the one copy that survives this PC. Nothing to do without one."""
    from config import load_config
    import updater
    cfg = (load_config().get("backup") or {})
    folder = (cfg.get("folder") or "").strip()
    if not folder:
        return
    LOG.info("=== Backup ===")
    try:
        made = updater.backup_database(folder=folder, keep=int(cfg.get("keep") or 14))
    except OSError as e:
        LOG.warning(f"Backup to {folder} failed: {e}")   # the drive may be unplugged
        return
    LOG.info(f"Database copied to {made}" if made else "No database to copy yet")


def weekly_stats(db, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    week_ago = (now - timedelta(days=7)).isoformat()
    one = lambda sql, *p: db.execute(sql, p).fetchone()[0]  # noqa: E731
    return {
        "new": one("SELECT COUNT(*) FROM listings WHERE first_seen > ?", week_ago),
        "sent": one("SELECT COUNT(*) FROM carta_log WHERE is_offer=1 AND created_at > ?", week_ago),
        "won": one("SELECT COUNT(*) FROM carta_log WHERE is_offer=1 AND outcome='won'"),
        "pending": one("SELECT COUNT(*) FROM carta_log WHERE is_offer=1 AND outcome='pending'"),
        "exposure": one("SELECT COALESCE(SUM(bid_amount),0) FROM carta_log "
                        "WHERE is_offer=1 AND outcome='pending'"),
    }


def run_weekly_report():
    LOG.info("=== Weekly report ===")
    from config import load_config
    from db import connect, source_health
    from sources import load_all
    from telegram_alert import alert_weekly_summary
    cfg = load_config()
    db = connect()
    try:
        tg = cfg.get("telegram", {})
        if tg.get("enabled"):
            d = cfg.get("dashboard", {})
            alert_weekly_summary(tg["token"], tg["chat_id"], weekly_stats(db),
                                 health=source_health(db, load_all()),
                                 dashboard_url=f"http://{d.get('host', '127.0.0.1')}:{d.get('port', 8050)}")
    finally:
        db.close()


def run_closing_watch():
    """The last bids of the e-leilões sales ending now (outcomes.py)."""
    import outcomes
    import unsold
    from db import connect
    db = connect()
    try:
        outcomes.watch_closing(db)
        unsold.recheck(db)          # the last bids it missed, a few at a time
    finally:
        db.close()


JOB_FUNCS = {
    "closing": run_closing_watch,
    "pt": run_pt_scrape,
    "eu": run_eu_scrape,
    "es": run_es_scrape,
    "retry": run_retry,
    "fotocasa": run_fotocasa,
    "backup": run_backup,
    "morning": run_morning_checks,
    "report": run_weekly_report,
}


# ─── Tick & lock ─────────────────────────────────────────────────────

def _acquire_lock() -> bool:
    for _ in range(2):
        try:
            fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                f.write(f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}\n")
            return True
        except FileExistsError:
            from locks import lock_holder
            age = time.time() - os.path.getmtime(LOCK_PATH)
            if age < LOCK_STALE_AFTER.total_seconds() and lock_holder(LOCK_PATH):
                return False
            LOG.warning("Removing stale scheduler.lock (its process is gone)")
            try:
                os.remove(LOCK_PATH)
            except FileNotFoundError:
                pass
    return False


def _release_lock():
    try:
        os.remove(LOCK_PATH)
    except FileNotFoundError:
        pass


def _last_runs(db) -> dict:
    from db import job_last_run
    return {job: job_last_run(db, job) for job in JOBS}


RECORD_ATTEMPTS = 3
RECORD_WAIT_S = 10


def _record(job: str) -> None:
    """Write down that `job` ran. A busy database is waited out a few times; it
    never stops the tick, whose other jobs would then not run (2026-11-18)."""
    import sqlite3
    from db import connect, set_job_last_run
    for attempt in range(1, RECORD_ATTEMPTS + 1):
        try:
            db = connect()
            try:
                set_job_last_run(db, job)
                return
            finally:
                db.close()
        except sqlite3.OperationalError as e:
            if attempt == RECORD_ATTEMPTS:
                LOG.error(f"Could not record that {job} ran ({e}); it may run again at the next tick")
                return
            LOG.warning(f"Recording {job} waited on the database ({e}); trying again")
            time.sleep(RECORD_WAIT_S)


def _run_recorded(job: str) -> bool:
    """Run one job and record it. False when a scrape was skipped because
    another scan already holds scan.lock — that job stays due."""
    try:
        outcome = JOB_FUNCS[job]()
    except Exception:
        LOG.exception(f"Job {job} failed")
        outcome = None
    if outcome is False:
        return False
    # Mark it run even if it failed: retrying a crashing job every
    # 30 minutes helps nobody. The error is in scheduler.log.
    _record(job)
    return True


def _start_scan_jobs(jobs: list[str]) -> list[str]:
    """Start the due scrapes on a background thread. The app's timetable
    calls this so deadline checks are not stuck behind a scan that lasts hours.
    The command-line tick runs the scrapes itself: that process must stay
    alive until they finish."""
    global _scan_thread
    with _scan_guard:
        if _scan_thread is not None and _scan_thread.is_alive():
            return []
        from locks import lock_holder
        from pipeline import LOCK_PATH
        if lock_holder(LOCK_PATH):
            return []

        def work():
            for job in jobs:
                # A scan that finished while this tick was on the short jobs
                # has already recorded itself.
                from config import load_config
                from db import connect
                db = connect()
                try:
                    still_due = job in due_jobs(
                        datetime.now().astimezone(), _last_runs(db),
                        load_config().get("schedule", {}))
                finally:
                    db.close()
                if still_due:
                    _run_recorded(job)

        _scan_thread = threading.Thread(target=work, name="scheduled-scan", daemon=True)
        _scan_thread.start()
        return list(jobs)


def on_battery() -> bool:
    """Is this a Windows laptop running on its battery? False when it cannot tell."""
    if sys.platform != "win32":
        return False
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                    ("saver", ctypes.c_ubyte), ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    status = Status()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))) and status.ac == 0


_waiting_for_mains = False


def _scans_wait() -> bool:
    """A scan takes hours and a flat battery throws it away: the timetable's
    scans stay due until the PC is plugged in. One you start yourself runs."""
    global _waiting_for_mains
    waiting = on_battery()
    if waiting and not _waiting_for_mains:
        LOG.info("On battery: scheduled scans wait until the PC is plugged in")
    _waiting_for_mains = waiting
    return waiting


def scan_due(now: datetime | None = None) -> bool:
    """Will the next tick start a scan? (The app asks before scoring at start.)"""
    if on_battery():
        return False
    from config import load_config
    from db import connect
    db = connect()
    try:
        due = due_jobs(now or datetime.now().astimezone(), _last_runs(db),
                       load_config().get("schedule", {}))
    finally:
        db.close()
    return any(job in SCAN_JOBS for job in due)


def tick(dry_run: bool = False, telegram: bool = True, block_scans: bool = True) -> list[str]:
    """Run every due job once. Returns the jobs that ran (or would run).

    `telegram`: also handle Telegram button taps waiting since the last tick.
    The app passes False: while it is open it listens to Telegram itself.
    `block_scans`: the command line waits for a scrape. The open app passes
    False and keeps checking the short jobs while the scrape runs.
    """
    from config import load_config
    from db import connect

    cfg = load_config()
    schedule = cfg.get("schedule", {})
    db = connect()
    try:
        if telegram and not dry_run:
            try:
                from telegram_bot import poll_once
                poll_once(db, cfg)
            except Exception:  # noqa: BLE001 — Telegram must not stop the timetable
                LOG.exception("Telegram updates failed")
        now = datetime.now().astimezone()
        due = due_jobs(now, _last_runs(db), schedule)
    finally:
        db.close()
    if dry_run or not due:
        return due

    quick = [job for job in due if job not in SCAN_JOBS]
    scans = [job for job in due if job in SCAN_JOBS]
    ran: list[str] = []
    if quick:
        if not _acquire_lock():
            LOG.info("Another tick is still running; skipping the short jobs.")
        else:
            try:
                for job in quick:
                    if _run_recorded(job):
                        ran.append(job)
            finally:
                _release_lock()
    if not scans or _scans_wait():
        return ran
    if block_scans:
        for job in scans:
            if _run_recorded(job):
                ran.append(job)
        return ran
    return ran + _start_scan_jobs(scans)


def run_loop(every_minutes: int = 5):
    LOG.info("Scheduler loop running (Ctrl+C to stop).")
    while True:
        try:
            ran = tick()
            if ran:
                LOG.info(f"Ran: {', '.join(ran)}")
        except Exception:
            LOG.exception("Tick failed")
        time.sleep(every_minutes * 60)


# ─── Windows Task Scheduler ──────────────────────────────────────────

def _pythonw() -> str:
    """pythonw.exe runs without flashing a console window every 30 minutes."""
    candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return candidate if os.path.exists(candidate) else sys.executable


def install_task(every_minutes: int = 30):
    script = os.path.join(SCRIPT_DIR, "scheduler.py")
    # A list, not a string: subprocess escapes the inner quotes the way
    # schtasks expects, which the old hand-built command line did not.
    cmd = ["schtasks", "/create", "/tn", TASK_NAME,
           "/tr", f'"{_pythonw()}" "{script}" tick',
           "/sc", "MINUTE", "/mo", str(every_minutes), "/f"]
    ret = subprocess.run(cmd).returncode
    if ret == 0:
        print(f"Task '{TASK_NAME}' installed: checks every {every_minutes} min and runs what is due.")
        print(f"Log: {LOG_PATH}")
    else:
        print("Failed. Try running as Administrator, or use: python scheduler.py run")


def remove_task():
    ret = subprocess.run(["schtasks", "/delete", "/tn", TASK_NAME, "/f"]).returncode
    print("Task removed." if ret == 0 else "Task not found.")


def status_task():
    subprocess.run(["schtasks", "/query", "/tn", TASK_NAME, "/fo", "LIST"])
    from db import connect
    db = connect()
    try:
        print("\nLast runs:")
        for job, last in _last_runs(db).items():
            print(f"  {job:<8} {last.astimezone():%Y-%m-%d %H:%M}" if last else f"  {job:<8} never")
    finally:
        db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Auction Scanner Scheduler")
    parser.add_argument("action", nargs="?", default="tick",
                        choices=["install", "remove", "status", "tick", "run", "due", *JOBS])
    args = parser.parse_args(argv)
    setup_logging()

    if args.action == "install":
        install_task()
    elif args.action == "remove":
        remove_task()
    elif args.action == "status":
        status_task()
    elif args.action == "tick":
        ran = tick()
        LOG.info(f"Tick: ran {', '.join(ran)}" if ran else "Tick: nothing due")
    elif args.action == "due":
        print("Due now:", ", ".join(tick(dry_run=True)) or "nothing")
    elif args.action == "run":
        run_loop()
    else:
        JOB_FUNCS[args.action]()


if __name__ == "__main__":
    main()
