"""What kept a scan from finishing on 2026-11-29: a flat battery, map servers
that did not answer, and a scoring that did not fit the PC's memory."""
import types

import pytest
import requests

import pipeline
import scheduler

ONLY_PT = {"schedule": {"eu_every_hours": 0, "retry_every_hours": 0, "fotocasa_every_hours": 0, "backup_every_hours": 0,
                        "check_times": ["00:00"], "weekly_report": "", "closing_every_minutes": 0}}


def test_scheduled_scans_wait_for_mains_and_short_jobs_do_not(db, monkeypatch):
    import config
    from db import job_last_run
    ran = []
    monkeypatch.setattr(scheduler, "JOB_FUNCS", {j: (lambda j=j: ran.append(j)) for j in scheduler.JOBS})
    monkeypatch.setattr(config, "load_config", lambda: ONLY_PT)
    monkeypatch.setattr(scheduler, "on_battery", lambda: True)
    assert scheduler.tick() == ["morning"] and ran == ["morning"]
    assert not scheduler.scan_due() and job_last_run(db, "pt") is None
    monkeypatch.setattr(scheduler, "on_battery", lambda: False)
    assert scheduler.scan_due()
    assert scheduler.tick() == ["pt"]


@pytest.mark.parametrize("job", [scheduler.run_pt_scrape, scheduler.run_eu_scrape])
def test_a_scan_skipped_for_another_is_not_recorded(monkeypatch, job):
    def busy(**_):
        raise pipeline.ScanBusy("another scan is running")
    monkeypatch.setattr(pipeline, "run_scan_apart", busy)
    assert job() is False


def _session(answer):
    asked = []

    def request(method, url, **kwargs):
        asked.append(url)
        return answer(url)
    return types.SimpleNamespace(request=request), asked


def test_a_server_that_does_not_answer_is_left_for_the_rest_of_the_scan():
    def answer(url):
        if "dead" in url:
            raise requests.ConnectTimeout("timed out")
        return "ok"
    session, asked = _session(answer)
    pipeline.skip_dead_hosts(session)
    for _ in range(4):
        with pytest.raises(requests.ConnectionError):
            session.request("GET", "https://dead.example/x")
        assert session.request("GET", "https://alive.example/x") == "ok"
    assert len([u for u in asked if "dead" in u]) == pipeline.DEAD_AFTER
    assert len([u for u in asked if "alive" in u]) == 4


def test_an_answer_in_between_or_another_error_does_not_count():
    outcomes = [requests.ConnectTimeout(), "ok", requests.ConnectTimeout(), requests.ReadTimeout(),
                requests.ConnectionError(), "ok"]

    def answer(url):
        got = outcomes.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    session, asked = _session(answer)
    pipeline.skip_dead_hosts(session)
    for _ in range(6):
        try:
            session.request("GET", "https://slow.example/x")
        except requests.RequestException:
            pass
    assert len(asked) == 6


def test_a_slim_rescore_saves_the_same_scores(db, add, monkeypatch):
    """The scores file must not depend on how much of a hidden listing is kept in memory."""
    import db as dbmod
    from scoring import MODES
    for n, price in enumerate((20000, 45000, 90000)):
        add("eleiloes", str(n), title="Moradia T3 com 100 m2", price=price, area_m2=100, concelho="Leiria")
    saved = {}

    def note(_db, mode, rows):
        saved.setdefault(mode, {}).update({r[0]: r[3] for r in rows})
    monkeypatch.setattr(dbmod, "_save_kept", note)
    monkeypatch.setattr(dbmod, "_load_kept", lambda *a, **k: {})
    filters = {"min_score": 60, "countries": ["PT"]}
    for mode in MODES:
        dbmod.load_listings(db, filters=filters, include_hidden=True, mode=mode, refresh=True)
    full, saved = saved, {}
    real, asked = dbmod.load_listings, []

    def spy(*a, **kw):
        asked.append(kw.get("slim_hidden"))
        return real(*a, **kw)
    monkeypatch.setattr(dbmod, "load_listings", spy)
    assert pipeline.rescore(db, {"filters": filters})
    assert asked == [True] * len(MODES)
    assert full and {m: {i: (d["rank"], d["score"]) for i, d in r.items()} for m, r in saved.items()} == \
        {m: {i: (d["rank"], d["score"]) for i, d in r.items()} for m, r in full.items()}
