"""The December 2026 portals (offline): whose price is it, what is it, where is it."""
import json
from datetime import date

from conftest import FakeResponse
from sources import DEFAULT_SOURCES, REGISTRY, load_all

load_all()
from sources import portals  # noqa: E402  (registers with the others)

SITE = {s.name: s for s in portals.SITES + portals.NETWORKS}
TODAY = date(2026, 12, 12)


def _rows(name, html):
    return portals.site_listings(f"<html><body>{html}</body></html>", SITE[name], TODAY)


def test_every_portal_is_in_the_ordinary_scan():
    assert len(SITE) == 28 and set(SITE) <= DEFAULT_SOURCES
    assert all(REGISTRY[name].country == site.country for name, site in SITE.items())


def test_a_card_never_takes_its_neighbours_price():
    ad = ('<div class="c"><a href="/annonces/achat/appartement/saint-quentin-02100/{i}.htm">Appartement 2 pièces 33 m²</a>'
          '<p>{p}</p></div>')
    rows = _rows("arthurimmo", ad.format(i=111, p="Prix sur demande") + ad.format(i=222, p="49 500 €"))
    (row,) = rows
    assert row["external_id"] == "222" and row["price"] == 49500 and row["area_m2"] == 33
    assert row["concelho"] == "Saint Quentin" and row["district"] == "02" and row["tipo"] == "casa"


def test_sold_rented_and_mispriced_homes_are_left_out():
    ad = '<div><a href="/vendita/torino/appartamento/{i}">Appartamento in Via Esempio 1, Torino (TO) {t} 75 m²</a></div>'
    rows = _rows("gabetti", ad.format(i=1, t="1.100 €") + ad.format(i=2, t="45.000 € Venduto") + ad.format(i=3, t="46.000 €"))
    assert [r["external_id"] for r in rows] == ["3"] and rows[0]["concelho"] == "Torino"


def test_rooms_next_to_a_size_are_not_part_of_it():
    (row,) = _rows("decisoes", '<a href="/pt/imoveis/moradia-t3_15">Moradia Devoluta T3 Santarém, Torres Novas 3 1 '
                   '120M<sup>2</sup> 100M<sup>2</sup> 20 000 €</a>')
    assert (row["area_m2"], row["concelho"], row["district"]) == (120, "Torres Novas", "Santarém")


def test_olx_skips_prefabs_and_tells_a_garage_from_a_home():
    ad = '<div><a href="/d/anuncio/x-ID{i}.html"><h4>{t}</h4></a><p>22.500 €</p><p>Vila do Conde - 10 de dezembro de 2026 18 m²</p></div>'
    (row,) = _rows("olx", ad.format(i="a1", t="Garagem fechada") + ad.format(i="a2", t="Casa modular T1"))
    assert row["tipo"] == "box, cantina o altro" and row["area_m2"] == 18 and row["concelho"] == "Vila Do Conde"


def test_a_spanish_valuation_is_not_a_price():
    ad = ('<div><a href="/subastas/{i}?culture=es">x</a><p>Subasta Valoración: 60.000,00 € {t} (Jaén) Ref. AB12 '
          'Fin: 16/12/2026 18:00:00 Puja mínima {m} €</p></div>')
    html = (ad.format(i="gj7fikxxt8bj", t="Piso en calle Uno 1 Piso Linares", m="0,00")
            + ad.format(i="gj7fikxxt8bk", t="Piso en calle Dos 2 Piso Linares", m="30.000,00")
            + ad.format(i="gj7fikxxt8bl", t="Furgoneta Vehículo industrial Linares", m="0,00"))
    first, second = _rows("subastasprocuradores", html)
    assert first["price"] is None and "valuation is €60,000" in first["description"]
    assert json.loads(first["raw_json"]) == {"seller_valuation": 60000} and first["concelho"] == "Linares"
    assert second["price"] == 30000 and second["date_end"] == "2026-12-16"


def test_french_court_sales_carry_a_date_and_past_ones_are_dropped():
    ad = ('<tr><td><a href="{i}-d-vente-encheres-immobilieres-x.html">61</a></td><td>PAU</td><td>64</td>'
          '<td>Appartement T2</td><td>5.000€</td><td>{d}</td></tr>')
    (row,) = _rows("infoencheres", f"<table>{ad.format(i=1, d='18/12/2026')}{ad.format(i=2, d='03/12/2026')}</table>")
    assert row["date_end"] == "2026-12-18" and row["min_price"] == 5000 and row["concelho"] == "Pau"
    assert portals._sale_date("14 JANV PREMIUM", TODAY) == "2027-01-14"
    assert portals._sale_date("Lundi 14 décembre", TODAY) == "2026-12-14"


def test_immonot_reads_the_town_after_the_kind_of_property():
    ad = '<div><a href="/immobilier-notaire/detail/7-{i}/achat-x.html"><h3>Achat - {t}</h3></a> 27 780 €</div>'
    a, b = _rows("immonot", ad.format(i=1, t="terrain à bâtir Langon-sur-Cher 41320") + ad.format(i=2, t="maison Le Mans 72000"))
    assert (a["concelho"], a["district"], a["tipo"]) == ("Langon-Sur-Cher", "41", "terreno") and b["concelho"] == "Le Mans"


def _network_page(*ads):
    data = json.dumps(ads).replace('"', "&quot;")
    return f'<estates-index :estates="{data}"></estates-index>'


