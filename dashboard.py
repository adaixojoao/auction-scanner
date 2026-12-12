"""
The app's web interface: Listings, Offers, Map, Sources and Settings.

Normally started by the desktop app (app.py), which opens it in its own
window. `python dashboard.py` still works and serves http://127.0.0.1:8050.

Scores, visibility and filters come from db.load_listings() — the same code
the report and the alerts use — so a listing scores the same everywhere.
Scraped text and URLs are untrusted: URLs are reduced to http(s) on the way
in (common.safe_url) and everything is escaped on the way out.
"""
from __future__ import annotations

import bisect
import hashlib
import itertools
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import collections
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit

from flask import (Flask, Response, abort, g, has_request_context, jsonify, redirect, render_template, request,
                   send_file)

import geo
from common import COUNTRY_NAMES, FLAGS, LOG, make_session, mode_max_price, price_to_pay, safe_url
from locks import lock_holder
from db import (DISMISS_REASONS, attention_reason, connect, hidden_category, keep_scores_for, load_best,
                 load_listings, minimum_bar, pursued_ids, set_listing_status, source_health,
                 unchecked_over_cap)

HERE = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.config["LAST_HEARTBEAT"] = None   # read by app.py to close with the window

NAV = [
    ("listings", "Listings", "/"),
    ("investigations", "Investigations", "/investigations"),
    ("offers", "Offers", "/offers"),
    ("outcomes", "Outcomes", "/outcomes"),
    ("map", "Map", "/map"),
    ("sources", "Sources", "/sources"),
    ("settings", "Settings", "/settings"),
]

SORT_KEYS = {
    "score": lambda x: x.get("rank", x.get("score", 0)),
    "price": lambda x: x.get("price") if x.get("price") is not None else 1e12,
    "date_end": lambda x: x.get("date_end") or "9999",
    "current_bid": lambda x: x.get("current_bid") or 0,
    "first_seen": lambda x: x.get("first_seen") or "",
    "country": lambda x: (x.get("country") or "").lower(),
    "source": lambda x: (x.get("source") or "").lower(),
    "title": lambda x: (x.get("title") or "").lower(),
}

# When the page does not pick a kind, each goal only shows what it is for:
# homes on Live / invest / My home; plots on land and forestry. Wrong-kind
# rows (score 0 "not land", or the flat "a home, not land" 40) used to fill
# the forestry and land tops — including shortlisted homes.
_MODE_KINDS = {
    "both": frozenset({"home"}),
    "home": frozenset({"home"}),
    "invest": frozenset({"home"}),
    "land": frozenset({"rural_plot", "urban_plot"}),
    "forest": frozenset({"rural_plot", "urban_plot"}),
}


def get_db():
    return connect()


def _config() -> dict:
    from config import load_config
    return load_config()


def _registry():
    from sources import load_all
    return load_all()


