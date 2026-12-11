import pytest

from datetime import datetime, timedelta, timezone

from scoring import categorize, market_value_as_is, market_value_estimate, score, score_detail


def item(**kw):
    base = {"source": "eleiloes", "country": "PT", "title": "", "description": ""}
    base.update(kw)
    return base


def test_fractional_share_with_spaces_scores_zero():
    # This listing was #2 in the old report with a score of 95.
    sc, reasons = score(item(title="1 / 2 (Um Meio) Prédio Urbano, casas baixas",
                             price=30900, current_bid=15450))
    assert sc == 0 and "fractional" in reasons[0]


def test_raw_proindiviso_flag_scores_zero():
    # Aliseda sets raw["proindiviso"]=True without injecting text; scorer must respect it.
    import json
    sc, reasons = score(item(
        source="aliseda", country="ES",
        title="Vivienda en Tarragona, calle PRAT DE LA RIBA 0",
        description="Gran oportunidad.",
        price=28640, area_m2=97,
        raw_json=json.dumps({"proindiviso": True}),
    ))
    assert sc == 0 and "proindiviso" in reasons[0]


def test_raw_nuda_propiedad_flag_scores_zero():
    # Fotocasa sets raw["nuda_propiedad"]=True for isBareOwnership listings;
    # other goals still skip them; Bare ownership ranks them.
    import json
    row = item(
        source="fotocasa", country="ES",
        title="Casa en Madrid, Calle Mayor",
        description="Magnífica vivienda.",
        price=45000, area_m2=90,
        raw_json=json.dumps({"nuda_propiedad": True}),
    )
    sc, reasons = score(row)
    assert sc == 0 and "usufruct" in reasons[0]
    bare, bare_why = score(row, mode="bare")
    assert bare > 0 and any("bare ownership" in r.lower() or "nuda" in r.lower() for r in bare_why)


def test_placeholder_price_scores_zero():
    # €1 base-bid tokens (fotocasa, imot, pvp etc.) must never score.
    for price in [1, 2, 50, 99]:
        sc, reasons = score(item(title="Terreno en Córdoba", price=price, area_m2=500000))
        assert sc == 0 and "placeholder" in reasons[0], f"price={price} slipped through: {reasons}"


def test_prices_above_floor_are_not_skipped():
    sc, _ = score(item(title="Moradia T2", price=100, area_m2=80))
    # €100 is at the floor — it should at minimum not be caught by the placeholder filter
    # (it may still score 0 for other reasons, but not the placeholder reason)
    sc2, reasons2 = score(item(title="Moradia T2", price=99, area_m2=80))
    assert sc2 == 0 and "placeholder" in reasons2[0]


def test_french_judicial_sources_get_forced_sale_bonus():
    # licitor (source="france") and encheres_publiques are court-mandated sales
    # and must score the same +6 forced-sale bonus as citius/zvg/pvp_giustizia.
    sc_fr, reasons_fr = score(item(source="france", country="FR",
                                   title="Maison à Voutezac", price=15000, area_m2=120))
    sc_pt, reasons_pt = score(item(source="citius", country="PT",
                                   title="Moradia em Guarda", price=15000, area_m2=120))
    assert any("forced sale" in r for r in reasons_fr), f"no forced-sale reason: {reasons_fr}"
    assert any("forced sale" in r for r in reasons_pt)
    # both get the bonus — FR score may differ due to country-specific factors
    assert sc_fr > 0 and sc_pt > 0


def test_notaires_judicial_flag_gets_forced_sale_bonus():
    import json
    sc_jud, reasons = score(item(source="notaires", country="FR",
                                 title="Maison à Seix", price=24000, area_m2=150,
                                 raw_json=json.dumps({"judicial": True})))
    sc_vol, _ = score(item(source="notaires", country="FR",
                           title="Maison à Seix", price=24000, area_m2=150))
    assert any("forced sale" in r for r in reasons), f"no forced-sale reason: {reasons}"
    assert sc_jud > sc_vol


def test_an_investment_home_counts_a_judicial_flag_as_no_minimum_bid():
    import json
    house = dict(source="notaires", country="FR", title="Maison à Seix", tipo="moradia",
                 price=24000, area_m2=150)
    flagged, reasons = score_detail(
        {**house, "raw_json": json.dumps({"judicial": True})}, mode="invest")
    plain, plain_reasons = score_detail(house, mode="invest")
    assert "no minimum bid" in reasons
    assert "no minimum bid" not in plain_reasons
    assert flagged > plain
    with_min, min_reasons = score_detail(
        {**house, "min_price": 20000, "raw_json": json.dumps({"judicial": True})}, mode="invest")
    assert "no minimum bid" not in min_reasons
    assert with_min < flagged


def test_dates_in_titles_are_not_fractions():
    sc, _ = score(item(title="Moradia penhorada em 11/2023", price=20000))
    assert sc > 0


def test_any_share_is_a_fraction_but_not_dates_or_case_numbers():
    from scoring import is_fractional_share as share, is_percent_share, score_detail
    assert share("29/84 DE IMOVEL EM GASIELAS, TOURIM")
    assert share("Venda de parte de bem(4986/100000)-prédio urbano")
    assert share("Direito de 3/32 em três prédios")
    assert share("1/10 do prédio urbano")
    assert share("quota de 9/16")
    assert share("1/112 avos do imóvel")
    assert not share("Moradia penhorada em 01/2025")
    assert not share("Online Auction Loja · Rio de Mouro, Sintra - 115.000,00 € Portugal DMI-1039/2026")
    assert not share("Citius judicial sale 1436/19.9T8VRL.1")
    assert not share("Processo 12/18.0T8PRT, moradia")
    assert not share("Moradia T3 no nº 12/14 da Rua Direita")          # house numbers
    assert not share("Loja na Rua do Sol, n.º 3/5")
    assert share("1 / 2 (Um Meio) Prédio Urbano")
    # Body-only share wording goes through the one scorer.
    for desc in ("Vende-se o quinhão hereditário do imóvel",
                 "Direito e ação sobre a fracção autónoma",
                 "Trata-se de metade da habitação do 2º andar"):
        sc, reasons = score_detail(item(title="Prédio urbano em Moura", price=20000, area_m2=90,
                                        description=desc))
        assert sc == 0 and "fractional" in reasons[0], desc
    assert is_percent_share("quinhão hereditário da herança")
    assert is_percent_share("direito e ação sobre o prédio")


def test_percent_share_of_solar_or_inmueble_is_caught():
    from scoring import is_percent_share
    assert is_percent_share("Solar, el cual, esta a la venta el 23% del solar.")
    assert is_percent_share("Se vende el 50% del inmueble")
    assert is_percent_share("Transmisión del 40% de la finca")
    assert not is_percent_share("Piso de 90m2 en el centro de Madrid, reformado")
    # fraction patterns: "1/6 de INDIVISO", "1/2 del inmueble"
    assert is_percent_share("Vendo 1/6 de INDIVISO. Inversores o gente especializada en compra de indivisos.")
    assert is_percent_share("Se vende 1/2 del inmueble ubicado en Madrid")
    assert is_percent_share("Transmisión de 3/4 de la finca registral")
    # bare "indiviso" word
    assert is_percent_share("Piso en indiviso, se vende participación")
    assert is_percent_share("VENDA DE 50% DO DIREITO DA PROPRIEDADE DA MORADIA")
    assert is_percent_share("Em venda apenas 50% do imóvel")
    assert not is_percent_share("Abre a 50% do valor base")
    assert is_percent_share("Subasta del 50% sobre vivienda unifamiliar")
    assert is_percent_share("8,333333% NUDA PROP. VIVIENDA EN CADIZ")
    assert is_percent_share("33,33% PLENO DOMINIO VIVIENDA EN MADRID")


def test_a_leilosoc_proportion_of_land_is_not_the_whole():
    from scoring import is_percent_share, score_detail
    title = "Proporção de Terreno com 23 Hectares · Quinta do Anjo, Palmela"
    desc = ("Proporção de Terreno de mato com Área Total de 23 hectares. "
            "O bem em venda não constitui uma propriedade plena, apenas uma parte do mesmo.")
    assert is_percent_share(title)
    assert is_percent_share(desc)
    sc, reasons = score_detail(item(title=title, description=desc, price=52500,
                                    area_m2=230000, source="leilosoc", country="PT",
                                    tipo="terreno"))
    assert sc == 0 and "fractional" in reasons[0]


def test_vacant_is_not_occupied():
    vacant, r1 = score(item(title="Moradia", description="Imóvel devoluto e desocupado", price=20000))
    occupied, r2 = score(item(title="Moradia", description="Imóvel arrendado", price=20000))
    negated, r3 = score(item(title="Moradia", description="O imóvel não se encontra arrendado", price=20000))
    assert "vacant (devoluto)" in r1 and "occupied/tenanted" not in r1
    assert "occupied/tenanted" in r2
    assert "occupied/tenanted" not in r3
    assert vacant > negated > occupied


