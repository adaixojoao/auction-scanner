import json

import pytest

import dashboard
from db import record_scrape


@pytest.fixture
def client(db, monkeypatch):
    import config
    config.save_config({"filters": {}, "cash_on_hand": 10_000_000,
                        "proponente": {"nome": "Test Person", "nif": "123",
                                       "morada": "Rua 1\n6300 Guarda", "email": "t@x.pt"}})
    dashboard.app.config["TESTING"] = True
    return dashboard.app.test_client()


def test_every_page_renders_with_the_shared_layout(client):
    for path in ("/", "/investigations", "/offers", "/outcomes", "/map", "/sources", "/settings"):
        r = client.get(path)
        assert r.status_code == 200, path
        html = r.get_data(as_text=True)
        assert 'class="topbar"' in html and "Scan now" in html and 'id="scan-stop"' in html, path
    assert client.get("/cartas-review").status_code == 302   # old bookmarks still work
    assert client.get("/health").headers["Location"].endswith("/sources")
    assert client.get("/static/app.js").status_code == 200


def test_listings_api_uses_shared_scoring_and_sanitises(client, db, add):
    add(external_id="a", title='<img src=x onerror=alert(1)>Moradia', price=20000, url="https://x.pt/1")
    db.execute("INSERT INTO listings (id, source, country, external_id, title, price, url, first_seen, last_seen) "
               "VALUES ('legacy:1','legacy','PT','1','Moradia',15000,'javascript:alert(1)','2026-01-01','2026-01-01')")
    db.commit()
    data = client.get("/api/listings?max_price=100000").get_json()
    by_id = {it["id"]: it for it in data["items"]}
    assert by_id["legacy:1"]["url"] is None
    assert "raw_json" not in by_id["eleiloes:a"]
    from scoring import score
    expected, _ = score({"title": '<img src=x onerror=alert(1)>Moradia', "price": 20000, "source": "eleiloes"})
    assert by_id["eleiloes:a"]["score"] == expected
    assert by_id["eleiloes:a"]["with_tax"] == 20610
    assert data["stats"]["new_today"] == 1   # the legacy row was first seen in January


def test_the_list_says_how_many_listings_were_left_over_the_cap(client, add):
    add("eleiloes", "dear", title="Moradia cara", tipo="moradia", price=150000, area_m2=120)
    add("eleiloes", "cheap", title="Moradia", tipo="moradia", price=40000, area_m2=90)
    data = client.get("/api/listings").get_json()
    assert data["stats"]["unchecked"] == 1 and data["stats"]["check_max_price"] == 100000
    assert all(it["id"] != "eleiloes:dear" for it in data["items"])


def test_hidden_view_shows_only_hidden_with_reasons(client, add):
    add(external_id="old", title="Moradia", price=20000, date_end="2000-01-01T10:00:00")
    add(external_id="live", title="Moradia", price=20000)
    open_ = client.get("/api/listings").get_json()
    assert [it["external_id"] for it in open_["items"]] == ["live"]
    assert open_["stats"]["hidden"] == {}   # expired rows are pre-filtered out of the open view
    hidden = client.get("/api/listings?show_hidden=1").get_json()
    assert [it["hidden_category"] for it in hidden["items"]] == ["expired"]


def test_listings_by_kind_follow_the_settings(client, add):
    add("eleiloes", "r1", title="Prédio rústico com olival", tipo="terreno_rustico", area_m2=8000, price=2000)
    add("eleiloes", "h1", title="Moradia T2", tipo="moradia", price=20000)
    add("eleiloes", "s1", title="Loja", tipo="loja/escritorio", price=20000)
    # A plot is ranked on the Investment land tab; on My home it is not a home.
    assert client.get("/api/listings?kind=rural_plot&mode=land").get_json()["items"] == []
    hidden = client.get("/api/listings?kind=rural_plot&mode=land&show_hidden=1").get_json()["items"]
    assert hidden[0]["kind"] == "rural_plot" and hidden[0]["hidden_category"] == "low score"
    assert any("too small" in r for r in hidden[0]["reasons"])
    on_home = client.get("/api/listings?kind=rural_plot&show_hidden=1").get_json()["items"]
    assert any("a plot, not a place to live" in r for r in on_home[0]["reasons"])
    stats = client.get("/api/listings").get_json()["stats"]
    assert (stats["homes"], stats["rural_plots"]) == (1, 0)

    client.post("/api/settings", json={"filters": {"rural_min_m2": 5000, "rural_max_eur_m2": 0.5}})
    rural = client.get("/api/listings?kind=rural_plot&mode=land").get_json()["items"][0]
    assert "medium rural plot (8 000 m²)" in rural["reasons"] and "very cheap land (€0.25/m²)" in rural["reasons"]
    assert client.get("/api/settings").get_json()["filters"]["rural_min_m2"] == 5000