def _num(value, default, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return default


# ─── Local-app safety ────────────────────────────────────────────────
# The app listens on 127.0.0.1 only, but any web page open in the browser can
# still send requests to it. Refuse requests that name another host (DNS
# rebinding) and state changes coming from another origin (CSRF).

@app.before_request
def _guard_local():
    if app.config.get("TESTING"):
        return None
    dash = _config().get("dashboard", {})
    port = dash.get("port", 8050)
    if dash.get("host", "127.0.0.1") in ("127.0.0.1", "localhost"):
        if request.host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            abort(403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            abort(403)
    return None


@app.context_processor
def _layout_context():
    """Everything base.html needs, on every page."""
    offers_waiting = 0
    try:
        db = get_db()
        try:
            offers_waiting = db.execute(
                "SELECT COUNT(*) FROM listing_status WHERE status = 'shortlisted'").fetchone()[0]
        finally:
            db.close()
    except Exception:
        pass
    return {"nav": NAV, "flags": FLAGS, "offers_waiting": offers_waiting}


def _page(template: str, key: str, title: str, **extra):
    cfg = _config()
    return render_template(template, active=key, page_title=title,
                           countries=list(COUNTRY_NAMES.items()),
                           max_price=int(cfg.get("max_price", 50000)), **extra)


# ─── Pages ───────────────────────────────────────────────────────────

@app.route("/")
def listings_page():
    from scoring import MODES
    cfg = _config()
    budgets = {mode: mode_max_price(cfg, mode, cfg.get("max_price") or 0) for mode in MODES}
    return _page("listings.html", "listings", "Listings", goal_budgets=budgets)


@app.route("/offers")
def offers_page():
    cfg = _config()
    p, smtp = cfg.get("proponente", {}), cfg.get("notifications", {})
    from db import FOLLOW_UP_DAYS
    return _page("offers.html", "offers", "Offers", follow_up_days=FOLLOW_UP_DAYS,
                 proponente_ok=all(p.get(k) for k in ("nome", "nif", "morada")),
                 smtp_ok=all(smtp.get(k) for k in ("smtp_host", "smtp_user", "smtp_password")))


@app.route("/outcomes")
def outcomes_page():
    return _page("outcomes.html", "outcomes", "Outcomes")


@app.route("/investigations")
def investigations_page():
    from scoring import MODES
    import investigation_stages
    return _page("investigations.html", "investigations", "Investigations", modes=list(MODES.items()),
                 queue_max=QUEUE_MAX,
                 stages=list({**investigation_stages.STAGES, **investigation_stages.DISPOSITIONS}.items()))


@app.route("/map")
def map_page():
    return _page("map.html", "map", "Map")


@app.route("/sources")
def sources_page():
    return _page("sources.html", "sources", "Sources")


@app.route("/settings")
def settings_page():
    import checklist
    from scoring import weight_groups
    cfg = _config()
    routes = [(route, label, [(it.key, it.label, it.key in checklist.blocking_keys(route, cfg)) for it in items])
              for route, (label, items) in checklist.TEMPLATES.items()]
    groups = weight_groups()
    return _page("settings.html", "settings", "Settings", weight_groups=groups,
                 weight_keys=[(mode, key) for mode, _, dials in groups for key, _ in dials],
                 checklist_routes=routes)


# Old addresses from before the pages were unified.
@app.route("/cartas-review")
def _old_cartas():
    return redirect("/offers")


@app.route("/health")
def _old_health():
    return redirect("/sources")


# ─── App plumbing ────────────────────────────────────────────────────

@app.route("/api/ping")
def api_ping():
    last = app.config.get("LAST_HEARTBEAT")
    # how long ago a window last checked in: app.py opens no second window while one is open
    return jsonify({"app": "auction-scanner",
                    "window_seen_s": None if last is None else round(time.monotonic() - last)})


@app.route("/api/heartbeat", methods=["POST"])
def api_heartbeat():
    app.config["LAST_HEARTBEAT"] = time.monotonic()
    return jsonify({"ok": True})


# ─── Listings ────────────────────────────────────────────────────────

def _mode(args) -> str:
    """Which goal the list is ranked for (scoring.MODES)."""
    from scoring import MODES
    mode = args.get("mode", "home")
    return mode if mode in MODES else "home"


# Not row data: the raw source record, and the shared lookups db._score_one
# hangs on every row for the scorer (tuple-keyed, so not JSON either).
_NOT_PUBLIC = frozenset({"raw_json", "land_market", "floor_market"})


def _public(item: dict) -> dict:
    """What the browser gets: no raw_json, a short description, the five wishes
    (worked out here, for the rows on screen only: db._DERIVED does not keep them)."""
    from scoring import wishes
    out = {k: v for k, v in item.items() if k not in _NOT_PUBLIC}
    if out.get("description"):
        out["description"] = out["description"][:300]
    out["hidden_category"] = hidden_category(item.get("hidden_reason"))
    out["wishes"] = wishes(item)
    return out


def _with_fees(item: dict) -> dict:
    """The row the list shows, plus the tax estimate so the price is not the only number."""
    out = {**_public(item), "climate_grade": _climate_of(item)["grade"]}
    if item.get("category") != "imoveis":
        return out
    from common import price_to_pay
    from costs import fee_lines
    value = float(price_to_pay(item) or 0)
    if value <= 0:
        return out
    lines = fee_lines(item, value)
    fees = sum(line["amount"] for line in lines)
    out["with_tax"] = round(value + fees)
    out["tax_note"] = lines[0]["note"] if lines else ""
    return out


@app.route("/api/meta")
def api_meta():
    db = get_db()
    try:
        sources = [r[0] for r in db.execute("SELECT DISTINCT source FROM listings ORDER BY source")]
        types = [r[0] for r in db.execute(
            "SELECT DISTINCT tipo FROM listings WHERE tipo IS NOT NULL ORDER BY tipo")]
    finally:
        db.close()
    return jsonify({"sources": sources, "types": types,
                    "sale_methods": [{"value": v, "label": label} for v, label in SALE_METHODS]})


def _climate_of(item: dict) -> dict:
    from scoring import climate_score
    return climate_score(item.get("climate"), item.get("kind"))


def _climate_matches(item: dict, grade: str, exact_only: bool) -> bool:
    from scoring import GRADE_ORDER
    c = _climate_of(item)
    if exact_only and c["confidence"] != "exact":
        return False
    if not grade:
        return True
    if grade in ("poor", "unknown"):
        return c["grade"] == grade
    return c["grade"] in GRADE_ORDER and GRADE_ORDER.index(c["grade"]) >= GRADE_ORDER.index(grade)


# The whole list of one goal, kept in memory: reading and checking 70,000
# listings takes a minute or two, so a page view gets the kept list at once and
# an old one (older than LIST_FRESH_S, or after a status change) is rebuilt in
# the background while the old one is still shown.
LIST_FRESH_S = 600
# One complete kept list of a goal. `policy` is the fingerprint of the settings
# it was built under (_policy_fingerprint); `ends`/`at` index the rows whose
# deadline was still ahead when it was built (deadline order), so a read can
# hide the ones that have ended since without rebuilding (_with_current_expiry).
_Kept = collections.namedtuple("_Kept", "built items tag policy ends at")
_LISTS: dict = {}            # mode -> _Kept, replaced whole, never edited in place
_LISTS_BUILDING: set = set()
_LISTS_LOCK = threading.Lock()
_BUILD_LOCKS: dict = {}      # mode -> lock: one build at a time, every window waits for the same one
# At 140,000 listings a 6 GB PC froze holding every goal's full list and kept
# scores. Only the goals asked for last keep a list; in it a hidden listing
# (99.7% of them) keeps only what the list filters, sorts and counts by
# (db._SLIM), and a page that shows hidden ones reads those rows in full
# (_full_rows). Kept scores stay in the scores file (db.keep_scores_for).
MAX_LISTS = 2
_LISTS_USED: dict = {}       # mode -> when a page last asked for it (a count: Windows' clock ticks in 15 ms)
_USE_ORDER = itertools.count(1)
_LISTS_ACTIVE: set = set()   # modes being built right now


def _keep_only_recent() -> None:
    """Let go of the lists beyond MAX_LISTS, the least recently asked for first."""
    with _LISTS_LOCK:
        recent = sorted(_LISTS, key=lambda m: _LISTS_USED.get(m, 0), reverse=True)
        for mode in recent[MAX_LISTS:]:
            if mode not in _LISTS_ACTIVE:
                _LISTS.pop(mode, None)


def _scan_busy() -> bool:
    """A scan (this app or the timetable) is writing. The page keeps its list."""
    from pipeline import LOCK_PATH
    return bool(lock_holder(LOCK_PATH))


def _scan_finished_at() -> str:
    db = get_db()
    try:
        row = db.execute("SELECT finished_at FROM scan_state WHERE id = 1").fetchone()
    finally:
        db.close()
    return (row["finished_at"] or "") if row else ""


# Settings a kept list does not depend on: delivery, accounts, schedules, the
# display cap (applied per request) and secrets. Everything else (filters,
# keywords, weights, budgets, cash, work limits, climate, location, checklist,
# bid cap, stewardship, availability window, photo checks) is in the
# fingerprint, so an unknown new setting rebuilds rather than serving old rows.
_POLICY_UNRELATED = frozenset({"notifications", "telegram", "auto_requests", "maps", "backup", "schedule",
                               "report", "apify_token", "proponente", "updates", "dashboard", "proxies",
                               "accounts", "max_listings"})
_POLICY_AI_KEYS = ("photo_check", "photos_per_scan")      # the rest of "ai" is providers and keys


def _policy_fingerprint(cfg: dict) -> str:
    """A short digest of the settings the kept lists are built from. Never
    logged or returned; secrets are left out before hashing."""
    relevant = {k: v for k, v in cfg.items() if k not in _POLICY_UNRELATED and k != "ai"}
    relevant["ai"] = {k: (cfg.get("ai") or {}).get(k) for k in _POLICY_AI_KEYS}
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _expiry_index(items: list, built_at: datetime) -> tuple[list, list]:
    """(deadlines, positions) of the rows whose effective end was after
    `built_at`, in deadline order. Rows already ended were judged by the build."""
    from common import effective_end
    pairs = []
    for i, it in enumerate(items):
        end = effective_end(it.get("date_end"))
        if end is not None and end > built_at:
            pairs.append((end, i))
    pairs.sort(key=lambda p: p[0])
    return [e for e, _ in pairs], [i for _, i in pairs]


def _now() -> datetime:
    """The UTC clock list visibility and presentation are read against.

    /api/listings captures one clock in Flask's request-local g, so visibility,
    hydration and deadline labels in one response agree. Background builders and
    callers outside that request use the real current clock (tests move it)."""
    if has_request_context():
        captured = getattr(g, "listings_now", None)
        if captured is not None:
            return captured
    return datetime.now(timezone.utc)


def _with_current_expiry(kept: _Kept, now: datetime | None = None) -> list:
    """The kept rows as they stand at `now`: a row whose deadline (common.effective_end,
    the loader's rule) has passed since the build reads "expired", unless it is
    dismissed (dismissal comes first, as in db.load_listings). Changed rows are
    copies; the kept list is shared and never edited. Only visibility is
    updated: scores and reasons stay as built until the next rebuild."""
    now = now or _now()
    passed = bisect.bisect_right(kept.ends, now)
    if not passed:
        return kept.items
    items = None                               # copied only when a row actually changes
    for i in kept.at[:passed]:
        it = kept.items[i]
        reason = it.get("hidden_reason") or ""
        if it.get("status") == "dismissed" or reason == "expired" or reason.startswith("dismissed"):
            continue
        if items is None:
            items = list(kept.items)
        items[i] = {**it, "hidden_reason": "expired"}
    return kept.items if items is None else items


class ListPolicyChanged(RuntimeError):
    """No list could be built under one settings policy within the attempts."""


def _build_list(mode: str, tag: str | None = None) -> list:
    with _LISTS_LOCK:
        lock = _BUILD_LOCKS.setdefault(mode, threading.Lock())
        started = time.monotonic()
    with lock:
        with _LISTS_LOCK:
            kept = _LISTS.get(mode)
        if kept is not None and kept.built >= started and kept.policy == _policy_fingerprint(_config()):
            return _with_current_expiry(kept)     # built by someone else while we waited
        with _LISTS_LOCK:
            _LISTS_ACTIVE.add(mode)
        try:
            for _attempt in range(3):
                cfg = _config()                    # one snapshot for this build
                policy = _policy_fingerprint(cfg)
                built_at = _now()
                keep_scores_for(())
                db = get_db()
                try:
                    items = load_listings(db, filters=cfg.get("filters"), include_hidden=True, mode=mode,
                                          slim_hidden=True, now=built_at)
                finally:
                    db.close()
                # Settings changed while it was built (here or in another window
                # or process): this list is out of date and is not published.
                if _policy_fingerprint(_config()) != policy:
                    logging.getLogger("auction-scanner").info("Settings changed during a list build; building again")
                    continue
                ends, at = _expiry_index(items, built_at)
                entry = _Kept(time.monotonic(), items, tag if tag is not None else _scan_finished_at(),
                              policy, ends, at)
                if _policy_fingerprint(_config()) != policy:      # changed while it was indexed
                    logging.getLogger("auction-scanner").info("Settings changed before a list was kept; building again")
                    continue
                with _LISTS_LOCK:
                    _LISTS[mode] = entry
                    _LISTS_USED.setdefault(mode, next(_USE_ORDER))
                _keep_only_recent()
                return _with_current_expiry(entry)     # a deadline that passed while it was built reads expired
            # Never shown as current: the page keeps its last good rows and offers Retry.
            raise ListPolicyChanged("Settings changed repeatedly while preparing listings. "
                                    "Wait for settings updates to finish, then retry.")
        finally:
            with _LISTS_LOCK:
                _LISTS_ACTIVE.discard(mode)
                _LISTS_BUILDING.discard(mode)


def score_only(mode: str) -> None:
    """Score a goal so its scores are on disk, without keeping its list in memory."""
    keep_scores_for(())
    db = get_db()
    try:
        load_listings(db, filters=_config().get("filters"), include_hidden=True, mode=mode, slim_hidden=True)
    finally:
        db.close()


def _full_rows(db, items: list, mode: str) -> list:
    """The rows a page shows, in full: a hidden listing kept slim in the list
    (db._SLIM) is read again, the same way, by its id."""
    slim = [it["id"] for it in items if it.get("_slim")]
    if not slim:
        return items
    full = {it["id"]: it for it in load_listings(db, filters=_config().get("filters"), include_hidden=True,
                                                 mode=mode, where=f"id IN ({','.join('?' * len(slim))})",
                                                 params=tuple(slim), now=_now())}
    return [full.get(it["id"], it) for it in items]


def refresh_cached_lists(finished_at: str) -> None:
    """Rebuild the lists already on screen once a scan has stopped writing."""
    if app.config.get("TESTING"):
        return
    for mode in list(_LISTS):
        _build_list(mode, tag=finished_at)


def _rebuild_soon(mode: str) -> None:
    if _scan_busy():
        return
    with _LISTS_LOCK:
        if mode in _LISTS_BUILDING:
            return
        _LISTS_BUILDING.add(mode)

    def run():
        try:
            _build_list(mode)
        except Exception:  # noqa: BLE001 — the old list stays on show
            with _LISTS_LOCK:
                _LISTS_BUILDING.discard(mode)
            logging.getLogger("auction-scanner").exception("Rebuilding the list failed")
    threading.Thread(target=run, name=f"list-{mode}", daemon=True).start()


def all_listings(mode: str) -> list:
    """Every listing of a goal, scored, hidden ones included (db.load_listings)."""
    if app.config.get("TESTING"):      # tests change the database between requests: never keep
        db = get_db()
        try:
            return load_listings(db, filters=_config().get("filters"), include_hidden=True, mode=mode,
                                 now=_now())
        finally:
            db.close()
    with _LISTS_LOCK:
        _LISTS_USED[mode] = next(_USE_ORDER)
        kept = _LISTS.get(mode)
    if kept is not None and kept.policy != _policy_fingerprint(_config()):
        return _build_list(mode)               # settings changed (here or elsewhere): not the old rows
    if _scan_busy() and kept is not None:
        return _with_current_expiry(kept)
    if kept is None:
        return _build_list(mode)
    finish = _scan_finished_at()
    if finish and kept.tag != finish:
        return _build_list(mode, tag=finish)   # the scan has finished: rebuild once, then serve it
    if time.monotonic() - kept.built > LIST_FRESH_S:
        _rebuild_soon(mode)
    return _with_current_expiry(kept)


def _matches(it: dict, country, source, tipo, max_price, search) -> bool:
    if (country and it.get("country") != country) or (source and it.get("source") != source)             or (tipo and it.get("tipo") != tipo):
        return False
    # A listed figure that is "Not a purchase price" (a deposit or a minimum bid)
    # says nothing about the price, so it is treated like a missing one.
    if (max_price and it.get("price") is not None and not it.get("price_unusable")
            and it["price"] > max_price):
        return False
    if search:
        s = search.lower()
        return any(s in (it.get(k) or "").lower() for k in ("title", "concelho", "district", "description"))
    return True


# The sale methods Listings filters by: letters.stated_sale_kind's classes of
# an explicit raw_json.modalidade (PT) or veilingwijze (NL). "unknown" is a missing or unclassified label,
# not a method known to be different. Never inferred from the source.
SALE_METHODS = (("carta_fechada", "Sealed bids"), ("negociacao", "Private negotiation"),
                ("leilao_eletronico", "Online auction"), ("leilao_presencial", "In-person auction"),
                ("unknown", "Unknown"),
                # Not a method: e-leilões sales that are over without reaching their minimum (unsold.py).
                ("unsold", "Ended under the minimum"))
_LIST_KINDS = ("", "home", "urban_plot", "rural_plot", "other")
_LIST_STATUSES = ("", "shortlisted", "dismissed")
_LIST_CLIMATES = ("", "excellent", "good", "caution", "poor", "unknown")


def _sale_method(it: dict) -> str:
    """The stated sale method of a listing, worked out once per kept row."""
    if "sale_method" not in it:
        from letters import _raw, stated_sale_kind
        it["sale_method"] = stated_sale_kind(_raw(it))
    return it["sale_method"]


def _filter_amount(value) -> float | None:
    """A browsing amount: 0 when empty, None when it is not a finite number ≥ 0."""
    if value is None or not str(value).strip():
        return 0.0
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _research_candidates(items: list, cash: float, full=None, present=None) -> dict:
    """Up to three priced leads, and unvalued ones kept in a separate group.

    Built from the listings this view already scored (db.research_selection).
    Not a second ranker. `full` turns slim rows into full ones for the cards;
    `present` gives each card the same short summaries and investigation
    summary as a row (_summaries: one checklist read).
    """
    import costs
    import geo
    from db import research_selection
    from scoring import condition
    # Task 8: extreme-discount leads bypass only the soft "low score" hiding;
    # hard exclusions (dismissed, duplicate, expired, gone, stale, cash,
    # keyword/config filters) are exact categories and are never bypassed.
    settings = _config()
    valued, unvalued = research_selection(items)
    if full is not None:
        valued, unvalued = full(valued), full(unvalued)
    presented, inquiries = present(valued + unvalued) if present is not None else ({}, {})
    def card(it, group):
        plan = costs.planning_view(it, cash, settings=settings)
        level = (geo.location_confidence(it) or {}).get("level")
        gaps = []
        if group == "unvalued":
            gaps.append("Investment value not established")
        if level not in ("exact", "sale"):
            gaps.append("Location is not established as the building")
        if condition(it) == "unknown":
            gaps.append("Condition is not stated")
        if not it.get("date_end"):
            gaps.append("No sale deadline is stored")
        if not costs.floor_resolution(it)["established"]:
            gaps.append("Floor area not established")
        gaps.append("Sale availability is not verified")
        gaps.append("Hazard coverage is not a complete survey")
        gaps.append("Title, possession and legal access are not verified")
        return {
            "id": it.get("id"), "title": it.get("title") or "", "source": it.get("source") or "",
            "url": safe_url(it.get("url")), "status": it.get("status") or "",
            "lookup": it.get("external_id") or it.get("id"),
            **{k: it.get(k) for k in _DETAIL_FIELDS if k not in ("status",)},
            "live_score": it.get("live_score"), "invest_score": it.get("invest_score"),
            "planning": plan, "presentation": presented.get(it.get("id")),
            "investigation": inquiries.get(it.get("id")),
            "valuation": ("Investment value not established" if group == "unvalued"
                          else "Local median used as a planning figure, not a valuation of this property"),
            "gaps": gaps,
        }
    return {
        "heading": "Research candidates — diligence incomplete",
        "valued": [card(it, "valued") for it in valued],
        "unvalued": [card(it, "unvalued") for it in unvalued],
        "duplicates": "Duplicate matching is unchanged: two cards can still be the same property.",
    }


# What an open details panel was built from. The page keeps a panel's details
# only while this token is unchanged: a scan (new price, bid, deadline or
# sighting), a status change, a new score, or an evidence revision (location,
# hazard, checklist, identity: db.evidence_revisions) changes it.
_DETAIL_FIELDS = ("last_seen", "price", "current_bid", "min_price", "date_end", "status", "hidden_reason",
                  "score", "rank", "offer_outcome")


def _add_detail_tokens(db, rows: list) -> None:
    ids = sorted({r["id"] for r in rows if r.get("id")})
    revs = {}
    if ids:
        revs = dict(db.execute(f"SELECT listing_id, SUM(rev) FROM evidence_revisions WHERE listing_id IN "
                               f"({','.join('?' * len(ids))}) GROUP BY listing_id", ids).fetchall())
    for r in rows:
        basis = [r.get(k) if r.get(k) not in ("", None) else None for k in _DETAIL_FIELDS]
        basis += [revs.get(r.get("id"), 0), _mode(request.args)]
        r["detail_token"] = hashlib.sha1(json.dumps(basis, default=str).encode()).hexdigest()[:12]


def _presentations(db, rows: list, stored: dict | None = None) -> dict:
    """Each full row's short summaries (presentation.py), by id. One batched
    checklist read for all of them (or the caller's `stored`), never one query per row."""
    import checklist
    import presentation
    cfg = _config()
    if stored is None:
        stored = checklist.stored_for(db, [it.get("id") for it in rows])
    now = _now()
    # A copy each: the cost and score helpers cache on the dict they read, and
    # these rows can be the kept list's own.
    return {it.get("id"): presentation.summary(dict(it), stored.get(it.get("id")), cfg, now) for it in rows}


def _investigations(rows: list, presented: dict, stored: dict, stages: dict) -> dict:
    """Each property row's investigation summary (investigation.summary), by id,
    from the page's one checklist read, its one stage read (each row's latest
    stage) and the summaries already built. Never breaks the list."""
    import investigation
    homes = [it for it in rows if it.get("category") == "imoveis"]
    cfg, mode, now, out = _config(), _mode(request.args), _now(), {}
    for it in homes:
        try:
            latest = stages.get(it["id"])
            out[it["id"]] = investigation.summary(investigation.assess(
                dict(it), stored.get(it["id"]), cfg, mode, presented.get(it["id"]), now,
                stages=[latest] if latest else None))
        except Exception:  # noqa: BLE001 — one malformed listing never breaks the page
            logging.getLogger("auction-scanner").exception("Investigation summary failed for %s", it.get("id"))
    return out


def _summaries(db, rows: list) -> tuple[dict, dict]:
    """(presentations, investigation summaries) of rows, by id: one checklist read for both."""
    import checklist
    import investigation_stages
    ids = [it.get("id") for it in rows]
    stored = checklist.stored_for(db, ids)
    presented = _presentations(db, rows, stored)
    return presented, _investigations(rows, presented, stored, investigation_stages.current_for(db, ids))


def _presented(db, rows: list) -> list:
    """The rows on one page as the browser gets them, with their summaries."""
    summaries, inquiries = _summaries(db, rows)
    # "map": the stored pin for the Listings map (geo.map_summary), or None.
    return [{**_with_fees(it), "presentation": summaries.get(it.get("id")), "map": geo.map_summary(it),
             "investigation": inquiries.get(it.get("id"))}
            for it in rows]


def _view_filters(args) -> dict | str:
    """The Listings view's filters from a query string (the page's own names), or why they are refused.
    Shared by Listings and the investigation queue, so both select the same properties."""
    f = {"country": args.get("country", ""), "source": args.get("source", ""),
         "max_price": _filter_amount(args.get("max_price")), "min_score": _filter_amount(args.get("min_score")),
         "search": args.get("search", "").strip(), "tipo": args.get("type", ""), "status": args.get("status", ""),
         "kind": args.get("kind", ""),          # home / urban_plot / rural_plot / other
         "properties_only": args.get("properties", "0") == "1",
         # Court, tax, social-security and bank sales (source_validation kind official / bank).
         "forced_only": args.get("forced", "0") == "1",
         "climate": args.get("climate", ""),   # excellent / good / caution: at least; poor / unknown: exactly
         "climate_exact": args.get("climate_exact", "0") == "1", "sale_method": args.get("sale_method", "")}
    if f["max_price"] is None or f["min_score"] is None:
        return "max_price and min_score must be numbers ≥ 0"
    if (f["kind"] not in _LIST_KINDS or f["status"] not in _LIST_STATUSES or f["climate"] not in _LIST_CLIMATES
            or f["sale_method"] not in ("", *(v for v, _ in SALE_METHODS))):
        return "unknown sort, direction, type, status, climate, sale method or page"
    return f


def _forced_sale(it: dict) -> bool:
    """A sale that must happen: a court, tax or social-security auction, or a bank selling what it repossessed."""
    import source_validation
    from scoring import forced_sale
    return forced_sale(it) or (source_validation.CATALOG.get(it.get("source")) or {}).get("kind") == "bank"


def _view_matched(rows: list, f: dict, mode: str, show_hidden: bool) -> list:
    """The rows a goal's view matches before the score cutoff (hidden ones included; the caller splits them)."""
    from datetime import timedelta
    max_price = f["max_price"]
    budget = mode_max_price(_config(), mode, _config().get("max_price") or 0)
    if mode == "both":
        # The all-in estimate against the cash is the ceiling, not the asking price.
        max_price = 0
    elif budget:
        # Each goal has its own budget (land and lets cost more): what this tab
        # may show. A browsing maximum narrows it; empty or larger, the budget holds.
        max_price = min(max_price, budget) if max_price else budget
    yesterday = (_now() - timedelta(days=1)).date().isoformat()
    status, kind = f["status"], f["kind"]
    allowed_kinds = None if kind else _MODE_KINDS.get(mode)
    matched = [it for it in rows
               if _matches(it, f["country"], f["source"], f["tipo"], max_price, f["search"])
               # long-ended sales are not counted among the open view's hidden ones
               and (show_hidden or it.get("unsold") or not it.get("date_end") or it["date_end"][:10] >= yesterday)
               and (not f["properties_only"] or it["category"] == "imoveis")
               and (not f["forced_only"] or _forced_sale(it))
               and (not status or it["status"] == status)
               and (not kind or it["kind"] == kind)
               # Wrong-kind rows stay out of the open tops; show_hidden still
               # lists them when scoring hid them (garage on Live, home on land).
               and (show_hidden or not allowed_kinds or it.get("kind") in allowed_kinds)]
    if f["climate"] or f["climate_exact"]:
        matched = [it for it in matched if _climate_matches(it, f["climate"], f["climate_exact"])]
    if f["sale_method"]:
        matched = [it for it in matched if _sale_method(it) == f["sale_method"]]
    return matched


def _set_aside_pursued(db, rows: list) -> list:
    """A listing you are already pursuing (a letter sent and still open, or
    won) is hidden from the goal tabs as "pursuing": the lists show only what
    is still to decide (owner's rule, 2026-12-10). Offers still lists it, and
    a status filter (e.g. shortlisted) still finds it."""
    pursued = pursued_ids(db)
    return [{**it, "hidden_reason": "pursuing: a letter is open"}
            if it["id"] in pursued and not it.get("hidden_reason") else it
            for it in rows]


@app.route("/api/listings")
def api_listings():
    args = request.args
    # One clock per response: visibility, hydration and deadline labels agree.
    g.listings_now = _now()
    f = _view_filters(args)
    if isinstance(f, str):
        return jsonify({"error": f}), 400
    show_hidden = args.get("show_hidden", "0") == "1"
    min_score = f["min_score"]
    sort = args.get("sort", "score")
    direction = args.get("dir", "desc")
    page = _num(args.get("page", "1"), 0, int)
    if sort not in SORT_KEYS or direction not in ("asc", "desc") or page < 1:
        return jsonify({"error": "unknown sort, direction, type, status, climate, sale method or page"}), 400
    mode = _mode(args)
    per_page = min(1000, max(1, _num(args.get("per_page"), 50, int)))

    db = get_db()
    try:
        try:
            if f["sale_method"] == "unsold":
                import unsold
                candidate_rows = unsold.rows(db, mode, _config().get("filters"), now=_now())
            else:
                candidate_rows = all_listings(mode)
        except ListPolicyChanged as exc:
            response = jsonify({"error": str(exc), "code": "list_policy_changed", "retryable": True})
            response.headers["Retry-After"] = "1"
            response.headers["Cache-Control"] = "no-store"
            return response, 503
        if not f["status"]:
            candidate_rows = _set_aside_pursued(db, candidate_rows)
        matched = _view_matched(candidate_rows, f, mode, show_hidden)
        # Research selection runs before the request's score cutoff: an
        # extreme-discount lead under min_score still reaches investigation.
        # Other rows keep the cutoff the page asked for.
        research_pool = [it for it in matched
                         if it.get("extreme_discount") or minimum_bar(it, mode) >= min_score]
        research = (_research_candidates(research_pool, float(_cash_public().get("amount") or 0),
                                         full=lambda rows: _full_rows(db, rows, mode),
                                         present=lambda rows: _summaries(db, rows))
                    if mode == "both" else None)
        loaded = [it for it in matched if minimum_bar(it, mode) >= min_score]
        hidden_counts = Counter(hidden_category(it["hidden_reason"]) for it in loaded
                                if it["hidden_reason"])
        if show_hidden:
            items = [it for it in loaded if it["hidden_reason"]]
        else:
            items = [it for it in loaded if not it["hidden_reason"]]

        # Only N (Settings → Show at most), after every filter. By score: the
        # best N, and on the two home goals an unseen home does not take a place
        # ahead of one whose photos were read. By another column: that order
        # over every match, then the cap, so "cheapest" is the cheapest match.
        # Ties keep the score order (a stable sort): pages do not overlap.
        found = len(items)
        cap = max(1, _num(_config().get("max_listings"), 100, int))
        from tops import place_unseen_homes_after
        # Always rank by score first so the cap is the best N; near-miss
        # demotion for Live and invest must run *after* that (re-sorting by
        # score again used to put over-cash homes back at the top, 2026-11-05).
        ranked = sorted(items, key=SORT_KEYS["score"], reverse=True)
        ranked = place_unseen_homes_after(ranked, mode)
        if mode == "both":
            ranked = ([it for it in ranked if not it.get("near_miss")]
                      + [it for it in ranked if it.get("near_miss")])
        if sort == "score":
            items = ranked[:cap]
            items.sort(key=SORT_KEYS["score"], reverse=(direction == "desc"))
        else:
            items = sorted(ranked, key=SORT_KEYS[sort], reverse=(direction == "desc"))[:cap]
        total = len(items)
        page = min(page, max(1, math.ceil(total / per_page)))    # past the last page: the last one
        full_page = _full_rows(db, items[(page - 1) * per_page:page * per_page], mode)
        page_items = _presented(db, full_page)
        _add_detail_tokens(db, page_items + (research["valued"] + research["unvalued"] if research else []))
        visible = [it for it in loaded if not it["hidden_reason"]]
        health = source_health(db, _registry())
        last_scrape = db.execute("SELECT MAX(timestamp) FROM scrape_log").fetchone()[0]
        unchecked_n, unchecked_cap = unchecked_over_cap(db)
    finally:
        db.close()

    return jsonify({
        "items": page_items,
        "total": total,
        "found": found,
        "cap": cap,
        "page": page,
        "per_page": per_page,
        # The same counts by name: matched every filter, left after the cap,
        # and the page actually shown (a page past the end shows the last).
        "matched_total": found,
        "display_total": total,
        "effective_page": page,
        "stats": {
            "total": total,
            "properties": sum(1 for it in visible if it["category"] == "imoveis"),
            "countries": len({it.get("country") for it in visible}),
            "new_today": sum(1 for it in visible if it["is_recent"]),
            "high_score": sum(1 for it in visible if it["score"] >= 40),
            "homes": sum(1 for it in visible if it["kind"] == "home"),
            "urban_plots": sum(1 for it in visible if it["kind"] == "urban_plot"),
            "rural_plots": sum(1 for it in visible if it["kind"] == "rural_plot"),
            "shortlisted": sum(1 for it in visible if it["status"] == "shortlisted"),
            "hidden": dict(hidden_counts),
            "sources_failing": sum(1 for h in health if h["state"] in ("error", "broken", "blocked")),
            "sources_quiet": sum(1 for h in health if attention_reason(h)),
            "unchecked": unchecked_n,
            "check_max_price": unchecked_cap,
        },
        "last_scrape": last_scrape,
        "cash": _cash_public(),
        # Task 8: selected from the matched list before the score cutoff (above).
        "research": research,
    })


@app.route("/api/listing")
def api_listing_detail():
    """Everything known about one listing, for the detail panel on Listings."""
    import costs
    import listing_info
    import research_evidence
    from photos import KEEP_SCORE
    from scoring import wishes
    listing_id = request.args.get("id", "")
    db = get_db()
    try:
        found = load_listings(db, filters=_config().get("filters"), include_hidden=True,
                              where="id = ?", params=(listing_id,), mode=_mode(request.args))
        if not found:
            return jsonify({"error": "no such listing"}), 404
        it = found[0]
        related = listing_info.related(db, it)
        results = listing_info.past_results(db, it)
        lots = listing_info.same_case_lots(db, it)
        history = geo.location_history(db, it["id"])
        try:
            research = research_evidence.research_panel(db, it)
        except Exception:  # noqa: BLE001 — research notes must never break the panel
            logging.getLogger("auction-scanner").exception("Research indicators failed for %s", listing_id)
            research = None
        user_note = db.execute("SELECT user_note FROM listings WHERE id=?", (listing_id,)).fetchone()
        user_note = (user_note["user_note"] or "") if user_note else ""
        contact_log = [dict(r) for r in db.execute(
            "SELECT method, sent_date, outcome, notes FROM carta_log WHERE listing_id=? ORDER BY created_at DESC",
            (listing_id,)).fetchall()]
        from db import listing_status_history
        status_history = listing_status_history(db, listing_id)
        # The row's own short summaries (presentation.py, one checklist read), for the comparison.
        presented = _presentations(db, [it]).get(it["id"])
        investigation = _drawer_investigation(db, it, presented)
    finally:
        db.close()
    return jsonify({
        "investigation": investigation,
        "id": it["id"], "title": it.get("title"), "source": it.get("source"),
        "url": safe_url(it.get("url")),
        "country": it.get("country"), "concelho": it.get("concelho"), "district": it.get("district"),
        "kind": it.get("kind"), "area_m2": it.get("area_m2"), "presentation": presented,
        "image": (listing_info.gallery(it) or [None])[0],
        "images": listing_info.gallery(it),
        "description": (it.get("description") or "")[:20000 if (it.get("rank") or 0) >= KEEP_SCORE else 4000],
        "score": it["score"], "rank": it.get("rank", it["score"]), "reasons": it.get("reasons") or [], "wishes": wishes(it),
        "excellent": it.get("excellent"),
        "facts": listing_info.facts(it), "related": related, "same_case": lots, "past_results": results,
        "costs": costs.estimate(it),
        # Planning total with the required reserve, as the Live and invest filter counts it.
        "planning": costs.planning_view(it, float(_config().get("cash_on_hand") or 0),
                                        settings=_config()),
        "bid_cap": _bid_cap(it),
        "climate": listing_info.climate_panel(it),
        "stewardship": _stewardship(it),
        "project": _forest_project(it),
        "location": {**geo.location_confidence(it), "history": history, "country": it.get("country") or "PT"},
        "how_to_find": listing_info.how_to_find(it),
        "contact_channel": _contact_channel(it),
        "official": listing_info.official_records(it),
        "street_view": listing_info.street_view(it, (_config().get("maps") or {}).get("google_key", "")),
        "outline": listing_info.outline_panel(it),
        "user_note": user_note,
        "owner_condition": it.get("owner_condition"),
        "owner_condition_note": it.get("owner_condition_note"),
        "owner_condition_at": it.get("owner_condition_at"),
        "contact_log": contact_log,
        "status_history": status_history,
        "research": research,
    })

# ─── Investigation queue (investigation.py): what is unknown, and what to find out next ───
QUEUE_DEFAULT, QUEUE_MAX = 20, 50
# The Listings view filters the queue accepts (_view_filters' query names).
_VIEW_FILTER_KEYS = ("country", "source", "max_price", "min_score", "search", "type", "status", "kind",
                     "climate", "climate_exact", "sale_method")


def _investigation_rows(mode: str, f: dict | None = None) -> tuple[list, list]:
    """The goal's eligible properties under the Listings view's filters `f`
    (_view_filters; none: every property) in the Listings score order (the same
    cached, scored rows, filters and ordering as the tab; nothing rescored),
    and the rows of every listing with checklist work for the history."""
    from tops import place_unseen_homes_after
    rows = all_listings(mode)
    f = f or _view_filters({})
    eligible = [it for it in _view_matched(rows, f, mode, show_hidden=False)
                if not it["hidden_reason"] and it.get("category") == "imoveis"
                and minimum_bar(it, mode) >= f["min_score"]]
    ranked = place_unseen_homes_after(sorted(eligible, key=SORT_KEYS["score"], reverse=True), mode)
    return ranked, rows


def _queue_entry(assessment: dict, item: dict) -> dict:
    keep = ("listing_id", "title", "opportunity", "dimensions", "unresolved", "concerns", "contradictions",
            "next_action", "deadline", "price")
    current = assessment["stage_history"]["current"]
    return {**{k: assessment[k] for k in keep}, "country": item.get("country"), "source": item.get("source"),
            "more_actions": len(assessment["more_actions"]),
            # The latest stage only: its reason is your own words and stays in the drawer.
            "stage": {k: current[k] for k in ("stage", "label", "reason_kind_label", "created_at")} if current else None}


@app.route("/api/investigation-queue")
def api_investigation_queue():
    """The first N eligible properties of a goal, each with its unresolved
    evidence and next action. Bounded: one batched checklist read for the page."""
    import checklist
    import investigation
    import investigation_stages
    mode = _mode(request.args)
    limit = _num(request.args.get("limit"), QUEUE_DEFAULT, int)
    offset = _num(request.args.get("offset"), 0, int)
    if not 1 <= limit <= QUEUE_MAX or offset < 0:
        return jsonify({"error": f"limit must be 1 to {QUEUE_MAX} and offset ≥ 0"}), 400
    view = _view_filters(request.args)
    if isinstance(view, str):
        return jsonify({"error": view}), 400
    # Research stage: "" any, "active" (not paused or rejected), "none" (no stage yet) or one stage.
    stage_filter = request.args.get("stage", "")
    if stage_filter not in ("", "active", "none", *investigation_stages.LABELS):
        return jsonify({"error": "unknown stage"}), 400
    g.listings_now = _now()
    try:
        ranked, rows = _investigation_rows(mode, view)
    except ListPolicyChanged as exc:
        return jsonify({"error": str(exc), "code": "list_policy_changed", "retryable": True}), 503
    eligible = {it["id"] for it in ranked}       # the history lists the others, whatever the stage filter
    db = get_db()
    try:
        if stage_filter:
            latest = investigation_stages.current_for(db, [it["id"] for it in ranked])
            at = lambda it: (latest.get(it["id"]) or {}).get("stage")  # noqa: E731
            ranked = [it for it in ranked
                      if (stage_filter == "none" and at(it) is None)
                      or (stage_filter == "active" and at(it) not in investigation_stages.DISPOSITIONS)
                      or at(it) == stage_filter]
        page = _full_rows(db, ranked[offset:offset + limit], mode)
        ids = [it["id"] for it in page]
        stored = checklist.stored_for(db, ids)
        presented = _presentations(db, page, stored)
        stages = investigation_stages.current_for(db, ids)
        worked = {r[0]: r[1] for r in db.execute(
            "SELECT listing_id, MAX(updated_at) FROM checklist_items GROUP BY listing_id")}
        for listing_id, last in db.execute(
                "SELECT listing_id, MAX(created_at) FROM investigation_stages GROUP BY listing_id"):
            worked[listing_id] = max(worked.get(listing_id) or "", last or "")
    finally:
        db.close()
    cfg, now = _config(), _now()
    queue = [_queue_entry(investigation.assess(it, stored.get(it["id"]), cfg, mode, presented.get(it["id"]), now,
                                               stages=[stages[it["id"]]] if it["id"] in stages else None), it)
             for it in page]
    shown = eligible
    history = [{"listing_id": it["id"], "title": it.get("title") or "Untitled listing",
                "state": it.get("hidden_reason") or "not in this goal's results",
                "last_checklist_change": worked[it["id"]]}
               for it in rows if it["id"] in worked and it["id"] not in shown]
    history.sort(key=lambda h: h["last_checklist_change"] or "", reverse=True)
    return jsonify({"mode": mode, "purpose": investigation.PURPOSES.get(mode), "limit": limit, "offset": offset,
                    "stage": stage_filter,
                    "eligible_total": len(ranked), "items": queue, "history": history[:QUEUE_MAX],
                    "history_total": len(history), "assessed_at": now.isoformat(timespec="seconds"),
                    "filters": {k: request.args[k] for k in _VIEW_FILTER_KEYS
                                if request.args.get(k) not in (None, "", "0")},
                    "scope": "Eligible properties of this goal and these filters, in the Listings score order. The queue shows "
                             f"{limit} at a time; it is not every opportunity, and nothing here means a "
                             "property is ready to buy."})


def _drawer_investigation(db, it: dict, presented: dict | None):
    """The drawer's investigation section: the same assessment as the queue, never breaking the panel."""
    import checklist
    import investigation
    import investigation_stages
    try:
        mode = _mode(request.args)
        rows = checklist.stored_for(db, [it["id"]]).get(it["id"])
        found = investigation.assess(it, rows, _config(), mode, presented, _now(),
                                     stages=investigation_stages.history(db, it["id"]))
        # The drawer records findings in place through POST /api/checklist; the brief never sees these.
        built = checklist.build(it, rows or {}, _config())
        record = {"items": {x["key"]: {k: x[k] for k in ("key", "label", "status", "notes", "reference",
                                                         "checked_on", "verified_by", "needs_recheck")}
                            for x in built["items"]},
                  "statuses": [[k, checklist.STATUS_LABELS[k]] for k in checklist.STATUSES]}
        return {**found, "eligibility": it.get("hidden_reason") or None, "status": it.get("status") or None,
                "record": record}
    except Exception:  # noqa: BLE001 — the assessment must never break the panel
        logging.getLogger("auction-scanner").exception("Investigation assessment failed for %s", it.get("id"))
        return None


def _investigation_of(listing_id: str, mode: str):
    """(assessment, item) for one listing, hidden ones included, or None."""
    import checklist
    import investigation
    import investigation_stages
    db = get_db()
    try:
        found = load_listings(db, filters=_config().get("filters"), include_hidden=True,
                              where="id = ?", params=(listing_id,), mode=mode, now=_now())
        if not found:
            return None
        it = found[0]
        stored = checklist.stored_for(db, [it["id"]])
        presented = _presentations(db, [it], stored).get(it["id"])
        stages = investigation_stages.history(db, it["id"])
    finally:
        db.close()
    assessment = investigation.assess(it, stored.get(it["id"]), _config(), mode, presented, _now(), stages=stages)
    assessment["eligibility"] = it.get("hidden_reason") or None
    return assessment, it


@app.route("/api/investigation")
def api_investigation():
    found = _investigation_of(request.args.get("id", ""), _mode(request.args))
    if found is None:
        return jsonify({"error": "no such listing"}), 404
    return jsonify(found[0])


@app.route("/api/investigation/stage", methods=["POST"])
def api_investigation_stage():
    """Append one research stage or disposition (investigation_stages.py). It changes
    nothing else: no status, letter or verification. The body is never logged."""
    import checklist
    import investigation_stages
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "the body must be a JSON object"}), 400
    item = _listing(str(data.get("id") or ""))
    if not item:
        return jsonify({"error": "no such listing"}), 404
    keys = [it.key for it in checklist.items_for(item)[1]]
    db = get_db()
    try:
        try:
            row = investigation_stages.record(db, item, data, keys)
        except investigation_stages.StageConflict as exc:
            return jsonify({"error": str(exc), "code": "stage_changed",
                            "current": (investigation_stages.current_for(db, [item["id"]]).get(item["id"])
                                        or {}).get("stage")}), 409
        except investigation_stages.StageError as exc:
            return jsonify({"error": str(exc)}), 400
        rows = investigation_stages.history(db, item["id"])
    finally:
        db.close()
    return jsonify({"accepted": row, "stage_history": investigation_stages.summary(rows, item)})