def test_casal_is_not_a_house():
    _, reasons = score(item(title="Prédio rústico denominado Fontainhas - Casal do Mato",
                            source="citius"))
    assert "full dwelling" not in reasons


def test_no_minimum_bonus_counted_once():
    _, reasons = score(item(title="Prédio", source="citius", price=12000))
    assert reasons.count("no minimum bid") == 1
    _, no_price = score(item(title="Prédio", source="citius", price=None))
    assert "no price — you set your offer" in no_price and "no minimum bid" not in no_price
    _, low_min = score(item(title="Prédio", source="citius", price=12000, min_price=200))
    assert "min bid only €200" in low_min and "no minimum bid" not in low_min


def test_no_price_on_an_offer_sale_is_a_chance():
    # Carta fechada / negociação particular: you name the price, so a missing
    # price is an opening, not a gap.
    home = "Prédio urbano, casa de habitação"
    sealed, r_sealed = score(item(title=home, price=0, source="citius",
                                  description="Venda mediante proposta em carta fechada"))
    private, r_private = score(item(title=home, price=None, source="citius",
                                    description="Venda por negociação particular"))
    assert "no price — you set your offer" in r_sealed and "sealed-bid (carta fechada)" in r_sealed
    assert "no price — you set your offer" in r_private
    assert sealed >= 60 and private >= 40   # the old 80 and 70, on the spread scale
    # an online listing whose price we simply did not read gets no such bonus
    _, r_online = score(item(title="Moradia", source="leilosoc"))
    assert "no price — you set your offer" not in r_online


def test_no_price_without_an_offer_sale_is_capped():
    """Cards that are not forced sales and publish no figure stay under the board."""
    from scoring import NO_PRICE_CAP, NO_PRICE_OFFER_CAP, property_kind, condition
    bare, r_bare = score(item(title="Historische eengezinswoning in Barby",
                              source="fotocasa", country="DE", price=None,
                              concelho="Barby"))
    assert "price unknown — cannot judge cheapness" in r_bare
    assert "no price — you set your offer" not in r_bare
    assert bare <= NO_PRICE_CAP
    # Dutch notarial lots are forced sales with no asking price: a lead, capped.
    nl, r_nl = score(item(title="Woonhuis in Barby", source="veilingnotaris", country="NL",
                          price=None, concelho="Barby"))
    assert "no price — you set your offer" in r_nl and nl <= NO_PRICE_OFFER_CAP
    # Commercial space is not a home, even when the platform lists it as vastgoed.
    assert property_kind(item(title="Warffum, Noorderstraat 11 (Bedrijfsruimte)",
                              description="Type: Bedrijfsruimte")) == "other"
    assert property_kind(item(title="Huis te koop in Trazegnies", country="BE")) == "home"
    assert property_kind(item(title="Bungalow 3 chambres à Huy", country="BE")) == "home"
    assert condition(item(title="Vlaardingen, Diepenbrockstraat 5 (Kluswoning)")) == "some"


def test_a_loja_t0_is_a_shop_not_a_home():
    """Whitestar's Loja T0 used to classify as home because T0 is a typology."""
    from scoring import property_kind, score_detail
    shop = item(title="Loja T0, Valença, Cristelo Covo E Arão", tipo="loja",
                price=67000, area_m2=196, source="whitestar")
    assert property_kind(shop) == "other"
    assert score_detail(shop, mode="invest")[0] == 0
    assert property_kind(item(title="Moradia T3 com loja no rés-do-chão", tipo="moradia",
                              price=50000, area_m2=120)) == "home"


def test_no_price_and_no_floor_court_homes_are_capped():
    from scoring import (MISSING_FLOOR_CAP, NO_PRICE_OFFER_CAP, OFF_WESTERN_CAP,
                         display_score, score_detail)
    court = item(title="Vivienda en Pontevedra", source="spain", country="ES",
                 price=None, area_m2=None, description="Finca urbana vivienda")
    sc, why = score_detail(court, mode="home")
    assert "no price — you set your offer" in why and sc <= NO_PRICE_OFFER_CAP
    assert display_score(sc) <= 60
    mild = {"heat": {"ssp245_2081-2100": 28}, "hot_days": {"rcp45_2071-2100": 0},
            "water_km": 2.0, "fire": {}, "flood": {}}
    no_floor = item(title="Maison à Hennebont", source="france", country="FR",
                    price=58000, area_m2=None, description="Une maison d'habitation",
                    climate=mild)
    sc2, why2 = score_detail(no_floor, mode="home")
    assert any("floor area not established" in r for r in why2) and sc2 <= MISSING_FLOOR_CAP
    azores = item(title="Moradia T2", price=20000, area_m2=80,
                  description="Casa em bom estado. Comarca dos Açores, código postal 9680-011")
    sc3, _ = score_detail(azores, mode="home")
    assert sc3 <= OFF_WESTERN_CAP


def test_price_outweighs_how_the_court_sells():
    court = dict(source="citius", description="Venda mediante proposta em carta fechada")
    dear_court, r_dear = score(item(title="Fracção - habitação no 3º andar", price=97500, **court))
    cheap_online, _ = score(item(title="Moradia", price=12000, concelho="Guarda"))
    assert "€97,500 — not a low price" in r_dear
    assert dear_court < cheap_online and cheap_online >= 60   # the old 80, on the spread scale


def test_half_shares_and_furniture():
    for title in ("Metade da fracção autónoma identificada pela letra A",
                  "Metade ( da habitação do 2º andar direito"):
        sc, reasons = score(item(title=title, price=46750))
        assert sc == 0 and "fractional" in reasons[0], title
    from scoring import property_kind as kind
    assert kind(item(title="Mobiliário de habitação", price=1270)) == "other"
    assert kind(item(title="Móveis de Habitação")) == "other"
    assert kind(item(title="Mobília de casa")) == "other"
    assert kind(item(title="Moradia T3 com mobiliário")) == "home"   # names the building first
    assert kind(item(title="Casa com mobília")) == "home"


def test_what_the_portal_says_is_not_property():
    # e-leilões typed this machine as a flat (subtype 22 of equipment, type 5).
    from scoring import property_kind as kind
    machine = item(title="Máquina de calcanheiras", tipo="equipamento", price=4250)
    assert categorize(machine) == "outros" and kind(machine) == "other"
    assert categorize(item(title="Mobília de casa", tipo="mobiliario")) == "outros"


def test_eleiloes_types_depend_on_the_main_type():
    from sources.pt import eleiloes_tipo
    assert eleiloes_tipo({"tipoId": 1, "subtipoId": 2}) == "moradia"       # was "loja/escritorio"
    assert eleiloes_tipo({"tipoId": 1, "subtipoId": 1}) == "apartamento"
    assert eleiloes_tipo({"tipoId": 1, "subtipoId": 27}) == "terreno_rustico"
    assert eleiloes_tipo({"tipoId": 5, "subtipoId": 22}) == "equipamento"  # not an apartment
    assert eleiloes_tipo({"tipoId": 4, "subtipoId": 16}) == "mobiliario"
    assert eleiloes_tipo({"tipoId": 6, "subtipoId": 37}) == "direitos"
    assert eleiloes_tipo({"subtipoId": 21}) == "moradia"                   # no tipoId: as before


def test_urgency_works_with_naive_dates():
    soon = (datetime.now(timezone.utc) + timedelta(days=2)).replace(tzinfo=None).isoformat()
    _, reasons = score(item(title="Moradia", price=20000, date_end=soon))
    assert any("urgent" in r for r in reasons)


def test_open_ended_portal_home_is_capped_below_dated_court_sales():
    """Pisos-style ads with no deadline used to fill My home at display 100."""
    from scoring import OPEN_ENDED_HOME_CAP
    portal = item(source="pisos", country="ES", title="Casa T3",
                  description="Vivienda en buen estado", price=40000, area_m2=100)
    court = item(source="financas", country="PT", title="Moradia T3 em bom estado",
                 description="Fração habitação", price=50000, area_m2=120,
                 date_end="2030-06-01T10:00:00")
    sc_p, why_p = score(portal)
    sc_c, why_c = score(court)
    assert any("open-ended sale ad" in r for r in why_p)
    assert not any("open-ended sale ad" in r for r in why_c)
    assert 0 < sc_p <= OPEN_ENDED_HOME_CAP
    assert sc_c > sc_p
    # A portal that publishes a deadline keeps its full score (no open-ended cap).
    dated_portal, why_d = score({**portal, "date_end": "2030-06-01T10:00:00"})
    assert not any("open-ended sale ad" in r for r in why_d)
    assert dated_portal > sc_p


