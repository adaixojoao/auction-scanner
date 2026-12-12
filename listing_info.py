"""listing_info.py — everything the scanner knows about one listing, for the
detail panel on Listings (and the Telegram alert).

- facts():       labelled details from the listing and its source's raw data
                 (case, court, agente, deposit, occupancy, visits, bank, rooms…);
- related():     the same sale on other sites (a Citius case that is also an
                 e-leilões auction), the Spanish land registry, a map;
- how_to_find(): steps to reach the exact sale when its link cannot, as on
                 Citius, whose results only exist behind a search form.

Scraped values are untrusted: links go through common.safe_url, and the page
escapes every value (AS.esc).
"""
from __future__ import annotations

import json
import re
import urllib.parse

from common import safe_url

CITIUS_SEARCH = "https://www.citius.mj.pt/portal/consultas/consultasvenda.aspx"


def raw_of(item: dict) -> dict:
    try:
        raw = json.loads(item.get("raw_json") or "{}")
        return raw if isinstance(raw, dict) else {}
    except (TypeError, ValueError):
        return {}


def _money(v) -> str | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return f"€{v:,.0f}" if v else None


def _first(raw: dict, *keys):
    for k in keys:
        v = raw.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _energy(value) -> str | None:
    """"UNPARSED- isento" → "Isento"; "detail-item" and blanks → nothing."""
    text = re.sub(r"^\s*unparsed-?\s*", "", str(value or ""), flags=re.I).strip()
    if not text or text.lower().startswith("detail"):
        return None
    return text[:1].upper() + text[1:]


def _floor(item: dict, key: str):
    """One part of what the law says about how low this sale may go (sale_floors)."""
    from sale_floors import legal_floor
    floor = legal_floor(item)
    return floor.get(key) if floor else None


def _certificate(raw: dict) -> str | None:
    """What the registry certificate says passes to the buyer (registry_charges)."""
    from registry_charges import summary
    read = summary(raw.get("cert"))
    return read[2] if read else None


def _budget_note(item: dict) -> str | None:
    from common import scrape_max_price
    from config import load_config
    from sale_floors import budget_note
    cfg = load_config()
    return budget_note(item, scrape_max_price(cfg, cfg.get("max_price") or 0))


def case_number(item: dict) -> str | None:
    """The court case ("3841/03.3TBBRR"), without the court that Citius appends."""
    raw = raw_of(item)
    proc = _first(raw, "processo", "expediente", "caseNumber")
    return str(proc).split(",")[0].strip() if proc else None