@app.route("/api/investigation/brief.md")
def api_investigation_brief():
    """The investigation brief as Markdown: no notes, contacts or buyer details."""
    import investigation
    found = _investigation_of(request.args.get("id", ""), _mode(request.args))
    if found is None:
        abort(404)
    assessment, item = found
    body = investigation.as_markdown(assessment, item)
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])[:80]
    return Response(body, mimetype="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="investigation_{safe}.md"',
                             "Cache-Control": "no-store"})


NOTE_MAX = 2000       # characters, as the browser counts them (UTF-16 units: the field's maxlength)


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


@app.route("/api/listing/note", methods=["POST"])
def api_listing_note():
    """Save a free-text note on a listing, exactly as sent (whitespace kept;
    empty removes it). The answer names the listing and the accepted length,
    never the text, so the page shows Saved only for what was stored. A
    missing listing is 404 and an over-long note 400: nothing is cut short.
    Two windows editing one note: the last save wins."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object required"}), 400
    listing_id, note = data.get("id"), data.get("note")
    if not isinstance(listing_id, str) or not listing_id:
        return jsonify({"error": "id required"}), 400
    if not isinstance(note, str):
        return jsonify({"error": "note must be text"}), 400
    length = _utf16_length(note)
    if length > NOTE_MAX:
        return jsonify({"error": f"A note holds at most {NOTE_MAX:,} characters."}), 400
    db = get_db()
    try:
        cur = db.execute("UPDATE listings SET user_note=? WHERE id=?", (note or None, listing_id))
        db.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "no such listing"}), 404
    finally:
        db.close()
    return jsonify({"ok": True, "id": listing_id, "length": length})


@app.route("/api/listing/condition", methods=["POST"])
def api_listing_condition():
    """Record or clear your verified condition on a listing (good / some /
    heavy / unknown). Scoring and the cost estimate use it instead of the ad.
    An empty condition clears the override. Survives rescrape and rescoring."""
    from db import OWNER_CONDITIONS, set_owner_condition
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object required"}), 400
    listing_id = data.get("id")
    if not isinstance(listing_id, str) or not listing_id:
        return jsonify({"error": "id required"}), 400
    condition = data.get("condition")
    if condition is not None and not isinstance(condition, str):
        return jsonify({"error": "condition must be text"}), 400
    note = data.get("note")
    if note is not None and not isinstance(note, str):
        return jsonify({"error": "note must be text"}), 400
    if note is not None and _utf16_length(note) > NOTE_MAX:
        return jsonify({"error": f"A note holds at most {NOTE_MAX:,} characters."}), 400
    state = (condition or "").strip().lower() or None
    if state is not None and state not in OWNER_CONDITIONS:
        return jsonify({"error": f"condition must be one of {', '.join(sorted(OWNER_CONDITIONS))}, or empty to clear"}), 400
    db = get_db()
    try:
        if not set_owner_condition(db, listing_id, state, note):
            return jsonify({"error": "no such listing"}), 404
        db.commit()
        row = db.execute(
            "SELECT owner_condition, owner_condition_note, owner_condition_at FROM listings WHERE id=?",
            (listing_id,)).fetchone()
    finally:
        db.close()
    return jsonify({"ok": True, "id": listing_id,
                    "owner_condition": row["owner_condition"],
                    "owner_condition_note": row["owner_condition_note"],
                    "owner_condition_at": row["owner_condition_at"]})


@app.route("/api/kept-photo")
def api_kept_photo():
    """A photo saved for a listing that scored 85 or more. Only a file this
    listing's own record names, inside the kept-photos folder."""
    import photos
    listing_id = request.args.get("id", "")
    try:
        n = int(request.args.get("n", "0"))
    except ValueError:
        abort(404)
    db = get_db()
    try:
        path = photos.kept_path(db, listing_id, n)
    finally:
        db.close()
    if not path:
        abort(404)
    return send_file(path, mimetype="image/jpeg")


