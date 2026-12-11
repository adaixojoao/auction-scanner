"""Prices to verify before believing them, and court cases too old to still be selling."""
import json
from datetime import timedelta

import pytest

import scoring
from common import make_listing, utcnow
from db import citius_abandoned, load_listings, old_case_year, upsert_listing

SEALED = "Venda mediante proposta em carta fechada"


def home(**kw):
    return {"source": "citius", "country": "PT", "title": "Moradia T3 com 100 m2", "description": SEALED, "area_m2": 100,
            "price": 50000, **kw}


@pytest.fixture
def local(monkeypatch):
    """Whether the price is too far under the local one."""
    monkeypatch.setattr(scoring, "price_too_far_below", lambda item, pay: pay < 20000)


def test_a_sealed_bid_with_a_sound_price_keeps_its_bonus(local):
    it = home()
    _, reasons = scoring.score(it)
    assert "sealed-bid (carta fechada)" in reasons and "price_check" not in it


@pytest.mark.parametrize("change,reason", [
    ({"price": 9000}, "homes here sell for"), ({"price": 0}, "no price in the notice"),
    ({"title": "Moradia T3", "area_m2": None}, "cannot be compared")])
def test_a_doubtful_price_is_flagged_and_loses_the_sealed_bid_bonus(local, monkeypatch, change, reason):
    if "area_m2" in change:
        monkeypatch.setattr("costs.building_m2", lambda item: (0.0, "none"))
    it = home(**change)
    _, reasons = scoring.score(it)
    assert any(reason in why for why in it["price_check"])
    assert any(r.startswith("verify the price") and reason in r for r in reasons)
    assert scoring._sealed_points(it, "home", it["price"], True, []) == 0
    assert scoring._sealed_points(home(), "home", 50000, False, []) == 0


def test_the_bonus_is_what_a_checked_price_earns(local):
    assert scoring._sealed_points(home(), "home", 50000, True, []) == 20 * scoring.w("sale") > 0


def test_the_flag_goes_when_the_price_is_corrected(local):
    it = home(price=9000)
    scoring.score(it)
    it["price"] = 50000
    scoring.score(it)
    assert "price_check" not in it


def test_the_investment_goal_flags_it_too(local):
    it = home(price=9000)
    _, reasons = scoring.score_detail(it, mode="invest")[:2]
    assert it["price_check"] and any(r.startswith("verify the price") for r in reasons)


def notice(processo, date_end=None):
    return {"id": "citius:x", "source": "citius", "date_end": date_end, "raw_json": json.dumps({"processo": processo})}


def test_the_2023_line():
    now, soon = utcnow(), (utcnow() + timedelta(days=20)).isoformat()
    assert citius_abandoned(notice("999901/22.0T8LRA"), now).endswith("2022")
    if now.year <= 2029:
        assert citius_abandoned(notice("999901/23.0T8LRA"), now) is None
    # A real date keeps it, marked as old.
    assert citius_abandoned(notice("999901/05.0T8LRA", soon), now) is None
    assert old_case_year(notice("999901/05.0T8LRA", soon), now) == 2005
    assert old_case_year(notice("999901/23.0T8LRA"), now) is None
    assert old_case_year({**notice("999901/05.0T8LRA"), "source": "vamgo"}, now) is None


@pytest.mark.parametrize("outcome,shown", [("pending", True), ("answered", True), ("lost", False), ("cancelled", False),
                                           ("expired", False)])
def test_a_case_you_wrote_about_stays_until_the_letter_is_closed(db, outcome, shown):
    upsert_listing(db, make_listing("citius", "a", "PT", title="Prédio urbano", tipo="imovel", price=20000,
                                    raw_json={"processo": "999904/03.0TBPMS"}))
    db.execute("INSERT INTO carta_log (processo, is_offer, outcome, created_at) VALUES ('999904/03.0TBPMS', 0, ?, ?)",
               (outcome, utcnow().isoformat()))
    db.commit()
    it, = load_listings(db, include_hidden=True)
    assert (it["hidden_reason"] is None) is shown and it["old_case"] == 2003


def test_the_flags_reach_the_page_and_survive_the_score_cache(db):
    upsert_listing(db, make_listing("citius", "a", "PT", title="Moradia T3", tipo="imovel", price=None, description=SEALED,
                                    date_end=(utcnow() + timedelta(days=20)).isoformat(),
                                    raw_json={"processo": "999904/05.0TBPMS", "modalidade": "Carta fechada"}))
    db.commit()
    first, again = load_listings(db)[0], load_listings(db)[0]
    assert first["price_check"] == again["price_check"] == ["no price in the notice"] and again["old_case"] == 2005
