"""The public sample report (/sample) and the backup age in /healthz."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from resurge.web import sample
from tests.test_hosted import ORIGIN, PW, login, make_client, start_analysis, wait_done  # noqa: F401 - a fixture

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
        assert pdf.headers["content-disposition"] == 'attachment; filename="Acme-Corp-sample-research-report.pdf"'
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


def test_admin_can_publish_and_remove_a_finished_web_analysis(make_client, tmp_path):
    client, app = make_client()
    make_run(tmp_path / "reports", "orphan-report")
    with client:
        url = "/api/admin/sample"
        assert client.get(url).status_code == 404
        assert client.post(url, json={"run_id": "orphan-report"}, headers=ORIGIN).status_code == 404
        app.state.accounts.set_owner_password(PW)
        assert login(client, "boss@example.com").status_code == 200
        assert client.get(url).json() == {"current": None, "runs": []}
        assert client.post(url, json={"run_id": "orphan-report"}, headers=ORIGIN).status_code == 404
        run_id = start_analysis(client)
        assert wait_done(app, run_id)["status"] == "done"
        assert client.get(url).json() == {"current": None, "runs": [run_id]}
        assert client.post(url, json={"run_id": "../data"}, headers=ORIGIN).status_code >= 400
        assert client.post(url, json={"run_id": "missing-run"}, headers=ORIGIN).status_code == 404
        assert client.post(url, json={"run_id": run_id}, headers=ORIGIN).json()["current"]["run_id"] == run_id
        assert client.get("/sample/report.pdf").status_code == 200
        assert client.post(url, json={"run_id": None}, headers=ORIGIN).json()["current"] is None
        assert client.get("/sample").status_code == 404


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


def test_home_preview_is_drawn_only_from_the_public_copy(tmp_path):
    assert sample.excerpts(tmp_path) == []
    folder = sample.folder(tmp_path)
    folder.mkdir()
    (folder / "about.json").write_text('{"target":"Example","run_id":"sample"}')
    (folder / "report.html").write_text("""
        <table><tr class="fact-row" id="F-1"><td>1</td>
        <td>A finding<blockquote>Original sentence</blockquote></td>
        <td>Checked</td><td><a>example.org</a></td></tr></table>
        <section id="features"><table class="matrix">
        <thead><tr><th>Feature</th><th>A</th><th>B</th></tr></thead>
        <tbody><tr><th>SSO</th><td><span><span>+</span> Yes</span><a>4</a></td>
        <td><span><span>?</span> Unknown</span></td></tr>
        <tr><th>Incomplete</th><td><span>No</span></td></tr></tbody></table></section>""")
    assert sample.preview(tmp_path)["comparison"] == {
        "companies": ["A", "B"], "features": [{"name": "SSO", "labels": ["Yes", "Unknown"]}]
    }
    assert sample.excerpts(tmp_path) == [
        {"anchor": "F-1", "claim": "A finding", "quote": "Original sentence", "source": "example.org"}
    ]
    sample.remove(tmp_path)
    assert sample.excerpts(tmp_path) == []


def test_sample_action_requires_a_supported_citation_and_preserves_rival_type(tmp_path):
    folder = sample.folder(tmp_path)
    folder.mkdir()
    (folder / "about.json").write_text('{"target":"Example"}')
    report = folder / "report.html"
    html = """
        <section id="landscape"><table><tbody>
          <tr><td><strong>Other</strong></td><td>Indirect</td></tr>
        </tbody></table></section>
        <section id="recommendations"><div class="action">
          <strong>Reduce setup time</strong><sup><a class="cite" href="#F-1">1</a></sup>
          <span class="sub">First step: Review support tickets.</span>
        </div></section>
        <table><tr class="fact-row" id="F-1"><td>1</td><td>Setup takes hours.</td>
        <td><span class="chip st-supported">Supported</span></td><td><a>example.org</a></td></tr></table>"""
    report.write_text(html)
    preview = sample.preview(tmp_path)
    assert preview["rivals"] == [{"name": "Other", "kind": "Indirect"}]
    assert preview["action"] == {"title": "Reduce setup time", "step": "Review support tickets.",
                                 "claim": "Setup takes hours.", "source": "example.org", "anchor": "F-1"}
    report.write_text(html.replace("st-supported", "st-failed"))
    sample._page_cache.clear()
    assert "action" not in sample.preview(tmp_path)
