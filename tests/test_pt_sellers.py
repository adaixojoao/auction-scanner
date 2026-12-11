"""The insolvency sellers' sites (sources/pt_sellers.py). Pages are cut down and every name is made up."""
import json
from datetime import timedelta

import pytest
from conftest import FakeResponse

import sources.pt_sellers as ps
from common import utcnow
from letters import channel, guidance, stated_sale_kind
from sources import load_all

REGISTRY = load_all()
SOON = utcnow() + timedelta(days=20)
PAST = utcnow() - timedelta(days=5)
DMY = SOON.strftime("%d/%m/%Y")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(ps, "DELAY", 0)


def saved(db, source):
    return {r["external_id"]: {**dict(r), "raw": json.loads(r["raw_json"])}
            for r in db.execute("SELECT * FROM listings WHERE source = ?", (source,))}


def serve(fake_http, pages):
    """Pages by the end of their address; anything else is an empty page."""
    def handler(method, url, kw):
        hit = next((v for k, v in pages.items() if url.endswith(k)), "<html></html>")
        return hit if isinstance(hit, FakeResponse) else FakeResponse(hit)
    return fake_http(handler)


@pytest.mark.parametrize("label,method", [
    ("NEGOCIAÇÃO PARTICULAR", ps.NEGOCIACAO), ("Negociação", ps.NEGOCIACAO), ("OPORTUNIDADE", ps.NEGOCIACAO),
    ("Carta Fechada", ps.CARTA), ("Leilão Electrónico a decorrer...", ps.ONLINE), ("Online", ps.ONLINE),
    ("Leilão Presencial", ps.PRESENCIAL), ("Brevemente", None), ("", None)])
def test_sale_method(label, method):
    assert ps.sale_method(label) == method
    if method:                                        # the Listings filter knows every one of them
        assert stated_sale_kind({"modalidade": method}) != "unknown"


@pytest.mark.parametrize("title,text,kind", [
    ("Moradia T3 com logradouro", "", "imovel"),
    ("1/18 Prédio Urbano", "", "imovel"),
    ("Quinhão hereditário s/ casa", "", "direitos"),
    ("Lote 1", "Quinhão hereditário referente a herança indivisa", "direitos"),
    ("Porsche Panamera, matrícula AA-00-AA", "", None),
    ("6 caixas de vinho tinto", "da Quinta do Exemplo", None),
    ("Quota no valor nominal de € 1.050,00", "com sede no Edifício Exemplo", None),
    ("Equipamentos de restauração", "guardados em armazém", None),
    ("Recheio de apartamento", "", None),
    ("Lote 3", "Prédio rústico composto por pinhal", "imovel")])
def test_lot_kind(title, text, kind):
    assert ps.lot_kind(title, text) == kind


@pytest.mark.parametrize("text,expected", [
    ("Moradia – Ribeira de Pena, Vila Real", ("Ribeira de Pena", "Vila Real")),
    ("Covão Velho, Vale do Urso, Proença a Nova", ("Proença-a-Nova", "Castelo Branco")),
    ("Rebordosa (Paredes)", ("Paredes", "Porto")), ("do Porto", ("Porto", "Porto")),
    ("Alcobaça e distrito de Leiria", ("Alcobaça", "Leiria")), ("Vale dos Ursos", (None, None)), (None, (None, None))])
def test_only_a_real_municipality_is_stored(text, expected):
    assert ps.find_concelho(text) == expected