def test_each_goal_defaults_to_its_own_kinds(client, add):
    """Forestry and land do not list shortlisted homes; home goals do not list plots."""
    add("eleiloes", "plot", title="Prédio rústico com olival", tipo="terreno_rustico",
        area_m2=120000, price=20000)
    add("eleiloes", "house", title="Moradia T2 em bom estado", tipo="moradia",
        area_m2=90, price=20000)
    client.post("/api/listings/status", json={"id": "eleiloes:house", "status": "shortlisted"})
    forest_ids = [it["id"] for it in client.get("/api/listings?mode=forest&min_score=0").get_json()["items"]]
    land_ids = [it["id"] for it in client.get("/api/listings?mode=land&min_score=0").get_json()["items"]]
    home_ids = [it["id"] for it in client.get("/api/listings?mode=home&min_score=0").get_json()["items"]]
    assert "eleiloes:house" not in forest_ids and "eleiloes:house" not in land_ids
    assert "eleiloes:plot" not in home_ids
    assert "eleiloes:house" in home_ids


def test_shortlist_and_dismiss(client, add):
    add(external_id="a", title="Moradia", price=20000)
    add(external_id="b", title="Moradia", price=20000)
    assert client.post("/api/listings/status", json={"id": "eleiloes:a", "status": "shortlisted"}).status_code == 200
    assert client.post("/api/listings/status", json={"id": "eleiloes:b", "status": "dismissed"}).status_code == 400
    assert client.post("/api/listings/status", json={
        "id": "eleiloes:b", "status": "dismissed", "reason": "occupied"}).status_code == 200
    assert client.post("/api/listings/status", json={"id": "eleiloes:a", "status": "bogus"}).status_code == 400
    assert client.post("/api/listings/status", json={"id": "nope", "status": None}).status_code == 404

    data = client.get("/api/listings").get_json()
    assert [it["id"] for it in data["items"]] == ["eleiloes:a"]
    assert data["stats"]["shortlisted"] == 1 and data["stats"]["hidden"] == {"dismissed": 1}
    only = client.get("/api/listings?status=shortlisted").get_json()
    assert [it["id"] for it in only["items"]] == ["eleiloes:a"]
    # restore
    client.post("/api/listings/status", json={"id": "eleiloes:b", "status": None})
    assert client.get("/api/listings").get_json()["total"] == 2


def test_offer_flow_review_letter_pdf_sent_won(client, db, add, monkeypatch):
    raw = {"processo": "165/26.3TBMRA, Juízo", "tribunal": "Juízo de Moura",
           "modalidade": "Venda mediante propostas em carta fechada", "agente_email": "ae@solic.pt"}
    add("citius", "p1", title="Moradia sita em Moura", price=30000, area_m2=120, concelho="Moura",
        raw_json=json.dumps(raw))

    offers = client.get("/api/offers").get_json()
    assert [o["id"] for o in offers["review"]] == ["citius:p1"]
    o = offers["review"][0]
    assert o["modalidade"] == "CARTA FECHADA" and o["bid"] == "4.000,00" and o["offer"] is None

    letter = client.get("/api/offers/letter?id=citius:p1&bid=4.000,00").get_json()
    assert "Test Person" in letter["text"] and "Juízo de Moura" in letter["text"]
    assert "EUR 4.000,00 (quatro mil euros)" in letter["text"]
    assert letter["to"] == "ae@solic.pt" and letter["bid_text"] == "quatro mil euros"
    assert "below the minimum of EUR 25,500" in letter["warning"]
    ok = client.get("/api/offers/letter?id=citius:p1&bid=26.000,00").get_json()
    assert ok["warning"] is None and "vinte e seis mil euros" in ok["text"]

    monkeypatch.setattr("letters._unicode_fonts", lambda: None)   # no font download in tests
    pdf = client.get("/api/offers/letter.pdf?id=citius:p1&bid=4.000,00")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    assert "carta_165-26.3TBMRA.pdf" in pdf.headers["Content-Disposition"]

    sent = client.post("/api/offers/sent", json={"id": "citius:p1", "bid": "4.000,00",
                                                 "checklist_override": "certidão seen at the court"}).get_json()
    offers = client.get("/api/offers").get_json()
    assert offers["review"] == [] and offers["sent"][0]["key"] == f"log:{sent['log_id']}"
    assert offers["sent"][0]["offer"]["bid"] == "4.000,00"

    assert client.patch(f"/api/carta-log/{sent['log_id']}", json={"outcome": "maybe"}).status_code == 400
    assert client.patch(f"/api/carta-log/{sent['log_id']}", json={"outcome": "won"}).status_code == 200
    offers = client.get("/api/offers").get_json()
    assert offers["sent"] == [] and offers["closed"][0]["offer"]["outcome"] == "won"
    listing = client.get("/api/listings?show_hidden=1").get_json()["items"][0]
    assert listing["offer_outcome"] == "won" and listing["hidden_category"] == "pursuing"


def test_shortlisted_listing_joins_offers_even_below_the_candidate_score(client, add):
    add("zvg", "k1", "DE", title="Garage", tipo="imovel", price=5000)   # parking: low score
    assert client.get("/api/offers").get_json()["review"] == []
    client.post("/api/listings/status", json={"id": "zvg:k1", "status": "shortlisted"})
    review = client.get("/api/offers").get_json()["review"]
    assert [o["id"] for o in review] == ["zvg:k1"]
    client.post("/api/listings/status", json={"id": "zvg:k1", "status": "dismissed", "reason": "not a home"})
    offers = client.get("/api/offers").get_json()
    assert offers["review"] == [] and [o["id"] for o in offers["rejected"]] == ["zvg:k1"]


