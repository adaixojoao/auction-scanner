"""Portals and auction lists added in December 2026 (PT, ES, IT, FR, BE).

Each one was read live on 2026-12-12 and returned homes within a €50,000 budget,
and each one's robots.txt allows the pages read here. Left out for that reason:
Capifrance, Orpi, Zimmo, iad Spain, iad Portugal and the 2dehands/Marktplaats search
service (robots.txt says no to the lists or to their price filter);
Supercasa, Immobiliare.it, Idealista, Subito, PAP and Ouest-France (they refuse the app).
Left out as stale: Enti e Tribunali's public-body sales, which date from 2012. Left out
as no use within budget: Licitor (two sales, both listed elsewhere), Trevi (life annuities).

A `Site` says which pages to open and how to recognise an advert's link. The card is
the largest block around that link that belongs to no other advert, so the price of a
neighbour is never read. A first page that fails raises, so the Sources page shows it.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from common import LOG, find_area, make_listing, make_session, parse_price, safe_url
from db import upsert_listing
from sources import ScanCount, register
from sources._market import _amounts

# An amount under this on a home's card is a fee, a monthly rent or a joke price.
FLOOR = 1000.0
HOME_FLOOR = 3000.0      # a "€1,100" flat for sale in Turin is a rent in the wrong section
_GONE = re.compile(r"\b(?:vendu|vendue|vendido|venduto|verkocht|sous (?:offre|compromis|option)|in optie|"
                   r"reservado|optie|sous promesse)\b", re.I)
_RENT = re.compile(r"\b(?:arrendar|arrendamento|aluguer|alugar|affitto|a louer|à louer|te huur|alquiler|location)\b", re.I)
_LAND = re.compile(r"\b(?:terreno|terrain|lote|loteamento|parcelle|grond|bouwgrond|terres?|solar|parcela|pr[ée]|bois)\b", re.I)
_STORE = re.compile(r"\b(?:garage|garagem|garagens|box|cantina|cave|posto auto|parking|trastero|arrecada[cç][aã]o|"
                    r"estacionamento|aparcamiento|garaje|emplacement)\b", re.I)
_SHOP = re.compile(r"\b(?:loja|lojas|escrit[oó]rio|armaz[eé]m|local comercial|negozio|attivit[aà]|magazzino|ufficio|"
                   r"laboratorio|capannone|commerce|bureaux?|local|nave|oficina|handelspand)\b", re.I)
_FR_MONTHS = ("janv", "f[ée]vr", "mars", "avr", "mai", "juin", "juil", "ao[uû]t", "sept", "oct", "nov", "d[ée]c")


@dataclass(frozen=True)
class Site:
    name: str
    country: str
    base: str
    urls: tuple[str, ...]           # "{max}" is the budget
    link: str                       # regex on the absolute link; group 1 is the site's own ID
    about: str
    town: str = ""                  # regex on the card text, else on the link; groups town / district
    town_in_link: bool = False
    auction: bool = False           # the amount is a starting price, and a date is a sale date
    keep_query: bool = False
    title: str = ""                 # regex on the card text; group 1 is the title
    size: str = ""                  # regex on the card text; group 1 is the size in m²
    skip: str = ""                  # adverts to leave out
    estimate: bool = False          # the amount shown is a valuation, not a price
    pause: float = 0.8


def _kind(title: str) -> str:
    """The word that comes first names the thing: "Appartement avec garage" is a flat."""
    found = [(m.start(), kind) for kind, pattern in
             (("terreno", _LAND), ("box, cantina o altro", _STORE), ("immobile commerciale", _SHOP),
              ("casa", re.compile(r"\b(?:apartamento|moradia|casa|piso|appartament\w*|appartement|maison|villa|villetta|"
                                  r"bilocale|trilocale|monolocale|quadrilocale|rustico|studio|huis|woning|immeuble|abitazione|habita[cç][aã]o|"
                                  r"pr[ée]dio|ferme|pavillon|chalet|duplex|adosado)\b", re.I)))
             if (m := pattern.search(title or ""))]
    return min(found)[1] if found else "imovel"


def _tidy(title: str) -> str:
    """The title without the photo counter, the sale day or the badge printed over it."""
    title = re.sub(r"^(?:Previous slide Next slide \d+ / \d+ |\d{1,2} [A-ZÉÈÛ]{3,5} (?:PREMIUM )?|Asta )", "", title)
    return re.sub(r"^(\w+) (?=\1\b)", "", title).strip()[:200]


def _card(link, site: Site, rx: re.Pattern, own: str):
    """The largest ancestor holding no other advert's link."""
    node = link
    for parent in link.parents:
        if parent.name in ("body", "html", "[document]"):
            break
        ids = {m.group(1) for a in parent.select("a[href]") if (m := rx.search(urljoin(site.base, a["href"])))}
        if ids - {own}:
            break
        node = parent
    return node