@app.route("/api/listing/location", methods=["POST"])
def api_listing_location():
    """Verify a listing's position: coordinates, an address (OpenStreetMap) or a
    Spanish cadastral reference (the Catastro). Asks first ({"confirm"}) when
    the new position looks wrong; resend with "confirm": true to keep it."""
    import cadastre
    import climate
    data = request.get_json(silent=True) or {}
    method, text = data.get("method"), str(data.get("value") or "").strip()[:300]
    if method not in geo.VERIFY_METHODS or not text:
        return jsonify({"error": "method (coordinates / address / cadastre) and value required"}), 400
    db = get_db()
    try:
        found = load_listings(db, include_hidden=True, where="id = ?", params=(str(data.get("id") or ""),))
        if not found:
            return jsonify({"error": "no such listing"}), 404
        item = found[0]
        if method == "coordinates":
            ll = geo.parse_coordinates(text)
            if not ll:
                return jsonify({"error": "Paste the latitude and longitude, e.g. 38.7223, -9.1393, "
                                         "or a Google Maps link with @latitude,longitude in it."}), 400
            pos = {"lat": ll[0], "lon": ll[1], "precision": "verified"}
        elif method == "cadastre":
            if (item.get("country") or "PT") != "ES":
                return jsonify({"error": "Only Spanish cadastral references can be looked up here (the "
                                         "Catastro). Paste the coordinates from a map instead."}), 400
            rc = cadastre.reference_given(text)
            if not rc:
                return jsonify({"error": "That is not a Spanish cadastral reference "
                                         "(14 characters, e.g. 3589701UK6938N)."}), 400
            try:
                hit = cadastre.catastro_position(make_session(), rc)
            except Exception as e:  # noqa: BLE001 — say so rather than fail
                return jsonify({"error": f"The Catastro did not answer ({type(e).__name__}). Try again later."}), 502
            if not hit:
                return jsonify({"error": "The Catastro does not know that reference."}), 400
            pos, text = {"lat": hit["lat"], "lon": hit["lon"], "precision": "verified"}, rc
        else:
            try:
                pos = geo.lookup_address(make_session(), text, item.get("country"))
            except Exception as e:  # noqa: BLE001
                return jsonify({"error": f"OpenStreetMap did not answer ({type(e).__name__}). Try again later."}), 502
            if not pos:
                return jsonify({"error": "OpenStreetMap did not find that address. Try fewer words "
                                         "(street, village, town), or paste coordinates."}), 400
        towns = geo.town_index(db)
        doubts = geo.verify_doubts(item, pos, towns)
        if doubts and not data.get("confirm"):
            return jsonify({"confirm": " ".join(doubts) + " Keep it anyway?"})
        geo.verify_location(db, item, pos, method, text)
        if climate.available():
            climate.assess_pending(db, [item], towns, limit=1)      # the local layers: no network
    finally:
        db.close()
    return jsonify({"ok": True, "location": geo.location_confidence(item)})


@app.route("/api/listing/location/clear", methods=["POST"])
def api_listing_location_clear():
    """Go back to the scanner's own position (the history keeps yours)."""
    import climate
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        found = load_listings(db, include_hidden=True, where="id = ?", params=(str(data.get("id") or ""),))
        if not found:
            return jsonify({"error": "no such listing"}), 404
        item = found[0]
        if not geo.clear_location(db, item):
            return jsonify({"error": "this listing has no position of yours"}), 400
        if climate.available():
            climate.assess_pending(db, [item], geo.town_index(db), limit=1)
    finally:
        db.close()
    return jsonify({"ok": True, "location": geo.location_confidence(item)})


