from pathlib import Path
from typing import TypedDict

from acu.netiquette import Violation
from acu.schemas import Critique, Decision, Diagnostic, Draft, NetiquetteReview, Problem, Ticket, ToolRun


class TicketState(TypedDict):
    """State of the graph while one Ticket is processed. Each node returns only the keys it changes."""

    ticket: Ticket
    violations: list[Violation]
    review: NetiquetteReview | None
    problems: list[Problem]
    tool_runs: list[ToolRun]  # empty without the sandbox
    diagnostics: list[Diagnostic | None]  # one per problem, None when not needed or failed
    replies: list[str]  # one per problem: the parts of the Draft
    critiques: list[Critique | None]  # empty without the critique; None for a fixed text or a failed review
    revisions: int
    draft: Draft | None
    decision: Decision | None  # None until the Assistant decides
    out_dir: Path
