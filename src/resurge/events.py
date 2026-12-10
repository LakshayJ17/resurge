"""Company activity feed: every hand-off, decision, review and LLM call is an event.

Events go to SQLite (the ``events`` table the website's progress view reads) and to synchronous callbacks
(the Rich console).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

# The 7 stages of a run, in the order they run; every role belongs to one
SCOPING = "Scoping"
RESEARCH = "Research"
FOCUS = "Focus"
ANALYSIS = "Analysis"
RISKS = "Risks & battlecards"
REPORTING = "Reporting"
LEARNING = "Learning"
STAGES = (SCOPING, RESEARCH, FOCUS, ANALYSIS, RISKS, REPORTING, LEARNING)
OPS = "Run"  # messages about the run as a whole (start, budget, model switches): not a stage


@dataclass
class Event:
    run_id: str | None
    stage: str
    agent: str
    kind: str  # start | done | info | warn | error | handoff | review | llm | metric
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    id: int = 0


class EventBus:
    def __init__(self, storage=None, run_id: str | None = None) -> None:
        self.storage = storage
        self.run_id = run_id
        self._callbacks: list[Callable[[Event], None]] = []
        self.history: list[Event] = []

    def subscribe(self, cb: Callable[[Event], None]) -> None:
        self._callbacks.append(cb)

    def emit(self, stage: str, agent: str, kind: str, message: str, **data: Any) -> Event:
        ev = Event(self.run_id, stage, agent, kind, message, data)
        if self.storage is not None:
            try:
                ev.id = self.storage.add_event(self.run_id, stage, agent, kind, message, data)
            except Exception:  # noqa: BLE001 - logging must never break the pipeline
                pass
        self.history.append(ev)
        if len(self.history) > 5000:
            self.history = self.history[-4000:]
        for cb in list(self._callbacks):
            try:
                cb(ev)
            except Exception:  # noqa: BLE001
                pass
        return ev