def _ad(number, **over):
    return {"id": number, "title": "Trilocale in vendita", "subtitle": "Taranto, Via Esempio", "surface": "80 Mq", "price": "€ 39.000",
            "detail_url": f"https://www.tecnocasa.it/vendita/appartamenti/taranto/taranto/{number}.html", "images": [], **over}


def test_tecnocasa_reads_the_results_the_page_carries():
    rows = portals.tecnocasa_listings(_network_page(_ad(1), _ad(2, price="Prezzo su richiesta")), SITE["tecnocasa_it"])
    (row,) = rows
    assert row["id"] == "tecnocasa_it:1" and row["price"] == 39000 and row["area_m2"] == 80
    assert (row["concelho"], row["district"], row["tipo"]) == ("Taranto", "Taranto", "casa")
    assert portals.tecnocasa_listings("<html></html>", SITE["tecnocasa_it"]) == []


def test_tecnorete_skips_what_tecnocasa_already_gave(db, fake_http, monkeypatch):
    monkeypatch.setattr(portals.time, "sleep", lambda _s: None)
    page = {"www.tecnocasa.it": _network_page(_ad(1)), "www.tecnorete.it": _network_page(_ad(1), _ad(2), _ad(3, price="€ 90.000"))}
    fake_http(lambda method, url, kw: FakeResponse(page[url.split("/")[2]]))
    assert REGISTRY["tecnocasa_it"].func(db, max_price=50000) == 1
    result = REGISTRY["tecnorete_it"].func(db, max_price=50000)
    assert result == 1 and result.scope == "partial"
    assert {r[0] for r in db.execute("SELECT id FROM listings")} == {"tecnocasa_it:1", "tecnorete_it:2"}


def test_a_photo_counter_is_not_part_of_the_price():
    (row,) = _rows("immobiliende", '<div><a href="/expose/101">1 / 11 39.999 € Kaufpreis 1.051 € / m² Hilbersdorf, 09131 Chemnitz '
                   'Fläche 38 m² Zimmer 1 Etage 1. OG</a></div>')
    assert (row["price"], row["area_m2"], row["concelho"]) == (39999, 38, "Chemnitz")


def test_french_property_writes_thousands_with_a_comma_and_location_is_not_a_rent():
    (row,) = _rows("frenchproperty", '<div><a href="/sale-property/9-AB1">More</a> House to Restore Location: Limousin, Haute-Vienne (87), '
                   'Gartempe Region: Limousin Location: Gartempe, 87320 2 bed house for sale in Gartempe. Habitable Size: 60 m² '
                   'Land Size: 544 m² €31,000 Convert Price €31,000 is approximately: £25,886</div>')
    assert (row["price"], row["area_m2"], row["concelho"], row["district"]) == (31000, 60, "Gartempe", "87")
    assert row["title"] == "2 bed house for sale" and row["tipo"] == "casa"


def test_portuguese_auction_titles_give_a_real_municipality():
    assert portals._pt_town("Venda Conjunta de 3 Terrenos- Miranda do Corvo") == ("Miranda do Corvo", "Coimbra")
    assert portals._pt_town("Apartamento T2 Alenquer _ 59Sant")[0] == "Alenquer"
    assert portals._pt_town("Terreno Vale Gião – Lapa 6 _ 192Cartaxo") == (None, None)   # the house's file number


def test_urbaniza_and_pisosembargados_name_the_town_once():
    (row,) = _rows("urbaniza", '<div><a href="/inmueble/casa-en-venta-mancha-real-jaen/DW-1/235030">Producto Bancario Casa en Mancha Real '
                   'Mancha Real 29.000 € 190 m² 4 Hab</a></div>')
    assert (row["title"], row["concelho"], row["area_m2"]) == ("Casa en Mancha Real", "Mancha Real", 190)
    (row,) = _rows("pisosembargados", '<div><a href="/comprar-piso-embargado/murcia/alguazas/calle-uno_3_1927016">+ 30 fotos</a> '
                   'Piso en Alguazas 36.000 € 40.000 € 69 m2 (521 €/m2) 2 Hab.</div>')
    assert (row["external_id"], row["price"], row["area_m2"], row["district"]) == ("1927016", 36000, 69, "Murcia")


def test_a_site_that_names_no_charset_is_read_as_utf8(db, fake_http, monkeypatch):
    monkeypatch.setattr(portals.time, "sleep", lambda _s: None)
    reply = FakeResponse('<div><a href="index.php?page=bem_detail&event_id=1&id=2">Valor Mínimo: 5.043,00 € Casa - Fundão até 08/01/2099</a></div>')
    fake_http(lambda method, url, kw: reply)
    assert REGISTRY["leilostar"].func(db, max_price=50000) == 1 and reply.encoding == "utf-8"
    assert db.execute("SELECT concelho, date_end FROM listings").fetchone()[:] == ("Fundão", "2099-01-08")


def test_ohne_makler_gives_the_home_and_not_the_plot():
    (row,) = _rows("ohnemakler", '<div><a href="/immobilie/abc12/">39.000 € Haus mit 155 m² und Hof 01945 Hermsdorf 6 155m² 560m² H Monatsrate ca.</a></div>')
    assert (row["price"], row["area_m2"], row["concelho"]) == (39000, 155, "Hermsdorf")
    (row,) = _rows("ohnemakler", '<div><a href="/immobilie/abc13/">49.000 € 4 Zi. Wohnung 08523 Plauen 4 90m² Monatsrate ca.</a></div>')
    assert row["area_m2"] == 90