def test_vertex_site_one_listing_per_lot(db, fake_http):
    card = """<article class="venda"><div class="title_area"><a href="./?page=venda&amp;venda={i}&amp;tipo=7">ACEDER</a>
      <p class="tipo_leilao">negociação particular</p></div><h1 class="post_title">Execução de Exemplo - Processo n.º
      999921/16.9T8PBL</h1><span>Inicio:</span><span>02/11/2026 | 00:00</span><span>Fim:</span><span>{d} | 23:59</span></article>"""
    lot = """<section class="section"><div><a href="./?page=leilao&amp;leilao={i}&amp;venda=868&amp;tipo=7"><img src="/images/{i}.jpg"></a>
      <h1>LOTE</h1><p class="texto_lote">{t}</p><table><tr><td>Valor Base</td><td>{b} €</td></tr><tr><td>Valor Minimo</td>
      <td>{m} €</td></tr></table></div></section>"""
    serve(fake_http, {
        "?tipo=7": card.format(i=868, d=DMY) + card.format(i=869, d=PAST.strftime("%d/%m/%Y")),
        "?page=venda&venda=868": f"<script>var terminovenda = new Date({int(SOON.timestamp())}).getTime();</script>"
        + lot.format(i=3052, t="Prédio urbano, casa de habitação com 80 m2, concelho de Alcobaça.", b="20.000,00", m="17.000,00")
        + lot.format(i=3053, t="Trator agrícola, matrícula AA-00-AA", b="5.000,00", m="4.000,00")
        + lot.format(i=3054, t="Prédio urbano, concelho de Alcobaça", b="500.000,00", m="425.000,00")})
    assert REGISTRY["vamgo"].func(db, max_price=100000) == 1
    home = saved(db, "vamgo")["3052"]
    assert (home["price"], home["min_price"], home["concelho"], home["district"]) == (20000, 17000, "Alcobaça", "Leiria")
    assert home["date_end"][:10] == SOON.date().isoformat() and home["area_m2"] == 80
    assert home["raw"]["modalidade"] == ps.NEGOCIACAO
    assert home["raw"]["processo"] == "999921/16.9T8PBL" and home["raw"]["judicial"] is True
    assert home["url"] == "https://www.vamgo.pt/?page=leilao&leilao=3052&venda=868&tipo=7"


def test_exclusivagora(db, fake_http):
    card = f"""<div class="list-grid-option"><div>Termina: {DMY} 11:00</div><div class="listings-info-block">
      <h4>Leilão Eletrónico</h4><h2>Moradia V3</h2><h5>Rebordosa (Paredes)</h5><p>Moradia V3</p>
      <a href="./?page=vendas-info&amp;venda=1337">SABER MAIS</a></div></div>"""
    serve(fake_http, {"?page=vendas": card, "venda=1337": "<p>Valor Base: 60.000,00 € Valor Mínimo: 51.000,00 € Valor "
          "Abertura: 30.000,00 € Valor Atual: Sem licitações</p><p>Nº Verba 1 Descrição Moradia com 120 m2 Download Documentos</p>"})
    assert REGISTRY["exclusivagora"].func(db) == 1
    home = saved(db, "exclusivagora")["1337"]
    assert (home["price"], home["min_price"], home["current_bid"], home["concelho"]) == (60000, 51000, None, "Paredes")
    assert home["raw"]["valor_abertura"] == 30000


def test_lena_reads_until_the_list_ends(db, fake_http):
    item = """<div id="ref{i}" class="item"><a href="leilao/{i}/x"><span class="titulo">{t}</span><div class="tipo">Negociação
      Particular</div><div class="ref"><span>Ref. processo</span>999992/26.5T8STS</div><div class="local"><span>Coimbra » Penacova</span>
      <span>Lorvão</span></div></a></div>"""
    batches = [item.format(i=1, t="Moradia para recuperar") + item.format(i=2, t="Renault, matrícula AA-00-AA"),
               item.format(i=3, t="Terreno rústico"), "."]
    detail = """<div class="boxTexto">Moradia T3 com 90 m2</div><div class="box_leilao_info lote"><div class="itemOP"><span>Lote</span> 1</div>
      <div class="itemOP"><span>Valor abertura</span>0,00€</div><div class="itemOP"><span>Valor mínimo</span>30.000,00€</div></div>"""

    def handler(method, url, kw):
        return FakeResponse(batches.pop(0) if url.endswith("lista_leiloes/") else detail)

    session = fake_http(handler)
    assert REGISTRY["leiloeiradolena"].func(db) == 2
    got = saved(db, "leiloeiradolena")
    assert set(got) == {"1", "3"} and not any("/2/" in c[1] for c in session.calls)
    assert (got["1"]["min_price"], got["1"]["concelho"], got["1"]["district"]) == (30000, "Penacova", "Coimbra")
    assert "Moradia T3" in got["1"]["description"] and got["1"]["raw"]["processo"] == "999992/26.5T8STS"