# (label, how to get it from (item, raw)). Only the ones with a value are shown.
_FACTS = [
    ("Case", lambda it, r: case_number(it)),
    ("Court", lambda it, r: _first(r, "tribunal", "autoridad", "court")),
    ("Sale type", lambda it, r: _first(r, "modalidade", "tipo_subasta", "type_verkoop", "veilingwijze")),
    ("Bid online", lambda it, r: "yes — no visit to the notary" if r.get("bieden_via_internet") else None),
    ("Status", lambda it, r: _first(r, "estado")),
    ("Base value", lambda it, r: _money(it.get("price"))),
    ("Minimum accepted", lambda it, r: _money(it.get("min_price")) if it.get("min_price") != it.get("price") else None),
    ("Opening value", lambda it, r: _money(r.get("valor_abertura"))),
    ("Current bid", lambda it, r: _money(it.get("current_bid"))),
    ("Deposit", lambda it, r: _money(r.get("deposito"))),
    ("Mise à prix", lambda it, r: _money(r.get("mise_a_prix"))),
    ("Amount claimed", lambda it, r: _money(r.get("claim_eur"))),
    ("Valuation", lambda it, r: _money(r.get("tasacion_eur")) if r.get("tasacion_eur") != it.get("price") else None),
    ("How low it can go", lambda it, r: _floor(it, "rule")),
    ("Against your budget", lambda it, r: _budget_note(it)),
    ("Registry certificate", lambda it, r: _certificate(r)),
    ("If it does not sell", lambda it, r: _floor(it, "next_round")),
    ("Before you count on it", lambda it, r: "; ".join(_floor(it, "caveats") or []) or None),
    ("Ends", lambda it, r: (
        "date unknown" if not it.get("date_end") or str(it.get("date_end")).startswith("9999")
        else str(it.get("date_end")).replace("T", " ")[:16])),
    ("Hearing", lambda it, r: (r.get("audience") or "").replace("T", " ")[:16] or None),
    ("Area", lambda it, r: f"{it['area_m2']:,.0f} m²".replace(",", " ") if it.get("area_m2") else None),
    ("Bedrooms", lambda it, r: _first(r, "prop_bedrooms", "field_nr_quartos")),
    ("Bathrooms", lambda it, r: _first(r, "prop_wc", "field_nr_wcs")),
    ("Energy rating", lambda it, r: _energy(_first(r, "prop_energy_rating", "field_cls"))),
    ("Address", lambda it, r: _first(r, "morada", "field_morada_completa")),
    ("Distance to town", lambda it, r: (it.get("town_distance") or {}).get("text")),
    ("Place", lambda it, r: ", ".join(p for p in (it.get("freguesia"), it.get("concelho"), it.get("district")) if p) or None),
    ("Occupancy", lambda it, r: _first(r, "situacion_posesoria", "occupation")),
    ("Visits", lambda it, r: _first(r, "visitable", "visite")),
    ("Charges", lambda it, r: _first(r, "cargas")),
    ("Main home of the debtor", lambda it, r: _first(r, "vivienda_habitual")),
    ("Debtor's address", lambda it, r: {True: "this house", False: "elsewhere"}.get(r.get("debtor_lives_here"))),
    ("Land registry ref.", lambda it, r: _first(r, "referencia_catastral")),
    ("Seller", lambda it, r: _first(r, "site_name", "organisatie")),
    ("Their reference", lambda it, r: _first(r, "prop_reference", "field_ul_referencia", "referencia")),
    ("Agente de execução", lambda it, r: None if r.get("agente_papel") else _first(r, "agente_nome")),
    ("Sale run by", lambda it, r: f"{r['agente_papel']}: {r.get('agente_nome') or ''}" if r.get("agente_papel") else None),
    ("Their address", lambda it, r: _first(r, "agente_morada")),
    ("Agente e-mail", lambda it, r: _first(r, "agente_email")),
    ("Agente phone", lambda it, r: _first(r, "agente_contacto")),
    ("Court e-mail", lambda it, r: _first(r, "autoridad_email")),
    ("Court phone", lambda it, r: _first(r, "autoridad_telefono")),
    ("Court address", lambda it, r: _first(r, "autoridad_direccion")),
    ("Lawyer", lambda it, r: _first(r, "avocat_nom")),
    ("Lawyer e-mail", lambda it, r: _first(r, "avocat_email")),
    ("Lawyer phone", lambda it, r: _first(r, "avocat_tel")),
    ("Lots in this sale", lambda it, r: r.get("lots") if (r.get("lots") or 0) > 1 else None),
]


def gallery(item: dict) -> list[str]:
    """Pictures for the detail panel. A listing at 85 or more shows every photo
    it still has, and the copies saved on this PC once the scan has kept them."""
    from urllib.parse import quote

    from photos import KEEP_GALLERY, KEEP_SCORE, photo_urls
    raw = raw_of(item)
    names = raw.get("kept_photos") if isinstance(raw.get("kept_photos"), list) else []
    names = [n for n in names if isinstance(n, str)]
    if names:
        ident = quote(str(item.get("id") or ""), safe="")
        return [f"/api/kept-photo?id={ident}&n={i}" for i in range(len(names))]
    if (item.get("rank") or 0) >= KEEP_SCORE:
        return photo_urls(item, limit=KEEP_GALLERY)
    from common import safe_url
    one = safe_url(item.get("image_url"))
    return [one] if one else []


def facts(item: dict) -> list[dict]:
    from common import price_to_pay
    price_to_pay(item)
    raw = raw_of(item)
    out = []
    for label, get in _FACTS:
        try:
            value = get(item, raw)
        except (TypeError, ValueError, KeyError):
            value = None
        if value not in (None, "", [], {}):
            out.append({"label": label, "value": str(value)[:500]})
    kept = raw.get("kept_photos") if isinstance(raw.get("kept_photos"), list) else []
    if kept:
        out.append({"label": "Photos kept", "value": f"{len(kept)} saved on this PC"})
    if item.get("price_unusable"):
        out.append({"label": "Purchase price", "value": str(item["price_unusable"])[:500]})
    for label, key in (("Photo check", "photo_check"), ("Outside", "outside_check")):
        notes = str((raw.get(key) or {}).get("notes") or "").strip()
        if notes:
            out.append({"label": label, "value": notes[:500]})
    return out


