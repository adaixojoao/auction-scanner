"""e-leilões sales that ended under their minimum (unsold.py), their sale type, and forgotten Citius notices."""
import json
from datetime import timedelta

import pytest
from conftest import FakeResponse, FakeSession

import outcomes
import unsold
from common import make_listing, utcnow
from db import citius_abandoned, load_listings, upsert_listing
from letters import stated_sale_kind

NOW = utcnow().replace(microsecond=0, tzinfo=None)


def iso(days):
    return (NOW + timedelta(days=days)).isoformat()


def sale(db, eid, *, bid=None, outcome="unknown", ended=-10, title=None, processo=None, price=50000):
    raw = {"referencia": f"NP{eid}", "modalidadeId": 2, **({"processo": processo} if processo else {})}
    upsert_listing(db, make_listing("eleiloes", eid, "PT", title=title or f"Moradia T3 {eid}", tipo="moradia", price=price,
                                    min_price=price * 0.85, concelho="Leiria", url=f"https://e-leiloes.pt/evento/NP{eid}",
                                    date_end=iso(ended), raw_json=raw))
    if ended < 0:
        outcomes.ensure_table(db)
        db.execute("INSERT INTO auction_results VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (f"eleiloes:{eid}", "eleiloes", "PT", "Leiria", "Leiria", "home", price, bid, outcome, iso(ended), iso(ended + 0.6)))
    db.commit()


def answers(by_ref):
    return FakeSession(lambda m, u, kw: FakeResponse(json_data={"item": by_ref.get(u.rsplit("/", 1)[1])}))


def test_recheck_settles_unknown_results(db):
    for eid in ("1", "2", "3", "4"):
        sale(db, eid)
    over = {"terminado": True, "cancelado": False, "dataFim": iso(-10)}
    session = answers({"NP1": {**over, "lanceAtual": 31000.0}, "NP2": {**over, "lanceAtual": 0.0},
                       "NP3": {**over, "cancelado": True, "lanceAtual": 0.0}})
    assert unsold.recheck(db, session, pause=0) == 2
    got = {r[0]: (r[1], r[2]) for r in db.execute("SELECT listing_id, outcome, final_bid FROM auction_results")}
    assert got == {"eleiloes:1": ("sold", 31000), "eleiloes:2": ("no bids", None),
                   "eleiloes:3": ("unknown", None), "eleiloes:4": ("unknown", None)}
    # The cancelled one and the missing one are not asked about again at once.
    before = len(session.calls)
    assert unsold.recheck(db, session, pause=0) == 0 and len(session.calls) == before


def test_failed_is_a_known_result_under_the_minimum(db):
    sale(db, "1", outcome="sold", bid=31000)                 # under 42,500
    sale(db, "2", outcome="sold", bid=45000)                 # reached it
    sale(db, "3", outcome="no bids")
    sale(db, "4", outcome="unknown")
    sale(db, "5", outcome="no bids", ended=-200)             # too long ago
    got = unsold.failed(db)
    assert set(got) == {"eleiloes:1", "eleiloes:3"}
    assert "€31,000" in unsold.sentence(got["eleiloes:1"]) and "nobody bid" in unsold.sentence(got["eleiloes:3"])


def test_one_on_sale_again_is_not_failed(db):
    sale(db, "1", outcome="no bids", title="Moradia Exemplo", processo="1/20.1T8LRA")
    sale(db, "2", outcome="no bids", title="Apartamento", processo="2/20.1T8LRA")
    sale(db, "3", ended=10, title="Moradia Exemplo", processo="1/20.1T8LRA")
    sale(db, "4", ended=10, title="Apartamento", processo="9/20.1T8LRA")       # another case's flat
    assert set(unsold.failed(db)) == {"eleiloes:2"}


def test_rows_show_the_ended_sale_but_not_a_dismissed_or_filtered_one(db):
    from db import set_listing_status
    for eid, title in (("1", "Moradia T3"), ("2", "Moradia T2"), ("3", "Moradia em ruína")):
        sale(db, eid, outcome="no bids", title=title)
    set_listing_status(db, "eleiloes:2", "dismissed")
    rows = {r["id"]: r for r in unsold.rows(db, "home", {"exclude_keywords": ["ruína"]})}
    assert rows["eleiloes:1"]["hidden_reason"] is None and rows["eleiloes:1"]["reasons"][0].startswith("Sale ended")
    assert rows["eleiloes:2"]["hidden_reason"].startswith("dismissed")
    assert rows["eleiloes:3"]["hidden_reason"].startswith("keyword")


def test_the_listings_filter(db):
    import config
    import dashboard
    config.save_config({"filters": {}, "cash_on_hand": 10_000_000, "max_listings": 50})
    dashboard.app.config["TESTING"] = True
    sale(db, "1", outcome="no bids")
    sale(db, "2", ended=10)
    client = dashboard.app.test_client()
    ids = lambda q: [i["id"] for i in client.get(f"/api/listings?mode=home&min_score=0{q}").get_json()["items"]]  # noqa: E731
    assert ids("&sale_method=unsold") == ["eleiloes:1"]
    assert "eleiloes:1" not in ids("")
    assert ids("&sale_method=negociacao") == ["eleiloes:2"]


@pytest.mark.parametrize("raw,kind", [({"modalidadeId": 1}, "leilao_eletronico"), ({"modalidadeId": 2}, "negociacao"),
                                      ({"modalidadeId": 7}, "unknown"), ({}, "unknown"),
                                      ({"modalidade": "?", "modalidadeId": 2}, "unknown")])
def test_eleiloes_states_its_sale_type_as_a_number(raw, kind):
    assert stated_sale_kind(raw) == kind


def notice(processo, date_end=None):
    return {"id": "citius:x", "source": "citius", "date_end": date_end, "raw_json": json.dumps({"processo": processo})}


def test_forgotten_citius_notices():
    now = utcnow()
    old, new = "999903/03.0TBPMS, Juízo de Execução", f"10/{now.year % 100 - 1:02d}.1T8LRA"
    assert citius_abandoned(notice(old), now).startswith("undated")
    assert citius_abandoned(notice("12/98.0TVLSB"), now).endswith("1998")
    assert citius_abandoned(notice(old, "2999-01-01T00:00:00"), now)              # a placeholder is no date
    assert citius_abandoned(notice(old, iso(20)), now) is None                    # a real date
    assert citius_abandoned(notice(new), now) is None and citius_abandoned(notice(None), now) is None
    assert citius_abandoned({**notice(old), "url": "https://e-leiloes.pt/evento/NP1"}, now) is None   # joined to its sale
    assert citius_abandoned(notice(old), now, {"999903/03.0TBPMS"}) is None          # you wrote about the case
    assert citius_abandoned(notice(old), now, {"citius:x"}) is None
    assert citius_abandoned({**notice(old), "source": "eleiloes"}, now) is None


def test_a_forgotten_notice_is_hidden_until_you_write_or_star_it(db):
    from db import set_listing_status
    for eid, proc in (("a", "999903/03.0TBPMS"), ("b", "999904/03.0TBPMS"), ("c", "999905/03.0TBPMS")):
        upsert_listing(db, make_listing("citius", eid, "PT", title=f"Prédio urbano {eid}", tipo="imovel", price=20000,
                                        raw_json={"processo": proc}))
    db.execute("INSERT INTO carta_log (processo, is_offer, created_at) VALUES ('999904/03.0TBPMS', 0, ?)", (iso(0),))
    set_listing_status(db, "citius:c", "shortlisted")
    db.commit()
    got = {i["id"]: i["hidden_reason"] for i in load_listings(db, include_hidden=True)}
    assert got["citius:a"].startswith("undated") and got["citius:b"] is None and got["citius:c"] is None
