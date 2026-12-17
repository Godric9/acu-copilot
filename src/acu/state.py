from pathlib import Path
from typing import TypedDict

from acu.history import History
from acu.memory import ValidatedCase
from acu.netiquette import Violation
from acu.schemas import Critique, Decision, Diagnostic, Draft, NetiquetteReview, Plan, Problem, Ticket, ToolRun


class TicketState(TypedDict):
    """State of the graph while one Ticket is processed. Each node returns only the keys it changes."""

    ticket: Ticket
    history: History | None  # None when the Ticket is not a Réouverture, or when its first answer is not found
    violations: list[Violation]
    review: NetiquetteReview | None
    problems: list[Problem]
    plan: Plan | None  # None in the fixed workflow
    plan_source: str  # "model", "fixed" (fallback), "code" (no choice to make), "" without a planner
    plans_refused: int
    steps_done: int
    tool_runs: list[ToolRun]  # empty without the sandbox
    diagnostics: list[Diagnostic | None]  # one per problem, None when not needed or failed
    recalled: list[list[ValidatedCase]]  # one list per problem; empty without the long-term memory
    replies: list[str]  # one per problem: the parts of the Draft
    critiques: list[Critique | None]  # empty without the critique; None for a fixed text or a failed review
    revisions: int
    draft: Draft | None
    decision: Decision | None  # None until the Assistant decides
    out_dir: Path