def test_viaserumos_lots(db, fake_http):
    def pair(a, b):
        return (f'<div class="bloco_valores_verbas_internos"><p class="titulo_termina_em">{a}</p>'
                f'<p class="verbas_topicos">{b}</p></div>')
    lot = ('<a class="bloco_verbas" href="https://viaserumos.pt/verba/{i}/"><h4 class="titulo_bloco_verba">Casa</h4>'
           '<p class="localizacao_verba">Freixial, Bucelas, Loures</p><div class="body1">Prédio urbano com 75m²</div>{v}</a>')
    good = pair("Tipo", "Imóveis") + pair("Valor base", "94.000,00 €") + pair("Valor mínimo", "80.000,00 €") + pair("Valor atual", "Sem licitações")
    serve(fake_http, {
        "/vendas/": '<a href="https://viaserumos.pt/venda/10667/"><p class="lote_n_leiloes_terminar">Carta Fechada</p></a>',
        "/venda/10667/": f"<p>Nº Processo: 999994/21.2T8VFX</p><p>Data de fim {DMY} 17:00:00</p>"
        + lot.format(i=1, v=good) + lot.format(i=2, v=pair("Tipo", "Veículos"))})
    assert REGISTRY["viaserumos"].func(db) == 1
    home = saved(db, "viaserumos")["1"]
    assert (home["price"], home["min_price"], home["current_bid"], home["concelho"]) == (94000, 80000, None, "Loures")
    assert stated_sale_kind(home["raw"]) == "carta_fechada"


def test_onefix_skips_ended_lots_and_reads_utf8(db, fake_http):
    card = """<div class="property_grid"><a href="/verba/{i}/x"><img src="/documentos/{i}.jpg"></a><div class="sale_amount">{s}</div>
      <div class="property-text"><a><h5 class="property-title">{t}</h5></a><span>Izeda, Bragança</span></div></div>"""
    detail = f"""<p>Verba nº 7 Moradia de R/chão, c/ 96,00m2. Tipo Moradia Processo: 999922/17.8T8STS GPS: 41.500000, -6.700000</p><ul>
      <li><b>Modalidade de Venda:</b></li><li>Leilão Eletrónico</li><li><b>Termina em:</b></li><li>{SOON:%Y-%m-%d} pelas 15:05</li>
      <li><b>Valor Base:</b></li><li>46 750,00 €</li><li><b>Valor mínimo de Venda:</b></li><li>39 737,50 €</li></ul>"""
    serve(fake_http, {"/Imoveis": card.format(i=1, s="5 DIAS", t="Moradia (p/ recuperar)") + card.format(i=2, s="LEILÃO TERMINADO", t="Rústico"),
                      "/verba/1/x": detail})
    assert REGISTRY["onefix"].func(db) == 1
    home = saved(db, "onefix")["1"]
    assert (home["price"], home["min_price"], home["concelho"]) == (46750, 39737.5, "Bragança")
    assert home["raw"]["lat"] == 41.500000 and home["date_end"].endswith("15:05:00")


def test_a_page_without_a_charset_is_read_as_utf8(fake_http):
    page = FakeResponse("x", headers={"Content-Type": "text/html"})
    serve(fake_http, {"/a": page})
    ps._Site("x", "https://example.pt").get("a")
    assert page.encoding == "utf-8"


