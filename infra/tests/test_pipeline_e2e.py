"""End-to-end pipeline test: API -> queue -> worker job -> real Playwright engine -> brain -> API report.

Runs without Docker: SQLite instead of Postgres, fakeredis instead of Redis (jobs run inline),
local files instead of S3, and the demo shop served from web/ on a local port.
Uses the offline mock model unless LLM_MODEL/LLM_API_KEY are set.

    pip install -r infra/requirements.txt -r engine/requirements.txt fakeredis pytest
    python -m playwright install chromium
    python -m pytest infra/tests -q
"""
from __future__ import annotations

import functools
import http.server
import os
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytest.importorskip("playwright.sync_api")
fakeredis = pytest.importorskip("fakeredis")
TASK = "Add the Chettinad Cotton Saree to the cart and place the order."


@pytest.fixture(scope="module")
def shop_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "web"))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/demo-shop/index.html"
    srv.shutdown()


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("e2e")
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp / 'perspecta.db'}"
    os.environ["AUDIT_RATE_LIMIT_PER_MINUTE"] = "0"
    for k in ("LLM_PROVIDER",):
        os.environ.pop(k, None)

    from fastapi.testclient import TestClient
    from rq import Queue

    from infra.app import main, storage

    uploads = tmp / "s3"

    def fake_upload(key: str, data: bytes, content_type: str) -> str:
        p = uploads / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return f"http://storage.test/{key}"

    storage.upload_bytes = fake_upload
    storage.ensure_bucket = lambda: None
    conn = fakeredis.FakeStrictRedis()
    main._queue = lambda: Queue("perspecta", connection=conn, is_async=False)  # run jobs inline
    with TestClient(main.app) as c:
        c.uploads = uploads
        yield c


def _audit(client, url):
    r = client.post("/api/audits", json={"url": url, "task": TASK,
                                         "personas": ["blind", "low_vision", "elderly_tamil"]})
    assert r.status_code == 201, r.text
    report = client.get(f"/api/audits/{r.json()['audit_id']}").json()
    assert report["status"] == "done"
    return report


def test_buggy_shop_every_persona_fails_on_its_bug(client, shop_url):
    report = _audit(client, shop_url)
    by = {r["persona"]: r for r in report["results"]}
    assert {p: r["status"] for p, r in by.items()} == {
        "blind": "gave_up", "low_vision": "gave_up", "elderly_tamil": "gave_up"}
    assert "4.1.2" in by["blind"]["failure"]["wcag_ref"]
    assert "1.4.3" in by["low_vision"]["failure"]["wcag_ref"]
    assert "fulfilment" in by["elderly_tamil"]["failure"]["reason"]
    assert any(v["id"] == "color-contrast" for v in report["axe_violations"])
    assert report["score"] < 25
    for r in report["results"]:
        assert r["video_url"].startswith("http://storage.test/audits/")
        assert all(s["screenshot_url"].startswith("http://storage.test/") for s in r["steps"])
    assert any(client.uploads.rglob("video.webm"))


def test_fixed_shop_everyone_finishes(client, shop_url):
    report = _audit(client, shop_url + "?fixed=1")
    assert [r["status"] for r in report["results"]] == ["success"] * 3
    assert report["score"] == 100