def test_sent_offer_for_home_mode_listing_appears_in_sent_tab(client, add):
    """A 'home' mode offer must survive in Sent/Closed even though api_offers only
    loads EARNING_MODES ('invest', 'land') listings into by_id (Task 6 regression).
    Before the fix, by_id.get(listing_id) returned None for 'home' mode listings
    and the log entry was silently skipped."""
    # fotocasa is treated as a portal ad (mode 'home'), not in EARNING_MODES
    add("fotocasa", "home1", "PT", title="Apartamento T2 para viver", price=80000,
        area_m2=90, concelho="Porto")
    # shortlist it so it appears in review
    client.post("/api/listings/status", json={"id": "fotocasa:home1", "status": "shortlisted"})
    # record a sent offer
    sent_resp = client.post("/api/offers/sent", json={
        "id": "fotocasa:home1", "bid": "30.000,00",
        "checklist_override": "override for test"
    }).get_json()
    assert sent_resp and "log_id" in sent_resp, f"Expected log_id in response: {sent_resp}"
    # The sent offer must appear in the Sent tab, not vanish
    offers = client.get("/api/offers").get_json()
    sent_ids = [o["id"] for o in offers.get("sent", [])]
    assert "fotocasa:home1" in sent_ids, (
        f"home-mode offer not in sent tab; sent={sent_ids}")


def test_offers_rank_court_and_bank_sales_not_portal_ads_or_a_home_to_live_in(client, add):
    # price=80000, area=100, Lugo ES (€1404/m² → 33% gap, under 70% extreme-discount threshold)
    add("fotocasa", "ad", "ES", title="Casa en buen estado junto al mar", price=80000,
        area_m2=100, concelho="Lugo", district="Lugo")
    add("citius", "court", title="Moradia em bom estado", price=20000, area_m2=100, concelho="Moura")
    review = client.get("/api/offers").get_json()["review"]
    ids = [o["id"] for o in review]
    assert "fotocasa:ad" not in ids
    court = next(o for o in review if o["id"] == "citius:court")
    assert court["mode"] in ("invest", "land")
    client.post("/api/listings/status", json={"id": "fotocasa:ad", "status": "shortlisted"})
    ids = [o["id"] for o in client.get("/api/offers").get_json()["review"]]
    assert "fotocasa:ad" in ids


class FakeSMTP:
    sent = []
    contexts = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeSMTP.contexts.append(context)

    def ehlo(self):
        pass

    def login(self, user, password):
        self.user = user

    def send_message(self, msg, to_addrs=None):
        FakeSMTP.sent.append((msg, to_addrs))
        return {}

    def quit(self):
        pass


def test_spanish_information_request_by_email(client, add, monkeypatch):
    raw = {"autoridad": "Juzgado nº 3 de Sevilla", "autoridad_email": "juzgado3@justicia.es"}
    add("spain", "SUB-JA-2099-1", "ES", title="Vivienda en Sevilla", tipo="inmueble", price=90000,
        date_end="2099-01-01T10:00:00", raw_json=json.dumps(raw))
    assert client.get("/api/offers").get_json()["review"] == []       # online sale: only if shortlisted
    client.post("/api/listings/status", json={"id": "spain:SUB-JA-2099-1", "status": "shortlisted"})
    o = client.get("/api/offers").get_json()["review"][0]
    assert o["channel"] == "online" and o["sale"] == "Online auction"
    assert [t["key"] for t in o["letter_types"]] == ["es_info"] and not o["letter_types"][0]["is_offer"]
    assert o["contact"] == {"role": "Court / authority", "name": "Juzgado nº 3 de Sevilla",
                            "email": "juzgado3@justicia.es", "phone": ""}

    letter = client.get("/api/offers/letter?id=spain:SUB-JA-2099-1&type=es_info").get_json()
    assert letter["to"] == "juzgado3@justicia.es" and letter["is_offer"] is False
    assert letter["warning"] is None and "Solicitud de información" in letter["subject"]
    assert client.get("/api/offers/letter?id=spain:SUB-JA-2099-1&type=fr_mandat").status_code == 400

    body = {"id": "spain:SUB-JA-2099-1", "type": "es_info", "to": "juzgado3@justicia.es"}
    no_smtp = client.post("/api/offers/email", json=body)
    assert no_smtp.status_code == 400 and "not set up" in no_smtp.get_json()["error"]

    client.post("/api/settings", json={"notifications": {"smtp_host": "smtp.example.com", "smtp_port": 587,
                                                         "smtp_user": "me@example.com", "smtp_password": "pw"}})
    monkeypatch.setattr("letters._unicode_fonts", lambda: None)
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    FakeSMTP.sent = []
    assert client.post("/api/offers/email", json={**body, "to": "not an address"}).status_code == 400
    sent = client.post("/api/offers/email", json=body).get_json()
    msg, to_addrs = FakeSMTP.sent[0]
    assert to_addrs == ["juzgado3@justicia.es", "me@example.com"] and msg["Reply-To"] == "t@x.pt"
    pdf = [p for p in msg.iter_attachments()][0]
    assert pdf.get_content_type() == "application/pdf" and pdf.get_filename().startswith("solicitud-info_")

    offers = client.get("/api/offers").get_json()
    assert offers["review"] == [] and offers["sent"][0]["offer"]["is_offer"] is False
    assert offers["sent"][0]["offer"]["sent_to"] == "juzgado3@justicia.es"
    listing = client.get("/api/listings?status=shortlisted").get_json()["items"][0]
    assert listing["offer_outcome"] is None and listing["status"] == "shortlisted"   # not an offer

    # an answer puts it back under To review, ready for the actual bid
    client.patch(f"/api/carta-log/{sent['log_id']}", json={"outcome": "answered"})
    offers = client.get("/api/offers").get_json()
    assert [o["id"] for o in offers["review"]] == ["spain:SUB-JA-2099-1"]
    assert offers["closed"][0]["offer"]["outcome"] == "answered"

    logged = client.post("/api/offers/sent", json={"id": "spain:SUB-JA-2099-1", "bid": "70.000,00",
                                                   "method": "online",
                                                   "checklist_override": "checked with the court"}).get_json()
    offer = client.get("/api/offers").get_json()["sent"][0]["offer"]
    assert offer["log_id"] == logged["log_id"] and offer["method"] == "online" and offer["bid"] == "70.000,00"