def test_leiloport_swapped_values_and_placeholder_dates(db, fake_http):
    cards = """<div id="lp_cards_wrapper"><div class="card"><input id="card10014"><h2>Moradia – Ribeira de Pena, Vila Real</h2>
      <div class="lp_view_detail"><a href="https://leiloport.pt/product/moradia/">Entrar</a></div></div></div>"""
    detail = """<div class="lp_product_left_info"><label>VALOR BASE DE VENDA</label><input value="34.000,00 €"></div>
      <div class="lp_product_left_info"><label>VALOR MÍNIMO DE VENDA</label><input value="40.000,00 €"></div>
      <p>Leilão termina em: 1/5/2099 10:00</p><div id="leilo_info_execucao"><span>Processo Executivo: </span>999926/03.5TBMG</div>
      <div id="tab-description"><h2>Description</h2><p>Moradia isolada. Faça a sua PROPOSTA !</p></div>"""
    serve(fake_http, {"carteira/?tipo=particular": cards, "/product/moradia/": detail})
    assert REGISTRY["leiloport"].func(db) == 1
    home = saved(db, "leiloport")["10014"]
    assert (home["price"], home["min_price"], home["date_end"]) == (40000, 34000, None)
    assert home["concelho"] == "Ribeira de Pena" and "PROPOSTA" not in home["description"]
    assert channel(home) == "online" and "written offer" in guidance(home)


def test_maximovalor(db, fake_http):
    card = """<div class="auctions"><a class="item" href="https://www.maximovalor.pt/leiloes-eletronicos/t3">
      <span class="thumbnail" style="background-image: url('https://www.maximovalor.pt/assets/modulos/leiloes-eletronicos/1171/01.jpg');"></span>
      <h4 class="title">APARTAMENTO T3</h4></a></div>"""
    detail = f"""<div class="field"><label>Distrito</label><div class="value">Porto</div></div><div class="field"><label>Concelho</label>
      <div class="value">Lousada</div></div><p>Descrição Apartamento com 90 m2 Documentos Termina em 16:18:05 ({SOON.day} {SOON:%B} {SOON.year} às 16:00)
      Valor de saída: 50 000 € Valor mínimo: 42 500 € Valor de abertura: 25 000 € Última licitação: 26 000 €</p>"""
    serve(fake_http, {"leiloes-eletronicos?categoria=2": card, "/t3": detail})
    assert REGISTRY["maximovalor"].func(db) == 1
    home = saved(db, "maximovalor")["e1171"]
    assert (home["price"], home["min_price"], home["current_bid"]) == (50000, 42500, 26000)
    assert home["concelho"] == "Lousada" and home["date_end"] == f"{SOON:%Y-%m-%d}T16:00:00"


def test_the_opening_value_is_the_price_only_when_nothing_else_is_given():
    lot = {"id": "1", "url": "https://example.pt/1", "title": "Prédio urbano", "opening": 25000.0}
    row = ps.lot_listing("leiloeiradolena", lot)
    assert (row["price"], row["min_price"]) == (25000, 25000)
    row = ps.lot_listing("leiloeiradolena", {**lot, "minimum": 30000.0})
    assert (row["price"], row["min_price"]) == (30000, 30000)
    row = ps.lot_listing("onefix", {**lot, "opening": 17000.0, "base": 41000.0, "minimum": 35000.0})
    assert (row["price"], row["min_price"]) == (41000, 35000)


def test_property_abroad_is_left_out():
    lot = {"id": "1", "url": "https://example.pt/1", "title": "TERRENO URBANO | SÃO PAULO (BRASIL)", "concelho": "Santo Tirso"}
    assert ps.lot_listing("maximovalor", lot) is None
    assert ps.lot_listing("maximovalor", {**lot, "title": "TERRENO URBANO | RUA DO BRASIL"})["concelho"] == "Santo Tirso"


def test_a_debtors_name_is_not_the_title():
    page = "<p>Descrição Prédio urbano com 80 m2 em Moura. Documentos</p>"
    card = {"id": "e1", "url": "https://example.pt/1", "title": "NOME DE EXEMPLO", "image": None}
    assert ps.maximovalor_lot(page, card, ps.ONLINE)["title"] == "Prédio urbano com 80 m2 em Moura"


def test_a_later_page_that_fails_makes_the_scan_partial(db, fake_http):
    def handler(method, url, kw):
        return FakeResponse("down", status=500) if "tipo=2" in url else FakeResponse("<html></html>")
    fake_http(handler)
    assert REGISTRY["solventium"].func(db).scope == "partial"


