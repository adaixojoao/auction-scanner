"""Portugal: the auction houses that sell for insolvency administrators and
enforcement agents, on their own sites.

Their sales are by negociação particular, carta fechada or online auction, and
many never reach Citius or e-leilões. Every scraper here stores the sale type the
site states in raw_json.modalidade (the Listings filter "Sale method" reads it)
and one listing per lot, because lots are sold apart.

Left out on purpose: lcpremium.pt (robots.txt refuses everyone) and
avaliberica.pt and bidizi.pt (theirs refuse automated readers).
"""
from __future__ import annotations

import csv
import functools
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from common import (LOG, find_area, find_floor_area, make_listing, make_session, normalize, parse_date_dmy,
                    parse_dt, parse_price, safe_url, utcnow)
from db import upsert_listing
from sources import ScanCount, register
from sources.pt import _citius_extract_location

DELAY = 0.4                 # between requests to one site
SITE_DELAY = {"leiloversatil": 3}         # its robots.txt asks for 3 seconds
MAX_SALES = 120             # detail pages read per site and scan

NEGOCIACAO, CARTA, ONLINE, PRESENCIAL = (
    "Negociação particular", "Carta fechada", "Leilão eletrónico", "Leilão presencial")

# ─── What the sites have in common ──────────────────────────────────

_PROPERTY = re.compile(
    r"\b(?:imove(?:l|is)|predios?|moradias?|apartamentos?|frac(?:c?ao|c?oes)|casas?|terrenos?|rustic[oa]s?|"
    r"urban[oa]s?|lojas?|armaze(?:m|ns)|garage(?:m|ns)|edificios?|quintas?|herdades?|vivendas?|"
    r"andar|arrecadac(?:ao|oes)|estacionamento|pavilhao|pavilhoes|unidade industrial|t[0-6])\b")
_GOODS = re.compile(
    r"\b(?:veiculos?|viaturas?|matriculas?|automove(?:l|is)|motociclos?|reboques?|caravanas?|embarcac(?:ao|oes)|"
    r"barcos?|equipamentos?|maquinas?|mobiliario|moveis|recheio|stock|marcas?|patentes?|empilhador(?:es)?|"
    r"relogios?|pintura|quadros?|joias?|ouro|time sharing|timesharing|caixas|vinhos?|garrafas?|licencas?|"
    r"quotas? (?:no valor|de \d|social|da sociedade|representativa)|participac(?:ao|oes) social)\b")
_SHARE_OF_ESTATE = re.compile(
    r"\b(?:quinha(?:o|oes) hereditarios?|meacao|quinhoes|"
    r"direitos? (?:e acao|a(?:o)? (?:quinhao|meacao|heranca)|a heranca|na heranca|de superficie))\b")


def sale_method(text) -> str | None:
    """The site's own sale-type label as the app spells it, or None."""
    t = normalize(text)
    if "carta" in t and "fechada" in t:
        return CARTA
    if "negociac" in t or "vendas particulares" in t or "venda particular" in t or t == "oportunidade":
        return NEGOCIACAO
    if "presencial" in t:
        return PRESENCIAL
    if "eletr" in t or "electr" in t or "online" in t:
        return ONLINE
    return None


def lot_kind(title, text="") -> str | None:
    """"imovel", "direitos" (a share of an estate: not a property to live in or
    let), or None for a car, a machine, a trade mark… The title decides when it
    says; goods are often described by the warehouse they stand in."""
    head = normalize(title)
    body = normalize(text)[:500]
    if _SHARE_OF_ESTATE.search(head) or (not _PROPERTY.search(head) and _SHARE_OF_ESTATE.search(body)):
        return "direitos"
    if _GOODS.search(head) and not _PROPERTY.search(head):
        return None
    if _PROPERTY.search(head):
        # "Recheio de apartamento", "Equipamentos e armazém": led by the goods.
        goods, home = _GOODS.search(head), _PROPERTY.search(head)
        return None if goods and goods.start() < home.start() else "imovel"
    if _GOODS.search(body[:80]):
        return None
    return "imovel" if _PROPERTY.search(body[:200]) else None


def _text(el, sep: str = " ") -> str:
    return re.sub(r"\s+", " ", el.get_text(sep, strip=True)).strip() if el is not None else ""


def _iso(text) -> str | None:
    """"2026-12-09 11:00:00", "2026-12-04 pelas 15:05", "09/12/2026 17:00" → ISO."""
    text = str(text or "")
    time_of_day = re.search(r"\b(\d{1,2}):(\d{2})", text)
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    day = None
    if m:
        try:
            day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    elif parse_date_dmy(text):
        day = datetime.fromisoformat(parse_date_dmy(text))
    if day is None:
        return None
    if time_of_day and int(time_of_day.group(1)) < 24 and int(time_of_day.group(2)) < 60:
        day = day.replace(hour=int(time_of_day.group(1)), minute=int(time_of_day.group(2)))
    return day.isoformat()


_PROCESSO = re.compile(r"\b(\d{1,6}/\d{2}\.\s?\d?[A-Z]{1,6}\d?[A-Z]{2,6}(?:-[A-Z]{1,2})?)\b")


def find_processo(text) -> str | None:
    m = _PROCESSO.search(str(text or "").upper())
    return m.group(1).replace(" ", "") if m else None


_DISTRICTS = dict(enumerate((
    "Aveiro", "Beja", "Braga", "Bragança", "Castelo Branco", "Coimbra", "Évora", "Faro", "Guarda", "Leiria", "Lisboa",
    "Portalegre", "Porto", "Santarém", "Setúbal", "Viana do Castelo", "Vila Real", "Viseu"), 1))


def _plain(name) -> str:
    return re.sub(r"[\s-]+", " ", normalize(name)).strip()


