import os
import sys

import pytest
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Block common outbound APIs; not a subprocess/OS sandbox.

    Never echo URLs or arguments: they may contain credentials.
    Preserve urlretrieve's historical OSError for download tests.
    Fixtures run after collection; imports must stay side-effect free.
    """
    import smtplib
    import socket
    import urllib.request

    def refuse(*args, **kwargs):
        raise AssertionError("test tried to reach the network: disabled in tests")

    def no_smtp(*args, **kwargs):
        raise AssertionError("test tried to send e-mail: disabled in tests")

    def no_download(*args, **kwargs):
        raise OSError("no network in tests")

    monkeypatch.setattr(requests.Session, "request", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(urllib.request, "urlretrieve", no_download)
    monkeypatch.setattr(smtplib, "SMTP", no_smtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", no_smtp)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


@pytest.fixture(autouse=True)
def no_climate_data(tmp_path, monkeypatch):
    """The real climate layers (gigabytes on this PC) must not change test results."""
    import climate
    monkeypatch.setattr(climate, "data_dir", lambda cfg=None: str(tmp_path / "no-climate-data"))
    climate._CACHE.clear()
    climate._PROBLEM.clear()


@pytest.fixture(autouse=True)
def plugged_in(monkeypatch):
    """Scheduled scans wait on battery (scheduler.on_battery): the laptop's charge must not change test results."""
    import scheduler
    monkeypatch.setattr(scheduler, "on_battery", lambda: False)
    monkeypatch.setattr(scheduler, "_waiting_for_mains", False)


@pytest.fixture(autouse=True)
def every_goal_kept():
    """The app keeps only the goals it has open (db.keep_scores_for): each test starts with all."""
    import db
    db._KEEP[0] = None
    yield
    db._KEEP[0] = None


@pytest.fixture(autouse=True)
def isolated_files(tmp_path, monkeypatch):
    """Never touch the real config.json, scan lock or reports folder."""
    import config
    import pipeline
    import scheduler
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(pipeline, "LOCK_PATH", str(tmp_path / "scan.lock"))
    monkeypatch.setattr(pipeline, "REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setattr(scheduler, "LOCK_PATH", str(tmp_path / "scheduler.lock"))
    # data/pt_home_prices.csv changes every quarter: tests use the fixed city
    # table unless they supply their own price file (tests/test_prices.py).
    import prices
    monkeypatch.setattr(prices, "PT_FILE", str(tmp_path / "no_pt_home_prices.csv"))
    monkeypatch.setattr(prices, "PT_PARISH_FILE", str(tmp_path / "no_pt_parish_prices.csv"))
    # data/polluters.csv (OpenStreetMap) and data/eprtr.csv (the EU register) are
    # refreshed from outside: tests that need one write their own.
    import geo
    monkeypatch.setattr(geo, "POLLUTION_FILE", str(tmp_path / "no_polluters.csv"))
    monkeypatch.setattr(geo, "EPRTR_FILE", str(tmp_path / "no_eprtr.csv"))


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    """Keep default database opens inside this test's temporary directory."""
    import db as dbmod
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "default-test.db"))


@pytest.fixture
def db(tmp_path, monkeypatch, isolated_database):
    import db as dbmod
    path = str(tmp_path / "test.db")
    monkeypatch.setattr(dbmod, "DB_PATH", path)
    conn = dbmod.connect(path)
    yield conn
    conn.close()


@pytest.fixture
def add(db):
    """add(source=..., external_id=..., **fields) → upserted listing dict."""
    from common import make_listing
    from db import upsert_listing

    counter = {"n": 0}

    def _add(source="eleiloes", external_id=None, country="PT", **fields):
        counter["n"] += 1
        row = make_listing(source, external_id or f"x{counter['n']}", country, **fields)
        upsert_listing(db, row)
        db.commit()
        return row
    return _add


class FakeResponse:
    def __init__(self, text="", status=200, json_data=None, headers=None):
        self.text = text
        self.status_code = status
        self._json = json_data
        self.content = text.encode("utf-8")
        self.headers = headers or {"content-type": "application/json" if json_data is not None else "text/html"}

    def json(self):
        if self._json is None:
            raise ValueError("not JSON")
        return self._json

    reason = "Not Found"

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


class FakeSession:
    """Routes requests to a handler(method, url, kwargs) → FakeResponse."""
    def __init__(self, handler):
        self.handler = handler
        self.headers = {}
        self.calls = []

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return self.handler(method, url, kw)


@pytest.fixture
def fake_http(monkeypatch):
    """fake_http(handler) patches make_session in every source module."""
    import importlib

    import sources
    sources.load_all()

    def install(handler):
        session = FakeSession(handler)
        for mod in ["sources._cards", "sources._market"] + [f"sources.{m}" for m in sources._MODULES]:
            module = importlib.import_module(mod)
            if hasattr(module, "make_session"):
                monkeypatch.setattr(module, "make_session", lambda *a, **k: session)
        monkeypatch.setattr("time.sleep", lambda *_: None)
        return session
    return install


@pytest.fixture(autouse=True)
def _every_source_is_read(monkeypatch):
    """Fixtures use listings from any source; test_switched_off_sources.py turns this back on."""
    import db as db_module
    monkeypatch.setattr(db_module, "_OFF_SOURCES", ())
