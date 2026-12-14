from pathlib import Path
from typing import TypedDict

from acu.netiquette import Violation
from acu.schemas import Diagnostic, Draft, NetiquetteReview, Ticket


class TicketState(TypedDict):
    """State of the graph while one Ticket is processed. Each node returns only the keys it changes."""

    ticket: Ticket
    violations: list[Violation]
    review: NetiquetteReview | None
    diagnostic: Diagnostic | None
    draft: Draft | None
    out_dir: Path