def test_the_first_page_failing_is_an_error(db, fake_http):
    fake_http(lambda m, u, kw: FakeResponse("down", status=500))
    for name in ps.SELLERS:
        with pytest.raises(Exception, match="500"):
            REGISTRY[name].func(db)


def test_leiloversatil_labels_in_one_row_and_values_in_the_next(db, fake_http):
    card = f"""<article><p class="tipo_leilao">LEILÃO ELECTRÓNICO</p><a href="./?page=venda&amp;venda=12&amp;tipo=2">ACEDER</a>
      <h1 class="post_title">Leilão Eletrónico | Moradia T3 em Pombal. https://www.example.pt/</h1>Fim: {DMY} 15:00</article>"""
    sale = """<section class="section"><a href="./?page=leilao&amp;leilao=90&amp;venda=12&amp;tipo=2"><img src="/images/1.jpg"></a>
      <p class="descricao_venda_detalhe">Moradia com 90 m2, concelho de Pombal.</p><table><tr class="linha_labels">
      <td>Tempo restante</td><td>Valor Minimo</td><td>Valor Abertura</td><td>Valor Actual</td></tr><tr class="linha_values">
      <td>VENDA TERMINADA</td><td>80.000,00 €</td><td>50.000,00 €</td><td>0,00 €</td></tr></table></section>"""
    serve(fake_http, {"?tipo=2": card, "?page=venda&venda=12": sale})
    assert REGISTRY["leiloversatil"].func(db) == 1
    home = saved(db, "leiloversatil")["90"]
    assert (home["min_price"], home["current_bid"], home["raw"]["valor_abertura"]) == (80000, None, 50000)
    assert home["title"] == "Moradia T3 em Pombal." and home["concelho"] == "Pombal"


def test_inlex_drops_ended_and_forgotten_lots(db, fake_http):
    def card(i, title, label="", extra=""):
        return (f'<div class="project-single"><div class="homes">{extra}<div class="c-verba-individual-label">{label}</div></div>'
                f'<h3><a href="/verba/{i}/x">{title}</a></h3><p class="homes-address"><span>Pataias, Alcobaça</span></p></div>')

    def page(dates, values=""):
        return (f"<p>Informação Geral Tipo: Moradia Casa com 80 m2 Partilhar Facebook Morada: Rua do Exemplo GPS: 39.5, -8.9 "
                f"Ver no Mapa Negociação Datas {dates} Visitas Por marcação {values}</p><p>Outras Verbas Leilão Eletrónico "
                "Valor Base 1 000,00 €</p>")
    end = f"Data Fim 15:00 - {SOON.day} {list(ps._PT_MONTHS)[SOON.month - 1].title()}, {SOON.year}"
    serve(fake_http, {
        "tipo_verbas/1/Imoveis": card(1, "Moradia T2") + card(2, "Casa antiga") + card(3, "Loja", extra="TERMINADO")
        + card(4, "Volvo, matrícula AA-00-AA"),
        "/verba/1/x": page(end, "Valores Valor Base 60 000,00 € Valor Mínimo Venda 51 000,00 €"),
        "/verba/2/x": page("Data Início 00:00 - 22 Agosto, 2019")})
    assert REGISTRY["inlex"].func(db) == 1
    home = saved(db, "inlex")["1"]
    assert (home["price"], home["min_price"], home["concelho"], home["area_m2"]) == (60000, 51000, "Alcobaça", 80)
    assert home["date_end"][:16] == f"{SOON.date().isoformat()}T15:00" and home["raw"]["modalidade"] == ps.NEGOCIACAO


@pytest.mark.parametrize("text,iso", [("15:00 - 14 Janeiro, 2027", "2027-01-14T15:00:00"),
                                      ("11 de março de 2026", "2026-03-11T00:00:00"), ("14 Foo, 2027", None), (None, None)])
def test_long_date(text, iso):
    assert ps._long_date(text) == iso


def wheelt(fake_http, pages, info):
    def handler(method, url, kw):
        if url.endswith("get-list-info"):
            return FakeResponse(json_data={"lots": info})
        return FakeResponse(next((v for k, v in pages.items() if url.endswith(k)), "<html></html>"))
    return fake_http(handler)


