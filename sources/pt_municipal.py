"""Portugal: town halls that sell their own property by hasta pública.

The bid is usually a sealed offer (proposta em carta fechada) handed in at the
town hall, followed by open bidding among those who sent one. Each town has a
page of its own making, with the price and the conditions in linked PDFs, so one
reader works from the words: a heading or link that announces the *sale* of
property, the dates near it, and the conditions document.

Only a sale with a deadline still to come is kept. These pages hold years of
finished sales, and nothing on them says which ones are over.

Seen returning sales: Figueira da Foz (Dec 2026). The other towns' pages load
but had no property on sale that month, so their sales are unconfirmed.

Left out: Lisboa (refuses automated readers), Porto and Amadora (the list is
drawn by JavaScript), and the lots of industrial estates, which are sold on the
condition of building a factory.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

from bs4 import BeautifulSoup

from common import LOG, normalize, parse_dt, parse_price, safe_url, utcnow
from sources import ScanCount, register
from sources.pt_sellers import _PT_MONTHS, _Site, _save, _text, CARTA, lot_kind

# (municipality, district, site, page with the sales under way)
TOWNS = (
    ("Figueira da Foz", "Coimbra", "https://www.cm-figfoz.pt", "/pages/728"),
    ("Leiria", "Leiria", "https://www.cm-leiria.pt",
     "/apoio-ao-municipe/imoveis-municipais-procedimentos/hastas-publicas?folders_list_161_folder_id=5263"),
    ("Coimbra", "Coimbra", "https://www.cm-coimbra.pt", "/areas/transparencia/hastas-publicas"),
    ("Aveiro", "Aveiro", "https://www.cm-aveiro.pt", "/servicos/hastas-publicas"),
    ("Ílhavo", "Aveiro", "https://www.cm-ilhavo.pt",
     "/municipio/camara-municipal/documentacao/hastas-publicas?folders_list_253_folder_id=1115"),
    ("Vila Nova de Gaia", "Porto", "https://www.cm-gaia.pt",
     "/pt/negocios/patrimonio-alienacoes-e-hastas-publicas/alienacoes-e-hastas-publicas/a-decorrer/"),
    ("Viseu", "Viseu", "https://www.cm-viseu.pt",
     "/pt/municipio/hasta-publica-oferta-publica-de-aquisicao/hasta-publica/"),
    ("Barreiro", "Setúbal", "https://www.cm-barreiro.pt", "/participar/hastas-publicas/em-vigor/"),
    ("Moita", "Setúbal", "https://www.cm-moita.pt", "/balcao-virtual/hastas-publicas/{year}"),
    ("Palmela", "Setúbal", "https://www.cm-palmela.pt", "/municipio/camara-municipal/patrimonio-municipal"),
    ("Portimão", "Faro", "https://www.cm-portimao.pt", "/doc-hastas-publicas"),
    ("Mafra", "Lisboa", "https://www.cm-mafra.pt", "/pages/558"),
    ("Montijo", "Setúbal", "https://www.mun-montijo.pt", "/municipio/camara-municipal/consulta-publica-e-hasta-publica"),
)
MAX_SUBPAGES = 8              # sale pages opened per town
MAX_DOCS = 2                  # documents read per sale

_SALE = re.compile(r"\b(?:alienac(?:ao|oes)|alienar|vendas?)\b")
_RIGHT_OF_USE = re.compile(r"\b(?:concess(?:ao|oes)|arrendamentos?|cess(?:ao|oes)|cedencia|atribuicao|ocupacao|exploracao|"
                           r"direito de (?:utilizacao|uso|superficie))\b")
_INDUSTRIAL = re.compile(r"\b(?:parque (?:empresarial|industrial)|zona industrial|area de acolhimento empresarial)\b")
_PAPERWORK = re.compile(r"^(?:listas?|relac|edital|condic|regulamento|planta|caderneta|certid|anexo|ata|programa|minuta|foto|imagem|"
                        r"requerimento|caderno|declarac|formulario|aviso|anuncio)")
_CONDITIONS = re.compile(r"condic|programa|caderno de encargos|edital|anuncio")
_DOC = re.compile(r"\.pdf(?:[?#]|$)", re.I)

_HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
_TITLES = [*_HEADINGS, "strong", "b", "p", "span", "li", "td", "summary", "button"]

_DATE = (r"(?:(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})|(\d{1,2})\s+de\s+([A-Za-zç]+)\s+de\s+(\d{4}))")
_WHEN = re.compile(_DATE, re.I)


def is_property_sale(title: str) -> bool:
    """A heading that announces the sale of real estate: not a lease, a
    concession, a market stall or scrapped cars."""
    t = normalize(title)
    sale, use = _SALE.search(t), _RIGHT_OF_USE.search(t)
    if not sale or (use and use.start() < sale.start()) or _PAPERWORK.match(t) or _INDUSTRIAL.search(t):
        return False
    return lot_kind(title) == "imovel"


def _when(m: re.Match, around: str) -> str | None:
    day, month, year = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (
        m.group(4), _PT_MONTHS.get(normalize(m.group(5))), m.group(6))
    hour = re.search(r"\b(\d{1,2})\s*[hH:]\s*(\d{2})?", around)
    try:
        at = datetime(int(year), int(month or 0), int(day))
        if hour:
            at = at.replace(hour=int(hour.group(1)), minute=int(hour.group(2) or 0))
    except ValueError:
        return None
    return at.isoformat()


def deadline(text: str) -> str | None:
    """The last day to hand in an offer; failing that, the day they are opened."""
    for cue in (r"data[- ]limite", r"propostas?\b.{0,260}?\bat[eé]\b", r"propostas?\s+decorre\b",
                r"abertura das propostas", r"hasta p[uú]blica (?:ter[aá] lugar|realiza-se|realizar-se-[aá])",
                # Coimbra sells in the room: "pelas 14:30 horas, do dia 26 de maio de 2026".
                r"\bpelas \d{1,2}[:hH]\d{0,2}(?: ?h(?:oras)?)?,? do dia\b"):
        for m in re.finditer(cue, text, re.I):
            found = _WHEN.search(text, m.end(), m.end() + 130)
            if found:
                after = re.split(r"\.\s+[A-ZÁÉÍÓÚ]", text[found.end():found.end() + 25])[0]
                at = _when(found, text[max(0, found.start() - 25):found.start()] + " " + after)
                if at:
                    return at
    return None


def base_price(text: str) -> float | None:
    """The base price, or None when the document gives several (one per lot)."""
    amounts = set()
    for m in re.finditer(r"(?:pre[cç]o|valor)[- ]base\b([^€\d]{0,80})(?:€\s*([\d. ]+,\d{2})|([\d. ]+,\d{2})\s*(?:€|euros))",
                         text, re.I):
        # "1% do valor base de licitação € 1.720,00" and "valor base de licitação,
        # com lanços mínimos de € 1.000,00" are the bidding step, not the price.
        if not re.search(r"%\s*(?:do|sobre o)\s*$", text[:m.start()]) and not re.search(r"lan[cç]o", m.group(1), re.I):
            amounts.add(parse_price(m.group(2) or m.group(3)))
    amounts.discard(None)
    return amounts.pop() if len(amounts) == 1 else None


def _point(text: str) -> tuple[float | None, float | None]:
    m = re.search(r"\b(3[6-9]|4[0-2])[.,](\d{4,})\s*º?\D{1,25}?(-\s?\d{1,2})[.,](\d{4,})", text)
    return (float(f"{m[1]}.{m[2]}"), float(f"{m[3].replace(' ', '')}.{m[4]}")) if m else (None, None)


def _main(html: str):
    soup = BeautifulSoup(html, "html.parser")
    for el in soup(["script", "style", "svg", "nav", "header", "footer", "form"]):
        el.extract()
    return soup


def _documents(links, site: str) -> list[tuple[str, str]]:
    return list(dict.fromkeys((_text(a), safe_url(a["href"], site + "/")) for a in links if _DOC.search(a["href"])))


def page_sales(html: str, site: str) -> list[dict]:
    """The property sales a town's page announces: {title, text, docs, href}.
    href is set when the sale has a page of its own."""
    soup, sales = _main(html), {}
    bare = lambda t: re.sub(r"^\W+|\W+$", "", t)  # noqa: E731 — Coimbra starts its titles with ▶️ and ⚫
    heads = [el for el in soup.find_all(_TITLES) if len(_text(el)) <= 300 and is_property_sale(_text(el))]
    # The innermost element that says it; a title that is a link is read below.
    heads = [el for el in heads if not el.find(_TITLES + ["a"], string=lambda t: t and is_property_sale(t))
             and not el.find_parent("a")]
    for head in heads:
        title = bare(_text(head))
        links, words = [], []
        for el in head.next_elements:
            if el is head or head in getattr(el, "parents", ()):
                continue
            if any(el is h for h in heads) or (getattr(el, "name", None) in _HEADINGS and _text(el)) or (
                    # Coimbra heads each sale with bold text.
                    head.name in ("strong", "b") and getattr(el, "name", None) == head.name and len(_text(el)) > 25):
                break
            if getattr(el, "name", None) == "a" and el.get("href"):
                links.append(el)
            elif getattr(el, "name", None) is None:
                words.append(str(el))
        sales.setdefault(title, {"title": title, "text": re.sub(r"\s+", " ", " ".join(words)).strip()[:3000],
                                 "docs": _documents(links, site), "href": None})
    for link in soup.select("a[href]"):
        title = _text(link)
        if title in sales or not is_property_sale(title):
            continue
        if _DOC.search(link["href"]):
            sales[title] = {"title": title, "text": "", "docs": _documents([link], site), "href": None}
        elif not link["href"].startswith(("#", "mailto:", "javascript:")):
            sales[title] = {"title": title, "text": "", "docs": [], "href": link["href"]}
    return list(sales.values())


def conditions_first(docs) -> list[str]:
    """The documents that can state the price, the conditions before the notice
    (which is often a scan with no text)."""
    rank = lambda doc: next((i for i, w in enumerate(("condic", "programa", "caderno de encargos", "edital", "anuncio"))  # noqa: E731
                             if w in normalize(doc[0])), 9)
    return [url for name, url in sorted(docs, key=rank) if _CONDITIONS.search(normalize(name))] or [u for _, u in docs]


def sale_lot(sale: dict, town: str, district: str, page_url: str, documents: list[str]) -> dict | None:
    """The sale as a lot, or None without a deadline still to come."""
    papers = [re.sub(r"\s+", " ", d) for d in documents]
    end = next((d for d in map(deadline, [sale["text"], *papers]) if d), None)
    if end is None or parse_dt(end) <= utcnow():
        return None
    whole = " ".join([sale["title"], sale["text"], *papers])
    about = next((m.group(0) for p in papers
                  if (m := re.search(r"Identifica[cç][aã]o do (?:im[oó]vel|pr[eé]dio|lote).{0,900}", p))), "")
    lat, lon = _point(whole)
    parish = re.search(r"\bfreguesia d[eao]s?\s+([^,.;()]{3,50}?)(?=[,.;()]| - |$)", sale["title"], re.I)
    key = hashlib.sha1(normalize(sale["title"]).encode()).hexdigest()[:12]
    return {
        "id": f"{re.sub(r'[^a-z]+', '-', normalize(town))}-{key}", "title": sale["title"],
        "url": safe_url(sale["href"], page_url) if sale.get("href") else page_url,
        "text": f"{sale['text']} {about}".strip(),
        "method": CARTA if re.search(r"carta fechada|(?:sobrescrito|envelope)[^.]{0,30}fechado", whole, re.I) else None,
        "base": next((v for v in map(base_price, [sale["text"], *papers]) if v), None),
        "end": end, "concelho": town, "district": district, "freguesia": parish.group(1).strip() if parish else None,
        "lat": lat, "lon": lon, "extra": {"vendedor": f"Município de {town}"}}


def _document_text(site: _Site, url: str) -> str:
    from perizia import pdf_text
    try:
        resp = site.session.get(url)
        resp.raise_for_status()
        return pdf_text(resp.content)
    except Exception as e:
        LOG.warning(f"camaras: {url} unreadable ({e})")
        site.partial = True
        return ""


def town_lots(site: _Site, town: str, district: str, path: str) -> list[dict]:
    page_url = safe_url(path, site.base + "/")
    lots, opened = [], 0
    for sale in page_sales(site.get(path) or "", site.base):
        if sale["href"]:
            if opened >= MAX_SUBPAGES:
                site.partial = True
                break
            opened += 1
            html = site.get(safe_url(sale["href"], page_url))
            if not html:
                continue
            soup = _main(html)
            sale["text"], sale["docs"] = _text(soup)[:6000], _documents(soup.select("a[href]"), site.base)
        stated = deadline(sale["text"])
        if stated and parse_dt(stated) <= utcnow():
            continue
        papers = [_document_text(site, url) for url in conditions_first(sale["docs"])[:MAX_DOCS]]
        lot = sale_lot(sale, town, district, page_url, papers)
        if lot:
            lots.append(lot)
    return lots


@register("camaras", "PT")
def scrape_camaras(db, max_price: float = 100000, **_):
    """Town halls selling their own property, mostly by sealed bid (hasta pública)."""
    saved, pages, partial, failure = 0, 0, False, None
    for town, district, base, path in TOWNS:
        site = _Site("camaras", base)
        try:
            lots = town_lots(site, town, district, path.format(year=utcnow().year))
        except Exception as e:
            LOG.warning(f"camaras: {town} failed ({e})")
            failure, partial = e, True
            continue
        saved += _save(db, "camaras", lots, max_price)
        pages, partial = pages + site.pages, partial or site.partial
    if not pages and failure is not None:
        raise failure
    return ScanCount(saved, "partial" if partial else "full", pages)