def _sale_date(text: str, today: date) -> str | None:
    """"10/12/2026", "Lundi 14 décembre", "14 JANV": the next time that day comes."""
    if m := re.search(r"\b(\d{1,2})/(\d{1,2})/(20\d\d)\b", text):
        day, month, year = int(m[1]), int(m[2]), int(m[3])
    elif m := re.search(r"\b(\d{1,2})\s+(" + "|".join(_FR_MONTHS) + r")\w*\.?(?:\s+(20\d\d))?", text, re.I):
        day = int(m[1])
        month = next(i for i, name in enumerate(_FR_MONTHS, 1) if re.match(name, m[2], re.I))
        year = int(m[3]) if m[3] else today.year + (month < today.month - 1)
    else:
        return None
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def site_listings(html: str, site: Site, today: date | None = None) -> list[dict]:
    """Every advert on one results page, as rows ready for the database."""
    today = today or date.today()
    soup = BeautifulSoup(html or "", "html.parser")
    for junk in soup.select("script, style, svg, noscript"):
        junk.decompose()
    rx, rows = re.compile(site.link), {}
    for link in soup.select("a[href]"):
        url = urljoin(site.base, link["href"])
        match = rx.search(url)
        if not match or match.group(1) in rows:
            continue
        own = match.group(1)
        card = _card(link, site, rx, own)
        text = re.sub(r"\s+", " ", card.get_text(" ", strip=True)).strip()
        # "006737 184 000 €": a reference number printed just before the price.
        bare = re.sub(r"\b0\d{5}\b", " ", text)
        if _GONE.search(text) or _RENT.search(text[:160]) or (site.skip and re.search(site.skip, text, re.I)):
            continue
        amounts = [a for a in _amounts(bare) if a >= FLOOR]
        if not amounts:
            continue
        heads = [re.sub(r"\s+", " ", h.get_text(" ", strip=True)) for h in card.select("h1,h2,h3,h4,h5,h6")]
        words = [h for h in heads if len(re.findall(r"[^\W\d_]", h)) > 5]
        named = re.search(site.title, text) if site.title else None
        title = _tidy(named[1] if named else (words[0] if words else "") or link.get("title") or text)
        place = re.search(site.town, url if site.town_in_link else text) if site.town else None
        parts = place.groupdict() if place else {}
        town = re.sub(r"[-+]", " ", parts.get("town") or "").strip(" ,") if site.town_in_link else parts.get("town")
        ends = _sale_date(text, today) if site.auction else None
        if ends and ends < today.isoformat():
            continue
        photo = next((src for img in card.select("img") if (src := img.get("data-src") or img.get("src") or "")
                      and not re.search(r"placeholder|logo|\.svg|data:|dpe|peb|epc", src)), None)
        # A life annuity's down payment is not a price; the words let scoring leave it out.
        annuity = "Viager. " if re.search(r"\brente\b", text, re.I) and "viager" not in text.lower() else ""
        # The advert's own words first, then its address ("/maison/…"), then the card.
        kind = next((k for part in (title, re.sub(r"[-_/]", " ", url), text[:120]) if (k := _kind(part)) != "imovel"), "imovel")
        if kind == "casa" and not site.auction and amounts[0] < HOME_FLOOR:
            continue
        size = re.search(site.size, text) if site.size else None
        # "T4 132 m2" is 132 m², not 4,132.
        area = float(size[1].replace(".", "").replace(",", ".")) if size else find_area(re.sub(r"\b[TFV]\d\b", " ", bare))
        if kind == "casa" and area and area > 1000:
            area = None                 # the plot's size, not the home's
        price, note, raw = amounts[0], "", None
        if site.estimate:
            raw = {"seller_valuation": amounts[0]}
            price, note = None, f"The seller's valuation is €{amounts[0]:,.0f}; no minimum price is stated. "
            if least := re.search(r"(?:Puja|Oferta) mínima ([\d.]+,\d\d) €", text):
                stated = parse_price(least[1])
                price, note = (stated, "") if stated and stated >= FLOOR else (price, note)
        rows[own] = make_listing(
            site.name, own, site.country, title=title, description=(annuity + note + text)[:1500],
            tipo=kind, area_m2=area, price=price, min_price=price if site.auction else None, date_end=ends,
            raw_json=raw,
            freguesia=(parts.get("parish") or "").strip() or None,
            concelho=(town or "").strip().title() or None, district=(parts.get("district") or "").strip().title() or None,
            url=safe_url(url if site.keep_query else url.split("?")[0]),
            image_url=safe_url(photo, site.base) if photo else None)
    return list(rows.values())