def figures(**kw):
    return {"status": "open", "end_at": SOON.strftime("%Y-%m-%d 11:00:00"), **kw}


def test_leilon_lists_the_lots_themselves(db, fake_http):
    def lot(i, title, over=False):
        return (f'<li class="lot" data-lot-id="{i}"><h2><a href="https://www.leilon.pt/pt/auction/lot/id/{i}">{title}</a></h2>'
                f'<div class="type">Carta Fechada</div><div class="description">Processo 999981/25.1T8VNF, Amarante</div>'
                + ('<p class="value terminated"></p>' if over else "") + "</li>")
    wheelt(fake_http, {"list?page=1": lot(1, "Moradia T3 | Amarante") + lot(2, "Prédio rústico", over=True) + lot(3, "Renault Clio")
                       + lot(4, "Terreno em Amarante")},
           {"1": figures(complete_amount="50000.00", reserve_amount="42500.00", base_amount="25000", licitation_amount="0"),
            "4": figures(status="closed", base_amount="10")})
    assert REGISTRY["leilon"].func(db) == 1
    home = saved(db, "leilon")["1"]
    assert (home["price"], home["min_price"], home["current_bid"], home["concelho"]) == (50000, 42500, None, "Amarante")
    assert home["raw"]["modalidade"] == ps.CARTA and home["raw"]["processo"] == "999981/25.1T8VNF"


@pytest.mark.parametrize("name", ["cparaiso", "leilosil"])
def test_a_sale_with_one_lot_opens_on_the_lot(db, fake_http, name):
    def sale(slug, when):
        return (f'<li><div class="title"><h2><a href="https://example.pt/pt/leiloes/{slug}">Moradia</a></h2></div>'
                f'<div class="lot-auction-type-container"><img title="Leilão Online"></div><span class="date-count">{when}</span></li>')
    lot = ('<h1 class="logo"></h1><h1>Moradia V3 - Freguesia de Vestiária, Concelho de Alcobaça</h1><div id="lot_62"></div>'
           '<div class="lot-view"><div class="description">Verba 01: Prédio urbano, área total de 183m2</div></div>')
    session = wheelt(fake_http, {"list?page=1": sale("aberta", "Termina a 14/12/2026") + sale("fechada", "Terminou a 01/12/2026"),
                                 "/aberta": lot}, {"62": figures(base_amount="92736.03", licitation_amount="94000")})
    assert REGISTRY[name].func(db) == 1
    home = saved(db, name)["62"]
    assert (home["price"], home["current_bid"], home["concelho"]) == (92736.03, 94000, "Alcobaça")
    assert home["raw"]["modalidade"] == ps.ONLINE and home["url"].endswith("/aberta")
    assert not any("fechada" in c[1] for c in session.calls)


def test_justavenda(db, fake_http):
    def card(i, status, title="Moradia T2"):
        return (f'<div id="auction-{i}"><span class="uppercase">Leilão Online</span><span class="status-label">{status}</span>'
                f'<div class="item-description">{title}</div><p>Fim da venda {DMY} 15:00 Valor Base: 4.335,00 € Última oferta: '
                '4.335,00 € Morada: Rua do Exemplo Distrito: Santarém Concelho: Cartaxo Freguesia: Ereira GPS: 39.16, -8.86</p></div>')
    serve(fake_http, {"/vendas/": card(1, "Leilão iniciado") + card(2, "Leilão terminado") + card(3, "Leilão iniciado", "Ford Transit")})
    assert REGISTRY["justavenda"].func(db) == 1
    home = saved(db, "justavenda")["1"]
    assert (home["price"], home["current_bid"], home["concelho"], home["district"]) == (4335, None, "Cartaxo", "Santarém")
    assert home["date_end"][:16] == f"{SOON.date().isoformat()}T15:00"


def test_every_seller_is_registered_everywhere():
    from letters import PT_SELLER_SOURCES
    from source_validation import CATALOG
    assert set(ps.SELLERS) == PT_SELLER_SOURCES
    assert all(REGISTRY[n].default and n in CATALOG for n in (*ps.SELLERS, "camaras"))
