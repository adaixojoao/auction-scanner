"""Town halls' own sales (sources/pt_municipal.py). Pages are cut down and every name is made up."""
import json
from datetime import timedelta

import pytest
from conftest import FakeResponse

import perizia
import sources.pt_municipal as pm
import sources.pt_sellers as ps
from common import utcnow
from letters import bid_card, channel, guidance
from sources import load_all

REGISTRY = load_all()
SOON = (utcnow() + timedelta(days=20)).strftime("%d/%m/%Y")
PAST = (utcnow() - timedelta(days=5)).strftime("%d/%m/%Y")
CONDITIONS = ("Condições da Hasta Pública 1. Objeto. A venda é feita mediante proposta em carta fechada, seguida de licitação verbal. "
              "2. Identificação do imóvel Terreno para construção com a área de 404,00 m2. Coordenadas 40.15541543, -8.86309473 "
              "4.1. O preço-base de licitação é fixado em € 72.000,00 (setenta e dois mil euros). "
              "4.3. Lanço mínimo de licitação - 1% do valor base de licitação € 720,00.")


@pytest.mark.parametrize("title,sale", [
    ("Alienação de Lote de Terreno Urbano na Avenida do Exemplo", True),
    ("Hasta Pública para alienação de parcela de terreno", True),
    ("Hasta Pública | Alienação de Imóveis Municipais – Garagens", True),
    ("Alienação de lotes de terreno destinado à exploração de um hotel", True),
    ("Concessão do direito de utilização de lojas para venda de gelados", False),
    ("Hasta Pública para Arrendamento de prédio rústico", False),
    ("Alienação de veículos em fim de vida", False),
    ("Alienação de 10 Espaços de Venda | Festival", False),
    ("Regulamento para alienação de bens imóveis", False),
    ("Lista de vendas de terrenos municipais", False),
    ("Alienação de lotes do Parque Empresarial do Exemplo", False)])
def test_only_sales_of_property(title, sale):
    assert pm.is_property_sale(title) is sale


@pytest.mark.parametrize("text,iso", [
    ("Data-limite para apresentação de proposta: 07/12/2026, até às 17h00. Abertura das propostas: 09/12/2026 pelas 10h00",
     "2026-12-07T17:00:00"),
    ("Data-limite de entrega das propostas: - 17H00 do dia 11 de dezembro de 2026", "2026-12-11T17:00:00"),
    ("O período de apresentação de propostas decorre de 5 de novembro a 14 de dezembro de 2026.", "2026-12-14T00:00:00"),
    ("Paços do Concelho, pelas 14:30 horas, do dia 26 de maio de 2026 e será conduzida", "2026-05-26T14:30:00"),
    ("autorizada por despacho de 16 de abril de 2026", None)])
def test_deadline(text, iso):
    assert pm.deadline(text) == iso


@pytest.mark.parametrize("text,price", [
    (CONDITIONS, 72000),
    # The bidding step must never be taken for the price: it makes a €1,000 garage.
    ("A licitação inicia-se com o valor base de licitação, sendo admitidos lanços mínimos de 1.000,00€", None),
    ("Lote 1: valor base 10.000,00 € Lote 2: valor base 12.000,00 €", None), ("", None)])
def test_base_price(text, price):
    assert pm.base_price(text) == price


def town(fake_http, monkeypatch, page, documents):
    """One town whose page is `page`; a document's text by the end of its address."""
    monkeypatch.setattr(ps, "DELAY", 0)
    monkeypatch.setattr(pm, "TOWNS", (("Figueira da Foz", "Coimbra", "https://www.example.pt", "/hastas"),))
    monkeypatch.setattr(perizia, "pdf_text", lambda data: documents[data.decode()])

    def handler(method, url, kw):
        name = url.rsplit("/", 1)[1]
        return FakeResponse(page if name == "hastas" else name)
    return fake_http(handler)


def rows(db):
    return [{**dict(r), "raw": json.loads(r["raw_json"])} for r in db.execute("SELECT * FROM listings WHERE source = 'camaras'")]


def test_a_sealed_bid_sale_is_read_with_its_conditions(db, fake_http, monkeypatch):
    page = f"""<nav><h3>Venda de terrenos</h3></nav>
      <h5>Alienação de Lote de Terreno na Avenida do Exemplo, freguesia de São Julião, Figueira da Foz</h5>
      <p>Data-limite para apresentação de proposta: {SOON}, até às 17h00.</p>
      <a href="/d/edital.pdf">Edital n.º 1</a><a href="/d/condicoes.pdf">Condições de Venda</a><a href="/d/planta.pdf">Planta</a>
      <h5>Alienação de Prédio Rústico, freguesia de Buarcos</h5><p>Data-limite para apresentação de proposta: {PAST}</p>
      <a href="/d/velha.pdf">Condições de Venda</a>"""
    session = town(fake_http, monkeypatch, page, {"edital.pdf": "", "condicoes.pdf": CONDITIONS})
    scan = REGISTRY["camaras"].func(db)
    assert scan == 1 and scan.scope == "full"
    lot, = rows(db)
    assert (lot["price"], lot["area_m2"], lot["concelho"], lot["freguesia"]) == (72000, 404, "Figueira da Foz", "São Julião")
    assert lot["raw"]["modalidade"] == ps.CARTA and lot["raw"]["lat"] == 40.15541543
    assert not any("velha" in c[1] or "planta" in c[1] for c in session.calls)      # a finished sale costs no downloads
    assert channel(lot) == "formal" and "town hall" in guidance(lot) and "town hall" in bid_card(lot)["text"]


def test_a_sale_without_a_date_to_come_is_left_out(db, fake_http, monkeypatch):
    page = '<p><strong>Alienação de Imóveis Municipais</strong></p><a href="/d/programa.pdf">Programa</a>'
    town(fake_http, monkeypatch, page, {"programa.pdf": "O preço base é de € 5.000,00."})
    assert REGISTRY["camaras"].func(db) == 0 and not rows(db)


def test_one_town_down_is_a_partial_scan_and_all_down_an_error(db, fake_http, monkeypatch):
    monkeypatch.setattr(ps, "DELAY", 0)
    monkeypatch.setattr(pm, "TOWNS", (("Moita", "Setúbal", "https://a.example.pt", "/x"), ("Viseu", "Viseu", "https://b.example.pt", "/x")))
    fake_http(lambda method, url, kw: FakeResponse("", status=500) if "//a." in url else FakeResponse("<html></html>"))
    assert REGISTRY["camaras"].func(db).scope == "partial"
    fake_http(lambda method, url, kw: FakeResponse("", status=500))
    with pytest.raises(Exception):
        REGISTRY["camaras"].func(db)