def test_open_ended_portal_invest_is_capped_below_dated_court_sales():
    """Whitestar-style ads with no deadline used to fill Invest at display 100."""
    from scoring import OPEN_ENDED_INVEST_CAP
    portal = item(source="whitestar", country="PT", title="Apartamento T3",
                  description="Apartamento em bom estado", price=40000, area_m2=100,
                  concelho="Lisboa")
    court = item(source="financas", country="PT", title="Apartamento T3 em bom estado",
                 description="Fração habitação", price=50000, area_m2=120,
                 concelho="Lisboa", date_end="2030-06-01T10:00:00")
    sc_p, why_p = score(portal, mode="invest")
    sc_c, why_c = score(court, mode="invest")
    assert any("open-ended sale ad" in r for r in why_p)
    assert not any("open-ended sale ad" in r for r in why_c)
    assert 0 < sc_p <= OPEN_ENDED_INVEST_CAP
    assert sc_c > sc_p
    dated_portal, why_d = score({**portal, "date_end": "2030-06-01T10:00:00"}, mode="invest")
    assert not any("open-ended sale ad" in r for r in why_d)
    assert dated_portal > sc_p


def test_no_bids_yet_is_only_for_auctions_not_portal_asking_prices():
    portal, why_p = score_detail(item(source="pisos", country="ES", title="Casa",
                                      price=40000, area_m2=100))
    auction, why_a = score_detail(item(source="citius", title="Moradia",
                                       price=40000, area_m2=100))
    assert "no bids yet" not in why_p
    assert "no bids yet" in why_a
    assert auction > portal


def test_price_drop_bonus():
    from scoring import score_detail
    base, _ = score_detail(item(title="Moradia", price=20000))
    dropped, reasons = score_detail(item(title="Moradia", price=20000, price_drop_pct=30))
    assert dropped == base + 10 and any("price cut" in r for r in reasons)


def test_market_value_matches_place_exactly():
    assert market_value_estimate(item(area_m2=100, concelho="Porto")) == 310000
    assert market_value_estimate(item(area_m2=100, concelho="Porto de Mós")) is None
    assert market_value_estimate(item(area_m2=100, concelho="Setúbal")) == 220000
    assert market_value_estimate(item(area_m2=100, concelho="Lisboa (Santa Maria Maior)")) == 420000
    assert market_value_estimate(item(area_m2=100, concelho="a")) is None
    house = item(area_m2=100, concelho="Porto", tipo="moradia", title="Moradia")
    standing = market_value_as_is(house)
    assert standing["after_work"] == 310000
    assert standing["amount"] == 310000 * 0.75          # condition not stated
    assert standing["amount"] <= standing["after_work"]
    assert "Estimate" in standing["note"] and "not a bid" in standing["note"]
    heavy = market_value_as_is({**house, "description": "para recuperação total, em ruína"})
    assert heavy["amount"] < standing["amount"] <= heavy["after_work"]


def test_categorize():
    assert categorize(item(title="Prédio com auditório")) == "imoveis"
    assert categorize(item(title="Audi A4 2015")) == "outros"
    assert categorize(item(title="Anel em ouro")) == "ouro_joias"
    assert categorize(item(title="Lote composto por lamina de ouro de 999.9‰.")) == "ouro_joias"
    assert categorize(item(title="Peças de Ouro e Relojoaria - Lisboa (V.6 - Cautela)")) == "ouro_joias"
    # A place called Ouro, or the river Douro, is not a jewelry lot.
    assert categorize(item(title="Moradia na Quinta do Ouro, Ourém")) == "imoveis"
    assert categorize(item(title="Prédio urbano sito na Rua do Ouro, Lisboa")) == "imoveis"
    assert categorize(item(title="Moradia em Ervedosa do Douro")) == "imoveis"
    assert categorize(item(title="Loja", tipo="loja")) == "imoveis"
    assert categorize(item(title="Vivienda en Loja", tipo="inmueble")) == "imoveis"
    assert categorize(item(title="3 dormitorios en Valencia", tipo="Piso")) == "imoveis"
    assert categorize(item(title="Une maison avec jardin", tipo="")) == "imoveis"
    assert categorize(item(title="Terrain à bâtir", tipo="")) == "imoveis"


def test_occupancy_from_the_detail_page_wins():
    import json
    raw = lambda occ: json.dumps({"occupation": occ})
    _, occupied = score(item(title="Vivienda", raw_json=raw("occupied")))
    assert "occupied/tenanted" in occupied
    # the page says vacant, so an "ocupado" elsewhere in the text does not count
    _, vacant = score(item(title="Vivienda", description="antes ocupado", raw_json=raw("vacant")))
    assert "occupied/tenanted" not in vacant and "vacant (devoluto)" in vacant
    _, french = score(item(title="Appartement occupé par le locataire"))
    assert "occupied/tenanted" in french
    _, libre = score(item(title="Maison libre de toute occupation"))
    assert "occupied/tenanted" not in libre and "vacant (devoluto)" in libre
    habitual = item(title="Vivienda", country="ES", raw_json=json.dumps({"vivienda_habitual": "Sí"}))
    _, why = score(habitual)
    assert "debtor's main home" in " ".join(why) and "occupied/tenanted" in why
    # A posesoria that says vacant is more precise than the main-home mark.
    empty = item(title="Vivienda", country="ES", raw_json=json.dumps(
        {"vivienda_habitual": "Sí", "occupation": "vacant"}))
    _, why = score(empty)
    assert "occupied/tenanted" not in why and "debtor's main home" in " ".join(why)


def test_a_catastro_dwelling_fills_a_missing_floor():
    import json
    raw = json.dumps({"catastro": {"use": "Residencial", "built_m2": 77, "year": 1978,
                                   "units": [{"use": "VIVIENDA", "m2": 77}]},
                      "ano_construcao": None})
    sc, why = score(item(title="Vivienda en Oviedo", country="ES", area_m2=0, price=20000,
                         raw_json=raw))
    text = " ".join(why)
    assert "77 m² from Catastro" in text and "size unknown" not in text and sc > 0
    from scoring import built_year
    assert built_year(item(raw_json=raw)) == 1978
    two = item(title="Vivienda", country="ES", area_m2=0, raw_json=json.dumps({
        "catastro": {"units": [{"use": "VIVIENDA", "m2": 40}, {"use": "VIVIENDA", "m2": 40}]}}))
    _, why = score(two)
    assert "2 dwellings" in " ".join(why) and "size unknown" in " ".join(why)


def test_a_stored_availability_counts_as_occupied_or_vacant():
    from scoring import _occupation
    assert _occupation({"raw_json": '{"disponibilita": ["LIBER"]}'}) == "vacant"
    assert _occupation({"raw_json": '{"disponibilita": ["OCCUP"]}'}) == "occupied"
    assert _occupation({"raw_json": '{"disponibilita": ["OCCST"]}'}) == "occupied"
    assert _occupation({"raw_json": '{"disponibilita": ["LIBER", "OCCUP"]}'}) == "occupied"
    assert _occupation({"raw_json": '{"disponibilita": ["NON_SPECIFICATA"]}'}) is None
    assert _occupation({"raw_json": '{"situacion_posesoria": "Ocupantes sin derecho de permanencia"}'}) == "occupied"
    assert _occupation({"raw_json": '{"situacion_posesoria": "No consta"}'}) is None
    # The page's own mark wins over a stray word in the description.
    assert _occupation({"raw_json": '{"occupation": "vacant", "disponibilita": ["OCCUP"]}'}) == "vacant"


def test_score_bounds():
    sc, _ = score(item(title="Moradia devoluta", source="citius", price=5000, area_m2=200,
                       description="venda por propostas em carta fechada"))
    assert 0 <= sc <= 100


# ─── What we are looking for: homes and plots at ridiculous prices ───────────

def test_what_a_listing_is():
    from scoring import property_kind as kind
    assert kind(item(title="Moradia T3 em Seia")) == "home"
    assert kind(item(title="Apartamento T2")) == "home"
    assert kind(item(title="Loja no rés-do-chão")) == "other"          # not a home because of "rés-do-chão"
    assert kind(item(title="Garagem no piso -1")) == "other"
    shop = item(title="EL LOCAL BAJO de la casa número nueve de la calle San Simón",
                description="Ocupa una superficie de dieciséis metros cuadrados.")
    assert kind(shop) == "other"
    assert score(shop)[0] == 0
    assert kind(item(title="Moradia T3 com loja no rés-do-chão")) == "home"
    assert kind(item(title="Prédio rústico denominado Fontainhas", area_m2=800)) == "rural_plot"
    assert kind(item(title="Terreno para construção")) == "urban_plot"
    assert kind(item(title="Lote 3 - Imóvel")) is None                   # an auction lot, not a building plot
    assert kind(item(title="Terreno", area_m2=20000)) == "rural_plot"
    assert kind(item(title="Terreno", area_m2=600)) == "urban_plot"
    assert kind(item(title="Solar do século XVIII")) is None             # a manor, in Portugal
    assert kind(item(title="Solar en Sevilla", country="ES")) == "urban_plot"
    assert kind(item(title="Prédio urbano", tipo="moradia")) == "home"
    assert kind(item(title="Prédio urbano", description="destinado a habitação")) == "home"
    assert kind(item(title="Imóvel", tipo="loja/escritorio")) == "other"


