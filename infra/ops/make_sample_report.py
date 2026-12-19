"""Generate web/sample/report.json (+ screenshots and replay videos) from a REAL pipeline run.

The dashboard's "View a sample report" button loads it, so a demo still works when the
API/worker are offline. Runs the same path as production minus Docker: API code, worker
job, Playwright engine and brain, with SQLite, fakeredis and local files for storage.

    python -m infra.ops.make_sample_report            # buggy demo shop
    python -m infra.ops.make_sample_report --fixed
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "web" / "sample"
TASK = "Add the Chettinad Cotton Saree to the cart and place the order."


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixed", action="store_true")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp())
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp / 'sample.db'}"
    os.environ["AUDIT_RATE_LIMIT_PER_MINUTE"] = "0"

    import fakeredis
    from fastapi.testclient import TestClient
    from rq import Queue

    from infra.app import main as api, storage

    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)

    def save(key: str, data: bytes, content_type: str) -> str:
        p = OUT / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return key  # relative to web/sample/

    storage.upload_bytes = save
    storage.ensure_bucket = lambda: None
    conn = fakeredis.FakeStrictRedis()
    api._queue = lambda: Queue("perspecta", connection=conn, is_async=False)

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "web"))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    local = f"http://127.0.0.1:{srv.server_address[1]}/demo-shop/index.html" + ("?fixed=1" if args.fixed else "")

    with TestClient(api.app) as c:
        r = c.post("/api/audits", json={"url": local, "task": TASK, "personas": ["blind", "low_vision", "elderly_tamil"]})
        report = c.get(f"/api/audits/{r.json()['audit_id']}").json()
    srv.shutdown()
    report["url"] = "https://demo-shop.perspecta.dev/" + ("?fixed=1" if args.fixed else "")
    (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"score {report['score']} · " + ", ".join(f"{x['persona']}={x['status']}" for x in report["results"]))
    print(f"wrote {OUT / 'report.json'}")


if __name__ == "__main__":
    main()