def test_sent_letters_are_kept_as_sent(client, add, monkeypatch):
    import config
    monkeypatch.setattr("letters._unicode_fonts", lambda: None)
    add("france", "f1", "FR", title="Maison", price=40000, date_end="2099-01-01T14:00:00")
    q = {"id": "france:f1", "type": "fr_mandat", "bid": "55.000,00"}
    text = client.get("/api/offers/letter", query_string=q).get_json()["text"]
    edited = text.replace("Maître ________________", "Maître Claire Martin")

    pdf = client.post("/api/offers/letter.pdf", json={**q, "text": edited})
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    sent = client.post("/api/offers/sent", json={**q, "text": edited, "method": "lawyer",
                                                 "checklist_override": "the lawyer checked it"}).get_json()

    # later changes to your details or the listing do not rewrite what was sent
    config.update_config({"proponente": {"nome": "Someone Else"}})
    offer = client.get("/api/offers").get_json()["sent"][0]["offer"]
    assert "Maître Claire Martin" in offer["letter_text"] and "Test Person" in offer["letter_text"]
    assert offer["method"] == "lawyer" and offer["letter_subject"].startswith("Demande de représentation")
    log_pdf = client.get(f"/api/offers/log/{sent['log_id']}.pdf")
    assert log_pdf.status_code == 200 and "lettre_f1.pdf" in log_pdf.headers["Content-Disposition"]


def test_letters_logged_before_they_were_stored_are_rebuilt(client, db, add, monkeypatch):
    monkeypatch.setattr("letters._unicode_fonts", lambda: None)
    add("citius", "p9", title="Moradia", price=30000,
        raw_json=json.dumps({"processo": "1/26.0T", "modalidade": "carta fechada"}))
    log_id = client.post("/api/carta-log", json={"listing_id": "citius:p9", "processo": "1/26.0T",
                                                 "bid_amount": 26000}).get_json()["id"]
    assert client.get("/api/offers").get_json()["sent"][0]["offer"]["letter_text"] == ""
    pdf = client.get(f"/api/offers/log/{log_id}.pdf")
    assert pdf.status_code == 200 and "carta_1-26.0T.pdf" in pdf.headers["Content-Disposition"]
    assert client.get("/api/offers/log/999.pdf").status_code == 404


def test_bid_warnings_follow_the_sale(client, add):
    add("novobanco", "b1", title="Apartamento T2", price=80000)
    add("france", "f1", "FR", title="Maison", price=40000)
    add("eleiloes", "e1", title="Moradia", price=30000)
    bank = client.get("/api/offers/letter?id=novobanco:b1&bid=10.000,00").get_json()
    assert bank["type"] == "pt_banco" and bank["warning"] is None           # no 85% rule for banks
    low = client.get("/api/offers/letter?id=france:f1&type=fr_mandat&bid=30.000,00").get_json()
    assert "mise à prix" in low["warning"]
    assert client.get("/api/offers/warning?id=eleiloes:e1&bid=1.000,00&type=online").get_json()["warning"]
    assert client.get("/api/offers/warning?id=eleiloes:e1&bid=26.000,00&type=online").get_json()["warning"] is None

    add("pvp_giustizia", "i1", "IT", title="Appartamento", price=40000)
    add("zvg", "z1", "DE", title="Haus", tipo="imovel", price=100000)
    warn = lambda lid, bid: client.get(f"/api/offers/warning?id={lid}&bid={bid}&type=online").get_json()["warning"]
    assert "offerta minima of EUR 30,000" in warn("pvp_giustizia:i1", "29.000,00")
    assert warn("pvp_giustizia:i1", "30.000,00") is None
    assert "EUR 50,000 (half)" in warn("zvg:z1", "60.000,00") and warn("zvg:z1", "70.000,00") is None
    client.post("/api/listings/status", json={"id": "zvg:z1", "status": "shortlisted"})
    z = next(o for o in client.get("/api/offers").get_json()["review"] if o["id"] == "zvg:z1")
    assert z["sale"] == "Court hearing (in person)" and z["bid_card"]["title"] == "Bid at the hearing"
    assert [t["key"] for t in z["letter_types"]] == ["de_info"]