def test_rural_plots_must_be_big_and_cheap():
    # Plots are ranked on Investment land (mode="land"); My home ranks homes.
    land = lambda **kw: score(item(**kw), mode="land")   # noqa: E731
    _, r_small = land(title="Prédio rústico", area_m2=3000, price=1500)
    big_cheap, r_big = land(title="Prédio rústico", area_m2=30000, price=4500)    # €0.15/m²
    big_dear, r_dear = land(title="Prédio rústico", area_m2=30000, price=45000)   # €1.50/m²
    _, r_unknown = land(title="Prédio rústico", price=4500)
    assert "rural plot too small (3 000 m² < 1.0 ha)" in r_small
    assert "medium rural plot (3.0 ha)" in r_big and "very cheap land (€0.15/m²)" in r_big
    assert "dear for rural land (€1.50/m²)" in r_dear
    assert "rural plot, size unknown" in r_unknown
    # Shown scores squash anything under the line to 0; the rank (raw points)
    # still puts a cheap plot above an unknown size above a plot that is too small.
    order = [score_detail(item(**kw), mode="land")[0] for kw in (
        dict(title="Prédio rústico", area_m2=30000, price=4500),
        dict(title="Prédio rústico", price=4500),
        dict(title="Prédio rústico", area_m2=3000, price=1500))]
    assert order == sorted(order, reverse=True) and len(set(order)) == 3
    assert big_cheap > big_dear
    # the limits come from Settings (config filters)
    _, relaxed = score(item(title="Prédio rústico", area_m2=3000, price=1500), mode="land",
                       targets={"rural_min_m2": 2000, "rural_max_eur_m2": 1})
    assert "medium rural plot (3 000 m²)" in relaxed and "very cheap land (€0.50/m²)" in relaxed


def test_each_tab_ranks_one_thing():
    """My home ranks homes, Investment land ranks plots: neither crowds out the
    other's list, and each says where the listing does belong."""
    from scoring import score_detail
    home = item(title="Moradia T3", area_m2=120, price=20000, description="Em bom estado. No centro da vila.")
    plot = item(title="Prédio rústico", area_m2=30000, price=4500, description="Terreno que confronta com o rio.")
    on_home = score_detail(plot)
    on_land = score_detail(home, mode="land")
    assert on_home[0] <= 40 and "a plot, not a place to live — see Investment land" in on_home[1]
    assert on_land[0] <= 40 and "a home, not land — see My home or Investment home" in on_land[1]
    assert score_detail(home)[0] > 40 and score_detail(plot, mode="land")[0] > 40


def test_homes_in_good_places_without_heavy_work():
    base = dict(title="Moradia", price=20000, area_m2=100)
    ruin, r_ruin = score(item(**base, description="Moradia em ruínas, para recuperar"))
    works, r_works = score(item(**base, description="Necessita de obras"))
    good, r_good = score(item(**base, description="Em bom estado de conservação"))
    plain, r_plain = score(item(**base))
    negated, r_negated = score(item(**base, description="Não necessita de obras"))
    assert "needs heavy work (ruin / full rebuild)" in r_ruin and "needs some work" in r_works
    assert "good condition" in r_good and "needs some work" not in r_negated
    assert "condition not stated — assume it needs work" in r_plain
    assert good > plain > works > ruin

    isolated, r_iso = score(item(**base, description="Casa em lugar isolado"))
    central, r_central = score(item(**base, description="No centro histórico"))
    town, r_town = score(item(**base, concelho="Guarda"))
    village, r_village = score(item(**base, district="Guarda"))   # a village in the Guarda district
    assert "isolated location" in r_iso and "good location (centro histórico)" in r_central
    assert any(r.startswith("in Guarda") for r in r_town)
    assert not any(r.startswith("in Guarda") for r in r_village)
    assert central > plain > isolated and town > village


def test_italian_condition_words_and_silent_cards():
    """Italian auction cards rarely say the state; when they do, catch it. Silent
    cards must not outrank a home that admits it needs work."""
    from scoring import condition
    assert condition({"title": "Appartamento", "description": "allo stato attuale non abitabile"}) == "heavy"
    assert condition({"title": "Casa", "description": "immobile al grezzo, priva di tramezzatura"}) == "heavy"
    assert condition({"title": "Abitazione", "description": "necessita di lavori di manutenzione"}) == "some"
    assert condition({"title": "Casa", "description": "immobile degradato, in stato di degrado"}) == "some"
    assert condition({"title": "Casa", "description": "molto degradato"}) == "heavy"
    # Live board misses (Sept/Oct 2026): plurals, "pessime condizioni", shells, collapsing.
    assert condition({"title": "Appartamento", "description": "soppalchi non abitabili"}) == "heavy"
    assert condition({"title": "Abitazione", "description": "in pessime condizioni di manutenzione"}) == "heavy"
    assert condition({"title": "Rustico", "description": "immobile diruto, edificio cadente"}) == "heavy"
    assert condition({"title": "Casa", "description": "fabbricato pericolante, in rovina"}) == "heavy"
    assert condition({"title": "Abitazione (collabente)", "description": ""}) == "heavy"
    assert condition({"title": "Abitazione", "description": "intera proprietà di un rustico di 121 mq"}) == "heavy"
    # Plural shells (Albosaggia): "n. 2 rustici" is not a liveable home.
    assert condition({"title": "Abitazione",
                      "description": "n. 2 rustici e n. 1 terreno agricolo"}) == "heavy"
    assert condition({"title": "Casa", "description": "fabbricato incompiuto, non ultimato"}) == "heavy"
    assert condition({"title": "Appartamento",
                      "description": "Stato di manutenzione scadente. Presenza di abusi"}) == "some"
    # "sottotetto abitabile" is a room, not proof the house is sound.
    assert condition({"title": "Casa", "description": "con seminterrato e sottotetto abitabile"}) == "unknown"
    assert condition({"title": "Casa", "description": "appartamento abitabile in buono stato"}) == "good"
    # Fener trap: the building was renovated, not this flat's finish.
    assert condition({
        "title": "Appartamento",
        "description": "Piano secondo di edificio ristrutturato. Condizioni buone",
    }) == "unknown"
    assert condition({
        "title": "Appartamento",
        "description": "appartamento ristrutturato in buono stato",
    }) == "good"
    base = dict(source="pvp_giustizia", country="IT", title="Abitazione di tipo civile",
                price=8000, area_m2=90, concelho="Talamona")
    silent, r_silent = score(item(**base))
    stated, _ = score(item(**base, description="da ristrutturare"))
    sound, _ = score(item(**base, description="in buono stato"))
    assert "condition not stated — assume it needs work" in r_silent
    assert sound > silent > stated


def test_condition_words_in_fr_pt_es_hr():
    from scoring import condition
    assert condition({"title": "Maison", "description": "partiellement en travaux"}) == "some"
    assert condition({"title": "Immeuble", "description": "trois appartements en travaux"}) == "some"
    assert condition({"title": "Moradia", "description": "Estado: novo"}) == "good"
    assert condition({"title": "Piso", "description": "vivienda en mal estado"}) == "heavy"
    assert condition({"title": "Kuća", "description": "ruševina, dotrajala"}) == "heavy"
    assert condition({"title": "Kuća", "description": "potrebno renoviranje"}) == "some"


def test_land_is_not_priced_like_buildings():
    # A flat's gap to the local €/m² is the Investment home goal.
    _, plot = score(item(title="Terreno para construção", area_m2=2000, concelho="Porto", price=50000))
    _, home = score(item(title="Apartamento", area_m2=80, concelho="Porto", price=50000))
    _, invested = score(item(title="Apartamento", area_m2=80, concelho="Porto", price=50000), mode="invest")
    assert not any("below local prices" in r for r in plot)
    assert not any("below local prices" in r for r in home)
    assert any("below local prices all-in" in r for r in invested)


def test_a_home_bigger_than_1000_m2_is_valued_as_a_building_on_the_investment_goal(monkeypatch):
    import scoring
    monkeypatch.setattr(scoring, "local_price", lambda item: (1000, "test €/m²"))
    house = dict(title="Moradia isolada", description="em bom estado", concelho="Guarda", price=20000)
    _, floor = score(item(**house, area_m2=150), mode="invest")
    _, scraped = score(item(**house, area_m2=20000), mode="invest")
    _, lived = score(item(**house, area_m2=150))
    assert any("below local prices all-in" in r for r in floor)
    # A capped 250 m² building with unpriced repairs is not a discount claim (6B).
    assert not any("below local prices all-in" in r for r in scraped)
    assert any("discount not established" in r for r in scraped)
    assert not any("below local prices" in r for r in lived)


