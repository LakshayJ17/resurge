"""The public sample report (/sample) and the backup age in /healthz."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from resurge.web import sample
from tests.test_hosted import make_client  # noqa: F401 - a fixture

REPORT = ("<!doctype html><html><head><title>Acme: competitor report</title></head>"
          "<body class='report'><h1>Acme Corp</h1><p>Findings</p></body></html>")


def make_run(reports: Path, run_id: str, target: str = "Acme Corp", downloads: bool = True) -> Path:
    d = reports / run_id
    d.mkdir(parents=True)
    (d / "report.html").write_text(REPORT.replace("Acme Corp", target))
    (d / "report.json").write_text(json.dumps({"brief": {"target": target}}))
    if downloads:
        (d / "report.pdf").write_bytes(b"%PDF-1.4 sample")
        (d / "report.pptx").write_bytes(b"PK sample")
    return d


def test_the_sample_is_public_with_its_downloads_and_nothing_else(make_client, tmp_path):
    client, _ = make_client()
    data = tmp_path / "data"
    with client:
        assert client.get("/sample").status_code == 404  # no sample yet
        assert client.get("/api/session").json()["config"]["sample"] is None
        assert "/sample" not in client.get("/sitemap.xml").text

        sample.publish(data, make_run(tmp_path / "reports", "run-1"), "Acme Corp", "run-1")
        page = client.get("/sample")  # no log-in needed
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert "<h1>Acme Corp</h1>" in page.text and "This is a sample report made by" in page.text
        assert 'href="/sample/report.pdf"' in page.text and page.text.count('class="resurge-sample"') == 1
        assert "resurge-sample" not in (sample.folder(data) / "report.html").read_text()  # added when served
        assert page.headers["content-security-policy"].startswith("default-src 'none'")  # the report CSP
        assert "x-robots-tag" not in page.headers  # search engines may list it
        assert page.headers["cache-control"] == "public, max-age=3600"
        assert client.get("/sample/", follow_redirects=False).headers["location"] == "/sample"

        pdf = client.get("/sample/report.pdf")
        assert pdf.status_code == 200 and pdf.content == b"%PDF-1.4 sample"
        assert pdf.headers["content-disposition"] == 'attachment; filename="Acme-Corp-sample-competitor-report.pdf"'
        assert client.get("/sample/report.pptx").status_code == 200
        for other in ("/sample/about.json", "/sample/report.json", "/sample/report.html", "/sample/..%2Fabout.json",
                      "/sample/%2e%2e/accounts.db"):
            assert client.get(other).status_code == 404, other

        assert client.get("/api/session").json()["config"]["sample"] == "Acme Corp"
        assert "<loc>http://testserver/sample</loc>" in client.get("/sitemap.xml").text
        assert "[Sample report](http://testserver/sample): a full report Resurge made on Acme Corp" in \
            client.get("/llms.txt").text

        assert sample.remove(data) is True
        assert client.get("/sample").status_code == 404 and client.get("/sample/report.pdf").status_code == 404


def test_a_new_sample_replaces_the_old_one_whole(tmp_path):
    data, reports = tmp_path / "data", tmp_path / "reports"
    sample.publish(data, make_run(reports, "run-1"), "Acme Corp", "run-1")
    sample.publish(data, make_run(reports, "run-2", "Globex", downloads=False), "Globex", "run-2")
    assert sample.info(data)["target"] == "Globex" and sample.info(data)["run_id"] == "run-2"
    folder = sample.folder(data)
    assert "Globex" in (folder / "report.html").read_text()
    assert not (folder / "report.pdf").exists()  # nothing of the old sample is left behind
    assert sorted(p.name for p in data.iterdir()) == ["sample"]  # no half-built or old copies either


def test_the_banner_goes_first_in_the_body():
    out = sample.with_banner("<html><BODY class=x><p>hi</p></BODY></html>")
    assert out.index("<BODY class=x>") < out.index("resurge-sample") < out.index("<p>hi</p>")
    assert sample.with_banner("<p>no body</p>").endswith("<p>no body</p>")
    assert sample.with_banner(out) == out  # a sample published with the banner already in it keeps just that one


def test_the_sample_command_lists_publishes_and_removes(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from resurge import cli
    from resurge.config import Settings

    monkeypatch.setattr(cli, "_settings", lambda *a, **k: Settings(home=tmp_path))
    make_run(tmp_path / "reports", "20261130-154305-acme-b087")
    run = CliRunner().invoke
    res = run(cli.app, ["sample"])
    assert res.exit_code == 0 and "No sample yet." in res.output and "20261130-154305-acme-b087" in res.output
    assert run(cli.app, ["sample", "../data"]).exit_code == 1
    assert run(cli.app, ["sample", "missing-run"]).exit_code == 1
    res = run(cli.app, ["sample", "20261130-154305-acme-b087"])
    assert res.exit_code == 0, res.output
    assert sample.info(tmp_path / "data")["target"] == "Acme Corp"
    assert "Current sample: Acme Corp" in run(cli.app, ["sample"]).output
    assert "Sample removed." in run(cli.app, ["sample", "--off"]).output and sample.info(tmp_path / "data") is None


def test_healthz_reports_the_backup_age_but_stays_healthy(make_client, tmp_path):
    client, _ = make_client()
    with client:
        assert "backup_age_h" not in client.get("/healthz").json()  # backups not set up
        marker = tmp_path / "data" / ".last-backup"
        marker.touch()
        two_hours_ago = time.time() - 2 * 3600
        os.utime(marker, (two_hours_ago, two_hours_ago))
        assert client.get("/healthz").json()["backup_age_h"] == 2.0
        os.utime(marker, (0, 0))  # backups long stopped: the uptime check warns, but the app itself is fine
        health = client.get("/healthz").json()
        assert health["ok"] is True and health["backup_age_h"] > 1000


def test_indexnow_hears_about_the_sample_once(tmp_path):
    import asyncio

    import httpx

    from resurge.web.discovery import PUBLIC_PAGES, SAMPLE_PAGE, announce

    sent: list[dict] = []
    t = httpx.MockTransport(lambda req: (sent.append(json.loads(req.content)), httpx.Response(200))[1])
    state = tmp_path / "indexnow.json"
    origin = "https://resurge.example.com"
    assert asyncio.run(announce(origin, "k" * 32, "100", state, transport=t)) is True
    pages = PUBLIC_PAGES + (SAMPLE_PAGE,)
    assert asyncio.run(announce(origin, "k" * 32, "100", state, transport=t, pages=pages)) is True  # a new page
    assert sent[-1]["urlList"][-1] == "https://resurge.example.com/sample"
    assert asyncio.run(announce(origin, "k" * 32, "100", state, transport=t, pages=pages)) is False  # told already
    assert len(sent) == 2 and re.search(r'"pages"', state.read_text())
