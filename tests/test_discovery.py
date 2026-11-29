"""What search engines and AI assistants see: robots.txt, sitemap.xml, llms.txt, "noindex" on private pages, and
the site's real address filled into pages built without it (without breaking the pages' script hashes)."""

from __future__ import annotations

import base64
import hashlib
import os
import re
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
