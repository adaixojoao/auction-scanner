"""The State and public-company sellers added in December 2026 (offline)."""
import json

from common import find_area
from conftest import FakeResponse
from scoring import SEALED_BID_PATTERNS, has_term
from sources import REGISTRY, load_all


def _advert(**over):
    ad = {"id": 13034, "codice": "X", "comune": "Taranto", "provincia": "Taranto", "prezzoBase": 36000, "mq": 130.0,
          "tipologiaComplessiImmobiliari": "RESIDENZIALI", "tipoAnnuncio": "VENDITA", "statoVendita": "VENDITA POST GARA",
          "scadenzaGara": None, "imgAnteprima": [7],
          "immobile": {"descrizione": "Appartamento libero di circa 120 mq al primo piano.", "indirizzo": "viale Esempio 1",
                       "nominativo": "Nome Cognome", "telefono": "000"}}
    return {**ad, **over}


def test_ferservizi_reads_an_unsold_flat_and_a_dated_tender():
    from sources.it import ferservizi_listing
    row = ferservizi_listing(_advert())
    assert row["id"] == "ferservizi:13034" and row["tipo"] == "casa" and row["area_m2"] == 120
    assert row["price"] == 36000 and row["min_price"] is None and row["date_end"] is None
    assert "Nome Cognome" not in json.dumps(row)          # the contact person stays on the site
    tender = ferservizi_listing(_advert(statoVendita="VENDITA IN GARA", scadenzaGara="20270129000000"))
    assert tender["date_end"] == "2027-01-29" and tender["min_price"] == 36000


def test_ferservizi_leaves_out_rentals_and_closed_tenders_and_does_not_call_a_cellar_a_home():
    from sources.it import ferservizi_listing
    assert ferservizi_listing(_advert(tipoAnnuncio="AFFITTO")) is None
    assert ferservizi_listing(_advert(statoVendita="IN ATTESA DI ESITO")) is None
    cellar = ferservizi_listing(_advert(immobile={"descrizione": "Locale cantina libero di circa 22 mq."}))
    assert cellar["tipo"] == "box, cantina o altro"


def test_ferservizi_scan_opens_only_sales_within_the_budget(db, fake_http):
    opened = []

    def handler(method, url, kw):
        if url.endswith("getChiaviRicerca"):
            return FakeResponse(json_data={"data": [{"id": 1, "isVendite": True, "prezzo": 36000}, {"id": 2, "isVendite": True, "prezzo": 900000},
                             {"id": 3, "isVendite": False, "prezzo": 500}]})
        opened.append(kw["params"]["id"])
        return FakeResponse(json_data={"annuncio": _advert(id=1)})
    fake_http(handler)
    assert REGISTRY["ferservizi"].func(db, max_price=50000) == 1 and opened == [1]


def _lot(size="70 mq appartamento - 16 mq cantina (sup. catastale)", kind="Fabbricati", use="Residenziale",
         text="Appartamento al piano ammezzato.", sold="", end="20/01/2027 ore 12:00"):
    return f"""<div id="main"><div class="carousel-inner"><img src="/AsteDemanio/download.php?id=1"></div>
    <h2>Descrizione</h2><p>{text}</p><ul><li class="list-group-item">Provincia: <strong>BOLOGNA</strong></li>
    <li class="list-group-item">Comune: <strong>VERGATO</strong></li><li class="list-group-item">Via: <strong>*</strong></li></ul>
    <table><tr><th>Lotto:</th><td>LOTTO 1</td></tr><tr><th><strong>Prezzo Base:</strong></th><td>13.350,00</td></tr>
    <tr><th>Prezzo di Aggiudicazione:</th><td>{sold}</td></tr><tr><th>Scadenza Offerte:</th><td>{end}</td></tr></table>
    <table><tr><th>Referente</th><td>Nome Cognome</td></tr></table>
    <table><tr><th>Tipologia:</th><td>{kind}</td></tr><tr><th>Destinazione:</th><td>{use}</td></tr>
    <tr><th>Superficie Lorda:</th><td>{size}</td></tr><tr><th>Stato Occupazionale</th><td>Libero</td></tr></table></div>"""


def test_demanio_reads_a_flat_sold_by_secret_offer():
    from sources.it import demanio_listing
    row = demanio_listing("20809", _lot())
    assert row["id"] == "demanio:20809" and row["price"] == row["min_price"] == 13350 and row["area_m2"] == 70
    assert row["concelho"] == "Vergato" and row["tipo"] == "casa" and row["date_end"] == "2027-01-20T12:00:00"
    assert row["title"] == "Casa dello Stato — Vergato" and "Nome Cognome" not in json.dumps(row)
    assert has_term(row["description"], SEALED_BID_PATTERNS, negations=False)