def test_sale_dates_export_to_a_calendar(client, add):
    add("france", "f1", "FR", title="Maison", price=40000, date_end="2099-10-15T14:00:00",
        raw_json=json.dumps({"tribunal": "Tribunal Judiciaire de Nîmes", "avocat_nom": "Jean Dupont"}))
    add("zvg", "z1", "DE", title="Haus", price=90000, date_end="2099-11-12")
    add("citius", "old", title="Moradia", price=9000, date_end="2000-01-01T10:00:00")
    add("citius", "nodate", title="Moradia sem data", price=9000)

    one = client.get("/api/offers/calendar.ics?id=france:f1")
    text = one.get_data(as_text=True)
    assert one.mimetype == "text/calendar" and "sale-france-f1.ics" in one.headers["Content-Disposition"]
    assert "DTSTART:20991015T120000Z" in text              # 14:00 in Paris
    assert "SUMMARY:Court hearing (FR): Maison" in text and "LOCATION:Tribunal Judiciaire de Nîmes" in text
    assert "Seller's lawyer: Jean Dupont" in text.replace("\r\n ", "") and "TRIGGER:-P1D" in text
    assert client.get("/api/offers/calendar.ics?id=citius:nodate").status_code == 404

    for lid in ("france:f1", "zvg:z1", "citius:old"):
        client.post("/api/listings/status", json={"id": lid, "status": "shortlisted"})
    everything = client.get("/api/offers/calendar.ics").get_data(as_text=True)
    assert everything.count("BEGIN:VEVENT") == 2 and "DTSTART;VALUE=DATE:20991112" in everything
    assert "citius:old" not in everything                   # past sales are left out


def test_scan_api(client, monkeypatch):
    started = []
    monkeypatch.setattr(dashboard, "_start_scan", lambda **kw: started.append(kw))
    assert client.get("/api/scan").get_json()["running"] is False
    assert client.post("/api/scan", json={"countries": ["PT"]}).status_code == 202
    assert client.post("/api/scan", json={"source": "citius"}).status_code == 202
    assert started == [{"countries": ["PT"], "source_names": None},
                       {"countries": None, "source_names": ["citius"]}]
    assert client.post("/api/scan", json={"countries": ["XX"]}).status_code == 400
    assert client.post("/api/scan", json={"source": "nope"}).status_code == 400
    assert client.post("/api/scan/stop").status_code == 409


def test_stop_asks_the_running_scan_to_finish_its_source(client, db):
    import os
    from pipeline import LOCK_PATH
    with open(LOCK_PATH, "w") as f:
        f.write(f"{os.getpid()} now")
    from common import utcnow
    started = utcnow().strftime("%Y-%m-%dT%H:%M:%S+00:00")
    db.execute("UPDATE scan_state SET running=1, started_at=? WHERE id=1", (started,))
    db.commit()
    assert client.post("/api/scan/stop").status_code == 202
    state = client.get("/api/scan").get_json()
    assert state["running"] is True and state["stop"] is True


def _kept(items, tag):
    """A complete kept list built under the current settings (dashboard._Kept)."""
    import time
    return dashboard._Kept(time.monotonic(), items, tag, dashboard._policy_fingerprint(dashboard._config()), [], [])


def test_an_open_list_waits_until_the_scan_finishes(db, monkeypatch):
    import os
    from pipeline import LOCK_PATH
    dashboard._LISTS["home"] = _kept([{"id": "kept"}], "2026-10-07T12:00:00+00:00")
    with open(LOCK_PATH, "w") as f:
        f.write(f"{os.getpid()} now")
    dashboard.app.config["TESTING"] = False
    try:
        assert dashboard.all_listings("home") == [{"id": "kept"}]    # stale on purpose, still served
    finally:
        dashboard.app.config["TESTING"] = True
        dashboard._LISTS.pop("home", None)
        os.remove(LOCK_PATH)

    built = []

    def fake(mode, tag=None):
        built.append(tag)
        return [{"id": "new"}]

    monkeypatch.setattr(dashboard, "_build_list", fake)
    db.execute("UPDATE scan_state SET finished_at='2026-10-07T12:00:00+00:00', running=0 WHERE id=1")
    db.commit()
    dashboard._LISTS["home"] = _kept([{"id": "current"}], "2026-10-07T12:00:00+00:00")
    dashboard.app.config["TESTING"] = False
    try:
        assert dashboard.all_listings("home") == [{"id": "current"}] and built == []
        dashboard._LISTS["home"] = _kept([{"id": "old"}], "yesterday")
        assert dashboard.all_listings("home") == [{"id": "new"}]
        assert built == ["2026-10-07T12:00:00+00:00"]
    finally:
        dashboard.app.config["TESTING"] = True
        dashboard._LISTS.pop("home", None)


def test_a_court_pdf_opens_in_the_reader(client, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(dashboard, "_download_pdf", lambda url: str(tmp_path / "avviso.pdf"))
    monkeypatch.setattr(dashboard, "_open_path", opened.append)
    url = "https://resource-pvp.giustizia.it/allegati/1/avviso%20di%20vendita.pdf?versionId=x"
    assert client.post("/api/open", json={"url": url}).status_code == 200
    assert opened == [str(tmp_path / "avviso.pdf")]
    assert client.post("/api/open", json={"url": "javascript:alert(1)"}).status_code == 400


def test_a_listing_page_opens_in_the_browser(client, monkeypatch):
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url))
    url = "https://pvp.giustizia.it/pvp/it/detail_annuncio.page?idAnnuncio=1"
    assert client.post("/api/open", json={"url": url}).status_code == 200
    assert opened == [url]