@functools.lru_cache(maxsize=1)
def _concelhos() -> dict[str, tuple[str, str | None]]:
    """Every Portuguese municipality: {plain name: (name, district)}. The codes in
    data/crime.csv end in the district's and the municipality's numbers."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "crime.csv")
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if len(row) > 3 and row[0] == "PT" and row[3] == "municipality":
                out[_plain(row[2])] = (row[2], _DISTRICTS.get(int(row[1][-4:-2])))
    return out


def find_concelho(*texts) -> tuple[str | None, str | None]:
    """(municipality, district) of the first text that names one. The sites write
    "hamlet, parish, municipality", sometimes with the district last."""
    known = _concelhos()
    for text in texts:
        parts = [re.sub(r"^(?:concelho\s+)?(?:d[aeo]s?|em|n[ao])\s+", "", p) for p in
                 re.split(r"\s*[,;/()|»]\s*|\s+[-–—]\s+|\s+e distrito\b.*", _plain_keep(text)) if p]
        hits = [known[p] for p in parts if p in known]
        if hits:
            # "Ribeira de Pena, Vila Real": the last one is the district.
            town = next((h for h in reversed(hits[:-1]) if h[1] == hits[-1][0]), None) or hits[-1]
            return town
    return None, None


def _plain_keep(text) -> str:
    """Normalised, with hyphens inside names ("Proença-a-Nova") as spaces."""
    return re.sub(r"\s+", " ", re.sub(r"(?<=\w)-(?=\w)", " ", normalize(text)))


def _place(lot: dict, title: str, text: str) -> dict:
    """A municipality only when it is one of the 308: local prices and distances
    are looked up by it, and the sites often give a hamlet."""
    said_district, said, parish = _citius_extract_location(text)
    if not re.search(r"\bconcelho\b|\bfreguesia de [^,.;]+ - ", text, re.I):
        said = None
    concelho, district = find_concelho(lot.get("concelho"), said, lot.get("place"), title)
    return {"concelho": concelho, "district": district or lot.get("district") or said_district,
            "freguesia": lot.get("freguesia") or parish}


_ABROAD = re.compile(r"\((?:brasil|brazil|angola|mocambique|cabo verde|espanha|franca)\)")


def lot_listing(source: str, lot: dict) -> dict | None:
    """The row for one lot, or None when it is not property or has ended.

    lot: id, url, title, and any of text, method, base, minimum, opening, bid,
    end, processo, image, district, concelho, freguesia, place, lat, lon, extra.
    """
    title, text = (lot.get("title") or "").strip(), (lot.get("text") or "").strip()
    kind = lot_kind(title, text)
    # Portuguese estates also hold property abroad, filed under the debtor's town.
    if kind is None or _ABROAD.search(normalize(title)):
        return None
    end = parse_dt(lot.get("end"))
    if end is not None and end <= utcnow():
        return None
    # A site sometimes has the two values the wrong way round (Leiloport).
    # With neither, the opening value is the only figure the seller gives (Leiloeira do Lena).
    values = [v for v in (lot.get("base"), lot.get("minimum")) if v] or [v for v in (lot.get("opening"),) if v]
    base, minimum = (max(values), min(values)) if values else (None, None)
    processo = lot.get("processo") or find_processo(f"{title} {text}")
    place = _place(lot, title, text)
    method = lot.get("method")
    raw = {"modalidade": method, "processo": processo, "valor_abertura": lot.get("opening"),
           "morada": lot.get("place"), "lat": lot.get("lat"), "lon": lot.get("lon"),
           # A case number means a court is behind the sale: it has to happen.
           "judicial": True if processo else None, **(lot.get("extra") or {})}
    whole = f"{title}. {text}"
    intro = " · ".join(p for p in (method, f"Processo {processo}" if processo else None, lot.get("place")) if p)
    return make_listing(
        source, lot["id"], "PT",
        title=title[:200] or f"{source} #{lot['id']}",
        description=f"{intro}. {text}"[:3000] if intro else text[:3000],
        tipo=kind, area_m2=find_floor_area(whole) or find_area(whole),
        price=base, min_price=minimum, current_bid=lot.get("bid"),
        url=lot["url"], image_url=lot.get("image"), date_end=lot.get("end"), **place,
        raw_json={k: v for k, v in raw.items() if v is not None})


def _save(db, source: str, lots, max_price: float) -> int:
    saved = 0
    for lot in lots:
        row = lot_listing(source, lot)
        # The minimum is what a buyer may offer, so it decides the budget.
        if row is None or (row["min_price"] or row["price"] or 0) > max_price:
            continue
        upsert_listing(db, row)
        saved += 1
    db.commit()
    return saved


class _Site:
    """One site's session: the first page must load; a later one that does not
    makes the scan partial, so nothing unseen is taken for gone."""

    def __init__(self, source: str, base: str):
        self.source, self.base = source, base
        self.session = make_session(timeout=30)
        self.pages, self.partial = 0, False

    def get(self, path: str) -> str | None:
        url = safe_url(path, self.base + "/")
        try:
            resp = self.session.get(url)
            resp.raise_for_status()
        except Exception as e:
            if not self.pages:
                raise
            LOG.warning(f"{self.source}: {url} failed ({e})")
            self.partial = True
            return None
        self.pages += 1
        time.sleep(DELAY and SITE_DELAY.get(self.source, DELAY))
        # Two of them do not name their charset, and requests then reads UTF-8 as Latin-1.
        if "charset" not in (resp.headers.get("Content-Type") or "").lower():
            resp.encoding = "utf-8"
        return resp.text

    def details(self, paths) -> list[tuple[str, str]]:
        """(path, page) of every sale page that loads, at most MAX_SALES."""
        paths = list(dict.fromkeys(paths))
        if len(paths) > MAX_SALES:
            self.partial = True
        out = []
        for path in paths[:MAX_SALES]:
            html = self.get(path)
            if html:
                out.append((path, html))
        return out

    def count(self, saved: int) -> ScanCount:
        return ScanCount(saved, "partial" if self.partial else "full", self.pages)


# ─── Solventium, VAMGO, VLeilões, Domus Legis: the same software ────
# ?tipo=N lists the sales of one type, and the menu says which type N is.
# ?page=venda&venda=N is a sale with its lots; ?page=leilao&leilao=N one lot.

_VERTEX_TYPES = (1, 2, 5, 6, 7, 10)         # 10: announced, no dates yet


def vertex_sales(html: str) -> dict[str, dict]:
    """{sale id: {method, end, title}} of one ?tipo= page. The slider at the top
    shows other sales too: only a card that states its type counts."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, dict] = {}
    for label in soup.select(".tipo_leilao"):
        card = label
        while card is not None and not card.select_one('a[href*="venda="]'):
            card = card.parent
        link = card.select_one('a[href*="venda="]') if card is not None else None
        m = re.search(r"[?&]venda=(\d+)", link["href"]) if link else None
        if not m:
            continue
        # The link can sit in an inner box: the card is the whole <article> around it.
        article = label.find_parent("article")
        if article is not None and len(article.select(".tipo_leilao")) == 1:
            card = article
        text = _text(card)
        ends = re.search(r"\bFim:?\s*(\d{2}/\d{2}/\d{4})\D{0,4}(\d{2}:\d{2})?", text)
        if "VENDA TERMINADA" in _text(label).upper():
            continue
        heading = card.select_one(".post_title, .titulo_venda, .texto_lote")
        found.setdefault(m.group(1), {
            "method": sale_method(_text(label)),
            "end": _iso(" ".join(p for p in ends.groups() if p)) if ends else None,
            "title": _text(heading), "processo": find_processo(text),
        })
    return found