def test_shops_and_garages_are_not_the_goal():
    shop, r_shop = score(item(title="Loja comercial", price=10000))
    home, _ = score(item(title="Moradia", price=10000))
    assert any("not a home or plot" in r for r in r_shop) and home - shop >= 30


def test_cheaper_is_better():
    very, r_very = score(item(title="Moradia", price=4000))
    dear, _ = score(item(title="Moradia", price=55000))
    assert "very cheap: €4,000" in r_very and very > dear
    # what you would pay: the current bid, not the base value
    _, r_bid = score(item(title="Moradia", price=40000, current_bid=4500))
    assert "very cheap: €4,500" in r_bid


def test_what_is_not_the_goal_stays_under_the_default_minimum_score():
    # Court-sale bonuses (forced sale, no minimum, sealed bid) used to lift these to 90–100.
    court = dict(source="citius", description="venda por propostas em carta fechada")
    shop, _ = score(item(title="Loja comercial", price=12000, **court))
    small_rural, _ = score(item(title="Prédio rústico - pinhal", price=1500, area_m2=2500, **court))
    ruin, _ = score(item(title="Casa em ruínas", price=4000, area_m2=80, **court))
    assert shop <= 35 and small_rural <= 35 and ruin <= 40
    good, _ = score(item(title="Moradia em bom estado", concelho="Guarda", price=30000, area_m2=90, **court))
    assert good >= 90
    # Too cheap to believe: no sealed-bid bonus until the price is checked (owner, 2026-12-11).
    doubtful, _ = score(item(title="Moradia em bom estado", concelho="Guarda", price=4000, area_m2=90, **court))
    assert doubtful < good


def test_the_ai_check_is_told_the_same_goal():
    from scoring import buyer_priorities
    text = buyer_priorities({"rural_min_m2": 20000, "rural_max_eur_m2": 0.3})
    assert "at least 20,000 m²" in text and "€0.30/m²" in text and "heavy work" in text
    assert "western continental Europe" in text
    assert "open-ended portal asking ad" in text
    assert "edificio" in text
    invest = buyer_priorities(mode="invest")
    assert "open-ended portal asking ad" in invest
    assert "edificio" in invest


def test_off_western_continental_europe_costs_a_flat_ten():
    from scoring import OFF_WESTERN_CONTINENTAL, off_western_continental, score_detail
    plain = item(title="Moradia T2", price=20000, area_m2=80, description="Casa em bom estado")
    azores = item(title="Moradia T2", price=20000, area_m2=80,
                  description="Casa em bom estado. Comarca dos Açores, código postal 9680-011")
    croatia = item(title="Moradia T2", price=20000, area_m2=80, description="Casa em bom estado",
                   country="HR", source="fina")
    assert off_western_continental(plain) is None
    assert off_western_continental(azores) == "Azores"
    assert off_western_continental(croatia) == "HR"
    base, _ = score_detail(plain)
    island, reasons = score_detail(azores)
    abroad, abroad_reasons = score_detail(croatia)
    from scoring import MAINLAND_PORTUGAL      # the plain one is in mainland Portugal
    assert island == pytest.approx(base - MAINLAND_PORTUGAL + OFF_WESTERN_CONTINENTAL)
    assert abroad == pytest.approx(base - MAINLAND_PORTUGAL + OFF_WESTERN_CONTINENTAL)
    assert "not western continental Europe (Azores)" in reasons
    assert "not western continental Europe (HR)" in abroad_reasons


def test_listings_that_all_reach_100_are_still_ordered():
    from scoring import score_detail
    court = dict(source="citius", description="venda por propostas em carta fechada")
    better = item(title="Moradia em bom estado", concelho="Guarda", price=30000, area_m2=90, **court)
    good = item(title="Moradia em bom estado", concelho="Guarda", price=40000, area_m2=90, **court)
    assert 100 > score(better)[0] > score(good)[0] >= 85       # the top is squeezed, not clamped
    assert score_detail(better)[0] > score_detail(good)[0] > 100


# ─── The owner's own examples (Sept 2026): this order, and the rest below it ───

def _ex(**kw):
    return item(**kw)


OWNER_WANTS = [   # a home to live in, best first. The price you pay outranks a dearer house
                  # in a better town; the local €/m² gap is the Investment home goal.
    _ex(title="Moradia em bom estado", description="Casa de habitação.",
        area_m2=100, price=9000),                                     # pristine, dirt cheap
    _ex(title="Moradia T3 em bom estado", description="Remodelada, no centro da vila.",
        concelho="Guarda", area_m2=120, price=45000),                  # pristine, great place, higher price
    _ex(title="Moradia T2", description="Necessita de obras. No centro da vila.",
        concelho="Guarda", area_m2=100, price=8000),                   # some repairs, dirt cheap, great place
]
OWNER_WANTS_LAND = [   # a plot as an investment, best first
    _ex(title="Prédio rústico com 8 ha", description="Terreno agrícola que confronta com o rio.",
        area_m2=80000, price=20000),                                  # large farm plot by water, very cheap
    _ex(title="Terreno rústico", description="Terreno de cultura junto à ribeira.",
        area_m2=20000, price=3000),                                   # medium farm plot by water, dirt cheap
]
OWNER_DOES_NOT_WANT = {
    "small home": _ex(title="Apartamento T0 com 25 m2", description="No centro da vila.",
                      concelho="Guarda", area_m2=25, price=8000),
    "partial home": _ex(title="1/2 de moradia", description="No centro.", area_m2=100, price=8000),
    "heavy repairs": _ex(title="Moradia em ruínas", description="Para reconstruir.", area_m2=100, price=5000),
    "expensive home": _ex(title="Moradia em bom estado", description="No centro da vila.",
                          concelho="Guarda", area_m2=120, price=95000),
    "bad location": _ex(title="Moradia em bom estado", description="Lugar isolado, caminho de terra.",
                        area_m2=100, price=9000),
    "parking": _ex(title="Lugar de aparcamento no rés-do-chão", price=2000),
    "unclear": _ex(title="Artigo urbano 4517, sito no Montoiro", price=1372),
}
OWNER_DOES_NOT_WANT_LAND = {
    "small plot": _ex(title="Terreno rústico", description="Junto à ribeira.", area_m2=2000, price=500),
    "small building plot": _ex(title="Lote de terreno para construção", area_m2=90, price=3000),
    "parking": _ex(title="Lugar de aparcamento no rés-do-chão", price=2000),
}


def test_the_owners_order():
    from scoring import score_detail
    for wanted, mode in ((OWNER_WANTS, "home"), (OWNER_WANTS_LAND, "land")):
        raws = [score_detail(x, mode=mode)[0] for x in wanted]
        assert raws == sorted(raws, reverse=True), (mode, raws)
        assert len(set(raws)) == len(raws), (mode, raws)


def test_what_the_owner_does_not_want_stays_under_the_minimum_score():
    from scoring import score_detail
    for wanted, unwanted, mode in ((OWNER_WANTS, OWNER_DOES_NOT_WANT, "home"),
                                   (OWNER_WANTS_LAND, OWNER_DOES_NOT_WANT_LAND, "land")):
        worst_wanted = min(score_detail(x, mode=mode)[0] for x in wanted)
        for label, x in unwanted.items():
            sc, reasons = score(x, mode=mode)
            assert sc <= 45 and sc < worst_wanted, (mode, label, sc, reasons)


def test_a_ruin_on_a_big_farm_is_valued_as_land():
    sc, reasons = score(item(title="Quinta com casa em ruínas",
                             description="Prédio misto com 6 ha de terreno agrícola.",
                             area_m2=60000, price=25000), mode="land")
    assert "ruin on a farm — valued as land" in reasons and "large rural plot (6.0 ha)" in reasons
    assert sc > 60


def test_water_is_next_to_the_plot_not_a_place_name():
    from scoring import water_nearby
    assert water_nearby("Terreno que confronta com o rio Mondego")
    assert water_nearby("Olival junto à ribeira, com poço")
    assert water_nearby("atravessado por uma linha de água")
    assert water_nearby("Finca rústica junto al río")
    assert not water_nearby("Prédio rústico em Rio Maior")
    assert not water_nearby("Terreno no concelho de Albufeira")
    assert not water_nearby("Moradia na Lagoa, Algarve")