def test_health_api(client, db):
    record_scrape(db, "bpi", count=0, status="error", message="boom")
    health = {h["source"]: h for h in client.get("/api/health").get_json()}
    assert health["bpi"]["state"] == "error" and health["bpi"]["country"] == "PT"
    assert health["eleiloes"]["state"] == "never run" and health["eleiloes"]["description"]


def test_settings_roundtrip_keeps_other_keys(client):
    import config
    config.update_config({"apify_token": "keep-me"})
    s = client.get("/api/settings").get_json()
    assert s["proponente"]["nome"] == "Test Person"
    r = client.post("/api/settings", json={
        "max_price": 60000,
        "filters": {"countries": ["PT", "ES"], "exclude_keywords": ["ocupado"], "min_score": 50},
        "telegram": {"enabled": True, "token": "abc", "chat_id": "1", "min_score": None},
        "dashboard": {"debug": True},       # not editable from the page: ignored
    })
    assert r.status_code == 200
    saved = config.load_user_config()
    assert saved["max_price"] == 60000 and saved["filters"]["countries"] == ["PT", "ES"]
    assert saved["apify_token"] == "keep-me" and "dashboard" not in saved
    assert "min_score" not in saved["telegram"]      # None means "leave as is"
    assert config.load_config()["telegram"]["min_score"] == 50
    assert client.post("/api/settings", json={"filters": {"countries": ["XX"]}}).status_code == 400


def test_background_task_is_windows_only(client, monkeypatch):
    monkeypatch.setattr(dashboard.sys, "platform", "linux")
    assert client.get("/api/background").get_json()["supported"] is False
    assert client.post("/api/background", json={"enabled": True}).status_code == 400


def test_background_task_toggle_on_windows(client, monkeypatch):
    import scheduler
    calls = []
    monkeypatch.setattr(dashboard.sys, "platform", "win32")
    monkeypatch.setattr(scheduler, "install_task", lambda: calls.append("install"))   # never a real task
    monkeypatch.setattr(scheduler, "remove_task", lambda: calls.append("remove"))
    monkeypatch.setattr(dashboard, "_task_installed", lambda: calls[-1:] == ["install"])
    assert client.get("/api/background").get_json() == {"supported": True, "installed": False}
    assert client.post("/api/background", json={"enabled": True}).get_json()["installed"] is True
    assert client.post("/api/background", json={"enabled": False}).get_json()["installed"] is False
    assert calls == ["install", "remove"]


def test_updates_from_settings(client, db, monkeypatch):
    import updater
    monkeypatch.setattr(updater, "status", lambda fetch=True: {
        "ok": True, "reason": "", "behind": 2 if fetch else 0, "changes": [], "current": {"sha": "abc"}})
    monkeypatch.setattr(updater, "last_update", lambda: None)
    assert client.get("/api/update?check=1").get_json()["behind"] == 2
    assert client.get("/api/update").get_json()["auto"] is True
    assert client.get("/api/update/last").get_json() is None

    restarted = []
    monkeypatch.setattr(dashboard, "_restart_soon", restarted.append)    # never end the test run
    monkeypatch.setattr(updater, "apply", lambda: {"ok": True, "updated": True, "reason": ""})
    # started with `python dashboard.py`: no restart, the user restarts
    assert client.post("/api/update", json={}).get_json()["restart"] is False
    monkeypatch.setitem(dashboard.app.config, "RESTART_APP", lambda: None)
    assert client.post("/api/update", json={}).get_json()["restart"] is True and len(restarted) == 1

    monkeypatch.setattr(updater, "apply", lambda: {"ok": False, "updated": False, "reason": "Git is not installed"})
    refused = client.post("/api/update", json={})
    assert refused.status_code == 400 and "Git" in refused.get_json()["error"]

    queued = []
    monkeypatch.setattr(dashboard, "_scan_running", lambda: True)
    monkeypatch.setattr(dashboard, "_update_after_scan", lambda: queued.append(1))
    monkeypatch.setitem(dashboard.app.config, "UPDATE_QUEUED", False)
    first = client.post("/api/update", json={})
    assert first.status_code == 202 and first.get_json()["queued"] is True
    client.post("/api/update", json={})
    assert len(queued) == 1          # waits once, however often you click


def test_export_report(client, add):
    add(external_id="a", title="Moradia", price=20000)
    r = client.get("/export/report.md")
    assert r.status_code == 200 and b"EU Investment Scanner Report" in r.data
    assert client.get("/export/report.exe").status_code == 404


def test_heartbeat_and_ping(client):
    assert client.get("/api/ping").get_json()["app"] == "auction-scanner"
    dashboard.app.config["LAST_HEARTBEAT"] = None
    client.post("/api/heartbeat")
    assert dashboard.app.config["LAST_HEARTBEAT"] is not None