@app.route("/api/listings/status", methods=["POST"])
def api_listing_status():
    data = request.get_json(silent=True) or {}
    if not data.get("id"):
        return jsonify({"error": "id required"}), 400
    if data.get("status") == "dismissed" and data.get("reason") not in DISMISS_REASONS:
        return jsonify({"error": "choose why you are dismissing it"}), 400
    db = get_db()
    try:
        if not db.execute("SELECT 1 FROM listings WHERE id = ?", (data["id"],)).fetchone():
            return jsonify({"error": "no such listing"}), 404
        try:
            set_listing_status(db, data["id"], data.get("status"), data.get("reason"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    finally:
        db.close()
    from common import effective_end
    now = datetime.now(timezone.utc)
    with _LISTS_LOCK:                          # the kept lists show it now, and are rebuilt
        for mode, kept in list(_LISTS.items()):
            items = list(kept.items)
            for i, it in enumerate(items):
                if it["id"] != data["id"]:
                    continue
                row = {**it, "status": data.get("status") or None}
                if row["status"] == "dismissed":
                    row["hidden_reason"] = "dismissed"
                elif (it.get("hidden_reason") or "").startswith("dismissed"):
                    end = effective_end(it.get("date_end"))
                    row["hidden_reason"] = "expired" if end is not None and end <= now else None
                items[i] = row
            _LISTS[mode] = kept._replace(items=items)
    for mode in list(_LISTS):
        _rebuild_soon(mode)
    return jsonify({"ok": True})


# ─── Scanning & sources ──────────────────────────────────────────────

@app.route("/api/scan", methods=["GET"])
def api_scan_status():
    from pipeline import scan_status
    db = get_db()
    try:
        return jsonify(scan_status(db))
    finally:
        db.close()


def _start_scan(countries=None, source_names=None):
    from pipeline import ScanBusy, run_scan_apart

    def work():
        try:
            run_scan_apart(countries=countries, source_names=source_names)
        except ScanBusy:
            pass
        except Exception:
            app.logger.exception("Scan failed")
    threading.Thread(target=work, name="scan", daemon=True).start()


@app.route("/api/scan", methods=["POST"])
def api_scan_start():
    from pipeline import LOCK_PATH, scan_status
    data = request.get_json(silent=True) or {}
    source = data.get("source")
    countries = data.get("countries")
    if source and source not in _registry():
        return jsonify({"error": f"unknown source {source}"}), 400
    if countries is not None and (not isinstance(countries, list)
                                  or any(c not in COUNTRY_NAMES for c in countries)):
        return jsonify({"error": "countries must be a list of country codes, or null"}), 400
    db = get_db()
    try:
        busy = scan_status(db)["running"]
    finally:
        db.close()
    if busy or lock_holder(LOCK_PATH):
        return jsonify({"error": "A scan is already running"}), 409
    _start_scan(countries=countries, source_names=[source] if source else None)
    return jsonify({"ok": True}), 202


@app.route("/api/scan/stop", methods=["POST"])
def api_scan_stop():
    from pipeline import LOCK_PATH, request_stop, scan_status
    db = get_db()
    try:
        if not scan_status(db)["running"] and not lock_holder(LOCK_PATH):
            return jsonify({"error": "No scan is running"}), 409
        request_stop(db)
    finally:
        db.close()
    return jsonify({"ok": True}), 202


# Outside the app window. A PDF opened in that window asks where to save it,
# because the window has no download bar and no PDF viewer.
_OPEN_DIR = os.path.join(tempfile.gettempdir(), "auction-scanner")
_OPEN_MAX = 25_000_000


def _is_pdf(url: str) -> bool:
    return urlsplit(url).path.lower().endswith(".pdf")


def _pdf_name(url: str) -> str:
    from urllib.parse import unquote
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "document.pdf"
    name = re.sub(r"[^\w.\- ]+", "_", name).strip(" .")[:120] or "document.pdf"
    return name if name.lower().endswith(".pdf") else name + ".pdf"


def _download_pdf(url: str) -> str:
    from common import make_session
    os.makedirs(_OPEN_DIR, exist_ok=True)
    path = os.path.join(_OPEN_DIR, _pdf_name(url))
    session = make_session(timeout=60)
    with session.get(url, stream=True) as resp:
        resp.raise_for_status()
        total = 0
        with open(path, "wb") as f:
            for chunk in resp.iter_content(65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > _OPEN_MAX:
                    raise ValueError("document is too large")
                f.write(chunk)
    return path


def _open_path(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: the PDF reader, not a save dialog
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


@app.route("/api/open", methods=["POST"])
def api_open():
    """Open a listing or its notice outside this window."""
    import webbrowser
    url = safe_url((request.get_json(silent=True) or {}).get("url"))
    if not url:
        return jsonify({"error": "That link cannot be opened"}), 400
    try:
        if _is_pdf(url):
            _open_path(_download_pdf(url))
        else:
            webbrowser.open(url)
    except Exception:
        app.logger.exception("Could not open an outside link")
        return jsonify({"error": "Could not open that link"}), 502
    return jsonify({"ok": True})


@app.route("/api/health")
def api_health():
    import source_validation
    db = get_db()
    try:
        registry = _registry()
        health = source_health(db, registry)
    finally:
        db.close()
    for h in health:
        src = registry.get(h["source"])
        h["country"] = src.country if src else None
        h["default"] = src.default if src else None
        h["description"] = src.description if src else None
        enriched = source_validation.enrich_health_row(h, src)
        h.update(enriched)
        h["attention"] = attention_reason(h)
    return jsonify(health)


@app.route("/api/sources/maintenance")
def api_sources_maintenance():
    """Weekly-style priority list: useful history but degraded health."""
    import source_validation
    db = get_db()
    try:
        rows = source_validation.maintenance_report(db, _registry())
    finally:
        db.close()
    return jsonify({"generated_at": __import__("common").utcnow_iso(), "priorities": rows})


@app.route("/api/sources/<name>/validate", methods=["POST"])
def api_source_validate(name):
    """Offline fixture check and, if asked, one rate-limited live probe.

    Never bypasses a bot wall. Body: {"live": false}.
    """
    import source_validation
    registry = _registry()
    if name not in registry:
        return jsonify({"error": f"unknown source {name}"}), 400
    data = request.get_json(silent=True) or {}
    live = bool(data.get("live"))
    db = get_db()
    try:
        # Fixtures are exercised by pytest (fake_http). Here we report whether
        # a fixture exists and optionally probe one live URL.
        result = source_validation.validate_source(
            db, name, live=live, registry=registry, fake_http=None)
        db.commit()
        return jsonify(result)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        db.close()


# ─── Offers ──────────────────────────────────────────────────────────

def _raw(item: dict) -> dict:
    try:
        return json.loads(item.get("raw_json") or "{}")
    except (TypeError, ValueError):
        return {}


def _modalidade(item: dict, raw: dict) -> str:
    """The Portuguese sale type (for the 85% rule)."""
    if item.get("source") == "eleiloes":
        return "LEILAO ELETRONICO"   # bids go in online, not by letter
    m = str(raw.get("modalidade") or "CARTA FECHADA").upper()
    if "NEGOCI" in m:
        return "NEGOCIACAO PARTICULAR"
    if "ADJUDIC" in m:
        return "ADJUDICACAO"
    return "CARTA FECHADA"


def _sale_label(item: dict, raw: dict) -> str:
    """How this sale works, in two or three words, for the Offers list."""
    from letters import (ES_SERVICER_SOURCES, PT_BANK_SOURCES, PT_COURT_SOURCES, PT_SELLER_SOURCES, channel,
                         stated_sale_kind)
    src, ch = item.get("source"), channel(item)
    if ch == "lawyer":
        return "Court hearing (lawyer)"
    if ch == "hearing":
        return "Court hearing (in person)"
    if ch == "formal":
        return "Town hall (sealed offer)" if src == "camaras" else "Court sale (formal offer)"
    if ch == "online":
        if src in PT_SELLER_SOURCES:
            return {"negociacao": "Private negotiation", "carta_fechada": "Sealed bid",
                    "leilao_presencial": "In-person auction"}.get(stated_sale_kind(raw), "Online auction")
        return "Online auction"
    if src in PT_BANK_SOURCES or src in ES_SERVICER_SOURCES:
        return "Bank sale"
    if src in PT_COURT_SOURCES:
        return {"CARTA FECHADA": "Sealed bid", "NEGOCIACAO PARTICULAR": "Private negotiation",
                "ADJUDICACAO": "Adjudication"}[_modalidade(item, raw)]
    return "Offer by letter"


def _contact_channel(item: dict) -> dict | None:
    """Where to see and bid on the sale and where questions go (letters.contact_channel)."""
    from letters import contact_channel
    return contact_channel(item)


def _contact(item: dict, raw: dict) -> dict:
    """Who handles the sale, when the detail page said: agente de execução (PT),
    the court or agency (ES), the seller's lawyer (FR)."""
    from courts import court_email
    court = court_email({**item, "raw_json": raw}) if item.get("source") == "citius" else None
    for role, keys in (("Agente de execução", ("agente_nome", "agente_email", "agente_contacto")),
                       ("Court / authority", ("autoridad", "autoridad_email", "autoridad_telefono")),
                       ("Seller's lawyer", ("avocat_nom", "avocat_email", "avocat_tel"))):
        name, email, phone = (raw.get(k) or "" for k in keys)
        if name or email or phone:
            if role == "Agente de execução" and raw.get("agente_papel"):
                role = raw["agente_papel"]          # a Citius "Encarregado da Venda"
            found = {"role": role, "name": name, "email": email, "phone": phone}
            if keys[0] == "agente_nome" and raw.get("agente_morada"):
                found["address"] = raw["agente_morada"]
            if court and court != email:
                found["court_email"] = court
            return found
    if court:
        return {"role": "Court", "name": raw.get("tribunal") or "", "email": court, "phone": ""}
    return {}


def _format_amount(value) -> str:
    from letters import format_bid
    return format_bid(value) if value is not None else ""


def _finite_amount(value) -> bool:
    """A JSON number that is finite and not negative (true/false, NaN and Infinity are not)."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def _bid_cap(item: dict, cfg: dict | None = None) -> dict:
    import bidcap
    return bidcap.for_item(item, cfg or _config())


def _forest_project(item: dict, cfg: dict | None = None):
    """The forestry project this plot can be on the land budget. None for a home."""
    import forestry
    from common import land_max_price
    cfg = cfg or _config()
    return forestry.project_plan(item, land_max_price(cfg, cfg.get("max_price") or 0))


def _stewardship(item: dict, cfg: dict | None = None) -> dict:
    import stewardship
    return stewardship.build(item, cfg or _config())


def _record_bid_cap(item: dict, log_id: int, bid: str) -> None:
    import bidcap
    from letters import parse_bid
    db = get_db()
    try:
        bidcap.record_offer(db, log_id, bidcap.for_item(item, _config()), parse_bid(bid))
    finally:
        db.close()


def _offer_view(it: dict, key: str, offer: dict | None = None, checks: dict | None = None,
                cfg: dict | None = None) -> dict:
    import checklist
    import listing_info
    import presentation
    from letters import bid_card, channel, classify_property, guidance, letter_types_for, place_of
    raw = _raw(it)
    area = it.get("area_m2") or 0
    types = [t.public(it) for t in letter_types_for(it)]
    first_offer = next((t for t in types if t["is_offer"]), None)
    ck = checklist.build(it, (checks or {}).get(it["id"], {}), cfg)
    return {
        "key": key,
        "id": it["id"],
        "source": it.get("source"),
        "country": it.get("country") or "PT",
        "title": it.get("title") or "",
        "description": (it.get("description") or "")[:400],
        "location": place_of(it),
        "price": it.get("price"),
        "min_price": it.get("min_price"),
        "current_bid": it.get("current_bid"),
        "area_m2": area,
        "date_end": it.get("date_end"),
        "url": it.get("url") or "",
        "processo": str(raw.get("processo") or raw.get("expediente") or "").split(",")[0].strip(),
        "tribunal": raw.get("tribunal") or raw.get("autoridad") or "",
        "modalidade": _modalidade(it, raw),
        "sale": _sale_label(it, raw),
        "channel": channel(it),
        "bid_card": bid_card(it),     # where the bid is made outside the app, to log it here
        "guidance": guidance(it),
        "contact_channel": _contact_channel(it),
        "letter_types": types,
        "categoria": classify_property(it.get("title") or "", it.get("description") or "", area) or "IMOVEL",
        "kind": it.get("kind"),
        "mode": it.get("mode") or "home",            # the goal it was scored for
        "mode_label": it.get("mode_label") or "",
        "score": it["score"],
        "rank": it.get("rank", it["score"]),
        "reasons": it["reasons"],
        "eligibility": presentation.eligibility(it),
        "climate": listing_info.climate_panel(it),
        "location_check": geo.location_confidence(it),
        "location_gate": location_gate_applies(it),     # with /api/offers' location_gate_mode
        "checklist": {"summary": ck["summary"], "blocking_left": len(ck["blocking_left"]),
                      "concerns": len(ck["concerns"])},
        "bid_cap": _bid_cap(it, cfg),
        "cash": _cash_state(it, (first_offer or {}).get("suggested", ""),
                            (first_offer or {}).get("key"), bool(first_offer)),
        "status": it.get("status"),
        "bid": (first_offer or {}).get("suggested", ""),   # online-only sales: nothing to suggest
        "contact": _contact(it, raw),
        "visit": raw.get("visite") or raw.get("visitable") or "",
        "offer": ({"log_id": offer["id"], "bid": _format_amount(offer.get("bid_amount")),
                   "outcome": offer.get("outcome"), "sent_date": offer.get("sent_date"),
                   "letter_type": offer.get("letter_type"), "is_offer": bool(offer.get("is_offer", 1)),
                   "method": offer.get("method"), "sent_to": offer.get("sent_to") or "",
                   "letter_text": offer.get("letter_text") or "",        # exactly what was sent
                   "letter_subject": offer.get("letter_subject") or "",
                   "location_level": offer.get("location_level"),
                   "location_override": offer.get("location_override") or "",
                   "cash_override": offer.get("cash_override") or "",
                   "checklist_summary": offer.get("checklist_summary") or "",
                   "bid_cap_recommended": offer.get("bid_cap_recommended"),
                   "bid_cap_absolute": offer.get("bid_cap_absolute"),
                   "bid_cap_note": offer.get("bid_cap_note") or "",
                   "winning_bid": offer.get("winning_bid"),
                   "all_in_cost": offer.get("all_in_cost"),
                   "monthly_rent": offer.get("monthly_rent"),
                   "sale_price": offer.get("sale_price"),
                   "months_held": offer.get("months_held"),
                   "lost_reason": offer.get("lost_reason") or "",
                   "diligence_blocker": offer.get("diligence_blocker"),
                   "occupancy_found": offer.get("occupancy_found") or "",
                   "title_found": offer.get("title_found") or "",
                   "access_found": offer.get("access_found") or "",
                   "condition_after": offer.get("condition_after") or ""}
                  if offer else None),
    }


def _historical_stub(log: dict) -> dict:
    """A listing-shaped record for a letter whose listing is not stored. Every
    property fact is absent (unknown), never zero or clean."""
    processo = log.get("processo") or ""
    return {"id": log.get("listing_id") or f"case:{log['id']}", "source": None,
            "country": log.get("country") or "PT",
            "title": f"Processo {processo}" if processo else "Letter without a stored listing",
            "description": "", "price": None, "min_price": None, "current_bid": None, "area_m2": None,
            "date_end": None, "url": "", "category": "imoveis", "kind": None, "mode": None,
            "score": 0, "rank": 0, "reasons": [], "status": None,
            "raw_json": json.dumps({"processo": processo, "tribunal": log.get("tribunal") or ""})}


@app.route("/api/offers")
def api_offers():
    import checklist
    from letters import channel, classify_property
    from scoring import EARNING_MODES, mixed_order
    from source_validation import asking_price

    db = get_db()
    try:
        # Ranked as an investment home or as land. A home to live in and a
        # forestry project stay on their own tabs.
        items = load_best(db, filters=_config().get("filters"), include_hidden=True,
                          modes=EARNING_MODES)
        logs = [dict(r) for r in db.execute("SELECT * FROM carta_log ORDER BY created_at DESC, id DESC")]
        checks = checklist.stored_all(db)
    finally:
        db.close()
    by_id = {it["id"]: it for it in items}

    # Out of "To review": anything waiting for an answer, and anything already offered on.
    busy = {log["listing_id"] for log in logs
            if log["outcome"] == "pending" or (log.get("is_offer", 1) and log["outcome"] != "cancelled")}
    cfg = _config()
    min_score = (cfg.get("filters") or {}).get("min_score")
    if min_score is None:
        min_score = 1
    size = max(1, _num(cfg.get("max_listings"), 100, int))
    shortlisted, candidates = [], []
    for it in items:
        if it["id"] in busy or it["category"] != "imoveis":
            continue
        if it["status"] == "shortlisted":           # your picks are always here
            shortlisted.append(it)
            continue
        if it["hidden_reason"]:
            continue
        # An asking price on a portal is not a sale you write a letter for.
        # It stays on the Listings tabs; a shortlisted one is already kept above.
        if asking_price(it.get("source")):
            continue
        # Strong candidates: your minimum score for their goal (the budget is
        # already applied by load_best), sales where the offer is a letter;
        # online auctions and French court sales only if you shortlist them.
        pay = price_to_pay(it)
        budget = mode_max_price(cfg, it.get("mode") or "home", cfg.get("max_price") or 0)
        if (it["score"] >= min_score and (not budget or pay <= budget) and channel(it) == "letter"
                and classify_property(it.get("title") or "", it.get("description") or "",
                                      it.get("area_m2") or 0) is not None):
            candidates.append(it)
    candidates.sort(key=mixed_order)
    review = [_offer_view(it, it["id"], checks=checks, cfg=cfg) for it in
              sorted(shortlisted, key=mixed_order) + candidates[:size]]

    # Sent/closed history must show every offer, regardless of whether the
    # listing scores for an EARNING_MODE goal today.  Load missing listings
    # individually so a home or forestry offer is never silently dropped.
    sent, closed = [], []
    missing_ids = {log["listing_id"] for log in logs if log["listing_id"] not in by_id}
    if missing_ids:
        _db = get_db()
        try:
            extra = load_listings(_db, filters=_config().get("filters"), include_hidden=True,
                                  where=f"id IN ({','.join('?' * len(missing_ids))})",
                                  params=list(missing_ids))
            by_id = {**by_id, **{it["id"]: it for it in extra}}
        finally:
            _db.close()
    for log in logs:
        it = by_id.get(log["listing_id"])
        historical = not it
        if historical:
            # A letter whose listing is not stored (a case-only record, or a
            # sale no longer in the scan) is still shown, as history only.
            it = _historical_stub(log)
        try:
            view = _offer_view(it, f"log:{log['id']}", log, checks=checks, cfg=cfg)
        except Exception:  # noqa: BLE001 — one odd old row must not hide the rest
            LOG.warning(f"Offer history row {log['id']} could not be shown", exc_info=True)
            continue
        if historical:
            view.update(historical_only=True, area_m2=None)   # unknown, not 0 m²
        (sent if log["outcome"] == "pending" else closed).append(view)

    rejected = [_offer_view(it, it["id"], checks=checks, cfg=cfg) for it in items
                if it["status"] == "dismissed" and it["category"] == "imoveis"]
    return jsonify({"review": review[:150], "sent": sent, "closed": closed, "rejected": rejected[:150],
                    "location_gate_mode": location_gate_mode(), "cash": _cash_public()})


def _listing(listing_id: str) -> dict | None:
    db = get_db()
    try:
        found = load_listings(db, filters=_config().get("filters"), include_hidden=True,
                              where="id = ?", params=(listing_id,))
    finally:
        db.close()
    return found[0] if found else None


def _letter_for(listing_id: str, bid: str, bid_text: str, letter_type: str | None = None,
                text: str | None = None):
    """(listing, letter). The letter is None when the listing does not exist or
    `letter_type` is not one of its letters. `text` is the user's edited version."""
    from letters import build_letter, get_type
    item = _listing(listing_id)
    if not item or (letter_type and not get_type(letter_type, item)):
        return item, None
    letter = build_letter(item, bid, bid_text, _config().get("proponente", {}), letter_type or None)
    return item, letter.with_text(text)


def bid_warning(item: dict, bid: str, letter_type: str | None = None) -> str | None:
    """Amounts that cannot work: below 85% of the valor base in Portuguese court
    sales by sealed bid or e-leilão, a French maximum below the mise à prix, an
    Italian offer below the offerta minima, a German bid below the ZVG limits."""
    from letters import DE_COURT_SOURCES, IT_COURT_SOURCES, PT_COURT_SOURCES, parse_bid
    price, value = item.get("price"), parse_bid(bid) or 0
    if not price:
        return None
    if (item.get("source") in PT_COURT_SOURCES | {"eleiloes"}
            and letter_type in (None, "pt_carta_fechada", "online")
            and _modalidade(item, _raw(item)) in ("CARTA FECHADA", "LEILAO ELETRONICO")):
        minimum = item.get("min_price") or price * 0.85
        if value < minimum:
            return (f"This offer is below the minimum of EUR {minimum:,.0f} (85% of the base value), "
                    "so it will normally not be accepted. Confirm the sale type with the agente de execução.")
    if letter_type == "fr_mandat" and value < price:
        return (f"Bidding starts at the mise à prix of EUR {price:,.0f}, so a maximum below it "
                "cannot win. Final prices are usually well above it.")
    if letter_type == "online" and item.get("source") in IT_COURT_SOURCES and value < price * 0.75:
        return (f"Below the offerta minima of EUR {price * 0.75:,.0f} (75% of the base price): "
                "such an offer is not admissible.")
    if letter_type == "online" and item.get("source") in DE_COURT_SOURCES and value < price * 0.7:
        return (f"Below 70% of the Verkehrswert (EUR {price * 0.7:,.0f}): at the first hearing the creditor "
                f"can ask for the sale to be refused, and bids under EUR {price * 0.5:,.0f} (half) are "
                "refused outright. At a later hearing these limits no longer apply.")
    return None


MAX_LETTER = 20_000   # characters; an edited letter is sent back to the server


def _letter_args(src) -> tuple[str, str, str, str, str]:
    """(listing id, amount, amount in words, letter type, edited text) from a query or JSON body."""
    return (src.get("id", ""), src.get("bid", ""), src.get("bid_text", ""), src.get("type") or "",
            (src.get("text") or "")[:MAX_LETTER])


@app.route("/api/offers/letter")
def api_offer_letter():
    listing_id, bid, bid_text, ltype, _text = _letter_args(request.args)
    item, letter = _letter_for(listing_id, bid, bid_text, ltype)
    if not item:
        return jsonify({"error": "no such listing"}), 404
    if not letter:
        return jsonify({"error": f"no letter of type {ltype!r} for this listing"}), 400
    return jsonify({"text": letter.text, "subject": letter.subject, "to": letter.to_email,
                    "bid_text": letter.extra.get("bid_text", ""), "filename": letter.filename,
                    "type": letter.type_key, "is_offer": letter.is_offer,
                    "warning": bid_warning(item, bid, letter.type_key) if letter.is_offer else None,
                    "cash": _cash_state(item, bid, letter.type_key, letter.is_offer)})


@app.route("/api/offers/warning")
def api_offer_warning():
    item = _listing(request.args.get("id", ""))
    if not item:
        return jsonify({"error": "no such listing"}), 404
    ltype = request.args.get("type") or None
    bid = request.args.get("bid", "")
    return jsonify({"warning": bid_warning(item, bid, ltype),
                    "cash": _cash_state(item, bid, ltype or "online", True)})


def _pdf_response(data: bytes, filename: str) -> Response:
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.route("/api/offers/letter.pdf", methods=["GET", "POST"])
def api_offer_letter_pdf():
    """The letter as PDF. POST (JSON) when it carries the user's edited text."""
    from letters import letter_pdf
    src = (request.get_json(silent=True) or {}) if request.method == "POST" else request.args
    _item, letter = _letter_for(*_letter_args(src))
    if not letter:
        abort(404)
    return _pdf_response(letter_pdf(letter), letter.filename)


@app.route("/api/offers/log/<int:log_id>.pdf")
def api_offer_log_pdf(log_id):
    """The letter as it was sent. Rows logged before letters were stored are rebuilt."""
    from letters import letter_pdf, text_pdf
    db = get_db()
    try:
        row = db.execute("SELECT * FROM carta_log WHERE id = ?", (log_id,)).fetchone()
    finally:
        db.close()
    if row is None:
        abort(404)
    if row["letter_text"]:
        return _pdf_response(text_pdf(row["letter_text"], ref=f"Ref: {row['processo'] or row['listing_id']}"),
                             row["letter_filename"] or f"letter_{log_id}.pdf")
    ltype = row["letter_type"] if row["letter_type"] != "online" else None
    _item, letter = _letter_for(row["listing_id"] or "", _format_amount(row["bid_amount"]), "", ltype)
    if not letter:
        abort(404)
    return _pdf_response(letter_pdf(letter), letter.filename)


def _log_sent(item: dict, *, letter=None, bid: str = "", method: str, sent_to: str = "",
              notes: str = "", location_override: str | None = None,
              cash_override: str | None = None) -> int:
    from outbox import log_sent
    db = get_db()
    try:
        return log_sent(db, item, letter=letter, bid=bid, method=method, sent_to=sent_to, notes=notes,
                        location_override=location_override, cash_override=cash_override)
    finally:
        db.close()


def _cash_public() -> dict:
    import offer_safety
    amount = offer_safety.cash_euros(_config())
    return {"set": amount > 0, "amount": amount if amount > 0 else None}


def _wants_cheque(item: dict, letter_type: str | None, is_offer: bool) -> bool:
    """The 5% cheque note applies to a Portuguese sealed offer or an e-leilão bid."""
    if not is_offer:
        return False
    src = item.get("source")
    if src == "eleiloes":
        return True
    return src == "citius" and (letter_type or "pt_carta_fechada") in ("pt_carta_fechada", "online")


def _cash_state(item: dict, bid: str = "", letter_type: str | None = None, is_offer: bool = True) -> dict:
    import costs
    from letters import parse_bid
    import offer_safety
    amount = parse_bid(bid) if bid else None
    cfg = _config()
    # The same required reserve as the listing filter (db.load_listings → over_cash).
    # A non-finite or negative hand-edited cash figure counts as unset, which refuses offers.
    return costs.cash_view(item, offer_safety.cash_euros(cfg), bid=amount,
                           cheque=_wants_cheque(item, letter_type, is_offer), settings=cfg)


def _cash_gate(item: dict, is_offer: bool, data: dict, bid: str):
    """(error response or None, the reason to record).

    Cash of 0 refuses every offer. An amount over the cash you can lose needs
    a reason. Information requests are not checked.
    """
    if not is_offer:
        return None, None
    state = _cash_state(item, bid, data.get("type") or None, True)
    if not state["set"]:
        return (jsonify({"error": state["text"], "cash_gate": "unset"}), 409), None
    if not state["over"]:
        return None, None
    reason = str(data.get("cash_override") or "").strip()[:500]
    if len(reason) < MIN_OVERRIDE_REASON:
        return (jsonify({"error": f"{state['text']} Say why you are sending this offer anyway.",
                         "cash_gate": True}), 409), None
    return None, reason


# ─── Offers: the location check (Settings → Location) ───────────────
# "warn" shows a warning on an offer for a listing placed only at its town or
# not at all; "block" also asks for your reason before the offer is sent or
# logged. Information requests are never checked: they are how you find out.
LOCATION_GATE_LEVELS = ("municipality", "unknown")
LOCATION_GATE_MODES = ("off", "warn", "block")
MIN_OVERRIDE_REASON = 5


def location_gate_mode() -> str:
    mode = (_config().get("location") or {}).get("gate")
    return mode if mode in LOCATION_GATE_MODES else "warn"


def location_gate_applies(item: dict) -> bool:
    return geo.location_confidence(item)["level"] in LOCATION_GATE_LEVELS


def _location_gate(item: dict, is_offer: bool, data: dict):
    """(error response or None, the reason to record)."""
    reason = str(data.get("location_override") or "").strip()[:500] or None
    if not is_offer or location_gate_mode() != "block" or not location_gate_applies(item):
        return None, reason if is_offer else None
    if not reason or len(reason) < MIN_OVERRIDE_REASON:
        label = geo.location_confidence(item)["label"]
        return (jsonify({"error": f"{label}: say why you are sending this offer anyway "
                                  "(Settings → Location asks for a reason).", "location_gate": True}), 409), None
    return None, reason


def _checklist_gate(item: dict, is_offer: bool, data: dict):
    """(error response or None, the checklist, the reason to record). An offer
    with blocking checklist items left needs your reason; a request does not."""
    import checklist
    db = get_db()
    try:
        ck = checklist.build(item, checklist.stored(db, item["id"]), _config())
    finally:
        db.close()
    if not is_offer or not ck["blocking_left"]:
        return None, ck, None
    reason = str(data.get("checklist_override") or "").strip()[:500]
    if len(reason) < checklist.MIN_OVERRIDE_REASON:
        return (jsonify({"error": f"Checklist: {ck['summary']} Say why you are sending this offer anyway.",
                         "checklist_gate": True}), 409), ck, None
    return None, ck, reason


def _offer_gates(item: dict, is_offer: bool, data: dict, bid: str):
    """The operational safeguards every recorded offer passes, in one order:
    location, checklist, cash. Returns (error response or None, what to record:
    {"location_override", "checklist", "checklist_override", "cash_override"}).
    Information requests pass every gate (each gate exempts them)."""
    blocked, location_reason = _location_gate(item, is_offer, data)
    if blocked:
        return blocked, None
    blocked, ck, ck_reason = _checklist_gate(item, is_offer, data)
    if blocked:
        return blocked, None
    blocked, cash_reason = _cash_gate(item, is_offer, data, bid)
    if blocked:
        return blocked, None
    return None, {"location_override": location_reason, "checklist": ck,
                  "checklist_override": ck_reason, "cash_override": cash_reason}


def _record_offer_evidence(item: dict, log_id: int, is_offer: bool, gates: dict, bid: str) -> None:
    """After the offer row is written: the checklist as it was (and any reason)
    and the bid-cap figures, for an offer only."""
    if is_offer:
        _record_checklist(item, log_id, gates["checklist"], gates["checklist_override"])
        _record_bid_cap(item, log_id, bid)


def _record_checklist(item: dict, log_id: int, ck: dict, reason: str | None) -> None:
    import checklist
    db = get_db()
    try:
        checklist.record_offer(db, item["id"], log_id, ck["summary"], reason)
    finally:
        db.close()


@app.route("/api/checklist")
def api_checklist():
    import checklist
    item = _listing(request.args.get("id", ""))
    if not item:
        return jsonify({"error": "no such listing"}), 404
    db = get_db()
    try:
        out = checklist.build(item, checklist.stored(db, item["id"]), _config())
        out["history"] = checklist.history(db, item["id"])[:50]
    finally:
        db.close()
    out["statuses"] = [[k, checklist.STATUS_LABELS[k]] for k in checklist.STATUSES]
    return jsonify(out)


@app.route("/api/checklist", methods=["POST"])
def api_checklist_save():
    """Your status for one item. Only you set statuses: nothing else writes them."""
    import checklist
    data = request.get_json(silent=True) or {}
    item = _listing(str(data.get("id") or ""))
    if not item:
        return jsonify({"error": "no such listing"}), 404
    fields = {k: str(data.get(k) or "").strip() for k in ("notes", "reference", "checked_on", "verified_by")}
    if fields["checked_on"] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields["checked_on"]):
        return jsonify({"error": "checked_on must be a date (YYYY-MM-DD)"}), 400
    db = get_db()
    try:
        try:
            checklist.set_status(db, item, str(data.get("key") or ""), str(data.get("status") or ""), **fields)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        out = checklist.build(item, checklist.stored(db, item["id"]), _config())
    finally:
        db.close()
    return jsonify(out)


@app.route("/api/checklist.pdf")
def api_checklist_pdf():
    import checklist
    from letters import text_pdf
    item = _listing(request.args.get("id", ""))
    if not item:
        abort(404)
    db = get_db()
    try:
        ck = checklist.build(item, checklist.stored(db, item["id"]), _config())
    finally:
        db.close()
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])
    return _pdf_response(text_pdf(checklist.as_text(item, ck), ref=f"Ref: {item['id']}"), f"checklist_{safe}.pdf")


@app.route("/api/stewardship")
def api_stewardship():
    """Climate & Land Stewardship Plan for a rural listing (stewardship.py)."""
    item = _listing(request.args.get("id", ""))
    if not item:
        return jsonify({"error": "no such listing"}), 404
    return jsonify(_stewardship(item))


@app.route("/api/stewardship.md")
def api_stewardship_md():
    import stewardship
    item = _listing(request.args.get("id", ""))
    if not item:
        abort(404)
    plan = stewardship.build(item, _config())
    body = stewardship.as_markdown(item, plan)
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])
    return Response(body, mimetype="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=stewardship_{safe}.md"})


