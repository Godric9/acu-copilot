import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, get_args

EventStatus = Literal["ok", "partial", "error"]


class Journal:
    """
    Processing log of one Ticket, written for a third party who audits the Agent.

    One JSON object per line (JSONL), appended and never rewritten: a crash keeps
    every event written so far, and each line reads on its own. An event holds a
    one-sentence summary, never the student's code or message.
    """

    def __init__(self, path: Path, ticket_id: str):
        self.path = path
        self.ticket_id = ticket_id

    def event(
        self,
        step: str,
        status: EventStatus,
        call_id: str | None = None,
        summary: str | None = None,
    ) -> None:
        """
        Append one event to the Journal.

        Args:
            step: The workflow step ("read", "netiquette", "reject", "netiquette_review", "classify", "diagnose", "draft", "write").
            status: "ok", "partial" or "error".
            call_id: The model call behind this step, the same id as in costs.csv.
            summary: One sentence on what went in and what came out.
        """
        # Literal is only checked by the editor: a typo like "OK" would break the analysis later.
        if status not in get_args(EventStatus):
            raise ValueError(f"Unknown event status: {status!r}")

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "ticket_id": self.ticket_id,
            "step": step,
            "status": status,
            "call_id": call_id,
            "summary": summary,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