def _coords(item: dict, raw: dict):
    lat = _first(raw, "lat", "prop_latitude", "coordenadasLAT")
    lon = _first(raw, "lon", "lng", "prop_longitude", "coordenadasLON")
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    return (lat, lon) if lat and lon and -90 <= lat <= 90 and -180 <= lon <= 180 else None


def past_results(db, item: dict, km: float = 25, wide_km: float = 50) -> dict | None:
    """What auctions near a Dutch listing sold for in the last year (the final
    bid on openbareverkoop.nl): {"km", "count", "median", "low", "high", "lots"}.
    Looks 25 km around, then 50; None outside the Netherlands or without a position."""
    import json as _json
    from statistics import median

    import geo
    from db import get_kv
    from sources.nl import NL_RESULTS_KEY
    if (item.get("country") or "").upper() != "NL":
        return None
    here = _coords(item, raw_of(item))
    if not here:
        return None
    try:
        results = _json.loads(get_kv(db, NL_RESULTS_KEY) or "[]")
    except ValueError:
        return None
    near = []
    for r in results:
        try:
            d = geo.distance_km(here[0], here[1], float(r["lat"]), float(r["lon"]))
        except (TypeError, ValueError, KeyError):
            continue
        if d <= wide_km:
            near.append({**r, "km": round(d, 1)})
    for radius in (km, wide_km):
        found = sorted((r for r in near if r["km"] <= radius), key=lambda r: r["km"])
        if found:
            prices = [r["price"] for r in found]
            return {"km": radius, "count": len(found), "median": median(prices), "low": min(prices),
                    "high": max(prices),
                    "lots": [{k: r.get(k) for k in ("name", "type", "price", "date", "km", "url")} for r in found[:5]]}
    return None


def street_view(item: dict, google_key: str = "") -> dict | None:
    """Street View and the satellite view where the listing is (geo.py)."""
    import geo
    pos = geo.position(item)
    if not pos:
        return None
    note = {"verified": "the position you verified", "cadastre": "the land cadastre",
            "sale": "position from the sale", "street": "the street, from OpenStreetMap",
            "village": "approximate: the village (Street View shows a nearby street)",
            "parish": "approximate: the parish centre", "municipality": "approximate: the town centre"}
    return {"url": geo.street_view_url(pos), "satellite": geo.satellite_url(pos),
            "embed": (geo.street_view_embed_url(pos, google_key)
                      if pos.get("precision") in ("sale", "street", "verified", "cadastre") else None),
            "precision": note.get(pos.get("precision"), pos.get("precision")),
            "lat": pos["lat"], "lon": pos["lon"]}


def outline_panel(item: dict) -> dict | None:
    """The house and its plot on the map (outline.py), for the detail panel.

    None until it is looked up for the listing's current pin: an outline found
    for an earlier pin is somebody else's building."""
    import outline
    found = outline.current(item)
    if not found:
        return None
    shapes = found.get("shapes") or {}
    return {"rows": outline.summary(found), "notes": outline.notes(item, found),
            "plot": shapes.get("plot") or [], "buildings": shapes.get("buildings") or [],
            "pin": found.get("pin")}


def climate_panel(item: dict) -> dict:
    """scoring.climate_score for the listing, and when there is none, what
    would give one."""
    import climate
    import geo
    from scoring import climate_score
    found = item.get("climate") or climate.stored(item)
    out = {**climate_score(found, item.get("kind")), "location": geo.location_confidence(item)["label"]}
    if found:
        return out
    if not climate._libraries():
        missing = "The climate libraries are not installed: pip install -r requirements-climate.txt."
    elif not climate.available():
        missing = ("The climate layers are not on this PC: download the data to "
                   "the auction-climate-data folder next to the app and run scripts/update_climate.py.")
    elif not geo.position(item):
        missing = ("No map position yet: the scan places a listing once it knows at least its "
                   "municipality.")
    elif "climate" in raw_of(item):
        missing = "Outside the climate maps' coverage."
    elif climate.problem():
        missing = (f"A climate layer could not be read on this PC ({climate.problem()}), so nothing was "
                   "stored rather than a grade without it. The next scan reads it again.")
    else:
        missing = "Not read yet: the next scan reads the climate layers for it."
    return {**out, "missing": missing}