def _listed_by_sister(db, site: Site, row: dict) -> bool:
    """Tecnorete repeats most of Tecnocasa's adverts under the same number."""
    return site.name == "tecnorete_it" and db.execute(
        "SELECT 1 FROM listings WHERE id = ?", (f"tecnocasa_it:{row['external_id']}",)).fetchone() is not None


def _read(db, site: Site, max_price: float, parse) -> ScanCount:
    session = make_session(timeout=30)
    seen: set[str] = set()
    pages = 0
    for number, template in enumerate(site.urls):
        try:
            resp = session.get(template.replace("{max}", str(int(max_price))))
            resp.raise_for_status()
        except Exception as exc:
            if number == 0:
                raise
            LOG.info(f"{site.name}: page {number + 1} not read ({type(exc).__name__})")
            continue
        pages += 1
        for row in parse(resp.text, site):
            if row["id"] in seen or (row["price"] or 0) > max_price or _listed_by_sister(db, site, row):
                continue
            # With no minimum stated, half the valuation is the usual floor for an offer.
            if row["price"] or json.loads(row["raw_json"] or "{}").get("seller_valuation", max_price * 9) <= max_price * 2:
                seen.add(row["id"])
                upsert_listing(db, row)
        db.commit()
        time.sleep(site.pause)
    LOG.info(f"{site.name}: {len(seen)} listings from {pages} pages")
    return ScanCount(len(seen), "partial", pages)


# ─── Tecnocasa and Tecnorete (IT, ES): the page carries its results as JSON ───

def tecnocasa_listings(html: str, site: Site) -> list[dict]:
    box = BeautifulSoup(html or "", "html.parser").select_one("estates-index")
    rows = []
    for ad in json.loads(box.get(":estates") or "[]") if box else []:
        url, price = ad.get("detail_url") or "", parse_price(ad.get("price"))
        where = re.search(r"/([^/]+)/([^/]+)/\d+\.html", url)
        if not price or price < FLOOR or not where:
            continue
        size = re.sub(r"<[^>]+>", "", ad.get("surface") or "").replace("Mq", "m2")
        title = f"{ad.get('title') or 'Casa'} — {ad.get('subtitle') or ''}".strip(" —")
        photos = ad.get("images") or []
        rows.append(make_listing(
            site.name, str(ad["id"]), site.country, title=title[:200],
            description=". ".join(str(x) for x in (title, size, ad.get("rooms"), ad.get("bathrooms")) if x),
            tipo=_kind(ad.get("title") or ""), area_m2=find_area(size), price=price,
            concelho=(ad.get("subtitle") or "").split(",")[0].strip() or where[2].replace("-", " ").title(),
            district=where[1].replace("-", " ").title(), url=safe_url(url),
            image_url=safe_url((photos[0].get("url") or {}).get("card")) if photos else None))
    return rows


