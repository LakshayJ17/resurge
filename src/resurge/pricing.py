"""Quote grounding for normalized plan prices."""

import math
import re

_NON_USD = re.compile(r"[€£¥₹₩₽₺₪₫฿]|(?<![A-Za-z])(A|AU|C|CA|NZ|S|SG|HK|R|MX|NT)\$|\b(EUR|GBP|JPY|INR|CNY|RMB|KRW|RUB|"
                      r"AUD|CAD|CHF|SEK|NOK|DKK|PLN|BRL|MXN|SGD|HKD|NZD|ZAR|TRY|ILS|AED|SAR|IDR|THB|VND|PHP)\b|"
                      r"\b(euros?|pounds? sterling|rupees?|yen|yuan)\b", re.I)
_USD = re.compile(r"(?<![A-Za-z])(?:US)?\$|\bUSD\b|\bUS dollars?\b", re.I)


def _non_usd(text: str) -> bool:
    """True when the price text is in another currency (and not also given in USD)."""
    if not _NON_USD.search(text or ""):
        return False
    stripped = _NON_USD.sub(" ", text or "")  # 'A$' contains '$' - remove non-USD markers before looking for USD
    return not _USD.search(stripped)


_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_USD_AMOUNT = re.compile(rf"(?:{_USD.pattern})\s*{_NUMBER}|{_NUMBER}\s*(?:\bUSD\b|US dollars?\b)", re.I)
_ANNUAL = re.compile(r"\b(?:annual(?:ly)?|year(?:ly)?|yr)\b", re.I)
_MONTHLY = re.compile(r"\b(?:month(?:ly)?|mo)\b", re.I)
# An amount can have its own period when both monthly and annual options appear in one quote.
_RATE_PERIOD = re.compile(r"\s*(?:(?:/|per\s+)\s*(?:seat|user|member)\s*)?(?:/|per\s+|a\s+)?\s*"
                          r"(month(?:ly)?|mo|annual(?:ly)?|year(?:ly)?|yr)\b", re.I)


def grounded_monthly_usd(price: float | None, quote: str) -> float | None:
    """Accept an amount in this quote, or its monthly equivalent rounded to cents for an annual price."""
    if price is None or not math.isfinite(price) or price < 0 or _non_usd(quote):
        return None
    amounts = list(_USD_AMOUNT.finditer(quote))
    annual_only = bool(_ANNUAL.search(quote) and not _MONTHLY.search(quote))
    if not amounts and not _NON_USD.search(quote) and (annual_only or _MONTHLY.search(quote)):
        amounts = list(re.finditer(_NUMBER, quote))
    for match in amounts:
        amount = re.search(_NUMBER, match[0])[0]
        quoted = float(amount.replace(",", ""))
        period = _RATE_PERIOD.match(quote, match.end())
        annual = bool(_ANNUAL.fullmatch(period[1])) if period else annual_only
        if annual:
            if annual_only and abs(quoted / 12 - price) <= 0.005000001:
                return price
        elif quoted == price:
            return price
    return None
