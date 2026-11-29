"""Investor view: stock listings, official filings and yearly financials of the companies in a report.

Sources, all free and allowed for this use:

* **Wikidata** (CC0): the exchanges a company is listed on and its tickers. A company is matched by its official
  website, never by name alone when a website is known, so a namesake is not picked; a product or subsidiary is
  followed to its listed parent (developer / parent organisation, two steps at most).
* **SEC EDGAR** (US public data): the company's CIK, its recent filings and the yearly figures from its financial
  statements. SEC asks for a User-Agent that names a contact and at most 10 requests a second (we send a handful).
* **Price at report time** (optional): Alpha Vantage with a free key (``ALPHAVANTAGE_API_KEY``). Free price feeds
  are licensed for personal use, so the hosted site leaves prices out unless ``RESURGE_SHOW_PRICES=1`` says the
  operator's data plan allows showing them to other people.

Nothing here is written by or shown to a language model, and nothing gives a view on a stock: every item is a fact
with a date and a source. Values from the network are checked before use (tickers against a pattern, numbers parsed
as floats, dates as dates), and every link is built here from checked parts rather than copied from a response.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx

from ..schemas import Filing, Financial, InvestorProfile, InvestorView, Listing, PriceSnapshot
from .http import ResponseTooLarge, make_client, request, user_agent, wikimedia_user_agent
from .sources import domain_of

log = logging.getLogger(__name__)

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers_exchange.json"
SEC_DATA = "https://data.sec.gov"
ALPHA_VANTAGE = "https://www.alphavantage.co/query"

DISCLAIMER = ("For information only. This is not investment advice, a research report or a recommendation to buy, "
              "sell or hold any security, and it contains no price targets. The figures are collected automatically "
              "from public sources (SEC EDGAR, Wikidata) and may be delayed, incomplete or wrong: check the official "
              "filings before relying on them. The publisher is not registered as an investment adviser or research "
              "analyst (SEBI or SEC).")
PRICES_OFF_NOTE = ("Share prices are not recorded on this site: free price feeds are licensed for personal use only. "
                   "Each listing links to its live price.")
PRICES_NO_KEY_NOTE = ("To record each company's share price at report time, add a free Alpha Vantage key "
                      "(ALPHAVANTAGE_API_KEY in .env). Each listing links to its live price.")
PRICES_FAILED_NOTE = "The price feed did not answer (its free tier allows 25 requests a day). Each listing links to its live price."
PRICES_ON_NOTE = "Share prices are for the trading day shown, retrieved when the report was made (Alpha Vantage)."

TOTAL_TIMEOUT_S = 120.0
CACHE_TTL_S = 6 * 3600  # listings, filings and financials change slowly; prices are never cached
TICKERS_TTL_S = 86400


@dataclass(frozen=True)
class Exchange:
    name: str  # short display name
    currency: str | None
    google: str | None  # Google Finance exchange code, for the live-price link
    av_suffix: str | None  # Alpha Vantage symbol suffix ("" = US); None = not covered


# Wikidata items of the exchanges we can label and link (others are shown by their Wikidata label, without a link).
# Order = which listing's price to record when a company has several (one request per company: the free tier is small).
EXCHANGES: dict[str, Exchange] = {
    "Q638740": Exchange("NSE", "INR", "NSE", None),  # quoted through BSE below (the feed covers Indian shares there)
    "Q638398": Exchange("BSE", "INR", "BOM", ".BSE"),
    "Q13677": Exchange("NYSE", "USD", "NYSE", ""),
    "Q82059": Exchange("Nasdaq", "USD", "NASDAQ", ""),
    "Q171240": Exchange("LSE", "GBX", "LON", ".LON"),
    "Q818723": Exchange("TSX", "CAD", "TSE", ".TRT"),
    "Q217475": Exchange("Tokyo", "JPY", "TYO", None),
    "Q496672": Exchange("HKEX", "HKD", "HKG", None),
    "Q151139": Exchange("Frankfurt", "EUR", "FRA", None),
    "Q732670": Exchange("ASX", "AUD", "ASX", None),
}
_SEC_EXCHANGES = {"Nasdaq": "Q82059", "NYSE": "Q13677"}  # SEC's exchange names for the US listings we show
_PRIORITY = {e.name: i for i, e in enumerate(EXCHANGES.values())}

FORMS = {
    "10-K": "Annual report", "10-Q": "Quarterly report", "8-K": "Major event or results announcement",
    "20-F": "Annual report (foreign company)", "40-F": "Annual report (Canadian company)",
    "6-K": "Report of a foreign company", "S-1": "Registration of new shares", "F-1": "Registration of new shares",
    "DEF 14A": "Proxy statement (shareholder meeting)", "SC 13D": "Holder of over 5% (active)",
    "SC 13G": "Holder of over 5% (passive)", "SCHEDULE 13D": "Holder of over 5% (active)",
    "SCHEDULE 13G": "Holder of over 5% (passive)",
}
ANNUAL_FORMS = {"10-K", "20-F", "40-F", "10-K/A", "20-F/A", "40-F/A"}
REVENUE_TAGS = [("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"), ("us-gaap", "Revenues"),
                ("us-gaap", "SalesRevenueNet"), ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
                ("ifrs-full", "RevenueFromContractsWithCustomers"), ("ifrs-full", "Revenue")]
INCOME_TAGS = [("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss"), ("ifrs-full", "ProfitLoss")]

_QID = re.compile(r"Q\d{1,12}")
_TICKER = re.compile(r"[A-Z0-9][A-Z0-9.&\-]{0,14}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
_DOC = re.compile(r"[\w.\-]{1,120}(?:/[\w.\-]{1,120})?")
_LEGAL = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc", "plc", "the",
          "sa", "ag", "nv", "se", "group", "holdings", "pvt", "private"}


class MarketDataError(Exception):
    """A data service answered with an error status."""


ERRORS = (httpx.HTTPError, ValueError, MarketDataError, ResponseTooLarge)


# --------------------------------------------------------------------------- helpers
def name_key(name: str) -> str:
    """'Atlassian Corp.' == 'atlassian'; 'monday.com Ltd' == 'mondaycom'."""
    words = re.split(r"[^\w]+", (name or "").lower().replace(".com", "com"))
    return " ".join(w for w in words if w and w not in _LEGAL)


def _ticker(value: Any) -> str | None:
    t = str(value or "").strip().upper()
    return t if _TICKER.fullmatch(t) else None


def _day(value: Any) -> str | None:
    s = str(value or "")[:10]
    try:
        return s if _DATE.fullmatch(s) and date.fromisoformat(s) else None
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    try:
        x = float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def quote_url(ex: Exchange, ticker: str) -> str | None:
    return f"https://www.google.com/finance/quote/{quote(ticker, safe='')}:{ex.google}" if ex.google else None


def _claims(entity: dict, prop: str) -> list[dict]:
    return [c for c in (entity.get("claims") or {}).get(prop) or [] if c.get("rank") != "deprecated"]


def _item_ids(entity: dict, prop: str) -> list[str]:
    out = []
    for c in _claims(entity, prop):
        qid = (((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {})
        qid = qid.get("id") if isinstance(qid, dict) else None
        if isinstance(qid, str) and _QID.fullmatch(qid):
            out.append(qid)
    return out


def _strings(entity: dict, prop: str) -> list[str]:
    vals = [(((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")) for c in _claims(entity, prop)]
    return [v for v in vals if isinstance(v, str)]


def _label(entity: dict) -> str:
    return str(((entity.get("labels") or {}).get("en") or {}).get("value") or "")[:120]


def _same_site(a: str | None, b: str | None) -> bool:
    da, db = domain_of(a or ""), domain_of(b or "")
    return bool(da) and da == db


# --------------------------------------------------------------------------- the lookup
class MarketData:
    """Looks up one report's companies. Requests go out one at a time per service, politely spaced."""

    def __init__(self, *, cache: Any = None, alphavantage_key: str = "", show_prices: bool = True,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.cache = cache
        self.key = alphavantage_key.strip()
        self.show_prices = show_prices
        self.transport = transport  # tests
        self._tickers: dict[str, tuple[str, str, str]] | None = None  # ticker -> (cik, name, exchange)
        self._by_name: dict[str, list[tuple[str, str, str, str]]] = {}
        self._labels: dict[str, str] = {}
        self._last: dict[str, float] = {}
        self.quote_failed = False

    async def _get(self, client: httpx.AsyncClient, host: str, url: str, *, params: dict | None = None,
                   max_bytes: int = 8_000_000, gap_s: float = 0.25) -> Any:
        wait = self._last.get(host, 0) + gap_s - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last[host] = time.monotonic()
        res = await request(client, "GET", url, params=params, max_bytes=max_bytes, follow_redirects=False)
        if not res.ok:
            raise MarketDataError(f"{host} answered {res.status}")
        return res.json()

    async def _cached(self, key: str) -> Any:
        if self.cache is None:
            return None
        try:
            return await self.cache.get("markets", key)
        except Exception:  # noqa: BLE001 - a cache problem only costs a lookup
            return None

    async def _store(self, key: str, value: Any, ttl: int) -> None:
        if self.cache is not None:
            try:
                await self.cache.set("markets", key, value, ttl_s=ttl)
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- Wikidata
    async def _entities(self, client: httpx.AsyncClient, ids: list[str], props: str = "claims|labels") -> dict:
        if not ids:
            return {}
        data = await self._get(client, "wikidata", WIKIDATA_API, params={
            "action": "wbgetentities", "ids": "|".join(ids[:50]), "props": props, "languages": "en", "format": "json"})
        ents = (data or {}).get("entities") or {}
        return {k: v for k, v in ents.items() if _QID.fullmatch(k) and isinstance(v, dict)}

    async def _find_entity(self, client: httpx.AsyncClient, name: str, website: str | None) -> dict | None:
        data = await self._get(client, "wikidata", WIKIDATA_API, params={
            "action": "wbsearchentities", "search": name[:80], "language": "en", "type": "item", "limit": "7",
            "format": "json"})
        ids = [str(x.get("id")) for x in (data or {}).get("search") or [] if _QID.fullmatch(str(x.get("id", "")))]
        ents = await self._entities(client, ids)
        named = []
        for qid in ids:
            e = ents.get(qid)
            if not e:
                continue
            if website:
                if any(_same_site(site, website) for site in _strings(e, "P856")):
                    return e
            elif name_key(_label(e)) == name_key(name) and _claims(e, "P414"):
                named.append(e)
        return named[0] if len(named) == 1 else None  # without a website, only an unambiguous listed namesake

    async def _listed_entity(self, client: httpx.AsyncClient, entity: dict) -> tuple[dict, str | None]:
        """The entity itself if listed, else its listed parent or developer (two steps at most)."""
        current, parent_name = entity, None
        for _ in range(2):
            if _claims(current, "P414"):
                return current, parent_name
            up = (_item_ids(current, "P749") + _item_ids(current, "P178") + _item_ids(current, "P176"))[:4]
            ents = await self._entities(client, up)
            nxt = next((ents[q] for q in up if q in ents and _claims(ents[q], "P414")), None)
            if nxt is None:
                nxt = next((ents[q] for q in up if q in ents), None)
                if nxt is None:
                    break
            current, parent_name = nxt, _label(nxt) or parent_name
        return (current, parent_name) if _claims(current, "P414") else (entity, None)

    async def _listings(self, client: httpx.AsyncClient, entity: dict) -> list[Listing]:
        rows: list[tuple[str, str]] = []
        for c in _claims(entity, "P414"):
            quals = c.get("qualifiers") or {}
            if quals.get("P582"):  # an end date: delisted from that exchange
                continue
            qid = (((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {})
            qid = qid.get("id") if isinstance(qid, dict) else None
            ticker = next((t for t in (_ticker((q.get("datavalue") or {}).get("value")) for q in quals.get("P249") or [])
                           if t), None)
            if isinstance(qid, str) and _QID.fullmatch(qid) and ticker:
                rows.append((qid, ticker))
        unknown = [q for q, _ in rows if q not in EXCHANGES and q not in self._labels]
        if unknown:
            for qid, e in (await self._entities(client, unknown, props="labels")).items():
                self._labels[qid] = _label(e)
        out, seen = [], set()
        for qid, ticker in rows:
            ex = EXCHANGES.get(qid) or Exchange(self._labels.get(qid) or "", None, None, None)
            if ex.name and (ex.name, ticker) not in seen:
                seen.add((ex.name, ticker))
                out.append(Listing(exchange=ex.name, ticker=ticker, currency=ex.currency, quote_url=quote_url(ex, ticker)))
        return sorted(out, key=lambda x: _PRIORITY.get(x.exchange, 99))

    # ---------------------------------------------------------------- SEC EDGAR
    async def _sec_tickers(self, client: httpx.AsyncClient) -> dict[str, tuple[str, str, str]]:
        if self._tickers is None:
            data = await self._cached("sec-tickers")
            if data is None:
                data = await self._get(client, "sec", SEC_TICKERS, max_bytes=4_000_000, gap_s=0.15)
                await self._store("sec-tickers", data, TICKERS_TTL_S)
            self._tickers = {}
            fields = (data or {}).get("fields") or []
            for row in (data or {}).get("data") or []:
                rec = dict(zip(fields, row)) if isinstance(row, list) else {}
                cik, ticker, exch = rec.get("cik"), _ticker(rec.get("ticker")), str(rec.get("exchange") or "")
                if isinstance(cik, int) and ticker and exch in _SEC_EXCHANGES:
                    self._tickers.setdefault(ticker, (f"{cik:010d}", str(rec.get("name") or "")[:120], exch))
                    self._by_name.setdefault(name_key(str(rec.get("name") or "")), []).append(
                        (f"{cik:010d}", ticker, exch, str(rec.get("name") or "")))
        return self._tickers

    async def _sec_filer(self, client: httpx.AsyncClient, cik: str, profile: InvestorProfile) -> None:
        profile.cik = cik
        profile.filer_url = f"https://www.sec.gov/edgar/browse/?CIK={int(cik)}"
        subs = await self._get(client, "sec", f"{SEC_DATA}/submissions/CIK{cik}.json", gap_s=0.15)
        recent = ((subs or {}).get("filings") or {}).get("recent") or {}
        forms, dates = recent.get("form") or [], recent.get("filingDate") or []
        accs, docs = recent.get("accessionNumber") or [], recent.get("primaryDocument") or []
        cutoff = (date.today() - timedelta(days=90)).isoformat()
        insiders, filings = 0, []
        for i, form in enumerate(forms[:1000]):
            form, day = str(form), _day(dates[i] if i < len(dates) else None)
            if not day:
                continue
            if form == "4":
                insiders += day >= cutoff
                continue
            base = form.removesuffix("/A")
            acc = str(accs[i]) if i < len(accs) else ""
            if base not in FORMS or not _ACCESSION.fullmatch(acc) or len(filings) >= 8:
                continue
            folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}"
            doc = str(docs[i]) if i < len(docs) else ""
            url = f"{folder}/{quote(doc)}" if _DOC.fullmatch(doc) and ".." not in doc else f"{folder}/{acc}-index.htm"
            filings.append(Filing(date=day, form=form, title=FORMS[base] + (" (amended)" if form != base else ""), url=url))
        profile.filings, profile.insider_filings_90d = filings, insiders
        facts_url = f"{SEC_DATA}/api/xbrl/companyfacts/CIK{cik}.json"
        try:
            facts = ((await self._get(client, "sec", facts_url, max_bytes=25_000_000, gap_s=0.15)) or {}).get("facts") or {}
        except ERRORS as e:  # no XBRL data (e.g. a new filer): filings are still useful
            log.info("no SEC financials for %s: %s", cik, type(e).__name__)
            return
        source = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={int(cik)}&type=10-K"
        for label, tags in (("Revenue", REVENUE_TAGS), ("Net income", INCOME_TAGS)):
            fig = annual_figure(facts, tags, label)
            if fig:
                fig.source_url = source
                profile.financials.append(fig)

    # ---------------------------------------------------------------- price
    async def _price(self, client: httpx.AsyncClient, profile: InvestorProfile) -> PriceSnapshot | None:
        by_name = {e.name: e for e in EXCHANGES.values()}
        nse = next((x.ticker for x in profile.listings if x.exchange == "NSE"), None)
        if nse:  # the feed covers Indian shares through BSE, by their NSE symbol
            symbol, exchange, currency = f"{nse}.BSE", "BSE", "INR"
        else:
            listing = next((x for x in profile.listings
                            if x.exchange in by_name and by_name[x.exchange].av_suffix is not None), None)
            if listing is None:
                return None
            ex = by_name[listing.exchange]
            symbol, exchange, currency = listing.ticker + (ex.av_suffix or ""), listing.exchange, ex.currency
        try:
            data = await self._get(client, "alphavantage", ALPHA_VANTAGE, gap_s=1.2, max_bytes=200_000,
                                   params={"function": "GLOBAL_QUOTE", "symbol": symbol, "apikey": self.key})
        except ERRORS:
            self.quote_failed = True
            return None
        q = (data or {}).get("Global Quote") if isinstance(data, dict) else None
        price = _float((q or {}).get("05. price"))
        if not q or price is None or price <= 0:
            self.quote_failed = self.quote_failed or bool(data and ("Note" in data or "Information" in data))
            return None
        return PriceSnapshot(symbol=symbol, exchange=exchange, price=price, currency=currency,
                             change_pct=_float(q.get("10. change percent")), trading_day=_day(q.get("07. latest trading day")),
                             source="Alpha Vantage")

    # ---------------------------------------------------------------- one company
    async def company(self, wiki: httpx.AsyncClient, sec: httpx.AsyncClient, name: str, website: str | None,
                      is_target: bool) -> InvestorProfile:
        key = f"v1|{name_key(name)}|{domain_of(website or '')}"
        hit = await self._cached(key)
        if isinstance(hit, dict):
            try:
                return InvestorProfile.model_validate({**hit, "company": name, "is_target": is_target})
            except ValueError:
                pass
        profile = InvestorProfile(company=name, is_target=is_target)
        cik, entity = None, None
        try:
            entity = await self._find_entity(wiki, name, website)
            if entity:
                listed, parent = await self._listed_entity(wiki, entity)
                profile.listings = await self._listings(wiki, listed)
                profile.parent = parent
                cik = next((c.zfill(10) for c in _strings(listed, "P5531") if c.isdigit() and len(c) <= 10), None)
        except ERRORS as e:
            log.info("Wikidata lookup failed for %s: %s", name, type(e).__name__)
        try:
            tickers = await self._sec_tickers(sec)
            us = next((x.ticker for x in profile.listings if x.exchange in ("Nasdaq", "NYSE")), None)
            if not cik and us and us in tickers:
                cik = tickers[us][0]
            # no listing on Wikidata: one exact name match among US listings, but only when Wikidata confirmed the
            # company by its website under that same name (or no website is known), so a namesake is not picked
            confirmed = entity is not None and name_key(_label(entity)) == name_key(name)
            if not cik and not profile.listings and (confirmed or not website):
                rows = self._by_name.get(name_key(name)) or []
                if len({r[0] for r in rows}) == 1:
                    cik = rows[0][0]
                    for _, ticker, exch, _ in rows:
                        ex = EXCHANGES[_SEC_EXCHANGES[exch]]
                        profile.listings.append(Listing(exchange=ex.name, ticker=ticker, currency=ex.currency,
                                                        quote_url=quote_url(ex, ticker)))
            if cik:
                await self._sec_filer(sec, cik, profile)
        except ERRORS as e:
            log.info("SEC lookup failed for %s: %s", name, type(e).__name__)
        await self._store(key, profile.model_dump(mode="json", exclude={"price"}), CACHE_TTL_S)
        return profile

    async def view(self, subjects: list[tuple[str, str | None, bool]]) -> InvestorView:
        """``subjects``: (name, website, is_target) for the client and each competitor."""
        view = InvestorView(sources=["Wikidata", "SEC EDGAR"])
        wiki = make_client(profile="api", agent=wikimedia_user_agent(), timeout=20, transport=self.transport)
        sec = make_client(profile="api", agent=user_agent(), timeout=30, transport=self.transport)
        try:
            for name, website, is_target in subjects:
                view.companies.append(await self.company(wiki, sec, name, website, is_target))
            if not view.listed:
                return view
            if not self.show_prices:
                view.prices_note = PRICES_OFF_NOTE
            elif not self.key:
                view.prices_note = PRICES_NO_KEY_NOTE
            else:
                av = make_client(profile="api", timeout=20, transport=self.transport)
                try:
                    for c in view.listed:
                        c.price = await self._price(av, c)
                finally:
                    await av.aclose()
                got = any(c.price for c in view.listed)
                view.prices_note = PRICES_ON_NOTE if got else PRICES_FAILED_NOTE if self.quote_failed else ""
                if got:
                    view.sources.append("Alpha Vantage")
        finally:
            await wiki.aclose()
            await sec.aclose()
        view.retrieved_at = datetime.now(timezone.utc)
        return view


def annual_figure(facts: dict, tags: list[tuple[str, str]], label: str) -> Financial | None:
    """The latest full fiscal year of the first matching XBRL tag (and the year before), from 10-K/20-F/40-F."""
    best: Financial | None = None
    for ns, tag in tags:
        units = (((facts.get(ns) or {}).get(tag) or {}).get("units") or {})
        for currency, rows in units.items():
            if not re.fullmatch(r"[A-Z]{3}", str(currency)) or not isinstance(rows, list):
                continue
            years: dict[str, tuple[float, str, str]] = {}
            for r in rows:
                if not isinstance(r, dict) or r.get("form") not in ANNUAL_FORMS:
                    continue
                start, end, val = _day(r.get("start")), _day(r.get("end")), _float(r.get("val"))
                if not (start and end) or val is None:
                    continue
                if not 330 <= (date.fromisoformat(end) - date.fromisoformat(start)).days <= 380:
                    continue  # quarters and odd periods
                filed = str(r.get("filed") or "")
                if end not in years or filed > years[end][1]:  # a later filing restates the figure
                    years[end] = (val, filed, str(r.get("form")).removesuffix("/A"))
            if not years:
                continue
            last = max(years)
            prior = next((years[e][0] for e in sorted(years, reverse=True)
                          if 330 <= (date.fromisoformat(last) - date.fromisoformat(e)).days <= 400), None)
            if best is None or last > best.period_end:
                best = Financial(label=label, value=years[last][0], currency=currency, period_end=last, prior=prior,
                                 form=years[last][2])
    return best


async def investor_view(subjects: list[tuple[str, str | None, bool]], *, cache: Any = None,
                        alphavantage_key: str = "", show_prices: bool = True,
                        transport: httpx.AsyncBaseTransport | None = None) -> InvestorView:
    md = MarketData(cache=cache, alphavantage_key=alphavantage_key, show_prices=show_prices, transport=transport)
    return await asyncio.wait_for(md.view(subjects), TOTAL_TIMEOUT_S)


__all__ = ["DISCLAIMER", "EXCHANGES", "MarketData", "annual_figure", "investor_view", "name_key"]