# Provinces with both rental demand and flats under €50,000, two pages each.
_IT_PROVINCES = ("puglia/taranto", "puglia/bari", "puglia/foggia", "puglia/brindisi", "puglia/lecce", "sicilia/palermo",
                 "sicilia/catania", "sicilia/messina", "sicilia/siracusa", "calabria/cosenza", "calabria/catanzaro",
                 "calabria/reggio-calabria", "piemonte/torino", "piemonte/alessandria", "piemonte/biella",
                 "liguria/genova", "liguria/savona", "campania/napoli", "campania/caserta", "campania/salerno",
                 "lazio/frosinone", "umbria/terni", "lombardia/pavia", "emilia-romagna/ferrara", "sardegna/sassari")
_ES_PROVINCES = ("andalucia/jaen", "andalucia/cordoba", "andalucia/almeria", "andalucia/granada", "andalucia/huelva",
                 "andalucia/cadiz", "andalucia/sevilla", "andalucia/malaga", "comunidad-valenciana/valencia",
                 "comunidad-valenciana/alicante", "aragon/zaragoza", "castilla-y-leon/valladolid",
                 "castilla-la-mancha/toledo", "extremadura/badajoz", "cataluna/tarragona")


def _network(name: str, country: str, host: str, path: str, provinces: tuple[str, ...], about: str) -> Site:
    return Site(name, country, f"https://www.{host}", tuple(
        f"https://www.{host}/{path}/{place}.html{page}?max_price={{max}}" for place in provinces for page in ("", "/pag-2")),
        "", about, pause=0.5)


NETWORKS = (
    _network("tecnocasa_it", "IT", "tecnocasa.it", "annunci/immobili", _IT_PROVINCES,
             "Tecnocasa Italy — agency homes within budget, 25 provinces"),
    _network("tecnorete_it", "IT", "tecnorete.it", "annunci/immobili", _IT_PROVINCES,
             "Tecnorete Italy — Tecnocasa's sister network, its own homes"),
    _network("tecnocasa_es", "ES", "tecnocasa.es", "venta/inmuebles", _ES_PROVINCES,
             "Tecnocasa Spain — agency homes within budget, 15 provinces"),
)

_GABETTI = ("torino", "genova", "taranto", "bari", "foggia", "brindisi", "palermo", "catania", "messina", "siracusa",
            "napoli", "caserta", "cosenza", "catanzaro", "sassari", "alessandria", "biella", "savona", "terni", "ferrara")
_DISTRICTS = ("Aveiro|Beja|Braga|Bragança|Castelo Branco|Coimbra|Évora|Faro|Guarda|Leiria|Lisboa|Portalegre|Porto|"
              "Santarém|Setúbal|Viana do Castelo|Vila Real|Viseu|[IÍ]lha [^\\d,]+")
_REPIMMO = (("allier", "03"), ("creuse", "23"), ("nievre", "58"), ("aisne", "02"), ("ardennes", "08"), ("vosges", "88"),
            ("haute-marne", "52"), ("meuse", "55"), ("haute-vienne", "87"), ("indre", "36"), ("loire", "42"), ("orne", "61"))