def map_url(item: dict) -> str | None:
    raw = raw_of(item)
    where = _coords(item, raw)
    if not where:
        import geo
        pos = geo.position(item)
        where = (pos["lat"], pos["lon"]) if pos else None
    if where:
        query = f"{where[0]:.6f},{where[1]:.6f}"
    else:
        parts = [_first(raw, "morada", "field_morada_completa"), item.get("freguesia"),
                 item.get("concelho"), item.get("district")]
        parts = [str(p) for p in parts if p]
        if not parts:
            return None
        query = ", ".join(parts)
    return "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(query)


def catastro_url(item: dict) -> str | None:
    """Spain's land registry page for the property (its referencia catastral)."""
    ref = re.sub(r"[^0-9A-Z]", "", str(raw_of(item).get("referencia_catastral") or "").upper())
    if len(ref) not in (14, 20):
        return None
    return ("https://www1.sedecatastro.gob.es/CYCBienInmueble/OVCListaBienes.aspx?"
            + urllib.parse.urlencode({"rc1": ref[:7], "rc2": ref[7:14]}))


def related(db, item: dict) -> list[dict]:
    """Links to the same sale elsewhere, the land registry and a map."""
    out = []
    proc = case_number(item)
    if proc and item.get("source") in ("citius", "eleiloes"):
        other = "eleiloes" if item["source"] == "citius" else "citius"
        like = f'%"processo": "{proc}%'
        for row in db.execute("SELECT id, url, title FROM listings WHERE source = ? AND raw_json LIKE ?",
                              (other, like)).fetchall()[:3]:
            url = safe_url(row["url"])
            if url and url != CITIUS_SEARCH:
                out.append({"label": f"Same case on {'e-leilões' if other == 'eleiloes' else 'Citius'}: "
                                     f"{(row['title'] or '')[:60]}", "url": url, "id": row["id"]})
    er = item.get("earlier_round")               # set by db.load_listings (rounds.py)
    if er:
        row = db.execute("SELECT url FROM listings WHERE id = ?", (er["id"],)).fetchone()
        was = f" at €{er['price']:,.0f}" if er.get("price") else ""
        out.append({"label": f"Earlier round, ended {er['ended']}{was} without a sale",
                    "url": safe_url(row["url"]) if row else None, "id": er["id"]})
    if item.get("source") == "eleiloes":
        import unsold
        over = unsold.failed(db).get(item.get("id"))
        if over:
            out.append({"label": unsold.sentence(over), "url": safe_url(item.get("url")), "id": item["id"]})
    cat = catastro_url(item)
    if cat:
        out.append({"label": "Land registry (Catastro)", "url": cat})
    raw = raw_of(item)
    original = safe_url(raw.get("original_url"))
    if original and original != item.get("url"):
        out.append({"label": f"Seller's page ({raw.get('site_name') or 'original'})", "url": original})
    # A Spanish court sale's own documents on the BOE: the notice, the registry's
    # charges certificate, the valuation.
    labels = {"charges": "Registry charges certificate", "notice": "Court notice (edicto)",
              "valuation": "Valuation report", "order": "Court order"}
    for doc in raw.get("boe_docs") or []:
        if not isinstance(doc, dict) or doc.get("kind") not in labels:
            continue
        url = safe_url("https://subastas.boe.es/" + str(doc.get("path") or "").lstrip("./"))
        if url:
            out.append({"label": f"{labels[doc['kind']]} (BOE): {str(doc.get('title') or '')[:60]}", "url": url})
    public = safe_url(raw.get("publicUrl"))
    if public and public != item.get("url"):
        out.append({"label": "Court notice", "url": public})
    m = map_url(item)
    if m:
        out.append({"label": "Map", "url": m})
    return out


def same_case_lots(db, item: dict) -> list[dict]:
    """Other lots sold in the same court case (a house and the plot next to it,
    several plots of one owner): worth buying together."""
    proc = case_number(item)
    if not proc or not item.get("id"):
        return []
    like = f'%"processo": "{proc}%'
    out = []
    for row in db.execute("""SELECT id, title, price, area_m2, url, source FROM listings
                             WHERE source = ? AND id != ? AND raw_json LIKE ?
                             ORDER BY price""", (item.get("source"), item["id"], like)).fetchall()[:12]:
        out.append({"id": row["id"], "title": (row["title"] or "")[:140], "price": row["price"],
                    "area": row["area_m2"], "url": safe_url(row["url"])})
    return out