def test_foreign_origins_are_refused(db, monkeypatch):
    import config
    config.save_config({})
    dashboard.app.config["TESTING"] = False
    try:
        c = dashboard.app.test_client()
        base = {"base_url": "http://127.0.0.1:8050"}
        assert c.get("/api/ping", **base).status_code == 200
        assert c.get("/api/ping", base_url="http://evil.example:8050").status_code == 403   # DNS rebinding
        assert c.post("/api/heartbeat", headers={"Origin": "https://evil.example"}, **base).status_code == 403
        assert c.post("/api/heartbeat", headers={"Origin": "http://127.0.0.1:8050"}, **base).status_code == 200
    finally:
        dashboard.app.config["TESTING"] = True


def test_carta_log_legacy_api(client):
    assert client.post("/api/carta-log", json={}).status_code == 400
    r = client.post("/api/carta-log", json={"listing_id": "citius:1", "processo": "1/26.0T",
                                             "country": "PT", "bid_amount": "2500"})
    assert r.get_json()["ok"]
    assert client.get("/api/carta-log").get_json()[0]["bid_amount"] == 2500


def test_listings_show_at_most_the_best_100(client, add):
    for n in range(130):
        add(external_id=f"m{n}", title="Moradia", price=5000 + n * 300)   # cheaper scores higher
    d = client.get("/api/listings?per_page=1000").get_json()
    assert d["total"] == 100 and d["found"] == 130 and d["cap"] == 100
    ids = {it["id"] for it in d["items"]}
    assert "eleiloes:m0" in ids and "eleiloes:m129" not in ids          # the best 100, not any 100
    by_price = client.get("/api/listings?per_page=1000&sort=price&dir=desc").get_json()["items"]
    assert by_price[0]["id"] == "eleiloes:m129"     # sorted over every match, then the cap (UI Batch 2)
    client.post("/api/settings", json={"max_listings": 20})
    assert client.get("/api/listings?per_page=1000").get_json()["total"] == 20


def test_offers_to_review_follow_the_owners_filters(client, add):
    import json as _json
    client.post("/api/settings", json={"max_price": 30000, "max_listings": 2, "filters": {"min_score": 1}})
    for n, price in enumerate((5000, 8000, 12000, 40000)):
        add("citius", f"c{n}", title="Moradia com 100 m2", price=price, area_m2=100,
            description="Venda mediante proposta em carta fechada",
            raw_json=_json.dumps({"processo": f"{n}/26.0T8XXX", "modalidade": "Venda mediante proposta em carta fechada"}))
    client.post("/api/listings/status", json={"id": "citius:c3", "status": "shortlisted"})
    review = client.get("/api/offers").get_json()["review"]
    ids = [c["id"] for c in review]
    assert ids[0] == "citius:c3"                         # your pick stays, even over budget
    assert ids[1:] == ["citius:c0", "citius:c1"]         # then the best 2 within budget


def test_listings_above_100_show_their_real_points(client, add):
    """Several listings reach 100: the page shows the unclamped points so the
    better one can be told apart (a €9,000 house beats the same at €12,000)."""
    desc = "Moradia T3 em excelente estado, remodelada, 120 m2, carta fechada"
    add(external_id="cheap", title="Moradia T3 renovada", description=desc, price=9000, area_m2=120,
        concelho="Lisboa", tipo="Moradia")
    add(external_id="dear", title="Moradia T3 renovada", description=desc, price=12000, area_m2=120,
        concelho="Lisboa", tipo="Moradia")
    items = client.get("/api/listings").get_json()["items"]
    assert [it["id"] for it in items] == ["eleiloes:cheap", "eleiloes:dear"]
    assert 100 > items[0]["score"] > items[1]["score"] >= 85      # squeezed, not clamped
    assert items[0]["rank"] > items[1]["rank"] > 100
    detail = client.get("/api/listing?id=eleiloes:cheap").get_json()
    assert detail["rank"] == items[0]["rank"]


def test_the_wishes_are_worked_out_for_the_rows_on_screen(client, add):
    add(external_id="w1", title="Moradia T3", tipo="moradia", price=20000, area_m2=160,
        description="Moradia em bom estado")
    row = client.get("/api/listings?max_price=100000").get_json()["items"][0]
    assert [w["key"] for w in row["wishes"]] == ["airport", "space", "swim", "condition", "water"]
    assert row["wishes"][1]["state"] == "yes"                              # 160 m²
    detail = client.get("/api/listing?id=eleiloes:w1").get_json()
    assert detail["wishes"] == row["wishes"]


def test_only_the_goals_asked_for_last_stay_in_memory(client, monkeypatch):
    """At 140,000 listings each goal's list took about 0.7 GB, and all five
    froze a 6 GB PC: the least recently asked for is let go."""
    import db as dbmod
    monkeypatch.setattr(dashboard, "load_listings", lambda db, **kw: [{"id": kw["mode"]}])
    dashboard.app.config["TESTING"] = False
    try:
        for mode in ("forest", "land", "home"):
            assert dashboard.all_listings(mode) == [{"id": mode}]
        assert set(dashboard._LISTS) == {"land", "home"}
        assert dbmod._KEEP[0] == set()                                     # kept scores stay on disk
        dashboard.all_listings("land")                                     # asked for again: the most recent
        dashboard.all_listings("both")
        assert set(dashboard._LISTS) == {"land", "both"}
    finally:
        dashboard.app.config["TESTING"] = True
        dashboard._LISTS.clear()
        dashboard._LISTS_USED.clear()


