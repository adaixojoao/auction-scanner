"""unsold.py — e-leilões sales that ended without reaching their minimum.

A court auction or private negotiation that closes with no bid, or with one
under the minimum, normally leaves the property unsold: what comes next
(another round, a private sale, an offer put to the creditors) is up to the
agente de execução and the parties. So it is when an offer by letter is worth
asking about. The Listings filter "Ended under the minimum" shows them.

The scans and outcomes.watch_closing() miss the last bid of many sales, which
are then kept as "unknown". e-leilões still answers with it weeks later:
recheck() asks, a few at a time, and settles them.

This module is not scoring code (db._SCORE_CODE): a change here keeps the scores.
"""
from __future__ import annotations

import json
import time
from datetime import timedelta

from common import LOG, normalize, parse_dt, utcnow, utcnow_iso

DAYS = 90                   # an older result says little about who still owns it
ASK_AGAIN_DAYS = 7          # a sale the site did not answer for is asked about again after this
MINIMUM_SHARE = 0.85        # of the base value, when the minimum is not stored


def _stamp(dt) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def recheck(db, session=None, limit: int = 40, now=None, pause: float = 0.5) -> int:
    """Ask e-leilões for the last bid of ended sales kept as "unknown"."""
    import outcomes
    from sources.pt import ELEILOES_DETAIL_API, _eleiloes_session
    now = now or utcnow()
    outcomes.ensure_table(db)
    rows = db.execute("""
        SELECT r.listing_id, l.raw_json FROM auction_results r JOIN listings l ON l.id = r.listing_id
        WHERE r.source = 'eleiloes' AND r.outcome = 'unknown' AND r.ended_at >= ? AND r.ended_at < ?
          AND (r.recorded_at < ? OR julianday(r.recorded_at) - julianday(r.ended_at) < ?)
        ORDER BY r.ended_at DESC LIMIT ?""",
                      (_stamp(now - timedelta(days=DAYS)), _stamp(now - timedelta(hours=outcomes.UNKNOWN_AFTER_H)),
                       _stamp(now - timedelta(days=ASK_AGAIN_DAYS)), outcomes.UNKNOWN_AFTER_H / 24 + 1, limit)
                      ).fetchall()
    db.commit()             # never wait on the site holding a write
    if not rows:
        return 0
    session = session or _eleiloes_session()
    settled = 0
    for listing_id, raw_text in rows:
        ref = json.loads(raw_text or "{}").get("referencia") or listing_id.split(":", 1)[1]
        try:
            resp = session.get(ELEILOES_DETAIL_API.format(id=ref), timeout=15)
            resp.raise_for_status()
            item = (resp.json() or {}).get("item") or {}
        except Exception as e:  # noqa: BLE001: asked again another day
            LOG.debug(f"Unsold: {listing_id} failed ({e})")
            item = {}
        if item.get("terminado") and not item.get("cancelado"):
            bid = item.get("lanceAtual") or None
            db.execute("UPDATE auction_results SET outcome = ?, final_bid = ?, ended_at = COALESCE(?, ended_at), "
                       "recorded_at = ? WHERE listing_id = ?",
                       ("sold" if bid else "no bids", bid, item.get("dataFim"), _stamp(now), listing_id))
            db.execute("UPDATE listings SET current_bid = ?, date_end = COALESCE(?, date_end) WHERE id = ?",
                       (bid, item.get("dataFim"), listing_id))
            settled += 1
        else:
            # Cancelled, reopened or gone: pushed back, so it does not hold up the others.
            db.execute("UPDATE auction_results SET recorded_at = ? WHERE listing_id = ?",
                       (utcnow_iso(), listing_id))
        db.commit()
        time.sleep(pause)
    LOG.info(f"Ended e-leilões sales asked about: {len(rows)}, settled: {settled}")
    return settled


def _case(raw_text) -> str:
    try:
        return str(json.loads(raw_text or "{}").get("processo") or "").split(",")[0].strip()
    except (ValueError, AttributeError):
        return ""


def failed(db, now=None) -> dict[str, dict]:
    """{listing id: {"final_bid", "minimum", "base", "ended"}} of the sales whose
    last bid is known and under the minimum, without those on sale again."""
    import outcomes
    now = now or utcnow()
    outcomes.ensure_table(db)
    rows = db.execute("""
        SELECT l.id, l.title, l.concelho, l.price, l.min_price, l.raw_json, r.final_bid, r.ended_at
        FROM auction_results r JOIN listings l ON l.id = r.listing_id
        WHERE r.source = 'eleiloes' AND r.outcome IN ('sold', 'no bids') AND r.ended_at >= ?
          AND l.price > 0""", (_stamp(now - timedelta(days=DAYS)),)).fetchall()
    # The same thing on sale again has a new reference, the same title and town
    # (and the same case, when both pages were read).
    again = {}
    for r in db.execute("SELECT title, concelho, raw_json FROM listings WHERE source = 'eleiloes' AND date_end > ?",
                        (_stamp(now),)):
        again.setdefault((normalize(r["title"]), normalize(r["concelho"])), []).append(_case(r["raw_json"]))
    found = {}
    for r in rows:
        ended = parse_dt(r["ended_at"])
        minimum = r["min_price"] or r["price"] * MINIMUM_SHARE
        if ended is None or ended > now or (r["final_bid"] or 0) >= minimum:
            continue
        case = _case(r["raw_json"])
        live = again.get((normalize(r["title"]), normalize(r["concelho"])), [])
        if any(not case or not other or other == case for other in live):
            continue
        found[r["id"]] = {"final_bid": r["final_bid"], "minimum": minimum, "base": r["price"],
                          "ended": ended.date().isoformat()}
    return found


def sentence(info: dict) -> str:
    bid = f"the best bid was €{info['final_bid']:,.0f}" if info.get("final_bid") else "nobody bid"
    return (f"Sale ended {info['ended']} and {bid}; the minimum was €{info['minimum']:,.0f}. It may be unsold: "
            "ask the agente de execução whether an offer would be put to the parties.")


def rows(db, mode: str, filters: dict | None, now=None) -> list[dict]:
    """The failed sales as Listings rows. They are over, so load_listings hides
    them as expired; here that alone does not hide one. Your own filters and
    dismissals still do."""
    from db import filter_reason, load_listings
    info = failed(db, now)
    if not info:
        return []
    items = load_listings(db, filters=filters, include_hidden=True, mode=mode, now=now,
                          where=f"id IN ({','.join('?' * len(info))})", params=tuple(info))
    out = []
    for item in items:
        item = dict(item)
        item["sale_method"] = "unsold"
        item["unsold"] = info[item["id"]]
        item["reasons"] = [sentence(item["unsold"]), *(item.get("reasons") or [])]
        if item.get("hidden_reason") == "expired":
            item["hidden_reason"] = (None if item.get("status") == "shortlisted"
                                     else filter_reason(item, filters, mode))
        out.append(item)
    return out