def _vertex_value(block, label: str) -> float | None:
    """"Valor Minimo 10.093,75 €" in a lot's table (label and value are separate cells)."""
    m = re.search(label + r"\s*:?\s*([\d.\s]+,\d{2})\s*€", _text(block), re.I)
    return (parse_price(m.group(1)) or None) if m else None


def _vertex_columns(block) -> dict[str, str]:
    """Leiloversátil puts a lot's labels in one table row and its values in the
    next: {"Valor Minimo": "80.000,00 €"}."""
    labels, values = block.select_one(".linha_labels"), block.select_one(".linha_values")
    if labels is None or values is None:
        return {}
    return {_text(a): _text(b) for a, b in zip(labels.find_all("td", recursive=False),
                                               values.find_all("td", recursive=False))}


def vertex_lots(html: str, base: str, sale: dict) -> list[dict]:
    """The lots of one sale page."""
    soup = BeautifulSoup(html, "html.parser")
    ended = re.search(r"terminovenda\s*=\s*new Date\((\d{9,11})\)", html)
    end = (datetime.fromtimestamp(int(ended.group(1)), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
           if ended else sale.get("end"))
    page = _text(soup)
    crumb = re.search(r"›\s*([^›]{4,40}?)\s*›", page)
    method = sale_method(crumb.group(1)) if crumb else None
    # Leiloversátil's reads "Leilão Eletrónico | Casa de rés-do-chão. https://…"
    heading = re.sub(r"^Leil[aã]o \w+ \| |\s*https?://.*$", "", sale.get("title") or "")
    point = re.search(r"Latitude:\s*(-?\d+\.\d+)\s*-\s*Longitude:\s*(-?\d+\.\d+)", page)
    lots = []
    for text_el in soup.select(".texto_lote, .descricao_venda_detalhe"):
        block = text_el.find_parent("section")
        link = block.select_one('a[href*="leilao="]') if block else None
        if not link:
            continue
        lot_id = (parse_qs(urlsplit(link["href"]).query).get("leilao") or [None])[0]
        if not lot_id or any(x["id"] == lot_id for x in lots):
            continue
        text = _text(text_el)
        if "VENDIDO" in _text(block).upper().split():
            continue
        image = block.select_one("img[src]")
        where = re.search(r"Localiza[cç][aã]o:\s*(.{3,90}?)(?:\s+Nota:|$)", text)
        columns = _vertex_columns(block)
        value = lambda label: (_vertex_value(block, label) or next(  # noqa: E731
            (parse_price(v) or None for k, v in columns.items() if re.fullmatch(label, k, re.I)), None))
        lots.append({
            "id": lot_id, "url": safe_url(link["href"], base + "/"), "text": text,
            "base": value(r"Valor (?:Base|de Venda)"), "minimum": value(r"Valor M[ií]nimo"),
            "opening": value(r"Valor (?:de )?Abertura"), "bid": value(r"Valor Actual"),
            "method": method or sale.get("method"), "end": end,
            "processo": find_processo(text) or find_processo(page[:1500]) or sale.get("processo"),
            "image": safe_url(image["src"], base + "/") if image else None,
            "place": where.group(1) if where else None,
            "extra": {"venda": sale.get("id")},
        })
    for lot in lots:
        # One lot: the sale's own heading is its title, unless that names the debtor.
        named = re.search(r"\b(?:insolv[eê]ncia|execu[cç][aã]o|processo)\b", heading, re.I)
        lot["title"] = heading[:200] if len(lots) == 1 and heading and not named else _first_words(lot["text"])
        if len(lots) == 1 and point:
            lot["lat"], lot["lon"] = float(point.group(1)), float(point.group(2))
    return lots


def _first_words(text: str, limit: int = 140) -> str:
    """A lot's description as a title: up to its first full stop or `limit`."""
    text = re.sub(r"^Lote composto por:\s*(?:\d+\s*-\s*)?", "", text or "")
    if len(text) <= limit:
        return text.rstrip(" .")
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;.") + "…"


def _scrape_vertex(db, source: str, base: str, max_price: float) -> ScanCount:
    site = _Site(source, base)
    sales: dict[str, dict] = {}
    for tipo in _VERTEX_TYPES:
        html = site.get(f"?tipo={tipo}")
        for sale_id, sale in (vertex_sales(html) if html else {}).items():
            sales.setdefault(sale_id, {**sale, "id": sale_id})
    now = utcnow()
    live = {f"?page=venda&venda={i}": s for i, s in sales.items()
            if not (parse_dt(s["end"]) and parse_dt(s["end"]) <= now)}
    saved = 0
    for path, html in site.details(live):
        saved += _save(db, source, vertex_lots(html, base, live[path]), max_price)
    return site.count(saved)


@register("solventium", "PT")
def scrape_solventium(db, max_price: float = 100000, **_):
    """solventium.pt — insolvency sales (negociação particular, carta fechada, online)."""
    return _scrape_vertex(db, "solventium", "https://www.solventium.pt", max_price)


@register("vamgo", "PT")
def scrape_vamgo(db, max_price: float = 100000, **_):
    """vamgo.pt — enforcement and insolvency sales, mostly negociação particular."""
    return _scrape_vertex(db, "vamgo", "https://www.vamgo.pt", max_price)


@register("vleiloes", "PT")
def scrape_vleiloes(db, max_price: float = 100000, **_):
    """vleiloes.com — insolvency sales in the north."""
    return _scrape_vertex(db, "vleiloes", "https://www.vleiloes.com", max_price)


@register("domuslegis", "PT")
def scrape_domuslegis(db, max_price: float = 100000, **_):
    """domuslegis.pt — insolvency sales around Porto."""
    return _scrape_vertex(db, "domuslegis", "https://www.domuslegis.pt", max_price)


# ─── Exclusivagora: a newer face on the same software ───────────────

EXCLUSIVAGORA = "https://www.exclusivagora.com"


def exclusivagora_sales(html: str) -> list[dict]:
    sales = []
    for block in BeautifulSoup(html, "html.parser").select(".listings-info-block"):
        link = block.select_one('a[href*="venda="]')
        m = re.search(r"[?&]venda=(\d+)", link["href"]) if link else None
        if not m:
            continue
        card = block.find_parent(class_="list-grid-option")
        ends = re.search(r"Termina:\s*(\d{2}/\d{2}/\d{4}(?:\s+\d{2}:\d{2})?)", _text(card))
        sales.append({"id": m.group(1), "href": link["href"], "title": _text(block.select_one("h2")),
                      "method": sale_method(_text(block.select_one("h4"))), "place": _text(block.select_one("h5")),
                      "text": _text(block.select_one("p")), "end": _iso(ends.group(1)) if ends else None})
    return sales


def exclusivagora_lot(html: str, sale: dict) -> dict:
    """One sale from its page. With several lots the values would be the first
    one's, so none is kept (the page has one "Nº Verba" per lot)."""
    page = _text(BeautifulSoup(html, "html.parser"))
    several = len(re.findall(r"N[ºo°]\s*Verba", page)) > 1
    point = re.search(r"Latitude:\s*(-?\d+\.\d+)\s*-\s*Longitude:\s*(-?\d+\.\d+)", page)
    text = re.search(r"\bDescri[cç][aã]o\s+(.+?)(?:\s+Download Documentos|\s+Localiza[cç][aã]o\b|$)", page)
    return {**{k: sale[k] for k in ("id", "title", "method", "end")},
            "url": safe_url(sale["href"], EXCLUSIVAGORA + "/"), "place": sale["place"] or None,
            "text": text.group(1) if text else sale["text"],
            "base": None if several else _vertex_value_text(page, r"Valor Base"),
            "minimum": None if several else _vertex_value_text(page, r"Valor M[ií]nimo"),
            "opening": None if several else _vertex_value_text(page, r"Valor Abertura"),
            "bid": None if several else _vertex_value_text(page, r"Valor Atual"),
            "lat": float(point.group(1)) if point else None, "lon": float(point.group(2)) if point else None,
            "extra": {"several_lots": True} if several else {}}


def _vertex_value_text(page: str, label: str) -> float | None:
    m = re.search(label + r"\s*:?\s*([\d.\s]+,\d{2})\s*€", page, re.I)
    return (parse_price(m.group(1)) or None) if m else None


@register("exclusivagora", "PT")
def scrape_exclusivagora(db, max_price: float = 100000, **_):
    """exclusivagora.com — insolvency sales, mostly in the north."""
    site = _Site("exclusivagora", EXCLUSIVAGORA)
    sales = [s for s in exclusivagora_sales(site.get("?page=vendas")) if lot_kind(s["title"], s["text"])]
    by_path = {s["href"]: s for s in sales}
    lots = [exclusivagora_lot(html, by_path[path]) for path, html in site.details(by_path)]
    return site.count(_save(db, "exclusivagora", lots, max_price))


# ─── Leiloeira do Lena ──────────────────────────────────────────────
# /lista_leiloes/ answers with the next dozen sales each time the same visitor
# asks, then with "." when there are no more.

LENA = "https://www.leiloeiradolena.com"


def lena_sales(html: str) -> list[dict]:
    sales = []
    for item in BeautifulSoup(html, "html.parser").select(".item[id^=ref]"):
        link = item.select_one("a[href]")
        if not link or not item["id"][3:].isdigit():
            continue
        spans = [_text(s) for s in item.select(".local span")]
        district, _, concelho = (spans[0] if spans else "").partition("»")
        sales.append({
            "id": item["id"][3:], "href": link["href"], "title": _text(item.select_one(".titulo")),
            "method": sale_method(_text(item.select_one(".tipo"))),
            "processo": find_processo(_text(item.select_one(".ref"))),
            "district": district.strip() or None, "concelho": concelho.strip() or None,
            "place": spans[1] if len(spans) > 1 else None,
            "end": _iso(_text(item.select_one(".dataFim"))),
            "suspended": "suspenso" in (item.get("class") or []),
        })
    return sales


def lena_lots(html: str, sale: dict) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    blocks = soup.select(".box_leilao_info.lote")
    intro = " ".join(_text(e) for e in soup.select(".boxSuspenso, .boxTexto"))
    image = soup.select_one('img[src^="mypic/"]')
    lots = []
    for block in blocks:
        values = {}
        for cell in block.select(".itemOP"):
            label = _text(cell.select_one("span"))
            values[normalize(label).rstrip(":")] = _text(cell)[len(label):].strip()
        number = values.get("lote") or "1"
        state = normalize(values.get("estado"))
        if "vendid" in state or "anulad" in state:
            continue
        body = _text(block.select_one(".boxInfo .descricao")) or intro
        lots.append({**{k: sale[k] for k in ("method", "processo", "district", "concelho", "place", "end")},
                     "id": sale["id"] if len(blocks) == 1 else f"{sale['id']}-{number}",
                     "url": safe_url(sale["href"], LENA + "/"),
                     "title": sale["title"] if len(blocks) == 1 else f"{sale['title']} — lote {number}",
                     "text": body, "minimum": parse_price(values.get("valor minimo")) or None,
                     "opening": parse_price(values.get("valor abertura")) or None,
                     "image": safe_url(image["src"], LENA + "/") if image else None,
                     "extra": {"estado": values.get("estado")} if values.get("estado") else {}})
    return lots


@register("leiloeiradolena", "PT")
def scrape_leiloeiradolena(db, max_price: float = 100000, **_):
    """leiloeiradolena.com — insolvency and inheritance sales around Leiria."""
    site = _Site("leiloeiradolena", LENA)
    sales: dict[str, dict] = {}
    for _page in range(15):
        html = site.get("lista_leiloes/")
        new = [s for s in lena_sales(html or "") if s["id"] not in sales]
        if not new:
            break
        sales.update({s["id"]: s for s in new})
    else:
        site.partial = True
    wanted = {s["href"]: s for s in sales.values() if lot_kind(s["title"]) or not _GOODS.search(normalize(s["title"]))}
    saved = 0
    for path, html in site.details(wanted):
        saved += _save(db, "leiloeiradolena", lena_lots(html, wanted[path]), max_price)
    return site.count(saved)


# ─── Vias & Rumos ───────────────────────────────────────────────────

VIASERUMOS = "https://viaserumos.pt"


def viaserumos_sales(html: str) -> list[dict]:
    """The sales on now (/vendas/), from their cards."""
    sales: dict[str, dict] = {}
    for link in BeautifulSoup(html, "html.parser").select('a[href*="/venda/"]'):
        m = re.search(r"/venda/(\d+)", link["href"])
        if not m:
            continue
        clock = link.select_one("[data-bricks-countdown-options]")
        when = re.search(r'"date":"([^"]+)"', clock["data-bricks-countdown-options"]) if clock else None
        foot = [_text(e) for e in link.select(".lote_n_leiloes_terminar")]
        sales.setdefault(m.group(1), {
            "id": m.group(1), "url": link["href"],
            "goods": _text(link.select_one(".titulo4")) or _text(link),
            "method": next((sale_method(t) for t in foot if sale_method(t)), None),
            "end": _iso(when.group(1)) if when else None})
    return list(sales.values())


def viaserumos_lots(html: str, sale: dict) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    page = _text(soup)
    ends = re.search(r"Data de fim\s+(\d{2}/\d{2}/\d{4} \d{2}:\d{2})", page)
    processo = re.search(r"N[ºo°] Processo:?\s*(\S+)", page)
    lots = []
    for link in soup.select('a.bloco_verbas[href*="/verba/"]'):
        m = re.search(r"/verba/(\d+)", link["href"])
        values = {}
        for pair in link.select(".bloco_valores_verbas_internos"):
            label = pair.select_one(".titulo_termina_em")
            if label:
                values[normalize(_text(label))] = _text(pair.select_one(".verbas_topicos"))
        if not m or (values.get("tipo") and normalize(values["tipo"]) not in ("imoveis", "direitos")):
            continue
        place = _text(link.select_one(".localizacao_verba"))
        image = link.select_one("img[src^=http]")
        lots.append({
            "id": m.group(1), "url": link["href"], "title": _text(link.select_one(".titulo_bloco_verba")),
            "text": _text(link.select_one(".body1")), "method": sale.get("method"),
            "base": parse_price(values.get("valor base")) or None,
            "minimum": parse_price(values.get("valor minimo")) or None,
            "bid": parse_price(values.get("valor atual")) or None,
            "processo": find_processo(processo.group(1)) if processo else None,
            # "Casal das Queimadas, Aldeia Gavinha, Alenquer": the municipality is last.
            "place": place or None,
            "end": _iso(ends.group(1)) if ends else sale.get("end"),
            "image": image["src"] if image else None, "extra": {"venda": sale["id"]}})
    return lots


@register("viaserumos", "PT")
def scrape_viaserumos(db, max_price: float = 100000, **_):
    """viaserumos.pt — insolvency sales, mostly in the centre."""
    site = _Site("viaserumos", VIASERUMOS)
    sales = {s["url"]: s for s in viaserumos_sales(site.get("vendas/"))}
    saved = 0
    for path, html in site.details(sales):
        saved += _save(db, "viaserumos", viaserumos_lots(html, sales[path]), max_price)
    return site.count(saved)


# ─── OneFix ─────────────────────────────────────────────────────────

ONEFIX = "https://www.onefix-leiloeiros.pt"
ONEFIX_LISTS = ("tipo_verbas/1/Imoveis", "modalidade_verbas/1/Carta_Fechada",
                "modalidade_verbas/3/Negociacao_Particular")


def onefix_lots(html: str) -> list[dict]:
    """The lots of a list page that are still on sale."""
    lots = {}
    for card in BeautifulSoup(html, "html.parser").select(".property_grid"):
        link = card.select_one('a[href^="/verba/"]')
        m = re.match(r"/verba/(\d+)", link["href"]) if link else None
        if not m or "TERMINADO" in _text(card.select_one(".sale_amount")).upper():
            continue
        image = card.select_one("img[src]")
        lots.setdefault(m.group(1), {
            "id": m.group(1), "href": link["href"], "title": _text(card.select_one(".property-title")),
            "place": _text(card.select_one(".property-text > span")) or None,
            "image": safe_url(image["src"], ONEFIX + "/") if image else None})
    return list(lots.values())


def onefix_detail(html: str, lot: dict) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    values = {}
    for label in soup.select("li > b"):
        value = label.parent.find_next_sibling("li")
        if value is not None:
            values.setdefault(normalize(_text(label)).rstrip(" :"), _text(value))
    page = _text(soup)
    text = re.search(r"Verba n[ºo°]\s*\S+\s+(.+?)\s+(?:Tipo\s+\w|Insolvente:|Processo:)", page)
    point = re.search(r"GPS:\s*(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", page)
    address = re.search(r"Morada:\s*(.+?)\s+GPS:", page)
    # "Izeda, Bragança": the parish, then the municipality.
    parish = (lot.get("place") or "").rpartition(",")[0]
    return {**lot, "url": safe_url(lot["href"], ONEFIX + "/"),
            "text": text.group(1) if text else "", "method": sale_method(values.get("modalidade de venda")),
            "base": parse_price(values.get("valor base")) or None,
            "minimum": parse_price(values.get("valor minimo de venda")) or None,
            "opening": parse_price(values.get("valor de abertura")) or None,
            "end": _iso(values.get("termina em")), "processo": find_processo(page),
            "concelho": lot.get("place"), "freguesia": parish.strip() or None,
            "place": address.group(1) if address else lot.get("place"),
            "lat": float(point.group(1)) if point else None, "lon": float(point.group(2)) if point else None}


@register("onefix", "PT")
def scrape_onefix(db, max_price: float = 100000, **_):
    """onefix-leiloeiros.pt — insolvency sales across the country."""
    site = _Site("onefix", ONEFIX)
    lots = {}
    for path in ONEFIX_LISTS:
        for lot in onefix_lots(site.get(path) or ""):
            if lot_kind(lot["title"]):
                lots.setdefault(lot["href"], lot)
    found = [onefix_detail(html, lots[path]) for path, html in site.details(lots)]
    return site.count(_save(db, "onefix", found, max_price))


# ─── Leiloport ──────────────────────────────────────────────────────
# Its private sales say offers under the advertised value are taken to the
# parties. Their end dates are placeholders years ahead.

LEILOPORT = "https://leiloport.pt"
LEILOPORT_TYPES = (("particular", NEGOCIACAO), ("cartafechada", CARTA), ("online", ONLINE))


def leiloport_cards(html: str) -> tuple[list[dict], int]:
    """(cards, number of pages) of one sale type's list."""
    soup = BeautifulSoup(html, "html.parser")
    cards = []
    for card in soup.select("#lp_cards_wrapper .card"):
        tick = card.select_one("input[id^=card]")
        link = card.select_one('.lp_view_detail a[href*="/product/"]')
        if not tick or not link or not tick["id"][4:].isdigit() or _text(card).startswith("Encerrado"):
            continue
        front = card.select_one(".front")
        image = re.search(r"url\(['\"]?([^'\")]+)", front.get("style") or "") if front else None
        cards.append({"id": tick["id"][4:], "url": safe_url(link["href"], LEILOPORT + "/"),
                      "title": _text(card.select_one("h2")), "text": _text(card.select_one(".description")),
                      "image": safe_url(image.group(1), LEILOPORT + "/") if image else None})
    pages = [int(n) for a in soup.select('a[href*="/carteira/page/"]')
             for n in re.findall(r"/page/(\d+)/", a["href"])]
    return cards, max(pages, default=1)


def leiloport_lot(html: str, card: dict, method: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    values = {}
    for row in soup.select(".lp_product_left_info"):
        field = row.select_one("input[value]")
        values[normalize(_text(row.select_one("label")))] = field["value"] if field else None
    body = soup.select_one("#tab-description")
    if body and body.select_one("h2"):
        body.select_one("h2").decompose()
    text = re.sub(r"\s*(?:Apresente a sua|Fa[cç]a a sua)\s+proposta\s*!*", "", _text(body) or card["text"], flags=re.I)
    ends = re.search(r"Leil[aã]o termina em:\s*(\d{1,2}/\d{1,2}/\d{4})(?:\s+(\d{1,2}:\d{2}))?", _text(soup))
    end = None
    if ends:
        day, month, year = (int(p) for p in ends.group(1).split("/"))
        end = _iso(f"{day:02d}/{month:02d}/{year} {ends.group(2) or ''}")
        if parse_dt(end) and parse_dt(end) > utcnow() + timedelta(days=730):
            end = None                   # "1/5/2032": no deadline
    where = re.search(r"(?:Localizado|sito) em ([^.]+?)(?:\.|\s+[AÁ]rea\b|$)", text)
    return {**card, "text": text, "method": method, "end": end, "place": where.group(1) if where else None,
            "base": parse_price(values.get("valor base de venda")) or None,
            "minimum": parse_price(values.get("valor minimo de venda")) or None,
            "processo": find_processo(_text(soup.select_one("#leilo_info_execucao"))),
            "extra": {"offers_below_minimum": True} if method == NEGOCIACAO else {}}


@register("leiloport", "PT")
def scrape_leiloport(db, max_price: float = 100000, **_):
    """leiloport.pt — court-ordered private sales that take offers under the asking value."""
    site = _Site("leiloport", LEILOPORT)
    cards: dict[str, tuple[dict, str]] = {}
    for tipo, method in LEILOPORT_TYPES:
        page, last = 1, 1
        while page <= min(last, 20):
            html = site.get(f"carteira/{f'page/{page}/' if page > 1 else ''}?tipo={tipo}")
            found, pages = leiloport_cards(html or "")
            last = max(last, pages)
            for card in found:
                if lot_kind(card["title"], card["text"]):
                    cards.setdefault(card["url"], (card, method))
            page += 1
    lots = [leiloport_lot(html, *cards[path]) for path, html in site.details(cards)]
    return site.count(_save(db, "leiloport", lots, max_price))


# ─── Maximovalor ────────────────────────────────────────────────────

MAXIMOVALOR = "https://www.maximovalor.pt"
MAXIMOVALOR_LISTS = (("negociacao-particular", NEGOCIACAO), ("carta-fechada", CARTA),
                     ("leiloes-eletronicos", ONLINE), ("leiloes-presenciais", PRESENCIAL))
_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"), 1)}


def maximovalor_cards(html: str) -> tuple[list[dict], int]:
    soup = BeautifulSoup(html, "html.parser")
    cards = []
    for link in soup.select(".auctions a.item[href]"):
        thumb = link.select_one(".thumbnail")
        # …/assets/modulos/leiloes-eletronicos/1103/01.jpg: the sale's own number.
        m = re.search(r"/modulos/([\w-]+)/(\d+)/[^'\")]*", (thumb.get("style") or "") if thumb else "")
        if not m:
            continue
        image = re.search(r"url\(['\"]?([^'\")]+)", thumb["style"])
        cards.append({"id": f"{'e' if m.group(1) == 'leiloes-eletronicos' else 'l'}{m.group(2)}",
                      "url": safe_url(link["href"], MAXIMOVALOR + "/"), "title": _text(link.select_one(".title")),
                      "image": safe_url(image.group(1)) if image else None})
    pages = [int(n) for a in soup.select(".paginacao a[href]") for n in re.findall(r"/(\d+)(?:\?|$)", a["href"])]
    return cards, max(pages, default=1)


def maximovalor_lot(html: str, card: dict, method: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    values = {}
    for field in soup.select(".field"):
        label = field.select_one("label")
        if label:
            values.setdefault(normalize(_text(label)), _text(field.select_one(".value")))
    page = _text(soup)
    text = re.search(r"\bDescri[cç][aã]o\s+(.+?)\s+(?:Documentos|Condi[cç][oõ]es Gerais de Venda|Licita[cç][oõ]es)\b",
                     page)
    ends = re.search(r"Termina em .{0,20}\((\d{1,2}) (\w+) (\d{4}) às (\d{2}:\d{2})", page)
    end = None
    if ends and ends.group(2).lower() in _MONTHS:
        end = _iso(f"{ends.group(3)}-{_MONTHS[ends.group(2).lower()]:02d}-{int(ends.group(1)):02d} {ends.group(4)}")

    def amount(label):
        m = re.search(label + r":\s*(\d[\d .]*(?:,\d{2})?)\s*€", page, re.I)
        return (parse_price(m.group(1)) or None) if m else None

    description = text.group(1) if text else ""
    # Some sales are headed by the debtor's name only.
    title = card["title"] if _PROPERTY.search(normalize(card["title"])) else _first_words(description) or card["title"]
    return {**card, "title": title, "method": method, "text": description, "end": end,
            "district": values.get("distrito") or None, "concelho": values.get("concelho") or None,
            "freguesia": values.get("freguesia") or None,
            "base": amount(r"Valor (?:de sa[ií]da|base)"), "minimum": amount(r"Valor m[ií]nimo"),
            "opening": amount(r"Valor de abertura"), "bid": amount(r"[ÚU]ltima licita[cç][aã]o")}


@register("maximovalor", "PT")
def scrape_maximovalor(db, max_price: float = 100000, **_):
    """maximovalor.pt — insolvency sales, mostly around Porto."""
    site = _Site("maximovalor", MAXIMOVALOR)
    cards: dict[str, tuple[dict, str]] = {}
    for path, method in MAXIMOVALOR_LISTS:
        page, last = 1, 1
        while page <= min(last, 20):
            html = site.get(f"{path}{f'/{page}' if page > 1 else ''}?categoria=2")     # 2: Bens Imóveis
            found, pages = maximovalor_cards(html or "")
            last = max(last, pages)
            for card in found:
                cards.setdefault(card["url"], (card, method))
            page += 1
    lots = [maximovalor_lot(html, *cards[path]) for path, html in site.details(cards)]
    return site.count(_save(db, "maximovalor", lots, max_price))


# ─── Leiloversátil: the same software as Solventium ─────────────────

@register("leiloversatil", "PT")
def scrape_leiloversatil(db, max_price: float = 100000, **_):
    """leiloversatil.pt — insolvency sales, mostly online auctions."""
    return _scrape_vertex(db, "leiloversatil", "https://www.leiloversatil.pt", max_price)


# ─── INLEX ──────────────────────────────────────────────────────────
# OneFix's addresses with another template. Its undated lots are private sales
# kept on the site for years ("Data Início 22 Agosto, 2023", Dec 2026).

INLEX = "https://www.inlexleiloeira.pt"
INLEX_LISTS = ("tipo_verbas/1/Imoveis", "modalidade_verbas/1/Carta_Fechada")
FIRST_YEAR = 2023             # an undated lot put up before this is taken for a forgotten one
_LONG_DATE = re.compile(r"(\d{1,2})\s+(?:de\s+)?([A-Za-zç]+),?\s+(?:de\s+)?(\d{4})")
_PT_MONTHS = {m: i for i, m in enumerate(("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto",
                                          "setembro", "outubro", "novembro", "dezembro"), 1)}


def _long_date(text) -> str | None:
    """"15:00 - 14 Janeiro, 2027" or "11 de dezembro de 2026" as an ISO date-time."""
    m = _LONG_DATE.search(str(text or ""))
    month = _PT_MONTHS.get(normalize(m.group(2))) if m else None
    if not month:
        return None
    return _iso(f"{int(m.group(1)):02d}/{month:02d}/{m.group(3)}" + "".join(
        f" {t}" for t in re.findall(r"\b\d{1,2}:\d{2}\b", str(text))[:1]))


def inlex_lots(html: str) -> list[dict]:
    """The lots of a list page that are still on sale."""
    lots = {}
    for card in BeautifulSoup(html, "html.parser").select(".project-single"):
        link = card.select_one('h3 a[href^="/verba/"]')
        m = re.match(r"/verba/(\d+)", link["href"]) if link else None
        if not m or "TERMINAD" in _text(card.select_one(".homes")).upper():
            continue
        image = card.select_one("img[src]")
        lots.setdefault(m.group(1), {
            "id": m.group(1), "href": link["href"], "title": _text(link),
            "place": _text(card.select_one(".homes-address")) or None,
            "method": sale_method(_text(card.select_one(".c-verba-individual-label"))),
            "image": safe_url(image["src"], INLEX + "/") if image else None})
    return list(lots.values())


def inlex_detail(html: str, lot: dict) -> dict | None:
    """The lot with its page's figures; None for one put up before FIRST_YEAR
    with no end date."""
    # The other lots it suggests carry their own sale type and countdown.
    page = _text(BeautifulSoup(html, "html.parser")).split("Outras Verbas")[0]
    start = _long_date((re.search(r"Data In[ií]cio\s+(.{5,40})", page) or [None, ""])[1])
    end = _long_date((re.search(r"Data (?:de )?(?:Fim|T[eé]rmino)\s+(.{5,40})", page) or [None, ""])[1])
    if not end and start and int(start[:4]) < FIRST_YEAR:
        return None
    text = re.search(r"Informa[cç][aã]o Geral\s+(.+?)\s+Partilhar\b", page)
    method = re.search(r"(Leil[aã]o Eletr[oó]nico|Carta Fechada|Negocia[cç][aã]o)\s+(?:Faltam|Datas|Brevemente|Visitas)\b", page)
    point = re.search(r"GPS:\s*(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", page)
    address = re.search(r"Morada:\s*(.+?)\s+GPS:", page)
    value = lambda label: (parse_price((re.search(label + r"\s+([\d .]+,\d{2})\s*€", page) or [None, ""])[1]) or None)  # noqa: E731
    return {**lot, "url": safe_url(lot["href"], INLEX + "/"), "text": text.group(1) if text else "",
            "method": lot.get("method") or (sale_method(method.group(1)) if method else None),
            "base": value("Valor Base"), "minimum": value("Valor M[ií]nimo(?: (?:de )?Venda)?"),
            "opening": value("Valor (?:de )?Abertura"), "end": end, "processo": find_processo(page),
            "concelho": lot.get("place"), "freguesia": (lot.get("place") or "").rpartition(",")[0].strip() or None,
            "place": address.group(1) if address else lot.get("place"),
            "lat": float(point.group(1)) if point else None, "lon": float(point.group(2)) if point else None}


@register("inlex", "PT")
def scrape_inlex(db, max_price: float = 100000, **_):
    """inlexleiloeira.pt — insolvency sales around Leiria, mostly private negotiation."""
    site = _Site("inlex", INLEX)
    lots = {}
    for path in INLEX_LISTS:
        for lot in inlex_lots(site.get(path) or ""):
            if lot_kind(lot["title"]):
                lots.setdefault(lot["href"], lot)
    found = [inlex_detail(html, lots[path]) for path, html in site.details(lots)]
    return site.count(_save(db, "inlex", [lot for lot in found if lot], max_price))


# ─── LeilOn, Leilosil, C. Paraíso: the same software ────────────────
# /pt/auction/list has the running sales. LeilOn lists the lots themselves; the
# other two list sales, whose pages hold the lots. The dates and figures are
# filled in by the page's own call to auction/get-list-info.

_WHEELT_PAGES = 10


def wheelt_sales(html: str) -> list[dict]:
    """The sales a list page shows that have not ended: {href, end, method}."""
    sales = {}
    for dated in BeautifulSoup(html, "html.parser").select("li .date-count"):
        card = dated.find_parent("li")
        link = card.select_one(".title a[href], h2 a[href]")
        if link is None or "lot" in (card.get("class") or []) or "Terminou" in _text(dated):
            continue
        kind = card.select_one(".lot-auction-type-container img[title]")
        sales.setdefault(link["href"], {"href": link["href"], "method": sale_method(kind["title"]) if kind else None})
    return list(sales.values())


def wheelt_lots(html: str, base: str, sale: dict | None = None) -> list[dict]:
    """The lots on a page, without the figures (wheelt_figures adds them)."""
    soup = BeautifulSoup(html, "html.parser")
    stated = None
    if sale is not None:
        # "Carta Fechada Começa a 10/11/2026 - 14:00 | Termina a …"; the menu names every type.
        m = re.search(r"(Leil[aã]o \w+|Negocia[cç][aã]o Particular|Carta Fechada)\s+(?:Come[cç]a|Termina|Come[cç]ou) a", _text(soup))
        stated = sale_method(m.group(1)) if m else None
    lots = []
    for card in soup.select("li.lot[data-lot-id]"):
        link = card.select_one("h2 a[href]")
        if link is None or card.select_one(".terminated"):
            continue
        image = card.select_one("img[src*='/lots/']")
        text = _text(card.select_one(".description"))
        lots.append({
            "id": card["data-lot-id"], "url": safe_url(link["href"], base + "/"), "title": _text(link), "text": text,
            "method": sale_method(_text(card.select_one(".type"))) or stated or (sale or {}).get("method"),
            "district": _text(card.select_one(".district")) or None,
            "image": safe_url(image["src"], base + "/") if image else None, "processo": find_processo(text)})
    single = soup.select_one(".lot-view .description")
    ids = set(re.findall(r'id="lot_(\d+)"', html))
    if not lots and single is not None and len(ids) == 1:
        # A sale with one lot opens on the lot itself.
        title = next((t for t in map(_text, soup.select("h1:not(.logo):not(.page-title)")) if t), "")
        image, text = soup.select_one("img[src*='/lots/']"), _text(single)
        details = _text(soup.select_one(".lot-details"))
        where = re.search(r"Concelho:\s*(.+?)(?:\s+\w+:|$)", details)
        lots.append({"id": ids.pop(), "url": safe_url((sale or {}).get("href") or "", base + "/"), "title": title,
                     "text": text, "method": stated or (sale or {}).get("method"), "processo": find_processo(text),
                     "concelho": where.group(1) if where else None,
                     "image": safe_url(image["src"], base + "/") if image else None})
    return lots


def wheelt_figures(lot: dict, info: dict) -> dict | None:
    """The lot with its dates and amounts, or None when it is closed.

    complete_amount is the base value, reserve_amount the minimum and
    base_amount the opening bid; C. Paraíso only gives the last."""
    if info.get("status") not in ("open", "pending"):
        return None

    def amount(key):
        try:
            return float(info.get(key) or 0) or None
        except (TypeError, ValueError):
            return None
    return {**lot, "base": amount("complete_amount"), "minimum": amount("reserve_amount"),
            "opening": amount("base_amount"), "bid": amount("licitation_amount"),
            "end": str(info.get("end_at") or "").replace(" ", "T") or None}


def _scrape_wheelt(db, source: str, base: str, max_price: float) -> ScanCount:
    site = _Site(source, base)
    lots: dict[str, dict] = {}
    sales: dict[str, dict] = {}
    for page in range(1, _WHEELT_PAGES + 1):
        html = site.get(f"pt/auction/list?page={page}")
        if not html:
            break
        for lot in wheelt_lots(html, base):
            lots.setdefault(lot["id"], lot)
        for sale in wheelt_sales(html):
            sales.setdefault(sale["href"], sale)
        if f"page={page + 1}" not in html:
            break
    for href, html in site.details(sales):
        for lot in wheelt_lots(html, base, sales[href]):
            lots.setdefault(lot["id"], lot)
    wanted = {i: lot for i, lot in lots.items() if lot_kind(lot["title"], lot["text"])}
    if not wanted:
        return site.count(0)
    resp = site.session.post(f"{base}/pt/auction/get-list-info", data={"lot_ids[]": list(wanted)},
                             headers={"X-Requested-With": "XMLHttpRequest"})
    resp.raise_for_status()
    info = resp.json().get("lots") or {}
    found = [wheelt_figures(lot, info[i]) for i, lot in wanted.items() if i in info]
    if len(info) < len(wanted):
        site.partial = True
    return site.count(_save(db, source, [lot for lot in found if lot], max_price))


@register("leilon", "PT")
def scrape_leilon(db, max_price: float = 100000, **_):
    """leilon.pt — insolvency sales in the north and centre."""
    return _scrape_wheelt(db, "leilon", "https://www.leilon.pt", max_price)


@register("leilosil", "PT")
def scrape_leilosil(db, max_price: float = 100000, **_):
    """leilosil.pt — insolvency sales in the north."""
    return _scrape_wheelt(db, "leilosil", "https://www.leilosil.pt", max_price)


@register("cparaiso", "PT")
def scrape_cparaiso(db, max_price: float = 100000, **_):
    """cparaiso.pt — insolvency sales, Lisbon."""
    return _scrape_wheelt(db, "cparaiso", "https://cparaiso.pt", max_price)


# ─── Justavenda ─────────────────────────────────────────────────────
# One page with every sale, the ended ones too.

JUSTAVENDA = "https://www.justavenda.pt"


def justavenda_lots(html: str) -> list[dict]:
    lots = []
    for card in BeautifulSoup(html, "html.parser").select('div[id^="auction-"]'):
        page = _text(card)
        if "terminado" in _text(card.select_one(".status-label")).lower():
            continue
        # The figures sit in labelled boxes; the long form below repeats some.
        ends = re.search(r"Fim da venda\s+(\d{2}/\d{2}/\d{4})\s+(\d{2}:\d{2})", page)
        base = re.search(r"Valor Base\s*:?\s*([\d.]+,\d{2})\s*€", page)
        bid = re.search(r"[UÚ]ltima oferta:\s*([\d.]+,\d{2})\s*€", page)
        text = re.search(r"Descri[cç][aã]o\s+(.+?)\s+WC\b", page)
        point = re.search(r"GPS:\s*(-?\d+\.\d+)\s*,?\s+(-?\d+\.\d+)", page)
        label = lambda name, then: (re.search(name + r":\s*(.+?)\s+" + then + ":", page) or [None, None])[1]  # noqa: E731
        image = card.select_one("img[src]")
        base_value = parse_price(base.group(1)) if base else None
        offer = parse_price(bid.group(1)) if bid else None
        lots.append({
            "id": card["id"].removeprefix("auction-"), "url": f"{JUSTAVENDA}/vendas/#{card['id']}",
            "title": _text(card.select_one(".item-description")), "text": text.group(1) if text else "",
            "method": sale_method(_text(card.select_one("span.uppercase"))), "base": base_value or None,
            # It shows the base value as the "last offer" until somebody bids.
            "bid": offer if offer and offer != base_value else None,
            "end": _iso(" ".join(ends.groups())) if ends else None, "processo": find_processo(page),
            "district": label("Distrito", "Concelho"), "concelho": label("Concelho", "Freguesia"),
            "freguesia": label("Freguesia", "GPS"), "place": label("Morada", "Distrito"),
            "lat": float(point.group(1)) if point else None, "lon": float(point.group(2)) if point else None,
            "image": safe_url(image["src"], JUSTAVENDA + "/") if image else None})
    return lots


@register("justavenda", "PT")
def scrape_justavenda(db, max_price: float = 100000, **_):
    """justavenda.pt — insolvency and enforcement sales, Lisbon and the west."""
    site = _Site("justavenda", JUSTAVENDA)
    return site.count(_save(db, "justavenda", justavenda_lots(site.get("vendas/") or ""), max_price))


SELLERS = ("solventium", "vamgo", "vleiloes", "domuslegis", "exclusivagora", "leiloeiradolena",
           "viaserumos", "onefix", "leiloport", "maximovalor",
           "leiloversatil", "inlex", "leilon", "leilosil", "cparaiso", "justavenda")