def test_a_page_of_hidden_listings_shows_them_in_full(client, db, add, monkeypatch):
    """The kept list holds a hidden listing slim (db._SLIM); the page reads it
    again in full, so what is shown is the same as without the slim list."""
    add(external_id="seen", title="Moradia T3", tipo="moradia", price=20000, area_m2=160,
        description="Moradia em bom estado, perto da praia")
    add(external_id="low", title="Garagem", tipo="garagem", price=900, area_m2=12, description="Garagem fechada")
    queries = ("/api/listings?max_price=100000", "/api/listings?max_price=100000&show_hidden=1",
               "/api/listings?max_price=100000&show_hidden=1&search=garagem", "/api/listings?show_hidden=1&sort=price")
    client.get(queries[0])            # scored now; both lists below read the kept scores
    plain = [client.get(q).get_json() for q in queries]
    monkeypatch.setattr(dashboard, "all_listings", lambda mode: dashboard._build_list(mode))   # the app's kept list
    try:
        kept = [client.get(q).get_json() for q in queries]
        assert any(it.get("_slim") for it in dashboard._LISTS["home"][1])
    finally:
        dashboard._LISTS.clear()
        dashboard._LISTS_USED.clear()
    for a, b in zip(plain, kept):
        assert a["items"] == b["items"] and a["stats"] == b["stats"]
    assert plain[1]["items"] and plain[1]["items"][0]["reasons"]            # a hidden row, in full


def test_settings_page_round_trip_keeps_hidden_secrets(client):
    """The Settings page loads secrets as null (shown blank), then saves every
    field back with blank secrets: that must keep them, while a new value
    replaces one and clear_secrets empties one. No response carries a secret."""
    import config
    config.update_config({"telegram": {"token": "old-bot-token", "chat_id": "1"},
                          "notifications": {"smtp_password": "old-smtp-pw", "smtp_user": "a@example.com"},
                          "ai": {"anthropic_key": "old-ai-key"}})
    page = client.get("/api/settings")
    shown = page.get_json()
    for secret in ("old-bot-token", "old-smtp-pw", "old-ai-key"):
        assert secret not in page.get_data(as_text=True)
    assert shown["telegram"]["token"] is None and shown["telegram"]["has_token"] is True
    # What settings.html sends: setv() shows null as "", and every field goes back.
    blank = lambda v: "" if v is None else v
    r = client.post("/api/settings", json={
        "telegram": {"token": blank(shown["telegram"]["token"]), "chat_id": "2"},
        "notifications": {"smtp_password": blank(shown["notifications"]["smtp_password"]),
                          "smtp_user": "b@example.com"},
        "ai": {"anthropic_key": blank(shown["ai"]["anthropic_key"])},
    })
    assert r.status_code == 200
    saved = config.load_user_config()
    assert saved["telegram"] == {"token": "old-bot-token", "chat_id": "2"}
    assert saved["notifications"]["smtp_password"] == "old-smtp-pw"
    assert saved["notifications"]["smtp_user"] == "b@example.com"
    assert saved["ai"]["anthropic_key"] == "old-ai-key"
    for secret in ("old-bot-token", "old-smtp-pw", "old-ai-key"):
        assert secret not in r.get_data(as_text=True)

    r = client.post("/api/settings", json={"telegram": {"token": "new-bot-token"}})
    assert r.status_code == 200 and "new-bot-token" not in r.get_data(as_text=True)
    assert config.load_user_config()["telegram"]["token"] == "new-bot-token"

    r = client.post("/api/settings", json={"clear_secrets": ["ai.anthropic_key"]})
    assert r.status_code == 200
    assert config.load_user_config()["ai"]["anthropic_key"] == ""
    after = client.get("/api/settings").get_json()
    assert after["ai"]["has_anthropic_key"] is False and after["telegram"]["has_token"] is True
    assert "new-bot-token" not in client.get("/api/settings").get_data(as_text=True)


def test_listings_leave_what_you_are_pursuing_to_offers(client, db, add):
    """Owner's rule (2026-12-10): a goal tab shows only what is still to
    decide. A home with a letter pending, answered or won is hidden as
    "pursuing"; a cancelled letter puts it back; a shortlist star alone
    keeps the card; the status filter still finds a pursued home."""
    for x in ("free", "short", "asked", "done"):
        add(external_id=x, title="Moradia", tipo="moradia", price=20000)
    from db import set_listing_status
    set_listing_status(db, "eleiloes:short", "shortlisted")
    set_listing_status(db, "eleiloes:asked", "shortlisted")
    db.execute("INSERT INTO carta_log (listing_id, outcome, created_at) VALUES ('eleiloes:asked', 'answered', '2026-12-01')")
    db.execute("INSERT INTO carta_log (listing_id, outcome, created_at) VALUES ('eleiloes:done', 'cancelled', '2026-12-01')")
    db.commit()
    shown = {it["id"] for it in client.get("/api/listings").get_json()["items"]}
    assert shown == {"eleiloes:free", "eleiloes:short", "eleiloes:done"}
    hidden = client.get("/api/listings?show_hidden=1").get_json()["items"]
    assert {it["id"]: it["hidden_category"] for it in hidden} == {"eleiloes:asked": "pursuing"}
    picked = {it["id"] for it in client.get("/api/listings?status=shortlisted").get_json()["items"]}
    assert picked == {"eleiloes:short", "eleiloes:asked"}