PREDIAL_ONLINE = "https://www.predialonline.pt/PredialOnline/"
_TAX_VALUE = re.compile(r"valor\s+(?:patrimonial(?:\s+tribut[áa]vel)?|tribut[áa]vel)\s*(?:de|:)?\s*€?\s*([\d][\d .]*,\d{2}|[\d][\d .]*)", re.I)

_CONSERVATORIA = re.compile(
    r"Conservat[óo]ria\s+(?:do\s+)?(?:Registo\s+Predial\s+)?(?:de|do|da)\s+(.+?)\s+sob\s+o\s+n[.ºo°]*\s*([\d/]+)", re.I)
_DESCRITO_SOB = re.compile(r"descrit[oa]\s+sob\s+o\s+n[.ºo°]*\s*([\d/]+)\s+da\s+Conservat[óo]ria\s+(?:do\s+Registo\s+Predial\s+)?(?:de|do|da)\s+([^,.;]+)", re.I)
_ARTIGO = re.compile(r"matriz(?:\s+predial)?\s+(urbana|r[úu]stica)?\s*(?:da\s+freguesia\s+de\s+[^,]+?\s+)?sob\s+o\s+art(?:igo)?\.?\s*n?[.ºo°]*\s*(\d+)", re.I)


def _land_register_from_text(text: str) -> list[dict]:
    """"descrito na Conservatória do Registo Predial de Penafiel sob o nº 01469/11062003 e
    inscrito na matriz predial urbana sob o artigo nº 158" → the identifiers."""
    found = []
    m = _CONSERVATORIA.search(text)
    if m:
        found.append({"conservatoria": m.group(1).strip(" ,"), "descricao": m.group(2)})
    else:
        m = _DESCRITO_SOB.search(text)
        if m:
            found.append({"conservatoria": m.group(2).strip(" ,"), "descricao": m.group(1)})
    art = _ARTIGO.search(text)
    if art:
        entry = found[0] if found else {}
        entry["artigos"] = [{"numero": art.group(2), "tipo": (art.group(1) or "").lower() or None}]
        if not found:
            found.append(entry)
    return found


def _m2(value) -> str:
    return f"{value:,.0f}".replace(",", " ") + " m²"


def _parcel_label(section, numero) -> str:
    shown = str(int(numero)) if str(numero or "").isdigit() else str(numero or "")
    return f"{section} {shown}".strip()


_FR_NOTES = {
    "several parcels — not placed as one pin": "Several parcels are named, so they were not given one pin.",
    "several communes — not placed as one pin": "More than one commune is named, so the parcel was not placed.",
    "the commune could not be named for certain": "The commune could not be named for certain, so the parcel was not placed.",
    "the cadastre did not return that one parcel": "The cadastre did not return that one parcel.",
}