def test_amounts_score_smoothly_not_in_steps():
    from scoring import score_detail

    def raw(**kw):
        return score_detail(item(title="Moradia", concelho="Guarda", **kw))[0]
    # €20,000 scores a little more than €20,001: no ties, no jumps
    assert 0 < raw(price=20000, area_m2=100) - raw(price=20001, area_m2=100) < 0.01
    # one more euro, m², hectare or percent never moves the score by more than a hair
    for lo in range(1000, 99000, 997):
        assert abs(raw(price=lo, area_m2=100) - raw(price=lo + 1, area_m2=100)) < 0.05, lo
    for m2 in range(20, 300, 7):
        assert abs(raw(price=20000, area_m2=m2) - raw(price=20000, area_m2=m2 + 1)) < 3, m2

    def rural(area, price):
        return score_detail(item(title="Prédio rústico", area_m2=area, price=price))[0]
    for ha in range(2000, 120000, 1990):
        assert abs(rural(ha, 10000) - rural(ha + 10, 10000)) < 0.1, ha
    # and cheaper, bigger, further below market is always at least as good
    prices = [raw(price=p, area_m2=100) for p in range(1000, 100000, 500)]
    assert all(a >= b for a, b in zip(prices, prices[1:]))


def test_curve_passes_through_its_points():
    from scoring import curve
    pts = [(0, 10), (10, 0)]
    assert curve(-5, pts) == 10 and curve(5, pts) == 5 and curve(99, pts) == 0


def test_timeshares_are_skipped():
    # Court sales in Benalmádena (Sept 2026): cheap "homes" that were one week a year.
    for title, desc in [
        ("Finca nº 13.623 del Registro de la Propiedad Nº 2 de Benalmádena",
         "que se concreta en el uso y disfrute de forma exclusiva y excluyente de esa finca "
         "(apartamento 501) durante la semana 37 de cada año"),
        ("Finca registral nº 13.649/37 inscrita en el Registro de la Propiedad",
         "Benalmádena, SEMANA SEIS DE CADA AÑO"),
        ("Direito real de habitação periódica - apartamento T1 em Albufeira", ""),
        ("Apartamento em regime de multipropriedade", ""),
        ("Appartement en multipropriété, semaine 12 chaque année", ""),
    ]:
        sc, reasons = score(item(title=title, description=desc, price=4400, source="spain", country="ES"))
        assert sc == 0 and reasons == ["timeshare (some weeks a year) — skip"], title
    from scoring import is_timeshare
    assert not is_timeshare("Moradia T3, visitas durante a semana, das 10h às 12h")
    assert not is_timeshare("Obras de 3 semanas concluídas em 2024")
    assert not is_timeshare("Vivienda en venta, 3 dormitorios, visitas cada semana")


def test_size_written_in_the_text():
    from common import find_area
    assert find_area("Une maison à usage d'habitation d'environ 35,50 m², comprenant") == 35.5
    assert find_area("Prédio com 1.250 m2 de terreno") == 1250
    assert find_area("Herdade com 8 ha") == 80000
    assert find_area("T2 em Lisboa, 3º andar") is None
    assert find_area("tiene una superficie total de 190 metros cuadrados") == 190
    assert find_area("superficie total de 45,33 metros") == 45.33
    assert find_area("superficie construida de cincuenta y cinco metros con sesenta y seis decímetros cuadrados") == 55.66
    assert find_area("superficie construida de ciento ochenta y tres metros y ochenta y ocho decímetros") == 183.88
    assert find_area("CUATRO METROS CUADRADOS CON SETENTA Y UN DECÍMETROS CUADRADOS") == 4.71
    assert find_area("superficie útil de sesenta y siete metros sesenta y cinco decímetros") == 67.65
    assert find_area("Ocupa una superficie de dieciséis metros cuadrados.") == 16
    assert find_area("superficie lorda commerciale di 128 metri quadri") == 128
    assert find_area("della superficie catastale di metri quadri 9 circa") == 9
    assert find_area("trinta e cinco metros quadrados") == 35
    assert find_area("teniendo un frente de dos metros") is None
    from common import find_floor_area
    assert find_floor_area("finca de 1000 metros cuadrados, casa de 90 m²") == 90
    # the Le Mans house from the real list: 35 m² is a small home, however cheap
    sc, reasons = score(item(source="france", country="FR", price=6000,
                             title="72Le MansUne maison à usage d'habitationd'environ 35,50 m², comprenant : entrée"))
    assert any(r.startswith("small home") for r in reasons) and sc <= 45


def test_storage_rooms_and_unclear_listings():
    from scoring import property_kind
    storage = item(source="citius", price=9733,
                   title="Fracção Autómoma designada pelas letras ZB, respeitante a arrumos ao nível do sotão")
    assert property_kind(storage) == "other" and score(storage)[0] <= 35
    assert property_kind(item(title="Casa com arrumos e quintal")) == "home"
    parking = item(source="citius", price=2000,
                   title="Lugar de aparcamento no rés-do-chão designado pela letra P")
    assert property_kind(parking) == "other" and score(parking)[0] <= 35
    computer = item(source="citius", price=300,
                    title="Um computador de marca Flaton, de cor preta, com a respetiva impressora")
    assert property_kind(computer) == "other" and score(computer)[0] <= 35
    sc, reasons = score(item(source="citius", price=1372, title="Artigo urbano 4517, sito no Montoiro"))
    assert "unclear what it is — check" in reasons and sc <= 40
    clear, _ = score(item(source="citius", price=1372, title="Moradia sita no Montoiro"))
    assert clear > sc


def test_a_house_sold_with_cheap_land_in_the_same_case(db, add):
    import json
    from db import load_listings
    case = json.dumps({"processo": "366/10.4TBVLN, Juízo de Valença"})
    add("citius", "366104TBVLN", title="Prédio urbano, casa de um pavimento, com área de 142 m2",
        price=7500, raw_json=case)
    add("citius", "366104TBVLN-2", title="Prédio Rústico composto de cultivo, com área de 2760 m2",
        price=500, area_m2=2760, raw_json=case)
    add("citius", "999", title="Moradia com 100 m2", price=7500,
        raw_json=json.dumps({"processo": "9/99.9TBXXX"}))
    add("citius", "999-2", title="Terreno rústico com 5000 m2", price=20000, area_m2=5000,   # not cheap
        raw_json=json.dumps({"processo": "9/99.9TBXXX"}))
    items = {it["id"]: it for it in load_listings(db, include_hidden=True)}
    assert "land in the same case (€500, 2 760 m²)" in items["citius:366104TBVLN"]["reasons"]
    assert not any(r.startswith("land in the same case") for r in items["citius:999"]["reasons"])
    assert items["citius:366104TBVLN"]["rank"] > items["citius:999"]["rank"]


def test_a_home_next_to_water():
    from scoring import score_detail          # both reach 100: compare before the cap
    by_river, reasons = score_detail(item(title="Moradia T2", description="Casa junto ao rio, em bom estado",
                                          price=20000))
    inland, _ = score_detail(item(title="Moradia T2", description="Casa em bom estado", price=20000))
    assert "next to water (junto ao rio)" in reasons and by_river > inland


# ─── Rejected outright (the owner's list of 24 Sept, from real listings) ───────

@pytest.mark.parametrize("title, description, why", [
    ("Prédio urbano (totalmente inacabado) em Paredes", "O imóvel encontra-se totalmente inacabado",
     "rejected: unfinished building"),
    ("Predio rustico, artigo matricial 560, destinado a cultura, pastagem e pinhal",
     "com a área de 1,960000 ha. Não descrio na CRP.", "rejected: not in the land register"),
    ("Nekretnina u vlasništvu ovršenika, kuća i dvorište", "Nekretnina nije slobodna od osoba i stvari.",
     "rejected: occupied"),
    ("Terreno T0, Tabuaço", "Terreno rústico, sito em Tabuaço. Imóvel em venda conjunta com o 331312.",
     "rejected: land only sold together with another lot"),
])
def test_rejected_outright(title, description, why):
    sc, reasons = score(item(title=title, description=description, price=3500, area_m2=900))
    assert why in reasons and sc <= 30, reasons


def test_a_ruin_cannot_rank_as_an_investment_just_because_it_is_cheap():
    """A house to rebuild is not a let. Price and a town rent must not lift it."""
    ruin = dict(source="aliseda", country="ES", concelho="Lugo", district="Lugo", tipo="vivienda",
                title="Vivienda en ruinas", description="Casa en ruinas, para rehabilitar",
                area_m2=90, price=3500)
    shown, reasons = score(ruin, mode="invest")
    raw, _ = score_detail(ruin, mode="invest")
    assert "needs heavy work" in " ".join(reasons)
    assert "the rent is not counted" in " ".join(reasons)
    assert raw <= 45 and shown == 0
    home_shown, home_reasons = score(item(title="Casa en ruinas", price=3500, area_m2=90, concelho="Lugo"))
    assert "needs heavy work" in " ".join(home_reasons) and home_shown == 0
    # Land stays land. "Terreno" is not a ruin keyword.
    land_raw, land_reasons = score_detail(item(
        title="Terreno rústico", tipo="terreno", area_m2=50000, price=20000, concelho="Guarda"), mode="land")
    assert "needs heavy work" not in " ".join(land_reasons)
    assert land_raw > 45


