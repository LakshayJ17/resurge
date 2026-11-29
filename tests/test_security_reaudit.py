"""Regression tests for the second security audit (2026-11-29): log-in lockouts and limits, IPv6 visitors, a log-in
racing a password change, the security log, the log-in redirect, the PDF contents page and server-side fetching."""

from __future__ import annotations

import asyncio
import json
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from resurge.web import accounts as acc_mod
from resurge.web.accounts import AccountError, Accounts
from resurge.web.captcha import ProofOfWork, solve
from resurge.web.hosted import _network
from tests.test_hosted import ORIGIN, PW, login, make_client, me, signup  # noqa: F401 - make_client is a fixture


def xff(ip: str) -> dict:
    """What Caddy sends: X-Forwarded-For set to the address it saw."""
    return {**ORIGIN, "X-Forwarded-For": ip}


def solved(client) -> str:
    return json.dumps(solve(client.get("/api/challenge").json()))


# --------------------------------------------------------------------------- log-in lockouts
def test_a_stranger_without_the_bot_check_cannot_lock_the_owner_out(make_client):
    client, _ = make_client(captcha=True, captcha_max_number=2_000, trust_proxy=True, proxy_kind="forwarded")
    with client:
        r = client.post("/api/signup", json={"email": "ana@example.com", "password": PW, "captcha": solved(client)},
                        headers=xff("198.51.100.10"))
        assert r.status_code == 201
        client.post("/api/logout", headers=xff("198.51.100.10"))
        for _ in range(12):  # no puzzle: refused before anything is counted against the address
            r = client.post("/api/login", json={"email": "ANA+x@example.com", "password": "x", "captcha": ""},
                            headers=xff("203.0.113.66"))
            assert r.status_code == 400
        r = client.post("/api/login", json={"email": "ana@example.com", "password": PW, "captcha": solved(client)},
                        headers=xff("198.51.100.10"))
        assert r.status_code == 200 and me(client)["email"] == "ana@example.com"


def test_the_account_wide_lock_reads_the_same_for_unknown_addresses(tmp_path):
    acc = Accounts(tmp_path / "a.db")
    acc.create_user("ana@example.com", PW)
    answers = {}
    for email in ("ana@example.com", "nobody@example.com"):
        for i in range(acc_mod.ACCOUNT_LOCK_AFTER):
            with pytest.raises(AccountError):
                acc.authenticate(email, "wrong password!!", f"198.51.{i // 4}.{i % 4}")  # under 5 tries per network
        with pytest.raises(AccountError) as e:
            acc.authenticate(email, "wrong password!!", "192.0.2.200")  # a fresh network
        answers[email] = str(e.value)
    assert answers == {"ana@example.com": acc_mod.LOCKED_MSG, "nobody@example.com": acc_mod.LOCKED_MSG}


def test_parallel_wrong_passwords_all_count(make_client):
    _, app = make_client(trust_proxy=True, proxy_kind="forwarded")

    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            await c.post("/api/signup", json={"email": "ana@example.com", "password": PW}, headers=xff("192.0.2.1"))
            rs = await asyncio.gather(*[c.post("/api/login", json={"email": "ana@example.com", "password": "nope nope"},
                                               headers=xff(f"203.0.113.{i}")) for i in range(8)])
        return [r.status_code for r in rs]

    assert asyncio.run(go()) == [400] * 8
    users = app.state.accounts.list_users()
    assert users[0]["failed_logins"] == 8  # what the admin panel shows is the counter the lock uses


def test_a_log_in_racing_a_password_change_gets_no_session(make_client, monkeypatch):
    """The attacker knows the old password; the owner changes it while the attacker's log-in is being checked."""
    client, app = make_client()
    accounts = app.state.accounts
    real_verify = acc_mod.verify_password
    state = {"armed": False}

    def interleaved(password, stored):
        ok = real_verify(password, stored)
        if state["armed"] and ok and password == PW:
            state["armed"] = False
            uid = accounts.list_users()[0]["id"]
            accounts.change_password(uid, PW, "a brand new secret phrase", "owner-ip")
        return ok

    monkeypatch.setattr(acc_mod, "verify_password", interleaved)
    with client:
        signup(client)
        attacker = TestClient(app)
        state["armed"] = True
        r = login(attacker)  # old password, checked just before the change landed
        assert r.status_code == 400 and "log in again" in r.json()["detail"]
        assert me(attacker) is None


def test_signing_up_with_the_admin_address_costs_the_same_hashing_work(make_client, monkeypatch):
    client, _ = make_client()  # admin_emails={"boss@example.com"}
    calls = []
    real = acc_mod.hash_password
    monkeypatch.setattr(acc_mod, "hash_password", lambda pw: calls.append(pw) or real(pw))
    with client:
        r = client.post("/api/signup", json={"email": "boss@example.com", "password": PW}, headers=ORIGIN)
        assert r.status_code == 400 and calls == [PW]  # hashed like a taken address, so timing can't single it out