SITES = (
    Site("decisoes", "PT", "https://www.decisoesesolucoes.com",
         tuple(f"https://www.decisoesesolucoes.com/pt/imoveis/?pg={n}&o=1&g={g}&or=10" for g in (2, 1) for n in (1, 2, 3, 4)),
         r"/pt/imoveis/[a-z0-9-]+_(\d+)", "Decisões e Soluções — agency homes, cheapest first",
         size=r"(\d+(?:,\d+)?) ?M 2",      # "3 120M 2": three rooms, 120 m²
         town=rf"(?P<district>{_DISTRICTS}), (?P<town>[A-ZÀ-Ú][^\d€]{{2,35}}?)\s+\d"),
    Site("predimed", "PT", "https://www.predimed.pt",
         tuple(f"https://www.predimed.pt/imoveis?precomin=3000&precomax={{max}}&sort=1&page={n}" for n in range(1, 6)),
         r"/Imovel/(\w+)", "Predimed — agency homes within budget", size=r"(\d{1,3}(?:\.\d{3})*(?:,\d+)?) m²",
         town=r"€ (?P<parish>[A-ZÀ-Ú][^\d€]{3,60}?)[. ]* \d"),
    Site("caimoveis", "PT", "https://www.caimoveis.pt",
         tuple(f"https://www.caimoveis.pt/Comprar/{kind}/?sort=1&pn={n}" for kind in ("Moradias", "Apartamentos") for n in (1, 2))
         + tuple(f"https://www.caimoveis.pt/Comprar/?sort=1&pn={n}" for n in range(1, 6)),
         r"/Comprar/.+[?&]uid=([0-9a-f-]{36})", "Crédito Agrícola — the bank's repossessed property, cheapest first",
         town=r"/Comprar/[^/]+/(?P<town>[^/]+)/", town_in_link=True, keep_query=True),
    Site("olx", "PT", "https://www.olx.pt",
         tuple(f"https://www.olx.pt/imoveis/{path}/?search%5Bfilter_float_price:from%5D=5000"
               f"&search%5Bfilter_float_price:to%5D={{max}}&page={n}"
               for path in ("apartamento-casa-a-venda/apartamentos-venda", "casas-moradias-para-arrendar-vender/moradias-venda")
               for n in (1, 2, 3)),
         r"olx\.pt/d/anuncio/.+-ID(\w+)\.html", "OLX Portugal — homes sold by owners and agents", size=r"(\d+) ?m²",
         skip=r"modular|pr[ée][ -]?fab|casas? de madeira|mobil[ -]?home|rulote|trespass|equipas? de trabalho",
         town=r"€\s+(?:Negoci[áa]vel\s+)?(?P<town>[A-ZÀ-Ú][^€\d]{2,60}?)\s+-\s"),
    Site("subastasprocuradores", "ES", "https://www.subastasprocuradores.com",
         tuple(f"https://www.subastasprocuradores.com/subastas?culture=es&OrderBy=EndDateAsc&Page={n}" for n in range(1, 24)),
         r"/subastas/([a-z0-9]{12,})", "Court agents' auction portal (Spain) — homes and land",
         title=r"Valoración: [\d.,]+ € (.+?) Ref\.", skip=r"transporte|veh[ií]culo|mobiliario|maquinaria|cr[ée]dito|marca|"
         r"participaciones|cuota indivisa|existencias|equipos", estimate=True,
         town=r"(?:Piso|Casa|Chalet|Local(?: comercial)?|Garaje|Trastero|Nave(?: industrial)?|Finca (?:rústica|urbana)|Solar|"
         r"Terreno|Parcela|Suelo|Vivienda|Edificio|Lote|Oficina) (?P<town>[A-ZÀ-Ú][^()€:]{2,40}) \((?P<district>[^)]+)\) Ref\.",
         auction=True),
    Site("gabetti", "IT", "https://www.gabetti.it",
         tuple(f"https://www.gabetti.it/vendita/{town}?prezzoMax={{max}}" for town in _GABETTI),
         r"/vendita/[^/]+/[^/]+/(\d+)", "Gabetti — agency homes within budget, 20 cities",
         town=r"/vendita/(?P<town>[^/]+)/", town_in_link=True),
    Site("quimmo", "IT", "https://www.quimmo.it",
         tuple(f"https://www.quimmo.it/vendita-immobili/case?pag={n}" for n in range(1, 26)),
         r"/annunci-immobili/[a-z0-9-]+-(\d{6,})", "Quimmo — insolvency and bank sales by auction or offer",
         town=r"(?:^|\s)(?P<town>[A-ZÀ-Ú][\w'’ ]{1,30}?) \((?P<district>[A-ZÀ-Ú][\w' -]+)\)\s+-", auction=True),
    Site("arthurimmo", "FR", "https://www.arthurimmo.com",
         tuple(f"https://www.arthurimmo.com/immobilier/pays/achat/bien-{kind}/france.htm?max_price={{max}}&page={n}"
               for kind in ("appartement", "maison", "immeuble") for n in (1, 2, 3)),
         r"/annonces/achat/[^/]+/[^/]+/(\d+)\.htm", "Arthurimmo — agency homes within budget",
         town=r"/achat/[^/]+/(?P<town>[a-z-]+)-(?P<district>\d\d)\d{3}/", town_in_link=True),
    Site("immonot", "FR", "https://www.immonot.com",
         tuple(f"https://www.immonot.com/immobilier-notaire/annonces.html?transactions=VENT&prixMax={{max}}&page={n}"
               for n in range(1, 21)),
         r"/immobilier-notaire/detail/([^/]+)/achat", "Immonot — homes sold by French notaries",
         town=r"(?:Achat|interactive) - [^A-ZÀÂÇÉÈÊÎÔŒ]*(?P<town>[A-ZÀÂÇÉÈÊÎÔŒ][^\d€]+?) (?P<district>\d\d)\d{3}\b"),
    Site("immonot36h", "FR", "https://www.immonot.com",
         tuple(f"https://www.immonot.com/immobilier-vente-interactive/annonces/vente-interactive.html?page={n}" for n in (1, 2, 3)),
         r"/immobilier-vente-interactive/detail/([^/]+)/", "Immonot 36h — notaries' online sales to the best offer",
         town=r"(?:Achat|interactive) - [^A-ZÀÂÇÉÈÊÎÔŒ]*(?P<town>[A-ZÀÂÇÉÈÊÎÔŒ][^\d€]+?) (?P<district>\d\d)\d{3}\b", auction=True),
    Site("infoencheres", "FR", "https://www.info-encheres.com/",
         ("https://www.info-encheres.com/recherche.php?ord=prixa&cat=1",
          "https://www.info-encheres.com/recherche.php?1=1&cat=1&ord=prixa&snr=20",
          "https://www.info-encheres.com/recherche.php?1=1&cat=1&ord=prixa&snr=40"),
         r"/(\d+)-d-vente-encheres", "Info-Enchères — French court sales, cheapest first",
         title=r"^\S+ (.+?) [\d.]+ ?€",
         town=r"^\S+ (?P<town>[^\d€]{2,40}) (?P<district>\d\d\d?|2[AB]) ", auction=True),
    Site("encheresimmo", "FR", "https://encheresimmobilieres.fr",
         tuple(f"https://encheresimmobilieres.fr/biens-en-vente?page={n}" for n in range(1, 10)),
         r"/ventes/(\d+)-", "Enchères Immobilières — French court sales",
         town=r"(?P<town>[A-ZÀ-Ÿ][A-ZÀ-Ÿ' -]+) \((?P<district>\d\d\d?|2[AB])\)", auction=True),
    Site("immoregion", "FR", "https://www.immoregion.fr",
         tuple(f"https://www.immoregion.fr/vente/{kind}?price_max={{max}}&page={n}" for kind in ("appartement", "maison") for n in (1, 2, 3)),
         r"/vente/[^/]+/[^/]+/id-(\d+)", "Immoregion — eastern France (Metz, Nancy, Épinal)",
         town=r"/vente/[^/]+/(?P<town>[^/]+)/id-", town_in_link=True),
    Site("repimmo", "FR", "https://www.repimmo.com",
         tuple(f"https://www.repimmo.com/annonces-immobilieres-gratuites-{name}/vente-{name}-{code}/" for name, code in _REPIMMO),
         r"/petite_annonces_immobiliere/(\d+)/", "Repimmo — owners' and agents' adverts, 12 cheap departments",
         town=r"a_vendre-(?P<town>[a-z_]+)-(?P<district>\d\d)\.php", town_in_link=True),
    Site("notairebe", "BE", "https://immo.notaire.be",
         tuple(f"https://immo.notaire.be/fr/biens-a-vendre?max_price={{max}}&order_by=price:DESC&page={n}" for n in range(1, 5)),
         r"/fr/[^/]+/a-vendre/[^/]+/(\d+)", "Belgian notaries — private and public sales within budget",
         town=r"\b\d{4} (?P<town>[A-ZÀ-Ú][\w'’ -]+?)(?: \d|$| (?=[A-ZÀ-Ú]))"),
)


def _add(site: Site, parse) -> None:
    @register(site.name, site.country, description=site.about, access="public_html")
    def scrape(db, max_price: float = 50000, **_):
        return _read(db, site, max_price, parse)


for _site in NETWORKS:
    _add(_site, tecnocasa_listings)
for _site in SITES:
    _add(_site, site_listings)
