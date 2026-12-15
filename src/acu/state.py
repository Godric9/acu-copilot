from pathlib import Path
from typing import TypedDict

from acu.netiquette import Violation
from acu.schemas import Diagnostic, Draft, NetiquetteReview, Problem, Ticket


class TicketState(TypedDict):
    """State of the graph while one Ticket is processed. Each node returns only the keys it changes."""

    ticket: Ticket
    violations: list[Violation]
    review: NetiquetteReview | None
    problems: list[Problem]
    diagnostics: list[Diagnostic | None]  # one per problem, None when not needed or failed
    draft: Draft | None
    out_dir: Path
