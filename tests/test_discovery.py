"""What search engines and AI assistants see: robots.txt, sitemap.xml, llms.txt, "noindex" on private pages, and
the site's real address filled into pages built without it (without breaking the pages' script hashes)."""

from __future__ import annotations

import base64
import hashlib
import os
import re

import pytest
import time

from tests.test_hosted import make_client, signup  # noqa: F401 - make_client is a fixture

PAGE = ('<!doctype html><title>Home</title><link rel="canonical" href="https://site.invalid"/>'
        '<meta property="og:image" content="https://site.invalid/og.png"/>'
        '<script>self.__next_f.push(["https://site.invalid/og.png"])</script>'
        '<script type="application/ld+json">{"url":"https://site.invalid/"}</script>')


def sha(script: bytes) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode()


def test_robots_sitemap_and_llms_use_the_public_address(make_client):
    client, _ = make_client(public_url="https://resurge.example.com", allowed_hosts={"testserver"})
    with client:
        robots = client.get("/robots.txt")
        assert robots.status_code == 200 and robots.headers["content-type"].startswith("text/plain")
        text = robots.text
        assert "User-agent: *\nAllow: /\n" in text and "Sitemap: https://resurge.example.com/sitemap.xml" in text
        for private in ("/api/", "/a/", "/dashboard", "/account", "/analysis"):
            assert f"Disallow: {private}\n" in text
        assert "admin" not in text  # the hidden admin page is not advertised
        sitemap = client.get("/sitemap.xml").text
        assert re.findall(r"<loc>([^<]+)</loc>", sitemap) == [
            "https://resurge.example.com/", "https://resurge.example.com/signup", "https://resurge.example.com/privacy"]
        llms = client.get("/llms.txt")
        assert llms.headers["content-type"].startswith("text/markdown")
        assert llms.text.startswith("# Resurge\n") and "Each account can run 2 analyses a day." in llms.text
        assert "(https://resurge.example.com/signup)" in llms.text and "gives no investment advice" in llms.text


def test_without_a_public_address_the_request_address_is_used(make_client):
    client, _ = make_client()
    with client:
        assert "Sitemap: http://testserver/sitemap.xml" in client.get("/robots.txt").text


def test_private_pages_are_marked_noindex_and_public_ones_are_not(make_client):
    client, _ = make_client()
    with client:
        signup(client)
        for path in ("/dashboard", "/api/session", "/a/x/report.html", "/healthz"):
            assert client.get(path, follow_redirects=False).headers.get("x-robots-tag") == "noindex, nofollow", path
        for path in ("/", "/robots.txt", "/preview.webp"):
            assert "x-robots-tag" not in client.get(path).headers, path


def test_the_real_address_is_filled_in_and_scripts_still_run(make_client, tmp_path):
    client, app = make_client(public_url="https://resurge.example.com", allowed_hosts={"testserver"})
    root = app.state.frontend.root
    (root / "index.html").write_text(PAGE)
    (root / "index.txt").write_text('0:["https://site.invalid/og.png"]')
    with client:
        r = client.get("/")
        assert "site.invalid" not in r.text
        assert '<link rel="canonical" href="https://resurge.example.com"/>' in r.text
        csp = r.headers["content-security-policy"]
        for script in re.findall(rb"<script[^>]*>(.*?)</script>", r.content):
            assert sha(script) in csp  # hashes of what is actually sent
        assert client.get("/index.txt").text == '0:["https://resurge.example.com/og.png"]'
        # a picture another site may show in a link preview
        assert client.get("/preview.webp").headers["cross-origin-resource-policy"] == "cross-origin"


def test_a_changed_page_is_read_again(make_client):
    client, app = make_client(public_url="https://resurge.example.com", allowed_hosts={"testserver"})
    root = app.state.frontend.root
    with client:
        (root / "index.html").write_text(PAGE)
        assert "resurge.example.com" in client.get("/").text
        (root / "index.html").write_text("<!doctype html><title>New</title><p>https://site.invalid/new</p>")
        later = time.time() + 5
        os.utime(root / "index.html", (later, later))
        assert "https://resurge.example.com/new" in client.get("/").text


# --------------------------------------------------------------------------- IndexNow
def test_indexnow_is_told_once_per_website_build(tmp_path):
    import asyncio
    import json as _json

    import httpx

    from resurge.web.discovery import announce, indexnow_key

    key = indexnow_key(tmp_path)
    assert re.fullmatch(r"[0-9a-f]{32}", key) and indexnow_key(tmp_path) == key  # made once, then kept
    sent = []

    def api(req):
        sent.append(_json.loads(req.content))
        return httpx.Response(202)

    t = httpx.MockTransport(api)
    state = tmp_path / "indexnow.json"
    assert asyncio.run(announce("https://resurge.example.com", key, "100", state, transport=t)) is True
    assert sent[0] == {"host": "resurge.example.com", "key": key,
                       "keyLocation": "https://resurge.example.com/indexnow-key.txt",
                       "urlList": ["https://resurge.example.com/", "https://resurge.example.com/signup",
                                   "https://resurge.example.com/privacy"]}
    assert asyncio.run(announce("https://resurge.example.com", key, "100", state, transport=t)) is False  # same build
    assert len(sent) == 1
    assert asyncio.run(announce("https://resurge.example.com", key, "200", state, transport=t)) is True  # a new build
    refused = httpx.MockTransport(lambda req: httpx.Response(403))
    assert asyncio.run(announce("https://resurge.example.com", key, "300", state, transport=refused)) is False
    assert _json.loads(state.read_text())["version"] == "200"  # a refusal is retried on the next start


def test_the_indexnow_key_file_is_served_only_when_it_is_on(make_client, monkeypatch):
    client, _ = make_client(public_url="https://resurge.example.com", allowed_hosts={"testserver"})
    with client:
        assert client.get("/indexnow-key.txt").status_code == 404  # off in tests (conftest)
    monkeypatch.setenv("RESURGE_INDEXNOW", "on")
    client, _ = make_client(public_url="https://resurge.example.com", allowed_hosts={"testserver"})
    with client:  # the announcement waits a minute, so the test ends (and cancels it) before anything is sent
        r = client.get("/indexnow-key.txt")
        assert r.status_code == 200 and re.fullmatch(r"[0-9a-f]{32}", r.text)


def test_the_built_site_keeps_the_stand_in_address_out_of_length_counted_data():
    """React sends long strings as length-counted rows ("<id>:T<hex length>,<text>"); swapping the stand-in address
    for a longer real one inside such a row breaks the page (React error 412). Short metadata rows are safe. Runs
    against frontend/out when the website has been built."""
    from pathlib import Path

    out = Path(__file__).resolve().parents[1] / "frontend" / "out"
    pages = list(out.rglob("*.txt"))
    if not pages:
        pytest.skip("website not built (npm run build in frontend/)")
    for page in pages:
        raw = page.read_bytes()
        for m in re.finditer(rb"(?m)^[0-9a-f]+:T([0-9a-f]+),", raw):
            assert b"site.invalid" not in raw[m.end():m.end() + int(m.group(1), 16)], page.name