def _french_records(item: dict, raw: dict) -> dict | None:
    """The French cadastre's parcel, and the building file when it names one building."""
    import cadastre
    text = f"{item.get('title') or ''} {item.get('description') or ''}"
    record = raw.get("fr_cadastre") if isinstance(raw.get("fr_cadastre"), dict) else {}
    refs = cadastre.french_parcels(text)
    if not record and not refs:
        return None
    facts = []
    if record.get("plot_m2"):
        facts.append({"label": "Plot", "value": _m2(record["plot_m2"])})
    if record.get("commune"):
        facts.append({"label": "Commune", "value": record["commune"]})
    for parcel in (record.get("parcels") or [])[:4]:
        area = f" — {_m2(parcel['plot_m2'])}" if parcel.get("plot_m2") else ""
        facts.append({"label": "Parcel", "value": _parcel_label(parcel.get("section"), parcel.get("numero")) + area})
    bdnb = record.get("bdnb") if isinstance(record.get("bdnb"), dict) else None
    if bdnb and bdnb.get("buildings") == 1:
        if bdnb.get("year"):
            facts.append({"label": "Year built", "value": str(bdnb["year"])})
        if bdnb.get("use"):
            facts.append({"label": "Use", "value": bdnb["use"]})
    check = None
    if bdnb and bdnb.get("buildings") == 1 and (bdnb.get("year") or bdnb.get("use")):
        check = ("Year and use are from France's national building database, for the one building "
                 "on this parcel. They are not the cadastre, and they are not used in the score.")
    elif bdnb and bdnb.get("buildings", 0) > 1:
        n = bdnb["buildings"]
        check = (f"The national building database lists {n} buildings on this parcel, "
                 "so no single year or use was taken.")
    elif bdnb and bdnb.get("buildings") == 0:
        check = "The national building database has no building on this parcel."
    elif record.get("note"):
        check = _FR_NOTES.get(record["note"], record["note"])
    copy = []
    if record.get("section") and record.get("numero"):
        copy.append({"label": "Parcel", "value": _parcel_label(record["section"], record["numero"])})
    if record.get("idu"):
        copy.append({"label": "Cadastral id", "value": record["idu"]})
    elif refs and not record.get("section"):
        copy.append({"label": "Parcel", "value": ", ".join(
            _parcel_label(ref["section"], ref["numero"]) for ref in refs[:4])})
    links = []
    if record.get("lat") and record.get("lon"):
        links.append({"label": "Open the cadastre map",
                      "url": f"https://www.geoportail.gouv.fr/plan/{record['lat']}/{record['lon']}"})
    steps = []
    if not record:
        steps.append({"text": "The French cadastre has not been read for this sale yet "
                              "(it is read during scans)."})
    return {"country": "FR", "registry": "Cadastre (France)", "facts": facts, "check": check,
            "copy": copy, "links": links, "steps": steps}


def official_records(item: dict) -> dict | None:
    """Where the government's own record of this property is, with the numbers
    to find it, and what that record says when it can be read for free."""
    raw = raw_of(item)
    country = item.get("country") or "PT"
    if country == "ES":
        ref = raw.get("referencia_catastral")
        cat = raw.get("catastro")
        if not (ref or cat):
            return None
        facts = []
        if cat:
            for label, key, unit in (("Use", "use", ""), ("Built area", "built_m2", " m²"),
                                     ("Plot", "plot_m2", " m²"), ("Year built", "year", "")):
                value = cat.get(key)
                if not value:
                    continue
                if key == "year":
                    value = str(int(value))
                elif isinstance(value, (int, float)):
                    value = f"{value:,.0f}".replace(",", " ") + unit
                facts.append({"label": label, "value": value})
            if cat.get("address"):
                facts.append({"label": "Address", "value": cat["address"]})
            for u in cat.get("units") or []:
                facts.append({"label": "Building", "value": f"{u.get('use')} ({u.get('m2') or '?'} m²)"})
        check = None
        if cat and cat.get("built_m2") and item.get("area_m2"):
            diff = abs(cat["built_m2"] - item["area_m2"]) / max(cat["built_m2"], item["area_m2"])
            check = (f"The sale says {item['area_m2']:,.0f} m²; Catastro says {cat['built_m2']:,.0f} m² built"
                     + (" — they differ, ask the court why." if diff > 0.2 else " — they match."))
        return {"country": "ES", "registry": "Catastro (Spain's land registry)", "facts": facts, "check": check,
                "copy": [{"label": "Referencia catastral", "value": ref}] if ref else [],
                "links": [{"label": "Open in Catastro", "url": catastro_url(item)}] if catastro_url(item) else [],
                "steps": [] if cat else [{"text": "Catastro has not been read for this sale yet (it is read "
                                                  "during scans; open the link to see it now)."}]}
    if country == "FR":
        return _french_records(item, raw)
    if country != "PT":
        return None

    entries = raw.get("registo_predial") or _land_register_from_text(
        " ".join(str(x or "") for x in (raw.get("descricao_completa"), item.get("description"))))
    copy = []
    for e in entries[:3]:
        where = e.get("conservatoria") or e.get("concelho")
        if e.get("descricao"):
            copy.append({"label": "Description no. (número da descrição)", "value": e["descricao"]})
        if e.get("fracao"):
            copy.append({"label": "Fraction (fração)", "value": e["fracao"]})
        if e.get("freguesia"):
            copy.append({"label": "Parish (freguesia)", "value": e["freguesia"]})
        if where:
            copy.append({"label": "Conservatória / concelho", "value": where})
        for a in e.get("artigos") or []:
            copy.append({"label": f"Tax article ({a.get('tipo') or 'artigo matricial'})", "value": a["numero"]})
    if raw.get("art_matricial") and not any(c["label"].startswith("Tax article") for c in copy):
        copy.append({"label": "Tax article (artigo matricial)", "value": str(raw["art_matricial"])})
    if raw.get("registo") and not any(c["label"].startswith("Description") for c in copy):
        copy.append({"label": "Description no. (número da descrição)", "value": str(raw["registo"])})
    facts = []
    vpt = _TAX_VALUE.search(" ".join(str(x or "") for x in (raw.get("descricao_completa"), item.get("description"))))
    if vpt:
        facts.append({"label": "Tax value (valor patrimonial tributário)", "value": f"€{vpt.group(1).strip()}"})
    try:
        from scoring import local_price
        local = local_price(item)
    except Exception:  # noqa: BLE001
        local = None
    if local:
        import prices
        move = prices.sale_move_text(prices.sale_move(
            "PT", item.get("concelho"), district=item.get("district"), parish=item.get("freguesia")))
        value = f"€{local[0]:,.0f}/m² ({local[1]})"
        if move:
            value = f"{value}; {move}"
        facts.append({"label": "Local median price", "value": value})
    if not copy and not facts:
        return None
    parish = item.get("freguesia") or next((e.get("freguesia") for e in entries if e.get("freguesia")), None)
    return {
        "country": "PT", "registry": "Registo Predial (land register) — certidão permanente",
        "copy": copy, "facts": facts, "check": None,
        "links": [{"label": "Predial Online", "url": PREDIAL_ONLINE}],
        "steps": [
            {"text": "Open Predial Online and sign in with your Cartão de Cidadão or Chave Móvel Digital."},
            {"text": "Choose “Criar nova certidão permanente” and enter the description number"
                     + (f", the parish ({parish})" if parish else ", the parish") + " and the fraction if there is one."},
            {"text": "Pay €15 (you pay it yourself); the access code comes by e-mail and the certificate "
                     "is valid for 6 months. “Consultar” with the code shows the owners, the area and "
                     "composition, and every charge on the property (mortgages, penhoras)."},
            {"text": "If the parish names differ between documents, use the one from the same document "
                     "as the description number."},
            {"text": "The tax record (caderneta predial) is visible only to its owner: ask the agente or the "
                     "court for it in the information request, quoting the tax article."},
        ],
    }