@app.route("/api/stewardship.pdf")
def api_stewardship_pdf():
    import stewardship
    from letters import text_pdf
    item = _listing(request.args.get("id", ""))
    if not item:
        abort(404)
    plan = stewardship.build(item, _config())
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])
    return _pdf_response(text_pdf(stewardship.as_text(item, plan), ref=f"Ref: {item['id']}"),
                         f"stewardship_{safe}.pdf")


@app.route("/api/stewardship.docx")
def api_stewardship_docx():
    import stewardship
    item = _listing(request.args.get("id", ""))
    if not item:
        abort(404)
    plan = stewardship.build(item, _config())
    try:
        data = stewardship.as_docx(item, plan)
    except ImportError:
        return jsonify({"error": "python-docx is not installed"}), 500
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename=stewardship_{safe}.docx"})


@app.route("/api/offers/sent", methods=["POST"])
def api_offer_sent():
    """Record a letter you sent yourself (post, your own e-mail, your lawyer),
    or with method "online" a bid you placed on an auction site."""
    data = request.get_json(silent=True) or {}
    listing_id, bid, bid_text, ltype, text = _letter_args(data)
    if data.get("method") == "online":
        item, letter = _listing(listing_id), None
        if not item:
            return jsonify({"error": "no such listing"}), 404
    else:
        item, letter = _letter_for(listing_id, bid, bid_text, ltype, text)
        if not item:
            return jsonify({"error": "no such listing"}), 404
        if not letter:
            return jsonify({"error": f"no letter of type {ltype!r} for this listing"}), 400
    is_offer = letter.is_offer if letter else True
    bad = _bad_amount(is_offer, bid)
    if bad:
        return bad
    blocked, gates = _offer_gates(item, is_offer, data, bid)
    if blocked:
        return blocked
    method = data.get("method") or ("online" if item.get("source") == "eleiloes" else "email")
    log_id = _log_sent(item, letter=letter, bid=bid, method=method,
                       sent_to=data.get("to", ""), notes=data.get("notes", ""),
                       location_override=gates["location_override"], cash_override=gates["cash_override"])
    _record_offer_evidence(item, log_id, is_offer, gates, bid)
    return jsonify({"ok": True, "log_id": log_id})


def _bad_amount(is_offer: bool, bid: str):
    """An offer's typed amount must be exact European text (4000, 4000,50 or
    4.000,50) before anything is stored or sent. A request has no amount."""
    import offer_safety
    if not is_offer or not str(bid or "").strip():
        return None
    try:
        offer_safety.parse_offer_text(str(bid))
    except offer_safety.SafetyError as e:
        return jsonify({"error": f"Amount {str(bid)[:40]!r}: {e}.", "amount_invalid": True}), 400
    return None


