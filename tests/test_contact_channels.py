"""Each kind of Portuguese sale names where it is bid on and where questions go.

Tax-office sales (Finanças): Portal das Finanças to bid, e-balcão for questions,
never e-mail to the tax office. Court electronic auctions: e-leiloes.pt, questions
to the agente de execução. Court sealed bids: the Citius notice, questions to the
agente de execução or the court.
"""
import json

import checklist
from letters import contact_channel, guidance, letter_types_for


def _financas():
    return {"id": "financas:3425.2026.31", "source": "financas", "country": "PT",
            "external_id": "3425.2026.31", "title": "Fração W, T3", "concelho": "Viana do Castelo",
            "raw_json": json.dumps({"numero": "3425.2026.31"})}


def _citius(modalidade):
    return {"id": "citius:1", "source": "citius", "country": "PT",
            "raw_json": json.dumps({"modalidade": modalidade, "processo": "5328/03.5TVLSB"})}


def test_financas_questions_go_through_ebalcao_not_email():
    ch = contact_channel(_financas())
    assert ch["kind"] == "financas"
    assert ch["email_ok"] is False
    assert "Portal das Finanças" in ch["bid"]
    assert "e-balcão" in ch["questions"]
    assert "not by e-mail" in ch["questions"]
    assert "3425.2026.31" in ch["question_text"]
    assert "ocupado" in ch["question_text"]


def test_financas_guidance_names_ebalcao_and_no_letter_is_offered():
    item = _financas()
    assert "e-balcão" in guidance(item)
    # No letter means nothing in the app can be e-mailed to the tax office.
    assert letter_types_for(item) == []


def test_eleiloes_questions_go_to_the_agente():
    for item in ({"id": "eleiloes:LO1", "source": "eleiloes", "country": "PT", "raw_json": "{}"},
                 _citius("Leilão eletrónico")):
        ch = contact_channel(item)
        assert ch["kind"] == "eleiloes"
        assert "e-leiloes.pt" in ch["bid"]
        assert "agente de execução" in ch["questions"]


def test_eleiloes_info_letter_is_addressed_to_the_agente():
    types = letter_types_for({"id": "eleiloes:LO1", "source": "eleiloes", "country": "PT", "raw_json": "{}"})
    info = [t for t in types if t.key == "pt_info"]
    assert info and "agente de execução" in info[0].label


def test_carta_fechada_follows_the_citius_notice():
    ch = contact_channel(_citius("Carta fechada"))
    assert ch["kind"] == "carta_fechada"
    assert "Citius" in ch["bid"] and "notice" in ch["bid"]
    assert "agente de execução" in ch["questions"] and "court" in ch["questions"]


def test_no_channel_outside_portugal_or_for_other_sellers():
    assert contact_channel({"source": "subastas", "country": "ES", "raw_json": "{}"}) is None
    assert contact_channel({"source": "novobanco", "country": "PT", "raw_json": "{}"}) is None


def test_financas_has_its_own_checklist_keeping_generic_keys():
    route, items = checklist.items_for(_financas())
    keys = {it.key for it in items}
    assert route == "pt_financas"
    assert {"questions", "account"} <= keys
    # Rows stored while tax-office sales used the generic checklist stay visible.
    assert {it.key for it in checklist.TEMPLATES["generic"][1] if not it.rural_only} <= keys
