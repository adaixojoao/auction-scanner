"""
sources — every scraper, one module per country, plus the registry that the
CLI, scheduler and health page are built from.

Adding a source:
  1. Write `def scrape_x(db, max_price=100000, **_)` in the country's module.
     Build rows with common.make_listing() and save them with db.upsert_listing().
     Return how many listings you saved. Let the first request's exception
     propagate — run_source() records it, so the health page can show it.
  2. Decorate it with @register("x", "PT").
That is all: --source choices, --country runs, the scheduler and /health pick
it up from REGISTRY.
"""
from __future__ import annotations

import importlib
import time
from dataclasses import dataclass
from typing import Callable

from common import COUNTRY_ORDER, LOG, utcnow_iso


@dataclass(frozen=True)
class Source:
    name: str
    country: str          # ISO code, or "EU" for pan-European aggregators
    func: Callable
    default: bool = True  # part of --country / "all" runs
    description: str = ""
    # Optional catalog fields (source_validation.CATALOG is the usual overlay).
    kind: str = ""              # official | aggregator | bank | experimental
    access: str = ""            # public_html | public_api | authenticated | blocked
    listing_type: str = "property"
    docs_url: str = ""
    limitation: str = ""
    parser_version: str = ""


class ScanCount(int):
    """A listing count that also says how much of the site the scrape covered.

    It is an int, so a scraper can return it where it used to return a count.
    scope "full": every results page was read, so a listing not seen has left
    the site. scope "partial": the scrape stopped early (a later page failed,
    the page limit was reached), so unseen listings say nothing about the site.
    """

    def __new__(cls, count: int, scope: str = "full", pages_seen: int | None = None):
        if scope not in ("full", "partial"):
            raise ValueError(f"unknown scan scope {scope!r}")
        obj = super().__new__(cls, count)
        obj.scope = scope
        obj.pages_seen = pages_seen
        return obj


class SourceUnavailable(RuntimeError):
    """The site cannot be scraped (closed, login-only, bot wall). Its message
    is shown as-is on the Sources page. run_source records status "blocked"."""


REGISTRY: dict[str, Source] = {}

_MODULES = ("pt", "pt_sellers", "pt_municipal", "es", "fr", "it", "nl", "hr", "de", "gr", "be", "ro", "pl", "cy", "bg", "sk", "lv", "lt", "eu",
            "at", "lu", "ie", "ee", "fi", "gb", "portals")
_loaded = False

# What an ordinary scan reads: forced sales (court, tax, social security,
# insolvency, execution) in Portugal, Spain, France, the Netherlands and Italy,
# bank repossessions, and the agency portals whose search was seen to honour a
# price ceiling (or to list cheap homes). Sites behind a login or a bot wall
# stay registered and run by name once an account is in Settings → Accounts.
DEFAULT_SOURCES = frozenset({
    "citius", "eleiloes", "financas", "leilosoc", "bidleiloeira",  # PT
    "solventium", "vamgo", "vleiloes", "domuslegis", "exclusivagora",  # PT insolvency sellers (pt_sellers.py)
    "leiloeiradolena", "viaserumos", "onefix", "leiloport", "maximovalor",
    "leiloversatil", "inlex", "leilon", "leilosil", "cparaiso", "justavenda",
    "camaras",                                                     # PT town halls (pt_municipal.py)
    "lexleiloes", "leilostar",                                     # PT auction houses (portals.py)
    "bcp", "bpi", "cgd", "santander", "whitestar",                 # PT banks
    "centroleiloes", "imobancos",                                  # PT banks
    "decisoes", "predimed", "caimoveis", "olx",                    # PT portals
    "imovirtual", "custojusto", "casasapo",                        # PT portals
    "boe_public", "placsp", "hacienda",                            # ES public bodies
    "tecnocasa_es", "subastasprocuradores",                        # ES portals
    "pisosembargados", "urbaniza",                                 # ES repossessed homes, agents
    "spain", "tgss", "eactivos",                                   # ES
    "aliseda", "altamira", "solvia", "servihabitat",               # ES banks
    "pisos", "habitaclia",                                         # ES portals
    "agorastore", "infoencheres", "encheresimmo", "immonot36h",    # FR public bodies, courts, notaries
    "immonot", "arthurimmo", "immoregion", "repimmo",              # FR portals
    "bienici", "etreproprio", "frenchproperty", "maisonavendre", "h36immo",
    "france", "vench", "notaires",                                 # FR (notaires: viager / nue-propriété)
    "paruvendu", "iadfrance", "citya", "safti", "optimhome", "laforet",  # FR portals
    "netherlands", "veilingnotaris", "vastgoedveiling",            # NL
    "remaxnl",                                                     # NL portal
    "pvp_giustizia", "fallcoaste", "italy", "astalegale",          # IT
    "ran", "tecnocasa_it", "tecnorete_it", "gabetti", "quimmo",    # IT notaries' public-body sales, portals
    "demanio", "ferservizi",                                       # IT State and railways, by written offer
    "era", "immovlan", "immoweb",                                  # BE agencies
    "notairebe",                                                   # BE portal
    "finimmo", "wallonie",                                         # BE State and Wallonia, by written offer
    "athome", "wortimmo",                                          # LU
    "kleinanzeigen", "immowelt",                                   # DE
    "zvg", "goauktion_de", "bima", "landesimmobilien",             # DE courts, auction houses, federal and state sales
    "immobiliende", "ohnemakler", "einsaimmo",                     # DE portals
    "willhaben", "wohnnet", "edikte",                              # AT (edikte: court sales)
    "greenacres",                                                  # EU portal (FR, PT, ES, IT)
    "troostwijk",                                                  # EU (Troostwijk/BVA real estate)
})