@app.route("/api/offers/email", methods=["POST"])
def api_offer_email():
    """Send the letter from here by e-mail, with its PDF attached, and log it.
    The exact letter is stored first (durable outbox): `operation_id` from the
    page names one send, so a second click never sends twice."""
    import offer_safety
    from outbox import email_operation
    data = request.get_json(silent=True) or {}
    item, letter = _letter_for(*_letter_args(data))
    if not item:
        return jsonify({"error": "no such listing"}), 404
    if not letter:
        return jsonify({"error": "no such letter for this listing"}), 400
    bad = _bad_amount(letter.is_offer, data.get("bid", ""))
    if bad:
        return bad
    blocked, gates = _offer_gates(item, letter.is_offer, data, data.get("bid", ""))
    if blocked:
        return blocked
    key = data.get("operation_id")
    if key is not None and (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", key)):
        return jsonify({"error": "operation_id must be 8–64 letters, digits or dashes"}), 400
    to = (data.get("to") or letter.to_email or "").strip()
    db = get_db()
    try:
        out = email_operation(db, _config(), item, letter, to=to, bid=data.get("bid", ""),
                              location_override=gates["location_override"],
                              cash_override=gates["cash_override"],
                              operation_key=f"page:{key}" if key else None)
    except offer_safety.SafetyError as e:
        return jsonify({"error": f"This send was already started with different content ({e}). "
                                 "Reload the letter and check it before sending.", "state": "needs_review"}), 409
    finally:
        db.close()
    public = {"operation_id": out["operation_id"], "state": out["state"], "scenario": out["scenario"]}
    if out["state"] == "sent":
        _record_offer_evidence(item, out["log_id"], letter.is_offer, gates, data.get("bid", ""))
        return jsonify({"ok": True, "log_id": out["log_id"], "to": to, **public})
    if out["state"] == "failed":
        return jsonify({"error": out["error"], **public}), 400
    return jsonify({"error": out["error"], "uncertain": True, **public}), 409


@app.route("/api/offers/operations/<op_id>")
def api_offer_operation(op_id):
    """Where one e-mailed offer stands: pending, sending, sent, failed,
    delivery_unknown or needs_review. No letter text, no secrets."""
    import durable_outbox
    db = get_db()
    try:
        op = durable_outbox.get(db, op_id)
        attempts = db.execute("SELECT started_at, finished_at, result FROM operational_attempts "
                              "WHERE operation_id = ? ORDER BY id", (op_id,)).fetchall() if op else []
    finally:
        db.close()
    if not op:
        return jsonify({"error": "no such operation"}), 404
    snap = op["snapshot"]
    return jsonify({"operation_id": op["id"], "state": op["state"], "listing_id": op["listing_id"],
                    "to": snap.get("to"), "kind": snap.get("kind"), "message_id": op["message_id"],
                    "carta_log_id": op["carta_log_id"], "detail": op["detail"],
                    "created_at": op["created_at"], "updated_at": op["updated_at"],
                    "scenario": snap.get("scenario"),
                    "attempts": [{"started_at": a[0], "finished_at": a[1], "result": a[2]} for a in attempts]})


def _calendar_event(it: dict):
    from ics_export import WHAT, event
    from letters import channel, guidance, place_of
    raw = _raw(it)
    contact = _contact(it, raw)
    notes = [guidance(it)]
    ch = _contact_channel(it)
    if ch:
        notes.append(ch["questions"])
    if contact:
        notes.append(f"{contact['role']}: " + " · ".join(v for v in (contact["name"], contact["phone"],
                                                                       contact["email"]) if v))
    if raw.get("visite") or raw.get("visitable"):
        notes.append(f"Visits: {raw.get('visite') or raw.get('visitable')}")
    notes.append(f"Listing: {it.get('url') or it['id']}")
    return event(it, what=WHAT["letter" if it.get("source") == "camaras" else channel(it)], description="\n\n".join(notes),
                 location=raw.get("tribunal") or place_of(it))


@app.route("/api/offers/calendar.ics")
def api_offers_calendar():
    """Sale dates as a calendar file: one listing (?id=), or everything you are
    working on: shortlisted listings and offers waiting for an answer."""
    from common import effective_end, utcnow
    from ics_export import calendar
    listing_id = request.args.get("id")
    filters = _config().get("filters")
    db = get_db()
    try:
        if listing_id:
            items = load_listings(db, filters=filters, include_hidden=True, where="id = ?",
                                  params=(listing_id,))
        else:
            pending = {r[0] for r in db.execute(
                "SELECT listing_id FROM carta_log WHERE outcome = 'pending' AND listing_id IS NOT NULL")}
            items = [it for it in load_listings(db, filters=filters, include_hidden=True)
                     if it["status"] == "shortlisted" or it["id"] in pending]
    finally:
        db.close()
    now = utcnow()
    events = [ev for it in items
              if (listing_id or (effective_end(it.get("date_end")) or now) > now)
              and (ev := _calendar_event(it))]
    if listing_id and not events:
        return jsonify({"error": "this listing has no sale date"}), 404
    name = (f"sale-{re.sub(r'[^A-Za-z0-9.-]+', '-', listing_id)}.ics" if listing_id
            else "auction-deadlines.ics")
    return Response(calendar(events), mimetype="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _advisory_acquisition_result(result: dict) -> dict:
    """AI advice cannot establish purchase readiness or set a bid.

    advisory_output.advisory_result keeps only advisory text and a REVIEW/SKIP
    verdict; any bid, value or readiness field from the model is dropped. An
    error answer is passed on as it is (the route returns 502)."""
    from advisory_output import advisory_result
    if not isinstance(result, dict) or "verdict" not in result:
        return dict(result) if isinstance(result, dict) else advisory_result(result)
    out = advisory_result(result)
    out["readiness_notice"] = (
        "Research advice only — acquisition readiness is not established. "
        "Neither the discovery score, an AI opinion nor a shadow-evaluator result "
        "verifies ownership, possession, title, lawful access or complete project costs. "
        "AI bid suggestions are not requested; complete evidence-backed diligence before a binding offer."
    )
    return out


# A known listing is described to the model from what is stored, never from
# what the page sent.
_STORED_FOR_AI = ("title", "description", "price", "min_price", "current_bid", "area_m2",
                  "date_end", "country", "source", "url", "kind")


@app.route("/api/analyze-property", methods=["POST"])
def api_analyze_property():
    from analysis import analyze_property
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({"error": "No data"}), 400
    filters = _config().get("filters") or {}
    data = {**data, "targets": {k: filters.get(k) for k in ("rural_min_m2", "rural_max_eur_m2")}}
    found = None
    if data.get("id"):
        db = get_db()
        try:
            rows = load_best(db, include_hidden=True, where="id = ?", params=(str(data["id"]),))
        finally:
            db.close()
        found = rows[0] if rows else None
    if found:
        # Judge it against the goal it suits, not always against a home to live in.
        data["mode"] = found.get("mode") or "home"
        data.update({k: found.get(k) for k in _STORED_FOR_AI})
    result = _advisory_acquisition_result(analyze_property(data))
    return jsonify(result), (502 if "verdict" not in result else 200)


@app.route("/api/carta-log", methods=["GET"])
def get_carta_log():
    db = get_db()
    try:
        rows = [dict(r) for r in db.execute("SELECT * FROM carta_log ORDER BY created_at DESC")]
    finally:
        db.close()
    return jsonify(rows)


# The legacy log route records two different things, and says which:
#   purpose "historical" (the default, for imports and offers made before
#   this app): written as told, never checked against today's safeguards, and
#   marked so in checklist_summary — it is not a validated offer;
#   purpose "operational": an offer recorded now, through the same gates as
#   /api/offers/sent (location, checklist, cash) on a listing that must exist.
HISTORICAL_SUMMARY = "Historical record: logged as told, not checked against the offer safeguards"
CARTA_LOG_PURPOSES = ("historical", "operational")


def _legacy_euro_amount(value):
    """(euros as a float or None, the canonical bid text) for a legacy bid_amount.

    bid_amount is an amount of euros, not locale-formatted bid text ("4.000,00"
    belongs to the typed Offers API): finite, ≥ 0, at most two decimals. The
    text comes from letters.format_bid and must read back as the same amount,
    so the gates and the stored amount always agree."""
    from decimal import Decimal, InvalidOperation

    from letters import format_bid, parse_bid
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("bid_amount must be a finite euro amount")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("bid_amount must be a finite euro amount") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("bid_amount must be a finite amount of euros ≥ 0")
    try:
        cents = amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError("bid_amount is outside the supported range") from None
    if cents != amount:
        raise ValueError("bid_amount supports at most two decimal places")
    number = float(cents)
    if not math.isfinite(number):
        raise ValueError("bid_amount is outside the supported range")
    text = format_bid(number)
    parsed = parse_bid(text)
    if parsed is None or Decimal(str(parsed)) != cents:
        raise ValueError("bid_amount cannot be represented by the current bid formatter")
    return number, text


@app.route("/api/carta-log", methods=["POST"])
def add_carta_log():
    """Legacy history import, or an offer recorded now through the canonical path.

    "historical" (the default) records an event as told, marked as never checked
    against today's safeguards. "operational" needs an existing listing and goes
    through the same gates, log and evidence helpers as /api/offers/sent. No
    email is sent here."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object required"}), 400
    purpose = data.get("purpose", "historical")
    if purpose not in CARTA_LOG_PURPOSES:
        return jsonify({"error": "purpose must be historical or operational"}), 400
    listing_id, processo = data.get("listing_id"), data.get("processo")
    if any(v is not None and not isinstance(v, str) for v in (listing_id, processo)):
        return jsonify({"error": "listing_id and processo must be text"}), 400
    listing_id = listing_id.strip() if listing_id else None
    processo = processo.strip() if processo else None
    if not (listing_id or processo):
        return jsonify({"error": "listing_id or processo required"}), 400
    is_offer = data.get("is_offer", True)
    if not isinstance(is_offer, bool):
        return jsonify({"error": "is_offer must be true or false"}), 400
    try:
        amount, bid_text = _legacy_euro_amount(data.get("bid_amount"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not is_offer:
        amount, bid_text = None, ""         # a request for information carries no bid
    outcome = data.get("outcome", "pending")
    if outcome not in OUTCOMES:
        return jsonify({"error": "unsupported outcome"}), 400
    method = data.get("method", "email")
    if not isinstance(method, str) or not method.strip():
        return jsonify({"error": "method must be nonempty text"}), 400
    method = method.strip()
    notes = data.get("notes", "")
    if not isinstance(notes, str):
        return jsonify({"error": "notes must be text"}), 400
    country = data.get("country") or "PT"
    if country not in COUNTRY_NAMES:
        return jsonify({"error": "unknown country code"}), 400
    for key in ("tribunal", "sent_date"):
        if data.get(key) is not None and not isinstance(data[key], str):
            return jsonify({"error": f"{key} must be text"}), 400

    if purpose == "operational":
        item = _listing(listing_id) if listing_id else None
        if not item:
            return jsonify({"error": "no such listing"}), 404
        # An operational record is an offer made now. Earlier dates and settled
        # outcomes are history, which today's gates cannot vouch for.
        if outcome != "pending" or data.get("sent_date"):
            return jsonify({"error": "Use purpose historical for prior dates or completed outcomes"}), 400
        if not is_offer:
            # The exact letter and its kind belong to the typed route.
            return jsonify({"error": "Record operational information requests through /api/offers/sent "
                                     "with their letter type"}), 400
        if amount is None or amount <= 0:
            return jsonify({"error": "operational offers require a positive bid_amount"}), 400
        blocked, gates = _offer_gates(item, True, {**data, "id": listing_id, "bid": bid_text}, bid_text)
        if blocked:
            return blocked
        log_id = _log_sent(item, letter=None, bid=bid_text, method=method, sent_to="", notes=notes,
                           location_override=gates["location_override"], cash_override=gates["cash_override"])
        _record_offer_evidence(item, log_id, True, gates, bid_text)
        return jsonify({"ok": True, "id": log_id, "purpose": purpose})

    # History may name a case no longer stored. It is never evidence that
    # today's gates were met.
    db = get_db()
    try:
        cur = db.execute("""
            INSERT INTO carta_log
            (listing_id, processo, tribunal, country, sent_date, bid_amount, method, outcome, notes, created_at,
             checklist_summary, is_offer)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (listing_id, processo, data.get("tribunal"), country, data.get("sent_date"), amount, method,
              outcome, notes, datetime.now(timezone.utc).isoformat(), HISTORICAL_SUMMARY, int(is_offer)))
        db.commit()
        log_id = cur.lastrowid
    finally:
        db.close()
    return jsonify({"ok": True, "id": log_id, "purpose": purpose})


OUTCOMES = ("pending", "won", "lost", "cancelled", "expired", "answered")


@app.route("/api/analytics")
def api_analytics():
    """How your offers did (analytics.py). Local only; no personal fields."""
    import analytics
    db = get_db()
    try:
        return jsonify(analytics.summary(db))
    finally:
        db.close()


@app.route("/api/analytics.csv")
def api_analytics_csv():
    import analytics
    db = get_db()
    try:
        body = analytics.export_csv(db)
    finally:
        db.close()
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=outcomes.csv"})


@app.route("/api/carta-log/<int:log_id>", methods=["PATCH"])
def update_carta_log(log_id):
    import analytics
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        row = db.execute("SELECT * FROM carta_log WHERE id=?", (log_id,)).fetchone()
        if row is None:
            return jsonify({"error": "not found"}), 404
        was = row["outcome"]
        if "outcome" in data:
            if data["outcome"] not in OUTCOMES:
                return jsonify({"error": f"outcome must be one of {', '.join(OUTCOMES)}"}), 400
            db.execute("UPDATE carta_log SET outcome=?, notes=? WHERE id=?",
                       (data["outcome"], data.get("notes", row["notes"] or ""), log_id))
            db.commit()
            row = db.execute("SELECT * FROM carta_log WHERE id=?", (log_id,)).fetchone()
        detail_keys = ("winning_bid", "all_in_cost", "lost_reason", "diligence_blocker",
                       "occupancy_found", "title_found", "access_found", "condition_after",
                       "monthly_rent", "sale_price", "months_held")
        if any(k in data for k in detail_keys):
            try:
                row = analytics.update_detail(db, log_id, data)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
    finally:
        db.close()

    if data.get("outcome") == "won" and was != "won":
        tg = _config().get("telegram", {})
        if tg.get("enabled"):
            from telegram_alert import alert_carta_won
            alert_carta_won(tg.get("token", ""), tg.get("chat_id", ""),
                            row["processo"] or row["listing_id"] or "?", row["bid_amount"] or 0, "won")
    return jsonify({"ok": True, "offer": {
        "log_id": row["id"], "outcome": row["outcome"],
        "winning_bid": row["winning_bid"], "all_in_cost": row["all_in_cost"],
        "monthly_rent": row["monthly_rent"], "sale_price": row["sale_price"],
        "months_held": row["months_held"],
        "lost_reason": row["lost_reason"] or "", "diligence_blocker": row["diligence_blocker"],
        "occupancy_found": row["occupancy_found"] or "", "title_found": row["title_found"] or "",
        "access_found": row["access_found"] or "", "condition_after": row["condition_after"] or "",
    }})


PROPONENTE_KEYS = ("nome", "nif", "morada", "email", "telefone", "localidade")


@app.route("/api/proponente")
def api_proponente():
    p = _config().get("proponente", {})
    return jsonify({k: p.get(k, "") for k in PROPONENTE_KEYS})


# ─── Settings ────────────────────────────────────────────────────────

# What the Settings page may change: section → allowed keys (None = a scalar).
EDITABLE = {
    "max_price": None,            # one budget per goal (common.py)
    "invest_max_price": None,
    "land_max_price": None,
    "bare_max_price": None,
    "bare_discount_rate": None,
    "cash_on_hand": None,         # price + taxes + fees + low end of repairs
    "check_max_price": None,      # the work spent on a listing (common.py)
    "light_checks_from": None,
    "max_listings": None,
    "availability_valid_hours": None,   # how long an open-page link check counts (confirm.py)
    "filters": ("countries", "exclude_keywords", "min_score", "min_area_m2", "rural_min_m2",
                "rural_max_eur_m2", "avoid_heavy_pollution", "weights"),
    "proponente": PROPONENTE_KEYS,
    "schedule": ("while_app_open", "pt_every_hours", "eu_every_hours",
                 "retry_every_hours", "fotocasa_every_hours"),
    "telegram": ("enabled", "token", "chat_id", "min_score", "deadline_min_score", "source_alerts",
                 "cut_min_pct", "cut_min_score"),
    "notifications": ("enabled", "smtp_host", "smtp_port", "smtp_user", "smtp_password",
                      "to_emails", "min_score"),
    "report": ("desktop_copy",),
    "updates": ("auto",),
    "auto_requests": ("enabled", "min_score", "per_day"),
    "maps": ("google_key",),
    "ai": ("provider", "ollama_url", "ollama_model", "anthropic_key", "photo_check", "photos_per_scan"),
    "backup": ("folder", "keep"),
    "climate": ("bid_guardrail",),
    "location": ("gate",),
    "checklist": ("blocking",),
    "bid_cap": ("max_all_in", "margin_pct", "contingency_pct", "rural_reserve_per_ha",
                "rural_reserve_fixed", "require_exact", "adviser_reserve_eur",
                "adviser_reserve_by_country"),
    "stewardship": ("enable_for_mixed", "profile", "cost_eur_per_ha"),
}


def _setting_is_secret(section: str, key: str) -> bool:
    return (section, key) in {
        ("notifications", "smtp_password"),
        ("telegram", "token"),
        ("ai", "anthropic_key"),
    }


@app.route("/api/settings", methods=["GET"])
def api_settings_get():
    cfg = _config()
    out = {}
    for section, keys in EDITABLE.items():
        if keys is None:
            out[section] = cfg.get(section)
        else:
            values = {}
            for key in keys:
                value = (cfg.get(section) or {}).get(key)
                if _setting_is_secret(section, key):
                    values[key] = None
                    values[f"has_{key}"] = bool(value)
                else:
                    values[key] = value
            out[section] = values
    return jsonify(out)


@app.route("/api/settings", methods=["POST"])
def api_settings_save():
    from config import update_config
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON object required"}), 400
    changes = {}
    for section, keys in EDITABLE.items():
        if section not in data:
            continue
        if keys is None:
            if data[section] is not None:
                changes[section] = data[section]
            continue
        if not isinstance(data[section], dict):
            return jsonify({"error": f"{section} must be an object"}), 400
        vals = {k: v for k, v in data[section].items()
                if k in keys and v is not None
                and (not _setting_is_secret(section, k) or v != "")}
        if vals:
            changes[section] = vals
    clear_secrets = data.get("clear_secrets", [])
    if not isinstance(clear_secrets, list):
        return jsonify({"error": "clear_secrets must be a list of section.key names"}), 400
    for field in clear_secrets:
        if not isinstance(field, str) or "." not in field:
            return jsonify({"error": "invalid secret field"}), 400
        section, key = field.split(".", 1)
        if not _setting_is_secret(section, key):
            return jsonify({"error": "unsupported secret field"}), 400
        changes.setdefault(section, {})[key] = ""
    weights = (changes.get("filters") or {}).get("weights")
    if weights is not None:
        from scoring import MODE_WEIGHTS, WEIGHTS
        flat = isinstance(weights, dict) and all(not isinstance(v, dict) for v in weights.values())
        nested = isinstance(weights, dict) and weights and all(isinstance(v, dict) for v in weights.values())
        def _dial_ok(name, value, allowed):
            return name in allowed and isinstance(value, (int, float)) and 0 <= value <= 2
        if flat and all(_dial_ok(k, v, WEIGHTS) for k, v in weights.items()):
            pass
        elif nested and all(mode in MODE_WEIGHTS and all(_dial_ok(k, v, MODE_WEIGHTS[mode]) for k, v in group.items())
                            for mode, group in weights.items()):
            pass
        else:
            return jsonify({"error": "weights: one dial per goal, each 0 to 2"}), 400
    if "availability_valid_hours" in changes:
        hours = changes["availability_valid_hours"]
        if (not isinstance(hours, (int, float)) or isinstance(hours, bool)
                or not math.isfinite(hours) or hours < 0):
            return jsonify({"error": "availability_valid_hours must be a number of hours ≥ 0"}), 400
    if not isinstance((changes.get("climate") or {}).get("bid_guardrail", False), bool):
        return jsonify({"error": "climate.bid_guardrail must be true or false"}), 400
    blocking = (changes.get("checklist") or {}).get("blocking")
    if blocking is not None:
        from checklist import TEMPLATES
        if not isinstance(blocking, dict) or any(
                route not in TEMPLATES or not isinstance(keys, list)
                or not set(keys) <= {it.key for it in TEMPLATES[route][1]} for route, keys in blocking.items()):
            return jsonify({"error": "checklist.blocking: route → list of that route's item keys"}), 400
    if (changes.get("location") or {}).get("gate", "warn") not in LOCATION_GATE_MODES:
        return jsonify({"error": "location.gate must be off, warn or block"}), 400
    bid_cap = changes.get("bid_cap")
    if bid_cap is not None:
        nums = ("max_all_in", "margin_pct", "contingency_pct", "rural_reserve_per_ha",
                "rural_reserve_fixed", "adviser_reserve_eur")
        if not isinstance(bid_cap, dict):
            return jsonify({"error": "bid_cap must be an object"}), 400
        if any(k in bid_cap and not _finite_amount(bid_cap[k]) for k in nums):
            return jsonify({"error": "bid_cap: amounts and percentages must be numbers ≥ 0"}), 400
        if "require_exact" in bid_cap and not isinstance(bid_cap["require_exact"], bool):
            return jsonify({"error": "bid_cap.require_exact must be true or false"}), 400
        by = bid_cap.get("adviser_reserve_by_country")
        if by is not None and (not isinstance(by, dict)
                               or any(not _finite_amount(v) for v in by.values())):
            return jsonify({"error": "bid_cap.adviser_reserve_by_country: country → amount ≥ 0"}), 400
    stewards = changes.get("stewardship")
    if stewards is not None:
        if "enable_for_mixed" in stewards and not isinstance(stewards["enable_for_mixed"], bool):
            return jsonify({"error": "stewardship.enable_for_mixed must be true or false"}), 400
    if "cash_on_hand" in changes and (not isinstance(changes["cash_on_hand"], (int, float))
                                     or changes["cash_on_hand"] < 0):
        return jsonify({"error": "cash_on_hand must be a number ≥ 0 (0 means not set)"}), 400
    for key in ("check_max_price", "light_checks_from"):
        if key in changes and (not isinstance(changes[key], (int, float)) or changes[key] < 0):
            return jsonify({"error": f"{key} must be a number ≥ 0 (0 turns it off)"}), 400
    countries = (changes.get("filters") or {}).get("countries")
    if countries is not None and any(c not in COUNTRY_NAMES for c in countries):
        return jsonify({"error": "unknown country code"}), 400
    update_config(changes)
    return jsonify({"ok": True})


# ─── Accounts (accounts.py) ──────────────────────────────────────────
# Kept apart from /api/settings: the password goes one way only (in, encrypted
# with DPAPI), and the page only learns whether one is stored.

@app.route("/api/accounts", methods=["GET"])
def api_accounts_get():
    import accounts
    return jsonify(accounts.public_view(_config()))


@app.route("/api/accounts", methods=["POST"])
def api_accounts_save():
    import accounts
    from config import update_config
    data = request.get_json(silent=True) or {}
    site = data.get("site")
    if site not in accounts.LOGINS:
        return jsonify({"error": "unknown site"}), 400
    if data.get("forget"):
        update_config({"accounts": {site: {"username": "", "secret": ""}}})
        return jsonify({"ok": True})
    username = str(data.get("username") or "").strip()
    if not username:
        return jsonify({"error": "username required"}), 400
    try:
        update_config(accounts.account_changes(site, username, data.get("password") or None))
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True})


