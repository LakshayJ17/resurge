"""Replay the recorded Swiggy retry outcome using local artifacts. No provider calls."""
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = "20261212-001217-swiggy-42b8"


def main():
    report = json.loads((ROOT / "reports" / RUN / "report.json").read_text())
    with sqlite3.connect((ROOT / "data/resurge.db").as_uri() + "?mode=ro", uri=True) as db:
        events = [row[0] for row in db.execute(
            "SELECT message FROM events WHERE run_id = ? ORDER BY id", (RUN,)
        )]
    start = next(i for i, message in enumerate(events) if message.startswith("Next: research again:"))
    end = events.index("Next: write the analysis from the verified facts", start)
    targets = events[start].removeprefix("Next: research again: ").split(", ")
    facts = defaultdict(list)
    for fact in report["facts"]:
        if fact["status"] in {"supported", "partial"}:
            facts[fact["competitor"], fact["dimension"]].append(fact)
    for target in targets:
        company, topic = target.split(" (")[0].rsplit(" ", 1)
        print(f"{company}/{topic}")
        for fact in facts[company, topic]:
            print(f"  {fact['id']}  {fact['claim']}")
    costs = [re.search(r"verified facts \((\d+) searches, (\d+) pages\)", m) for m in events[start:end]]
    costs = [match for match in costs if match]
    print("Focused-round agent totals:", sum(int(m[1]) for m in costs), "searches,",
          sum(int(m[2]) for m in costs), "pages")
    for review in report["reviews"]:
        if review["stage"] == "research":
            print(review["issues"][0])


if __name__ == "__main__":
    main()
