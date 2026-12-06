"""Numbers for the admin dashboard: analyses over time, companies, depths, failures, speed, quality and feedback.

A pure function over rows the app already stores (jobs, run quality scores, ratings), so nothing extra is tracked.
Days are UTC, like the daily limits.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Any

from ..agents.client_success import REASONS
from .progress import depth_of

FINISHED, FAILED = "done", "failed"


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def usage_stats(jobs: list[dict], qualities: dict[str, float], feedback: list[dict], now: float | None = None,
                days: int = 30) -> dict[str, Any]:
    now = time.time() if now is None else now
    jobs = [j for j in jobs if j["status"] != "checking"]  # 'checking' = a request still being screened
    ended = [j for j in jobs if j["status"] in (FINISHED, FAILED)]
    finished = [j for j in ended if j["status"] == FINISHED]

    durations = [(j["finished_at"] - j["started_at"]) / 60 for j in finished if j.get("started_at") and j.get("finished_at")]
    scores = [qualities[j["run_id"]] for j in finished if j["run_id"] in qualities]
    week_ago = now - 7 * 86400

    # analyses per day for the last `days` days, oldest first
    today = now - (now % 86400)
    per_day = {_day(today - i * 86400): {"finished": 0, "failed": 0} for i in range(days - 1, -1, -1)}
    for j in ended:
        d = per_day.get(_day(j["created_at"]))
        if d is not None:
            d["finished" if j["status"] == FINISHED else "failed"] += 1

    names: dict[str, Counter] = {}
    for j in jobs:
        target = (j.get("target") or "").strip()
        if target:  # empty once the account that ran it was deleted
            names.setdefault(target.lower(), Counter())[target] += 1
    companies = sorted(((c.most_common(1)[0][0], sum(c.values())) for c in names.values()), key=lambda x: (-x[1], x[0]))

    depths = Counter(depth_of(j.get("brief")) for j in jobs if j.get("brief") not in (None, "", "{}"))
    failures = Counter((j.get("error") or "Unknown reason").strip() for j in ended if j["status"] == FAILED)

    up = sum(1 for f in feedback if f["rating"] > 0)
    reasons = Counter(r for f in feedback for r in f["reasons"] if r in REASONS)
    return {
        "totals": {
            "analyses": len(jobs),
            "finished": len(finished),
            "failed": len(ended) - len(finished),
            "success_rate": round(len(finished) / len(ended), 3) if ended else None,
            "avg_minutes": round(sum(durations) / len(durations), 1) if durations else None,
            "avg_quality": round(sum(scores) / len(scores), 1) if scores else None,
            "people": len({j["user_id"] for j in jobs if j.get("user_id")}),
            "last_7_days": sum(1 for j in jobs if j["created_at"] >= week_ago),
        },
        "daily": [{"day": d, **v} for d, v in per_day.items()],
        "companies": [{"name": n, "runs": c} for n, c in companies[:10]],
        "depths": [{"depth": d, "runs": depths[d]} for d in ("quick", "standard", "deep") if depths[d]],
        "failures": [{"reason": r, "runs": c} for r, c in failures.most_common(5)],
        "feedback": {
            "up": up,
            "down": len(feedback) - up,
            "reasons": [{"label": REASONS[r][0], "positive": REASONS[r][1], "count": c} for r, c in reasons.most_common()],
            "recent": [{"run_id": f["run_id"], "target": f.get("target") or "(deleted)", "email": f.get("email") or "(deleted)",
                        "rating": f["rating"], "reasons": [REASONS[r][0] for r in f["reasons"] if r in REASONS],
                        "comment": f.get("comment") or "", "ts": f["updated_at"]} for f in feedback[:25]],
        },
    }
