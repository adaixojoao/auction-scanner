"""Belgium: biddit.be notary auctions, Immoweb, Immovlan, ERA and the State's own sales."""
from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime

from bs4 import BeautifulSoup

from common import LOG, find_area, find_price, make_listing, make_session, parse_price, to_number
from db import upsert_listing
from sources import ScanCount, register


def biddit_listing(item: dict) -> dict | None:
    eid = str(item.get("id", item.get("propertyId", "")) or "")
    if not eid:
        return None
    price = (to_number(item.get("minimumBid")) or to_number(item.get("startingPrice"))
             or to_number(item.get("price")) or 0)
    addr = item.get("address") or {}
    return make_listing(
        "biddit", eid, "BE",
        title=str(item.get("title") or item.get("description") or f"Biddit {eid}")[:200],
        description=item.get("description") or item.get("shortDescription"),
        tipo=item.get("type", "imovel"),
        area_m2=item.get("livingArea") or item.get("area"),
        price=price,
        current_bid=item.get("currentBid") or item.get("highestBid"),
        min_price=item.get("minimumBid") or price,
        district=addr.get("city") or addr.get("municipality") or item.get("city"),
        concelho=addr.get("postalCode"),
        url=item.get("url") or f"https://www.biddit.be/catalog/detail/{eid}",
        base_url="https://www.biddit.be",
        image_url=item.get("imageUrl") or item.get("mainImage"),
        date_end=item.get("endDate"),
        raw_json=json.dumps(item, ensure_ascii=False)[:2000],
    )


# Not in the default scan: Biddit's search API rejects anything but a signed-in
# browser (F5 firewall). Bot checks are not worked around; with an account in
# Settings → Accounts the same API is tried with that session.
@register("biddit", "BE", default=False)
def scrape_biddit(db, max_price: float = 50000, config: dict | None = None, **_):
    """biddit.be — Belgian online notary auctions."""
    import accounts
    from sources import SourceUnavailable
    session = accounts.account_session(db, config or {}, "biddit")
    if session is None:
        raise SourceUnavailable(accounts.missing_account_message("biddit"))
    session.headers["Accept"] = "application/json"
    total_scraped = 0

    for page in range(0, 20):
        try:
            resp = session.get("https://www.biddit.be/api/v1/properties", params={
                "page": page, "size": 50, "sort": "endDate,asc",
                "status": "OPEN", "maxPrice": int(max_price),
            })
            if resp.status_code in (404, 400):
                break
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            if page == 0:
                raise
            break

        items = data if isinstance(data, list) else data.get("content", data.get("properties", []))
        if not items:
            break
        for item in items:
            listing = biddit_listing(item)
            if not listing or (listing["price"] or 0) > max_price:
                continue
            upsert_listing(db, listing)
            total_scraped += 1

        db.commit()
        LOG.info(f"  Biddit page {page}: {len(items)} items (total: {total_scraped})")
        if len(items) < 50:
            break
        time.sleep(1)
    return total_scraped


# ─── Immoweb ─────────────────────────────────────────────────────────
# Belgium's main portal. The search page embeds its results as JSON in a
# ":results" attribute, with map positions and surfaces. Most cheap houses there
# are life annuities (a monthly payment, not a price) or already under option:
# only plain sales and notary public sales are kept.

IMMOWEB = "https://www.immoweb.be"
IMMOWEB_SEARCHES = {"maison": "maison", "terrain-a-batir": "terrain"}
IMMOWEB_MAX_PAGES = 15
IMMOWEB_KINDS = {"HOUSE": "Maison", "VILLA": "Villa", "BUNGALOW": "Bungalow", "CHALET": "Chalet",
                 "FARMHOUSE": "Ferme", "COUNTRY_COTTAGE": "Fermette", "TOWN_HOUSE": "Maison de ville",
                 "MANSION": "Maison de maître", "MIXED_USE_BUILDING": "Immeuble mixte", "LAND": "Terrain",
                 "BUILDING_LAND": "Terrain à bâtir"}
IMMOWEB_SALE_TYPES = {"residential_sale", "first_session_with_reserve_price", "public_sale"}


