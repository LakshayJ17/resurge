"""The Budget Keeper: one run's budget, sized to stay inside free-tier quotas.

Steps ask ``budget.can(kind)`` before spending. 18 AI calls are held back during research so analysis and reporting
can always finish.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class BudgetLimits:
    llm_calls: int = 100
    tokens: int = 1_100_000
    searches: int = 64
    pages: int = 48
    competitors: int = 3
    research_agent_steps: int = 6  # decisions each company's Research Agent may make
    revision_rounds: int = 1  # rewrites the Coordinator may order after a review
    pages_per_competitor: int = 10
    results_per_query: int = 5


class Budget:
    def __init__(self, **overrides: int) -> None:
        base = asdict(BudgetLimits())
        base.update({k: v for k, v in overrides.items() if v is not None and k in base})
        self.limits = BudgetLimits(**base)
        self.used: dict[str, int] = {"llm_calls": 0, "tokens": 0, "searches": 0, "pages": 0}
        self.reserved_llm_calls = 0  # held back during research so analysis/reporting can always finish

    def can(self, kind: str, n: int = 1) -> bool:
        limit = getattr(self.limits, kind)
        if kind == "llm_calls":
            limit -= self.reserved_llm_calls
        return self.used.get(kind, 0) + n <= limit

    def spend(self, kind: str, n: int = 1) -> None:
        self.used[kind] = self.used.get(kind, 0) + n

    def remaining(self, kind: str) -> int:
        return max(0, getattr(self.limits, kind) - self.used.get(kind, 0))

    def pressure(self) -> float:
        """Highest fraction of any consumable budget already used (0..1+)."""
        return max(self.used[k] / max(1, getattr(self.limits, k)) for k in self.used)

    def llm_pressure(self) -> float:
        """Fraction of the LLM budget (calls or tokens) used - the one that matters for LLM-only work."""
        return max(self.used["llm_calls"] / max(1, self.limits.llm_calls),
                   self.used["tokens"] / max(1, self.limits.tokens))

    def snapshot(self) -> dict:
        return {"used": dict(self.used), "limits": asdict(self.limits),
                "pressure": round(self.pressure(), 3)}