def register(name: str, country: str, *, default: bool = True, description: str = "",
             kind: str = "", access: str = "", listing_type: str = "property",
             docs_url: str = "", limitation: str = "", parser_version: str = ""):
    def deco(func):
        if name in REGISTRY:
            raise ValueError(f"source {name!r} registered twice")
        REGISTRY[name] = Source(
            name, country, func, default and name in DEFAULT_SOURCES,
            description or (func.__doc__ or "").strip().split("\n")[0],
            kind=kind, access=access, listing_type=listing_type,
            docs_url=docs_url, limitation=limitation, parser_version=parser_version)
        return func
    return deco


def load_all() -> dict[str, Source]:
    global _loaded
    if not _loaded:
        for mod in _MODULES:
            importlib.import_module(f"sources.{mod}")
        _loaded = True
    return REGISTRY


def sources_for(countries=None, *, include_optional: bool = False) -> list[Source]:
    """Sources for the given country codes (None = all), in display order."""
    load_all()
    wanted = None if countries is None else {c.upper() for c in countries}
    rank = {c: i for i, c in enumerate(COUNTRY_ORDER)}
    picked = [s for s in REGISTRY.values()
              if (include_optional or s.default)
              and (wanted is None or s.country in wanted)]
    order = list(REGISTRY)
    return sorted(picked, key=lambda s: (rank.get(s.country, 99), order.index(s.name)))


def describe_error(e: Exception) -> str:
    """One readable line for the Sources page; the full error goes to the log."""
    import requests
    from urllib.parse import urlsplit

    if isinstance(e, SourceUnavailable):
        return str(e)
    url = getattr(getattr(e, "request", None), "url", None) or ""
    host = urlsplit(url).netloc or ""
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return f"HTTP {e.response.status_code} {e.response.reason or ''} from {host or 'the site'}".strip()
    if isinstance(e, requests.Timeout):
        return f"{host or 'The site'} did not answer in time"
    if isinstance(e, (requests.ConnectionError, requests.exceptions.ProxyError)):
        if "10013" in str(e):   # WinError 10013: a local firewall rule refused the socket
            return f"Could not connect to {host or 'the site'}: blocked by this PC's firewall"
        return f"Could not connect to {host or 'the site'} (site down, moved, or blocked)"
    if isinstance(e, ValueError) and "JSON" in str(e):
        return "The site did not return the expected data (JSON) — its API may have changed"
    return f"{type(e).__name__}: {e}"[:300]


def _source_count(result) -> int:
    """Reject missing/invalid counts rather than reporting a successful empty scan."""
    from operator import index

    value = result.get("count") if isinstance(result, dict) else result
    if isinstance(value, bool):
        raise ValueError("scraper must return a non-negative integer count")
    try:
        count = index(value)
    except TypeError as exc:
        raise ValueError("scraper must return a non-negative integer count") from exc
    if count < 0:
        raise ValueError("scraper must return a non-negative integer count")
    return count


# Longest one source may take (config source_time_limit_min; 0 = no limit).
# notaires and pisos.com take about 20 minutes on a good day.
SOURCE_TIME_LIMIT_MIN = 30