def immoweb_results(page_html: str) -> list[dict]:
    m = re.search(r":results='([^']*)'", page_html)
    if not m:
        return []
    try:
        return json.loads(html.unescape(m.group(1)))
    except ValueError:
        return []


def parse_immoweb(ad: dict, tipo: str) -> dict | None:
    price = ad.get("price") or {}
    flags = ad.get("flags") or {}
    if (price.get("type") not in IMMOWEB_SALE_TYPES or not price.get("mainValue")
            or flags.get("main") == "under_option" or "life_annuity" in (flags.get("secondary") or [])):
        return None
    prop = ad.get("property") or {}
    loc = prop.get("location") or {}
    town = loc.get("locality")
    raw = {}
    if loc.get("latitude") and loc.get("longitude"):
        raw["geo"] = {"lat": loc["latitude"], "lon": loc["longitude"],
                      "precision": "village" if loc.get("approximated") else "street"}
    public = price.get("type") != "residential_sale"
    land, built = prop.get("landSurface"), prop.get("netHabitableSurface")
    pitch = prop.get("salesPitch")
    if isinstance(pitch, dict):                  # one text per language
        pitch = pitch.get("fr") or pitch.get("nl") or pitch.get("en") or next(iter(pitch.values()), None)
    description = " · ".join(str(x) for x in (
        prop.get("title"), pitch,
        f"Surface habitable {built} m²" if built else None, f"Terrain {land} m²" if land else None,
        "Vente publique (notaire)" if public else None,
        f"PEB {ad['transaction']['certificate']}" if (ad.get("transaction") or {}).get("certificate") else None) if x)
    kind = IMMOWEB_KINDS.get(prop.get("subtype") or prop.get("type") or "",
                             (prop.get("subtype") or "").replace("_", " ").capitalize())
    return make_listing(
        "immoweb", ad["id"], "BE", title=f"{kind or 'Maison'} à {town} ({loc.get('postalCode') or ''})",
        description=description, tipo=tipo, area_m2=(land if tipo == "terrain" else built) or land or built,
        price=float(price["mainValue"]), min_price=float(price["mainValue"]),
        district=loc.get("province"), concelho=town,
        url=f"{IMMOWEB}/fr/annonce/{ad['id']}",
        image_url=next((m.get("mediumUrl") or m.get("smallUrl") for m in (ad.get("media") or {}).get("pictures") or []
                        if m.get("mediumUrl") or m.get("smallUrl")), None),
        raw_json=json.dumps(raw) if raw else None,
    )


@register("immoweb", "BE", description="Immoweb — houses and building land in Belgium (no life annuities)")
def scrape_immoweb(db, max_price: float = 50000, **_):
    """Immoweb — houses and building land in Belgium, plain and notary public sales only."""
    session = make_session(timeout=40)
    total = 0
    for slug, tipo in IMMOWEB_SEARCHES.items():
        for page in range(1, IMMOWEB_MAX_PAGES + 1):
            try:
                # isALifeAnnuitySale=false drops viagers from the search so the
                # cheapest pages are plain sales (the parser still skips them).
                resp = session.get(f"{IMMOWEB}/fr/recherche/{slug}/a-vendre",
                                   params={"countries": "BE", "maxPrice": int(max_price),
                                           "orderBy": "cheapest", "isALifeAnnuitySale": "false",
                                           "page": page})
                resp.raise_for_status()
            except Exception as e:  # noqa: BLE001 — one search failing is not the source failing
                if total == 0 and page == 1 and slug == next(iter(IMMOWEB_SEARCHES)):
                    raise
                LOG.info(f"Immoweb {slug} p{page}: {type(e).__name__}")
                break
            ads = immoweb_results(resp.text)
            for ad in ads:
                row = parse_immoweb(ad, tipo)
                if row and row["price"] <= max_price:
                    upsert_listing(db, row)
                    total += 1
            db.commit()
            if len(ads) < 30:
                break
            time.sleep(2)
    LOG.info(f"Immoweb: {total} listings")
    return total