@app.route("/api/accounts/test", methods=["POST"])
def api_accounts_test():
    """Sign in once now, whatever the pause, and say how it went."""
    import accounts
    site = (request.get_json(silent=True) or {}).get("site")
    if site not in accounts.LOGINS:
        return jsonify({"error": "unknown site"}), 400
    creds = accounts.credentials(_config(), site)
    if not creds:
        return jsonify({"ok": False, "message": "No username and password stored."})
    try:
        accounts.LOGINS[site]["login"](make_session(timeout=30), *creds)
    except accounts.LoginNeedsCode:
        return jsonify({"ok": False, "message": "The site asked for an SMS code: the app cannot sign in on its own."})
    except accounts.LoginFailed as e:
        return jsonify({"ok": False, "message": str(e)})
    except Exception as e:  # noqa: BLE001: offline, site down
        return jsonify({"ok": False, "message": f"Could not reach the site ({type(e).__name__})."})
    return jsonify({"ok": True, "message": "Signed in."})


def _task_installed() -> bool:
    from scheduler import TASK_NAME
    try:
        return subprocess.run(["schtasks", "/query", "/tn", TASK_NAME],
                              capture_output=True).returncode == 0
    except OSError:
        return False


@app.route("/api/background", methods=["GET"])
def api_background():
    supported = sys.platform == "win32"
    return jsonify({"supported": supported, "installed": supported and _task_installed()})


@app.route("/api/background", methods=["POST"])
def api_background_set():
    if sys.platform != "win32":
        return jsonify({"error": "The background task is only available on Windows"}), 400
    import scheduler
    if (request.get_json(silent=True) or {}).get("enabled"):
        scheduler.install_task()
    else:
        scheduler.remove_task()
    return jsonify({"ok": True, "installed": _task_installed()})


# ─── Updates ─────────────────────────────────────────────────────────

@app.route("/api/update", methods=["GET"])
def api_update_status():
    """This PC's version against GitHub master. ?check=1 asks GitHub (a few
    seconds); without it the last known state is shown."""
    import updater
    st = updater.status(fetch=request.args.get("check") == "1")
    st["last_update"] = updater.last_update()
    st["auto"] = (_config().get("updates") or {}).get("auto", True)
    return jsonify(st)


@app.route("/api/update/last")
def api_update_last():
    """What the last automatic update brought (cheap: no git), or null."""
    import updater
    return jsonify(updater.last_update())


@app.route("/api/backup", methods=["GET"])
def api_backup_status():
    """The backup folder, and the copies already in it (newest first)."""
    import glob
    cfg = _config().get("backup") or {}
    folder = (cfg.get("folder") or "").strip()
    out = {"folder": folder, "keep": cfg.get("keep") or 14, "copies": [], "error": None}
    if not folder:
        return jsonify(out)
    try:
        found = sorted(glob.glob(os.path.join(os.path.expanduser(folder), "auctions-*.db")), reverse=True)
        out["copies"] = [{"name": os.path.basename(f), "mb": round(os.path.getsize(f) / 1e6, 1),
                          "at": datetime.fromtimestamp(os.path.getmtime(f), timezone.utc).isoformat()}
                         for f in found[:5]]
        if not os.path.isdir(os.path.expanduser(folder)):
            out["error"] = "That folder does not exist (is the drive plugged in?)"
    except OSError as e:
        out["error"] = str(e)
    return jsonify(out)


@app.route("/api/backup", methods=["POST"])
def api_backup_now():
    """Copy the database to the backup folder now."""
    import updater
    cfg = _config().get("backup") or {}
    folder = (cfg.get("folder") or "").strip()
    if not folder:
        return jsonify({"error": "Set a backup folder first."}), 400
    try:
        made = updater.backup_database(folder=folder, keep=int(cfg.get("keep") or 14))
    except OSError as e:
        return jsonify({"error": f"Could not write to {folder}: {e}"}), 400
    if not made:
        return jsonify({"error": "There is no database to copy yet."}), 400
    return jsonify({"ok": True, "path": made, "mb": round(os.path.getsize(made) / 1e6, 1)})


def _scan_running() -> bool:
    from pipeline import scan_status
    db = get_db()
    try:
        return scan_status(db)["running"]
    finally:
        db.close()


@app.route("/api/update", methods=["POST"])
def api_update_apply():
    """Update now, then restart the app so the new version runs. During a scan
    the update waits for the scan to finish (202)."""
    import updater
    if _scan_running():
        if not app.config.get("UPDATE_QUEUED"):
            app.config["UPDATE_QUEUED"] = True
            threading.Thread(target=_update_after_scan, daemon=True).start()
        return jsonify({"queued": True}), 202
    st = updater.apply()
    if not st["ok"]:
        return jsonify({"error": st["reason"]}), 400
    restart = app.config.get("RESTART_APP")
    st["restart"] = bool(st["updated"] and restart)
    if st["restart"]:
        threading.Thread(target=_restart_soon, args=(restart,), daemon=True).start()
    return jsonify(st)


def _update_after_scan():
    import updater
    try:
        while _scan_running():
            time.sleep(10)
        st = updater.apply()
        restart = app.config.get("RESTART_APP")
        if st["updated"] and restart:
            _restart_soon(restart)
    finally:
        app.config["UPDATE_QUEUED"] = False


def _restart_soon(restart):
    """Start the new version and end this process, once the answer is out."""
    time.sleep(1.0)
    restart()
    logging.shutdown()
    os._exit(0)


# ─── Exports ─────────────────────────────────────────────────────────

@app.route("/export/report.<ext>")
def export_report(ext):
    if ext not in ("md", "docx", "pdf"):
        abort(404)
    from pipeline import build_report
    cfg = _config()
    cfg = {**cfg, "report": {**cfg.get("report", {}), "desktop_copy": False}}
    db = get_db()
    try:
        md_path = build_report(db, cfg)
    finally:
        db.close()
    path = os.path.join(os.path.dirname(md_path), f"report.{ext}")
    if not os.path.exists(path):
        return jsonify({"error": f"report.{ext} could not be generated "
                                 "(is python-docx / fpdf2 installed?)"}), 500
    stamp = datetime.now().strftime("%Y-%m-%d")
    return send_file(path, as_attachment=True, download_name=f"Auction-Report-{stamp}.{ext}")


def main():
    cfg = _config()
    dash = cfg.get("dashboard", {})
    from local_guard import require_local_host
    host = require_local_host(dash.get("host", "127.0.0.1"))
    port = dash.get("port", 8050)
    print(f"\n  Auction Scanner — http://{host}:{port}")
    print("  (the desktop app, app.py, opens this in its own window)\n")
    # Flask's debugger executes code typed into the browser; never on by default.
    app.run(host=host, port=port, debug=bool(dash.get("debug", False)))


if __name__ == "__main__":
    main()
