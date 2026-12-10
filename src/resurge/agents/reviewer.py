"""Reviewer: scores analysis, risks and battlecards against a rubric; a "revise" verdict sends the work back for
one rewrite with concrete issues.
"""

from __future__ import annotations

import re
from typing import Literal

from ..llm import LLMModel
from ..schemas import Fact, StageReview
from ..text import truncate
from .base import Agent


class ReviewOutput(LLMModel):
    score: float = -1.0  # no score given: rejected by the validator, not a silent 5
    verdict: Literal["pass", "revise", "fail"] = "revise"
    issues: list[str] = []
    suggestions: list[str] = []


REVIEW_RUBRIC = """Score 0-10 against this rubric:
- Evidence (35%): statements are supported by the cited facts; nothing contradicts the facts.
- Specificity (20%): concrete, decision-relevant (numbers, names), no generic filler.
- Consistency (15%): sections agree with each other and with the profiles.
- Coverage (15%): every competitor and the client's key questions are addressed.
- Actionability (15%): recommendations are specific, prioritised and justified.
verdict: pass if score >= 7, revise if 4-6.9, fail if < 4. List at most 8 specific issues (name the section and item)."""


_WORD = re.compile(r"[A-Za-z]{3,}")


def _review_problems(out: ReviewOutput) -> list[str]:
    """A malformed review (no score, or issues that are only fact IDs) is sent back, then another model tries."""
    problems = []
    if not 0 <= out.score <= 10:
        problems.append("give a numeric score from 0 to 10")
    bare = [i for i in out.issues if len(_WORD.findall(re.sub(r"F-[0-9a-f]+", "", i))) < 3]
    if bare:
        problems.append("each issue must be a sentence naming the section and the problem, not just fact IDs")
    if 0 <= out.score < 7 and not out.issues:
        problems.append("a score below 7 needs the issues that cost the points")
    return problems


class Reviewer(Agent):
    key = "reviewer"

    async def review(self, stage: str, content: str, checks: list[str], avoid_families=()) -> StageReview:
        user = (f"DELIVERABLE UNDER REVIEW: {stage}\n\nAUTOMATED CHECK RESULTS:\n"
                + ("\n".join(f"- {c}" for c in checks) or "- all passed")
                + f"\n\nCONTENT:\n{truncate(content, 16000)}")
        try:
            out, resp = await self.ask(ReviewOutput, user, rules=REVIEW_RUBRIC, temperature=0.0,
                                       avoid_families=avoid_families, validator=_review_problems)
        except Exception as e:  # noqa: BLE001
            self.ctx.errors.append(f"QA review {stage}: {e}")
            # not a pass: nobody reviewed it. It is left out of the quality score and of model learning.
            return StageReview(stage=stage, reviewer=f"{self.title} (unavailable)", score=0.0, verdict="skipped",
                               issues=["Not reviewed: no reviewer from a different model family was available, "
                                       "so only the automated checks ran"] + checks[:4])
        score = max(0.0, min(10.0, float(out.score)))
        verdict = "pass" if score >= 7 else ("revise" if score >= 4 else "fail")
        review = StageReview(stage=stage, reviewer=f"{self.title}@{resp.model_id}", score=round(score, 1),
                             verdict=verdict, issues=[truncate(i, 240) for i in out.issues[:8]],
                             suggestions=[truncate(s, 240) for s in out.suggestions[:6]])
        self.emit("review", f"{stage}: {review.score}/10, {verdict}", model=resp.signature, issues=review.issues[:3])
        return review


def facts_for_review(usable: list[Fact], content: str, limit: int = 60) -> str:
    """The fact list a reviewer checks citations against: every fact the content cites (a cited fact left out looks
    unverified, and a fix-it.ai review marked down sound citations that way), then the most confident, to ``limit``."""
    cited = [f for f in usable if f.id in content]
    rest = sorted((f for f in usable if f.id not in content), key=lambda f: -f.confidence)
    picked = cited + rest[:max(0, limit - len(cited))]
    return "\n".join(f"[{f.id}] {truncate(f.claim, 140)}" for f in picked)