def how_to_find(item: dict) -> dict | None:
    """Steps to reach the exact sale when its link opens only a search page."""
    if item.get("source") == "financas":
        numero = raw_of(item).get("numero") or str(item.get("external_id") or "")
        return {"site": "Portal das Finanças",
                "why": "A sale's page there is addressed by a code that changes every time you sign in, "
                       "so no stored link can open it.",
                "steps": [
                    {"text": "Open the sales list (the link on this listing) and sign in with your NIF.",
                     "url": "https://vendas.portaldasfinancas.gov.pt/vendasat/lista/vendas"},
                    {"text": "Press Ctrl+F and search for the sale number, then click Detalhe:", "copy": numero},
                    {"text": "Bids and sealed offers are made there, with your own account."},
                ]}
    if item.get("source") != "citius":
        return None
    raw = raw_of(item)
    proc = case_number(item)
    court = raw.get("tribunal")
    modalidade = raw.get("modalidade")
    steps = [
        {"text": "Open the Citius sales search (the link on this listing).", "url": CITIUS_SEARCH},
        {"text": "Tribunal: choose", "copy": court} if court else
        {"text": "Tribunal: choose the court of the case (it is not in the scanned data)."},
        {"text": "Tipo de Bem: Imóvel · Estado da Venda: Em venda"
                 + (f" · Modalidade da Venda: {modalidade}" if modalidade else "")},
        {"text": "Tick “Ignorar Datas”, then click Pesquisar."},
        {"text": "In the results press Ctrl+F and search for the case number:", "copy": proc} if proc else
        {"text": "In the results press Ctrl+F and search for a few words of the title."},
        {"text": "The sale shows the agente de execução (or the court) to contact for visits and "
                 "documents; the Offers page writes the letter."},
    ]
    return {"site": "Citius", "why": "Citius has no page per sale: its results exist only after a search.",
            "steps": steps}
