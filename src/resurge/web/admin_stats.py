"""Numbers for the admin dashboard: analyses over time, companies, depths, failures, speed, quality, feedback, people
and the health of the free AI models.

Pure functions over rows the app already stores (jobs, run quality scores, ratings, model calls), so nothing extra
is tracked. Days are UTC, like the daily limits. Each period is compared with the period just before it.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from typing import Any

from ..agents.client_success import REASONS
from .progress import depth_of

FINISHED, FAILED = "done", "failed"
RANGES = (7, 30, 90)
# audit events that mean something was refused or went wrong (the security tab can show only these)
PROBLEM_EVENTS = ("login_failed", "login_locked", "login_throttled", "login_disabled", "lockout", "signup_blocked",
                  "signup_bot", "signup_throttled", "signup_reserved", "input_blocked", "chat_blocked",
                  "guardrail_blocked", "guardrail_unavailable", "password_change_failed", "admin_disabled_user",
                  "admin_reauth_required")


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def _minutes(j: dict) -> float | None:
    if j.get("started_at") and j.get("finished_at"):
        return (j["finished_at"] - j["started_at"]) / 60
    return None


def _avg(xs: list[float], digits: int = 1) -> float | None:
    return round(sum(xs) / len(xs), digits) if xs else None


def _totals(jobs: list[dict], qualities: dict[str, float]) -> dict[str, Any]:
    ended = [j for j in jobs if j["status"] in (FINISHED, FAILED)]
    finished = [j for j in ended if j["status"] == FINISHED]
    return {
        "analyses": len(jobs),
        "finished": len(finished),
        "failed": len(ended) - len(finished),
        "success_rate": round(len(finished) / len(ended), 3) if ended else None,
        "avg_minutes": _avg([m for j in finished if (m := _minutes(j)) is not None]),
        "avg_quality": _avg([qualities[j["run_id"]] for j in finished if j["run_id"] in qualities]),
        "people": len({j["user_id"] for j in jobs if j.get("user_id")}),
    }


def usage_stats(jobs: list[dict], qualities: dict[str, float], feedback: list[dict], now: float | None = None,
                days: int = 30) -> dict[str, Any]:
    now = time.time() if now is None else now
    days = days if days in RANGES else 30
    jobs = [j for j in jobs if j["status"] != "checking"]  # 'checking' = a request still being screened
    today = now - (now % 86400)
    start = today - (days - 1) * 86400  # the period: the last `days` UTC days, today included
    period = [j for j in jobs if j["created_at"] >= start]
    before = [j for j in jobs if start - days * 86400 <= j["created_at"] < start]

    per_day: dict[str, dict[str, Any]] = {_day(start + i * 86400): {"finished": 0, "failed": 0, "q": []}
                                          for i in range(days)}
    for j in period:
        d = per_day.get(_day(j["created_at"]))
        if d is None or j["status"] not in (FINISHED, FAILED):
            continue
        d["finished" if j["status"] == FINISHED else "failed"] += 1
        if j["status"] == FINISHED and j["run_id"] in qualities:
            d["q"].append(qualities[j["run_id"]])

    names: dict[str, Counter] = {}
    for j in period:
        target = (j.get("target") or "").strip()
        if target:  # empty once the account that ran it was deleted
            names.setdefault(target.lower(), Counter())[target] += 1
    companies = sorted(((c.most_common(1)[0][0], sum(c.values())) for c in names.values()), key=lambda x: (-x[1], x[0]))
    depths = Counter(depth_of(j.get("brief")) for j in period if j.get("brief") not in (None, "", "{}"))
    failures = Counter((j.get("error") or "Unknown reason").strip() for j in period if j["status"] == FAILED)

    rated = [f for f in feedback if f["updated_at"] >= start]
    up = sum(1 for f in rated if f["rating"] > 0)
    reasons = Counter(r for f in rated for r in f["reasons"] if r in REASONS)
    return {
        "days": days,
        "totals": _totals(period, qualities),
        "previous": _totals(before, qualities),
        "daily": [{"day": d, "finished": v["finished"], "failed": v["failed"], "quality": _avg(v["q"])}
                  for d, v in per_day.items()],
        "companies": [{"name": n, "runs": c} for n, c in companies[:10]],
        "depths": [{"depth": d, "runs": depths[d]} for d in ("quick", "standard", "deep") if depths[d]],
        "failures": [{"reason": r, "runs": c} for r, c in failures.most_common(5)],
        "feedback": {
            "up": up,
            "down": len(rated) - up,
            "reasons": [{"label": REASONS[r][0], "positive": REASONS[r][1], "count": c} for r, c in reasons.most_common()],
            "recent": [{"run_id": f["run_id"], "target": f.get("target") or "(deleted)", "email": f.get("email") or "(deleted)",
                        "rating": f["rating"], "reasons": [REASONS[r][0] for r in f["reasons"] if r in REASONS],
                        "comment": f.get("comment") or "", "ts": f["updated_at"]} for f in feedback[:25]],
        },
    }


def people_stats(jobs: list[dict]) -> dict[int, dict[str, Any]]:
    """Per account: analyses run, how many failed, and when the last one started."""
    out: dict[int, dict[str, Any]] = defaultdict(lambda: {"runs": 0, "failed": 0, "last_run": None})
    for j in jobs:
        if not j.get("user_id") or j["status"] == "checking":
            continue
        p = out[j["user_id"]]
        p["runs"] += 1
        p["failed"] += j["status"] == FAILED
        p["last_run"] = max(p["last_run"] or 0, j["created_at"])
    return dict(out)


def models_view(registry, storage, settings, now: float | None = None) -> dict[str, Any]:
    """The free AI models: requests used today per provider (against its daily limit, where there is one), calls and
    failures over the last 24 hours per model, and models switched off for now after errors."""
    from ..llm.ratelimit import RateLimiter

    now = time.time() if now is None else now
    limiter = RateLimiter(storage, registry)
    stats = {r["model_id"]: r for r in storage.llm_call_stats(now - 86400)}
    active = {p.name for p in registry.active_providers(settings)}
    providers = []
    for p in registry.providers.values():
        used = [r for mid, r in stats.items() if mid.split("/", 1)[0] == p.name]
        if not used and (p.name not in active or p.local):  # a local model nobody used isn't worth a row
            continue
        today = storage.get_usage(f"p:{p.name}", limiter.day(p))[0]
        providers.append({
            "name": p.name, "active": p.name in active, "requests_today": today, "daily_limit": p.rpd,
            "calls": sum(r["calls"] for r in used), "failed": sum(r["failed"] or 0 for r in used),
            "trains_on_data": bool(p.trains_on_data),
        })
    providers.sort(key=lambda x: (-x["calls"], -x["requests_today"], x["name"]))
    models = []
    for mid, r in stats.items():
        spec = registry.models.get(mid)
        used_today = storage.get_usage(f"m:{mid}", limiter.day(registry.providers[spec.provider]))[0] if spec else None
        models.append({"model": mid, "calls": r["calls"], "failed": r["failed"] or 0,
                       "seconds": round(r["latency_ms"] / 1000, 1) if r["latency_ms"] else None,
                       "requests_today": used_today, "daily_limit": spec.rpd if spec else None,
                       "last_error": (r["last_error"] or "")[:160]})
    disabled = [{"model": mid, "until": h["disabled_until"], "reason": (h.get("reason") or "")[:160]}
                for mid, h in storage.all_health().items() if (h.get("disabled_until") or 0) > now]
    disabled.sort(key=lambda x: x["until"])
    return {"providers": providers, "models": models, "disabled": disabled}