def test_demanio_sizes_and_kinds():
    from sources.it import demanio_listing
    land = demanio_listing("1", _lot(size="2.240,00 mq (sup. catastale)", kind="Area", use="Agricola"))
    assert land["area_m2"] == 2240 and land["tipo"] == "terreno"
    plot = demanio_listing("2", _lot(size="2198 mq (sup. catastale)", text="Fabbricato abbandonato."))
    assert plot["area_m2"] is None and "Terreno e fabbricato: 2198" in plot["description"]
    assert demanio_listing("3", _lot(size="14 mq", text="Box auto interrato."))["tipo"] == "box, cantina o altro"
    assert demanio_listing("4", _lot(sold="15.000,00")) is None and demanio_listing("5", _lot(end="")) is None


def test_demanio_notices_carry_their_publication_date():
    from sources.it import demanio_notices
    card = ('<div class="row"><h3>Avviso</h3><p>{d} - Protocollo: 1</p>'
            '<a href="/AsteDemanio/sito.php/lotti?l_np=&amp;id-bando={i}">Elenco Lotti</a></div>')
    html = f'<div id="main">{card.format(d="01/12/2026", i=6248)}{card.format(d="05/02/2025", i=5000)}</div>'
    assert demanio_notices(html) == [("6248", "2026-12-01"), ("5000", "2025-02-05")]


def test_an_italian_size_with_thousands_is_read_whole():
    assert find_area("superficie catastale di mq 2.240,00, con accesso") == 2240
    assert find_area("mq 33,00, composto da tre locali") == 33 and find_area("di mq 90.") == 90


def _offer(slug, end, kind="Maison", size="108 m²", flag="", price="€98 000"):
    when = f'<div class="views-field-field-offer-ending-date"><time datetime="{end}T12:00:00Z">x</time></div>' if end else ""
    return f"""<div class="view__row"><div class="views-field-field-highlight-type-1">{flag}</div>
    <div class="views-field-field-location-ext-address-line1">Rue Exemple 12,<br>7608 Péruwelz</div>
    <a href="https://www.finimmoweb.be/fr/offre/{slug}"><img src="/a.webp"></a><div class="offer-type">{kind}</div>
    <div class="area">{size}</div><div class="price">{price}</div>{when}</div>"""


def test_finimmo_keeps_open_sales_and_tells_the_plot_from_the_building():
    from sources.be import belgian_area, finimmo_listings
    page = (_offer("a", "2027-01-11") + _offer("b", "2026-12-01") + _offer("c", "2027-01-11", flag="Vendu")
            + _offer("d", None, size="8 a 85 ca") + _offer("e", "2027-01-11", kind="Terrain", size="1 ha 94 a 17 ca"))
    rows = {r["external_id"]: r for r in finimmo_listings(page, today="2026-12-12")}
    assert set(rows) == {"a", "d", "e"}
    assert rows["a"]["price"] == 98000 and rows["a"]["area_m2"] == 108 and rows["a"]["concelho"] == "Péruwelz"
    assert rows["d"]["area_m2"] is None and rows["e"]["area_m2"] == 19417 and rows["e"]["tipo"] == "terrain"
    assert belgian_area("7a42ca") == 742 and belgian_area("") is None


def _region(ref, state="En vente", price="75 000,00&nbsp;&euro;", kind="Immeuble", size="", end=""):
    limit = f"<div><label>Remettre offre avant le : </label> {end}</div>" if end else ""
    return f"""<div class="finAnnonceSmall"><div class="finStatut">{state}</div>
    <a href="/immeubles-a-vendre/main/biens-en-vente/{ref}.html"><img src="/f.jpg"></a>
    <div class="finSummary"><p>Rue Exemple 43<br/>6000&nbsp;Charleroi</p><div><label>Type de bien : </label>{kind}</div>
    <div><label>Superficie : </label>{size} m&sup2;</div><div><label>Prix : </label>{price}</div>
    <div><label>Type de vente : </label>Vente de gré à gré par remise d'offre</div><div class="finDate">{limit}</div></div></div>"""


def test_wallonie_drops_sold_suspended_late_and_priceless_sales():
    from sources.be import wallonie_listings
    page = (_region("1") + _region("2", state="Vendu") + _region("3", state="Vente suspendue") + _region("4", price="")
            + _region("5", end="26/10/2026") + _region("6", kind="Terrain", size="2 550", end="18/12/2026"))
    rows = {r["external_id"]: r for r in wallonie_listings(page, today="2026-12-12")}
    assert set(rows) == {"1", "6"}
    assert rows["1"]["price"] == 75000 and rows["1"]["concelho"] == "Charleroi" and rows["1"]["date_end"] is None
    assert rows["6"]["area_m2"] == 2550 and rows["6"]["date_end"] == "2026-12-18"


def test_sealed_sales_are_recognised_in_french_italian_and_spanish():
    for text in ("VENTE SOUS PLIS, ouverture le 21", "offerte segrete", "en sobre cerrado"):
        assert has_term(text, SEALED_BID_PATTERNS, negations=False), text


def test_the_new_public_sellers_are_in_the_default_scan():
    load_all()
    assert all(REGISTRY[n].default for n in ("ferservizi", "demanio", "finimmo", "wallonie"))