@register("immovlan", "BE", description="Immovlan — houses, flats and land for sale in Belgium")
def scrape_immovlan(db, max_price: float = 50000, **_):
    """Immovlan — houses, flats and land for sale in Belgium."""
    from sources._market import scrape_named
    return scrape_named(db, "immovlan", max_price)


@register("era", "BE", description="ERA — houses, flats and plots for sale in Belgium")
def scrape_era(db, max_price: float = 50000, **_):
    """ERA — houses, flats and plots for sale in Belgium, at or under the budget."""
    from sources._market import scrape_named
    return scrape_named(db, "era", max_price)


# ─── Finimmoweb: what the federal State sells ─────────────────────────
# The federal finance ministry sells the State's houses, offices and land "de
# gré à gré au plus offrant": a written offer before the date, then, when there
# is more than one, a round between the bidders. Ten or so to a page.
FINIMMO = "https://www.finimmoweb.be"
FINIMMO_MAX_PAGES = 30
_BE_TOWN = re.compile(r"\b(\d{4})\s+([^\d,;]+?)\s*$")
_BE_ACRES = re.compile(r"(?:(\d+)\s*ha)?\s*(?:(\d+)\s*a(?:res?)?\b)?\s*(?:(\d+)\s*(?:ca|centiares?)\b)?", re.I)


def belgian_area(text: str | None) -> float | None:
    """ "1 ha 94 a 17 ca" → 19417, "7a42ca" → 742, "108 m²" → 108."""
    text = " ".join((text or "").split())
    plain = find_area(text) if re.search(r"m\s?[²2]", text, re.I) else None
    if plain:
        return plain
    spaced = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", text, flags=re.I)
    for m in _BE_ACRES.finditer(spaced):
        if any(m.groups()):
            ha, a, ca = (int(g or 0) for g in m.groups())
            return float(ha * 10000 + a * 100 + ca) or None
    return None


def finimmo_listings(page_html: str, today: str | None = None) -> list[dict]:
    """The sales still open on one page of the State's list."""
    today = today or datetime.now().strftime("%Y-%m-%d")
    rows = []
    for card in BeautifulSoup(page_html, "html.parser").select(".view__row"):
        link = card.select_one('a[href*="/offre/"], a[href*="/node/"]')
        place = card.select_one(".views-field-field-location-ext-address-line1")
        if not link or not place:
            continue
        end = card.select_one(".views-field-field-offer-ending-date time[datetime]")
        end = end["datetime"][:10] if end else None
        flag = card.select_one(".views-field-field-highlight-type-1")
        if (flag and re.search(r"vendu|option", flag.get_text(" "), re.I)) or (end and end < today):
            continue
        address = " ".join(place.get_text(" ", strip=True).split())
        town = _BE_TOWN.search(address)
        kind = " ".join(x.get_text(" ", strip=True) for x in card.select(".offer-type")) or "Bien"
        size = card.select_one(".area")
        size = size.get_text(" ", strip=True) if size else ""
        money = card.select_one(".price")
        land = "terrain" in kind.lower() and "maison" not in kind.lower()
        area = belgian_area(size)
        built = bool(re.search(r"m\s?[²2]", size, re.I))      # ares are the plot, m² the building
        img = card.select_one("img[src]")
        price = find_price(money.get_text(" ", strip=True)) if money else None
        rows.append(make_listing(
            "finimmo", link["href"].strip().rstrip("/").rsplit("/", 1)[-1], "BE",
            title=f"{kind} — {address}"[:200],
            description=" · ".join(x for x in (f"{kind}, {address}", f"{'surface' if built else 'terrain'} {size}" if size else "",
                                               "vendu par l'État belge (Finimmo) de gré à gré au plus offrant, "
                                               "par remise d'offre avant la date de clôture") if x),
            tipo="terrain" if land else kind.lower(), area_m2=area if land or built else None, price=price,
            concelho=town.group(2).strip() if town else None, date_end=end,
            url=link["href"].strip(), image_url=img["src"] if img else None, base_url=FINIMMO,
            raw_json={"address": address, "size": size},
        ))
    return rows