def test_recovery_is_heavy_work_but_a_house_sold_with_land_is_kept():
    sc, reasons = score(item(title="Moradia em Banda T3", description="Imóvel para recuperação total.", price=23000,
                             area_m2=94))
    assert "needs heavy work (ruin / full rebuild)" in reasons and sc <= 40
    sc, reasons = score(item(title="Moradia Geminada T2", description="Moradia Venda em conjunto com terreno 40725",
                             price=15000, area_m2=144))
    assert "sold together with another lot (its price is not shown)" in reasons and sc > 45


def test_plots_are_not_taken_for_houses():
    from scoring import property_kind as kind
    assert kind(item(title="Lote de terreno destinado a construção de moradia unifamiliar", area_m2=200)) == "urban_plot"
    assert kind(item(title="Terreno T0, Tabuaço", area_m2=924)) == "urban_plot"
    assert kind(item(title="Terreno em Paialvo", description="Terra com oliveira com 3000m2", area_m2=3000)) == "rural_plot"
    assert kind(item(title="Terreno com moradia T3")) == "home"          # a house on land is still a house


def test_lote_moradia_is_a_plot_and_detached_is_not_isolated():
    from scoring import property_kind as kind
    # Montepio via Imobancos (Sept 2026): 28 "Lote Moradia" plots scored 100 as houses.
    lote = item(source="imobancos", title="Lote Moradia, ref: 18159LT 43", tipo="terreno p/ moradia", price=34000,
                area_m2=400, description="lote de terreno com 689 m2, para construção de moradia isolada de 2 Pisos")
    assert kind(lote) == "urban_plot"
    sc, reasons = score(lote)
    assert sc < 90 and not any("below local prices" in r for r in reasons)
    assert kind(item(title="Casa T2", tipo="terreno")) == "home"          # the title names a house
    _, detached = score(item(title="Moradia isolada T3 em bom estado", price=20000))
    _, remote = score(item(title="Casa em lugar isolado", price=20000))
    assert "isolated location" not in detached and "isolated location" in remote


def test_a_house_is_scored_on_how_far_it_really_is_from_town():
    house = dict(title="Moradia T3", tipo="moradia", area_m2=110, price=40000, concelho="Moura")

    def at(km):
        return score(item(**house, town_distance={"km": km, "town": "Moura", "approx": False,
                                                  "text": f"{km} km from Moura"}))

    in_town, edge, far = at(0.5)[0], at(6)[0], at(25)[0]
    assert in_town > edge > far
    assert far <= 60 and "25 km from Moura" in at(25)[1]      # far from everything is isolated
    # The words are only a fallback: with a measured distance they add a little, not 15.
    words = dict(house, description="Moradia no centro da vila")
    guessed, _ = score(item(**words))
    measured, reasons = score(item(**words, town_distance={"km": 0.5, "town": "Moura", "approx": False,
                                                           "text": "0.5 km from Moura"}))
    assert measured > guessed and "0.5 km from Moura" in reasons
    # "Isolated" in the text still decides on its own.
    _, remote = score(item(title="Casa em lugar isolado", price=20000, concelho="Moura",
                           town_distance={"km": 0.5, "town": "Moura", "approx": False,
                                          "text": "0.5 km from Moura"}))
    assert "isolated location" in remote and "0.5 km from Moura" not in remote


def test_a_bid_below_the_minimum_accepted_is_judged_at_the_minimum():
    """e-leilões opens at 50% of the base value but accepts from 85%: the €11,750
    opening bid does not buy a €23,500 house, €19,975 does."""
    from common import price_to_pay
    import costs
    house = {"title": "Moradia em Felgueiras", "description": "Moradia de r/c e 1º andar, 100 m2",
             "price": 23500, "min_price": 19975, "current_bid": 11750, "area_m2": 100,
             "source": "eleiloes", "country": "PT", "concelho": "Resende", "category": "imoveis"}
    assert price_to_pay(house) == 19975
    assert price_to_pay({**house, "current_bid": 21000}) == 21000
    assert price_to_pay({**house, "current_bid": None}) == 19975
    # Spain's "puja mínima" can be the bidding step, not a buying price.
    assert price_to_pay({"price": 174300, "min_price": 1743, "current_bid": None}) == 174300
    assert price_to_pay({"price": 36163, "min_price": 25000, "current_bid": None}) == 25000
    at_floor, reasons = score_detail({**house, "current_bid": 19975})
    assert score_detail(house)[0] == at_floor            # the low bid earns nothing extra
    assert not any("50%" in r for r in reasons)
    est = costs.estimate(house)
    assert est["base"] == 19975 and est["basis"].startswith("the minimum offer")


def test_years_on_sale_cost_points():
    """Nobody bought it in six years: usually there is a reason."""
    import json as _json
    # date_end keeps these off the open-ended portal cap so years-on-sale can still rank them.
    now = datetime(2026, 9, 25, tzinfo=timezone.utc)
    fresh = {"source": "whitestar", "country": "PT", "title": "Moradia T2", "description": "", "price": 15000,
             "area_m2": 90, "date_end": "2030-06-01T10:00:00",
             "raw_json": _json.dumps({"data_publicacao": "2026-03-01"})}
    stale = {**fresh, "raw_json": _json.dumps({"data_publicacao": "2020-02-21"})}
    old_case = {**fresh, "source": "citius", "raw_json": _json.dumps({"processo": "536/06.0TTGRD-A"})}
    new_case = {**fresh, "source": "citius", "raw_json": _json.dumps({"processo": "468/24.6T8MBR"})}
    f, _ = score_detail(fresh, now=now)
    s, reasons = score_detail(stale, now=now)
    assert s < f and "on sale since 2020 (7 years)" in reasons
    o, reasons = score_detail(old_case, now=now)
    n, _ = score_detail(new_case, now=now)
    assert o < n and "court case from 2006 (20 years)" in reasons


def test_household_contents_are_not_a_home():
    """"Recheio de habitação" is the furniture of a home, sold on its own."""
    from scoring import property_kind
    assert property_kind({"title": "Recheio de habitação", "description": ""}) != "home"
    assert property_kind({"title": "Moradia com recheio", "description": ""}) == "home"


def test_a_hotels_laundry_room_is_not_a_home():
    """A "fração autónoma" is a whole flat, but in an apartment hotel it can be
    the laundry: the use named decides."""
    from scoring import property_kind
    laundry = ("A fracção autónoma, do edificio em propriedade horizontal, denominado Flats 1, "
               "sito no Corpo C, 1º. piso, lavandaria, com 498,65 m2")
    flat = "Fracção autónoma designada pela letra C, correspondente ao 1º andar direito do prédio urbano"
    assert property_kind({"title": laundry, "description": ""}) == "other"
    assert property_kind({"title": flat, "description": ""}) == "home"


def test_an_unknown_size_and_a_text_that_does_not_add_up_are_said():
    base = {"source": "citius", "country": "PT", "price": 7500,
            "title": "Prédio urbano, composto de casa de um pavimento, sito no lugar de Lage"}
    with_size, _ = score_detail({**base, "area_m2": 90})
    unknown, reasons = score_detail(base)
    assert "size unknown — ask" in reasons
    odd, reasons = score_detail({**base, "area_m2": 90, "description":
                                 "descrito na Conservatória de Registo Criminal de Vila Pouca de Aguiar"})
    assert odd < with_size and any(r.startswith("text does not add up") for r in reasons)


def test_a_typed_decimal_area_is_read_whole():
    from common import find_area
    assert find_area("Habitação no 3º andar, com a área de 106, 63 m2") == 106.63


def test_villa_in_a_place_name_is_not_a_house():
    """Italian cadastral "C.C. Villa Banale" is a place: the lot is fields and woods."""
    from scoring import property_kind
    land = {"title": "C.C. Villa Banale, P.T. 343 II, P.F. 509/4; C.C. Villa Banale, P.F. 510",
            "description": "terreni per una superficie catastale complessiva di 2.778 mq, in parte a bosco"}
    assert property_kind(land) == "rural_plot"
    assert property_kind({"title": "Villa singola di 171,80 mq con terreno", "description": ""}) == "home"


def test_a_lease_contract_means_occupied():
    _, rented = score(item(title="Moradia", description="Existe um contrato de arrendamento, renda de 222,86 €"))
    assert "occupied/tenanted" in rented
    _, free = score(item(title="Moradia", description="Não existe contrato de arrendamento"))
    assert "occupied/tenanted" not in free


def test_no_keys_on_servihabitat_means_occupied():
    _, reasons = score(item(title="Piso en venta en Sevilla", description="72m2 3 hab. 1 baño ! Llaves no disponibles"))
    assert "occupied/tenanted" in reasons