def run_source(db, source: Source, *, max_price: float, config: dict | None = None) -> dict:
    """Run one scraper, never raising. Records the outcome in scrape_log.

    Statuses: ok (listings), empty (page ok, nothing kept), error (HTTP/network
    or unexpected), blocked (SourceUnavailable — bot wall, closed site, login).

    Source functions may return an int (count), a ScanCount (a count with
    .scope and .pages_seen) or a dict:
        {"count": int, "scope": "full"|"partial", "pages_seen": int | None}
    When scope="partial" the run stopped early (budget, timeout, mid-scrape
    error) and last_ok_by_source() will not advance the freshness clock for
    this source (F13). Sources that return an int are treated as full runs.
    Counts must be non-negative integers; missing counts, None, booleans and
    coerced strings/floats are invalid and recorded as errors.
    """
    from db import record_scrape

    started_iso = utcnow_iso()
    t0 = time.monotonic()
    count, status, scope, pages_seen, message = _run_once(db, source, max_price, config, started_iso)
    if status == "error" and _database_was_locked(message):
        # Another writer held the database (2026-11-22: a rescore beside a scan
        # lost 15 sources). It is not the site's fault: wait and read it again.
        LOG.warning(f"Source {source.name}: database busy, trying again in {LOCKED_RETRY_WAIT_S}s")
        time.sleep(LOCKED_RETRY_WAIT_S)
        count, status, scope, pages_seen, message = _run_once(db, source, max_price, config, started_iso)
    duration = round(time.monotonic() - t0, 1)
    record_scrape(db, source.name, count=count, status=status, message=message,
                  duration_s=duration, timestamp=started_iso, scope=scope,
                  pages_seen=pages_seen)
    LOG.info(f"{source.name}: {count} listings ({status}, {duration}s)")
    return {"source": source.name, "count": count, "status": status,
            "message": message, "duration_s": duration}


# How long a source waits before its one retry when the database was locked.
LOCKED_RETRY_WAIT_S = 60


def _database_was_locked(message: str | None) -> bool:
    return bool(message) and "database is locked" in message


def _run_once(db, source: Source, max_price: float, config: dict | None, started_iso: str):
    """One attempt at a source: (count, status, scope, pages_seen, message)."""
    from common import SourceTimeLimit, past_source_deadline, source_deadline

    message = None
    scope: str | None = None
    pages_seen: int | None = None
    # One slow site must not hold up the rest of the scan (placsp sat 40 min on one feed).
    limit_min = (config or {}).get("source_time_limit_min", SOURCE_TIME_LIMIT_MIN)
    try:
        with source_deadline(limit_min * 60 if limit_min else None):
            result = source.func(db, max_price=max_price, config=config or {})
            timed_out = past_source_deadline()
        count = _source_count(result)
        if isinstance(result, dict):
            scope = result.get("scope")
            pages_seen = result.get("pages_seen")
        else:
            # A ScanCount reports coverage; a plain integer retains legacy full scope.
            scope = getattr(result, "scope", "full")
            pages_seen = getattr(result, "pages_seen", None)
        status = "ok" if count > 0 else "empty"
        if timed_out:
            # What was read is kept, but unseen listings say nothing about the site.
            scope = "partial"
            message = f"stopped at the {limit_min}-minute time limit; the rest is read next scan"
            LOG.warning(f"Source {source.name}: {message}")
        db.commit()
    except SourceTimeLimit:
        db.commit()                     # the pages read before the limit are kept
        count = db.execute(
            "SELECT COUNT(*) FROM listings WHERE source = ? AND last_seen >= ?",
            (source.name, started_iso)).fetchone()[0]
        status, scope = ("ok" if count else "error"), "partial"
        message = f"stopped at the {limit_min}-minute time limit before it finished"
        LOG.warning(f"Source {source.name}: {message}")
    except SourceUnavailable as e:
        db.rollback()
        count, status, scope = 0, "blocked", "partial"
        message = str(e)
        LOG.warning(f"Source {source.name} blocked: {e}")
    except Exception as e:  # noqa: BLE001 — one broken site must not stop the run
        db.rollback()
        count, status, scope = 0, "error", "partial"
        message = describe_error(e)
        LOG.error(f"Source {source.name} failed: {type(e).__name__}: {e}")
    return count, status, scope, pages_seen, message