# --------------------------------------------------------------------------- IPv6 visitors
def test_an_ipv6_visitor_is_counted_per_slash64():
    assert _network("2001:db8:1:2::1") == _network("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert _network("2001:db8:1:3::1") != _network("2001:db8:1:2::1")
    assert _network("::ffff:198.51.100.7") == _network("198.51.100.7") == "198.51.100.7"
    assert _network("unknown") == "unknown"


def test_limits_hold_across_one_ipv6_slash64(make_client):
    client, _ = make_client(trust_proxy=True, proxy_kind="forwarded", request_burst=3, request_rate=0.001)
    with client:
        codes = [client.get("/api/session", headers=xff("2001:db8:1:2::1")).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        assert client.get("/api/session", headers=xff("2001:db8:1:2::2")).status_code == 429  # same /64
    client, _ = make_client(trust_proxy=True, proxy_kind="forwarded")
    with client:
        made = [client.post("/api/signup", json={"email": f"u{i}@example.com", "password": PW},
                            headers=xff(f"2001:db8:1:2::{i + 10:x}")).status_code for i in range(6)]
        assert made[:5] == [201] * 5 and made[5] == 429


# --------------------------------------------------------------------------- security log
def test_refused_requests_are_logged_once_per_network(make_client):
    client, app = make_client()
    with client:
        before = len(app.state.accounts.recent_audit(10_000))
        for _ in range(60):
            client.post("/api/login", json={"email": "x@example.com", "password": "x"}, headers=ORIGIN)
        events = [e["event"] for e in app.state.accounts.recent_audit(10_000)[: -before or None]]
        assert events.count("login_throttled") == 1


def test_old_security_log_rows_are_removed(tmp_path):
    acc = Accounts(tmp_path / "a.db")
    acc.audit("login_failed", email="old@example.com")
    acc._exec("UPDATE audit SET ts=?", (time.time() - (acc_mod.AUDIT_KEEP_DAYS + 1) * 86400,))  # noqa: SLF001
    acc.audit("login_failed", email="new@example.com")
    acc.purge_expired_sessions()
    assert [e["email"] for e in acc.recent_audit(10)] == ["new@example.com"]


def test_a_bot_check_answer_with_infinity_is_refused_not_a_crash(make_client):
    assert ProofOfWork(max_number=2_000).verify('{"salt":"1.a","challenge":"x","signature":"y","number":1,'
                                                '"maxnumber":Infinity}') is False
    _, app = make_client(captcha=True)
    client = TestClient(app, raise_server_exceptions=False)
    with client:
        r = client.post("/api/login", json={"email": "a@example.com", "password": "x", "captcha":
                        '{"salt":"1.a","challenge":"x","signature":"y","number":Infinity,"maxnumber":1}'},
                        headers=ORIGIN)
        assert r.status_code == 400


# --------------------------------------------------------------------------- log-in redirect
@pytest.mark.parametrize("path, expected", [
    ("/a/run1/site/index.html", "/a/run1/site/index.html"),
    ("/a/x/..%2f..%2f/evil.com", "/dashboard"),
    ("/a/x/%2e%2e/%2e%2e//evil.com", "/dashboard"),
])
def test_a_logged_out_report_link_returns_only_to_a_plain_report_path(make_client, path, expected):
    client, _ = make_client()
    with client:
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/login?next=" + expected


# --------------------------------------------------------------------------- PDF contents page
def test_competitor_names_cannot_add_links_or_images_to_the_pdf_contents(tmp_path):
    from resurge.outputs.pdf_report import build_pdf
    from resurge.sample_report import make_sample_report

    report = make_sample_report()
    old = next(p.name for p in report.profiles if p.category != "target")
    new = 'Acme<a href="https://evil.example/login">sign in</a><img src="/etc/x.png"/>'
    for p in report.profiles:
        p.name = new if p.name == old else p.name
    for c in report.competitors:
        c.name = new if c.name == old else c.name
    for f in report.facts:
        f.competitor = new if f.competitor == old else f.competitor
    fm = report.feature_matrix
    fm.competitors = [new if x == old else x for x in fm.competitors]
    for cell in fm.cells:
        cell.competitor = new if cell.competitor == old else cell.competitor
    data = build_pdf(report, tmp_path / "r.pdf").read_bytes()
    assert not re.search(rb"/URI \([^)]*evil", data)


# --------------------------------------------------------------------------- server-side fetching
@pytest.mark.parametrize("ip", ["::7f00:1", "::a9fe:a9fe", "::ffff:0:7f00:1", "fec0::1"])
def test_retired_ipv6_forms_are_never_treated_as_public(ip):
    from resurge.tools.http import is_public_ip

    assert is_public_ip(ip) is False