def test_small_plots_are_not_wanted_and_guarda_no_longer_counts():
    from scoring import score_detail
    plot = dict(source="eleiloes", country="PT", title="Prédio rústico", tipo="terreno", price=5000)
    _, small = score_detail({**plot, "area_m2": 8000})
    assert any(r.startswith("rejected: plot too small (8 000 m² < 1.0 ha)") for r in small)
    _, ok = score_detail({**plot, "area_m2": 12000})
    assert not any("too small" in r for r in ok)
    _, abroad = score_detail({**plot, "country": "ES", "title": "Finca rústica", "area_m2": 20000})
    assert any(r.startswith("rejected: plot too small (2.0 ha < 2.5 ha)") for r in abroad)
    big = {**plot, "area_m2": 40000}
    # The owner already has a flat in Guarda (2026-09-26): being near it is worth nothing now.
    far, _ = score_detail({**big, "guarda": {"km": 200, "approx": False, "text": "far"}})
    near, reasons = score_detail({**big, "guarda": {"km": 8, "approx": False, "text": "8.0 km from Guarda"}})
    assert near == far and "8.0 km from Guarda" not in reasons
    home = dict(source="eleiloes", country="PT", title="Moradia T3", tipo="moradia", area_m2=120, price=20000)
    assert score_detail({**home, "guarda": {"km": 5, "approx": False, "text": "g"}})[0] == score_detail(home)[0]


def test_a_small_urban_plot_is_not_rejected_for_its_size():
    from scoring import score_detail
    _, reasons = score_detail(dict(source="eleiloes", country="PT", title="Lote de terreno para construção",
                                   tipo="terreno", price=8000, area_m2=600))
    assert not any("too small" in r and r.startswith("rejected") for r in reasons)


def test_italian_shells_and_offices_filed_as_homes():
    from scoring import property_kind, score_detail
    office = dict(source="astalegale", country="IT", title="Abitazione di tipo civile · Via Campo di Marte 2 · Perugia",
                  description="A. Piena proprietà di ufficio in Perugia, Via Campo di Marte 2, al primo piano", price=25000)
    assert property_kind(office) == "other"
    assert property_kind({**office, "description": "Appartamento vicino all'ufficio postale"}) == "home"
    for words in ("appartamento allo stato grezzo", "Complesso residenziale al rustico di 242 mq"):
        _, reasons = score_detail(dict(source="pvp", country="IT", title="Appartamento", description=words,
                                       price=12000, area_m2=120))
        assert "rejected: unfinished building" in reasons, words
    _, reasons = score_detail(dict(source="pvp", country="IT", title="Casale rustico con terreno", price=12000,
                                   area_m2=120))
    assert "rejected: unfinished building" not in reasons


def test_amoc_collapse_cold_costs_points_where_winters_would_freeze():
    from scoring import score_detail
    base = item(source="fotocasa", country="FR", title="Maison", price=25000, area_m2=100)
    mild = {"amoc_cold10": {"on": 4.2, "off": -2.7}}       # Galicia
    harsh = {"amoc_cold10": {"on": -7.6, "off": -23.6}}    # Vosges
    sc_mild, _ = score_detail({**base, "climate": mild})
    sc_harsh, reasons = score_detail({**base, "climate": harsh})
    assert sc_harsh < sc_mild
    assert any("Atlantic current collapses" in r for r in reasons)
    off, off_reasons = score_detail({**base, "climate": harsh}, targets={"weights": {"amoc": 0}})
    assert any("poor climate" in r for r in off_reasons)
    assert off < sc_mild


def test_amoc_collapse_drying_costs_points():
    from scoring import score_detail
    base = item(source="fotocasa", country="FR", title="Maison", price=25000, area_m2=100)
    wetter, _ = score_detail({**base, "climate": {"amoc_dry_mm": 33}})      # north Galician coast
    drier, reasons = score_detail({**base, "climate": {"amoc_dry_mm": -162}})  # Valbonnais
    assert drier < wetter
    assert any("water balance" in r for r in reasons)
def test_spanish_subsidised_housing_is_skipped():
    sc, reasons = score(item(source="aliseda", country="ES", title="Vivienda en Narón", price=29750,
                             area_m2=89, description="Vivienda protegida en venta en Narón (La Coruña)."))
    assert sc == 0 and "subsidised" in reasons[0]


def test_mainland_portugal_gets_a_step_up_but_not_the_islands():
    from scoring import score_detail
    pt = item(title="Moradia T2", price=20000, area_m2=80, description="Casa em bom estado")
    es = {**pt, "country": "ES", "source": "fotocasa"}
    azores = {**pt, "description": "Casa em bom estado. Comarca dos Açores"}
    assert "mainland Portugal" in score_detail(pt)[1]
    assert "mainland Portugal" not in score_detail(azores)[1] and "mainland Portugal" not in score_detail(es)[1]


def test_the_five_wishes_at_a_glance():
    from scoring import wishes
    home = item(country="ES", source="fotocasa", title="Casa en Poio", price=15000, area_m2=300,
                description="Casa en buen estado junto al río", airport={"km": 24}, beach={"km": 0.5},
                climate={"water_km": 0.3})
    got = {w["key"]: (w["state"], w["text"]) for w in wishes(home)}
    assert got["airport"] == ("yes", "24 km") and got["space"] == ("yes", "300 m²")
    assert got["swim"] == ("yes", "sea 0.5 km") and got["condition"] == ("yes", "good")
    assert got["water"][0] == "yes"
    far = {w["key"]: w["state"] for w in wishes(item(title="Moradia", price=20000, area_m2=60, climate={"hot_days": {}}))}
    assert far["swim"] == "no" and far["space"] == "no" and far["condition"] == "unknown"


def test_listing_traps_seen_in_the_top_15():
    """Each was ranked near the top before (2026-10-06)."""
    from scoring import NOT_VISITABLE, _skip_reason, has_term, property_kind
    import json
    share = "Compartes el inmueble con otros 5 socios, y disfrutas 60 días al año."
    assert _skip_reason({}, "Vivienda en Antigua", share).startswith("a share")
    camp = "Bungalow de TEMPORADA. NO ES POSIBLE COMO VIVIENDA HABITUAL, NO SE PUEDE ALQUILAR"
    assert _skip_reason({}, "Casa en Malgrat", camp).startswith("seasonal")
    assert property_kind({"title": "Casa en Chiclana", "tipo": "vivienda", "area_m2": 500,
                          "description": "‼️‼️PARCELAS EN LA ZONA DE EL NOVO SANTI PETRI 500m2"}) == "urban_plot"
    assert property_kind({"title": "Prédio rústico com 585 m2, Casa Caída, Estreito", "tipo": "terreno_rustico",
                          "description": ""}) == "rural_plot"
    assert property_kind({"title": "Casa en San Pedro", "tipo": "vivienda", "area_m2": 90,
                          "description": "En lo alto, presentamos esta maravillosa finca de más de 40.000m2 "
                                         "con dos cabañas"}) == "rural_plot"
    assert has_term("Piso de 3 dormitorios. No Visitable.", NOT_VISITABLE, negations=False)
    hidden = item(title="Vivienda", price=20000, area_m2=80, raw_json=json.dumps({"visitable": "No"}))
    assert score(hidden)[0] == 0 and score(hidden)[1][0].startswith("cannot be visited")
    unknown = item(title="Vivienda", price=20000, area_m2=80, description="Casa em bom estado",
                   raw_json=json.dumps({"visitable": "No consta"}))
    assert not score(unknown)[1][0].startswith("cannot be visited")
    street = item(title="Vivienda", price=20000, area_m2=80,
                  raw_json=json.dumps({"visitable": "Sí (Desde el exterior)"}))
    assert not score(street)[1][0].startswith("cannot be visited")
    prose = item(title="Piso", description="Piso de 3 dormitorios. No visitable.", price=20000, area_m2=70)
    assert score(prose)[0] == 0 and score(prose)[1][0].startswith("cannot be visited")


def test_a_portuguese_unit_registered_for_services_is_not_a_home():
    """Finanças Olhão 1104.2026: "destinada a Serviços … 2º andar" ranked as a home."""
    from scoring import property_kind as kind
    office = ("Fração autónoma designada pela letra J que faz parte do prédio constituído em propriedade "
              "horizontal, destinada a Serviços e descrito na Conservatória, correspondente ao 2º andar do prédio")
    flat = "Fração autónoma destinada a habitação, tipo T3, composto por 4 assoalhadas, 4.º andar direito"
    house = "Moradia de rés-do-chão e 1º andar com loja destinada a comércio"
    assert kind({"title": office[:120], "description": office, "tipo": "imovel", "country": "PT"}) == "other"
    assert kind({"title": flat[:120], "description": flat, "tipo": "imovel", "country": "PT"}) == "home"
    assert kind({"title": house, "description": house, "tipo": "imovel", "country": "PT"}) == "home"