@register("finimmo", "BE", description="Finimmoweb — houses, buildings and land sold by the Belgian State, by written offer")
def scrape_finimmo(db, max_price: float = 50000, **_):
    session = make_session(timeout=40)
    total, seen, scope, pages = 0, set(), "partial", 0
    for page in range(FINIMMO_MAX_PAGES):
        resp = session.get(f"{FINIMMO}/fr/offres", params={"page": page})
        resp.raise_for_status()
        pages += 1
        if "view__row" not in resp.text:
            scope = "full"
            break
        for row in finimmo_listings(resp.text):
            if row["id"] in seen or (row["price"] or 0) > max_price:
                continue
            seen.add(row["id"])
            upsert_listing(db, row)
            total += 1
        db.commit()
        time.sleep(0.5)
    return ScanCount(total, scope, pages)


# ─── Wallonia: what the region sells for itself and its towns ─────────
# One page with every property the region's acquisition committees sell: an
# offer in writing, often followed by a session between the bidders. Sold,
# suspended and past-deadline ones stay on the page and are left out, as are
# cards with no price (old ones nobody has updated since 2023).
WALLONIE = "https://finances.wallonie.be"


def wallonie_listings(page_html: str, today: str | None = None) -> list[dict]:
    today = today or datetime.now().strftime("%Y-%m-%d")
    rows = []
    for card in BeautifulSoup(page_html, "html.parser").select(".finAnnonceSmall"):
        link, summary = card.select_one('a[href*="/biens-en-vente/"]'), card.select_one(".finSummary")
        if not link or not summary:
            continue
        state = card.select_one(".finStatut")
        state = state.get_text(" ", strip=True) if state else ""
        facts = {}
        for label in summary.select("label"):
            name = label.get_text(" ", strip=True).rstrip(" :")
            facts[name] = " ".join(label.parent.get_text(" ", strip=True).split()).split(":", 1)[-1].strip()
        dates = [f"{m[3]}-{m[2]}-{m[1]}" for k, v in facts.items() if re.search("offre avant|ench", k, re.I)
                 for m in [re.search(r"(\d{2})/(\d{2})/(\d{4})", v)] if m]
        end = min(dates) if dates else None
        price = parse_price(facts.get("Prix"))
        if re.search(r"vendu|suspendu|option", state, re.I) or not price or (end and end < today):
            continue
        address = " ".join(summary.p.get_text(" ", strip=True).split()) if summary.p else ""
        town = _BE_TOWN.search(address)
        kind = facts.get("Type de bien") or "Bien"
        land, area = kind.lower() == "terrain", find_area(facts.get("Superficie"))
        img = card.select_one("img[src]")
        rows.append(make_listing(
            "wallonie", link["href"].rsplit("/", 1)[-1].removesuffix(".html"), "BE",
            title=f"{kind} — {address or 'Wallonie'}"[:200],
            # An "immeuble" has no size said to be the building's: 12,976 m² is the plot.
            description=" · ".join(x for x in (f"{kind}, {address}", f"superficie {facts['Superficie']}" if land and area else
                                               f"terrain et bâti {facts['Superficie']}" if area else "",
                                               facts.get("Type de vente"), "vendu par la Région wallonne (SPW Finances)") if x),
            tipo=kind.lower(), area_m2=area if land else None, price=price, min_price=price,
            concelho=town.group(2).strip() if town else None, date_end=end,
            url=link["href"], image_url=img["src"] if img else None, base_url=WALLONIE,
            raw_json={"address": address, "state": state},
        ))
    return rows


@register("wallonie", "BE", description="SPW Finances — houses and land sold by the Walloon region and its towns, by written offer")
def scrape_wallonie(db, max_price: float = 50000, **_):
    session = make_session(timeout=40)
    resp = session.get(f"{WALLONIE}/immeubles-a-vendre.default.html")
    resp.raise_for_status()
    total = 0
    for row in wallonie_listings(resp.text):
        if row["price"] <= max_price:
            upsert_listing(db, row)
            total += 1
    db.commit()
    return ScanCount(total, "full", 1)
