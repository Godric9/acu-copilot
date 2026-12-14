from pathlib import Path
from typing import TypedDict

from acu.schemas import Diagnostic, Draft, Ticket


class TicketState(TypedDict):
    """State of the graph while one Ticket is processed. Each node returns only the keys it changes."""

    ticket: Ticket
    diagnostic: Diagnostic | None
    draft: Draft | None
    out_dir: Path
