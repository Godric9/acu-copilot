"""
Short-term memory: what was already answered to a Ticket, for its Réouverture.

T-001-R1 is the first Réouverture of T-001. Its history is read from the output folders
of T-001, found by Ticket id: no login, no mail, no code and no trace is kept here.
"""

import json
import re
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel

from acu.schemas import Category, ErrorType, Problem, ReopenedProblem, Ticket

REOPENING = re.compile(r"(.+)-R([1-9]\d*)")


class KnownProblem(BaseModel):
    """One Problem already answered, with the last Diagnostic made for it."""

    summary: str
    category: Category
    failed_test: str | None = None
    file: str | None = None
    function: str | None = None
    line: int | None = None
    error_type: ErrorType | None = None  # the explanation is left out: it often holds the fix


class History(BaseModel):
    """The summary of a Ticket: its Problems, numbered from 1, and every validated reply, oldest first."""

    problems: list[KnownProblem]
    replies: list[str]


def original_id(ticket_id: str) -> str | None:
    """Return "T-001" for "T-001-R2", and None for a Ticket that is not a Réouverture."""
    match = REOPENING.fullmatch(ticket_id)
    return match[1] if match else None


def earlier_folders(folder: Path) -> list[Path]:
    """The output folders of the original Ticket and of its earlier Réouvertures, oldest first, when they end with a validated reply."""
    match = REOPENING.fullmatch(folder.name)
    if not match:
        return []
    names = [match[1], *(f"{match[1]}-R{n}" for n in range(1, int(match[2])))]
    return [f for name in names if (f := folder.with_name(name)) and (f / "draft.md").exists()]


def load_history(folder: Path) -> History | None:
    """
    Build the summary for the Réouverture whose outputs go in <folder>. No model call.

    None when the original Ticket has no validated reply in this variant and run.
    """
    earlier = earlier_folders(folder)
    if not earlier or earlier[0].name != original_id(folder.name):
        return None
    known, replies = [], []
    for past in earlier:
        for record in json.loads((past / "problems.json").read_text(encoding="utf-8")):
            if "origin" in record and record["origin"] is None and not record["treat"]:
                continue  # a Problème annexe sent to a new Ticket
            place = record["diagnostic"] or {}
            problem = KnownProblem(
                summary=record["summary"], category=record["category"], failed_test=record["failed_test"],
                **{key: place.get(key) for key in ("file", "function", "line", "error_type")},
            )  # fmt: skip
            if 1 <= (record.get("origin") or 0) <= len(known):
                known[record["origin"] - 1] = problem
            else:
                known.append(problem)
        replies.append((past / "draft.md").read_text(encoding="utf-8").strip())
    return History(problems=known, replies=replies)


def with_earlier_files(ticket: Ticket, folder: Path, serializer) -> Ticket:
    """
    Return the Ticket with the code of the last mail that had some, when this one attaches no .c file.

    "I do not understand your answer" comes without attachment, and the code is still the one to read.
    The old trace comes along only if there is no new one.
    """
    for past in reversed(earlier_folders(folder)):
        if ticket.code_files:
            break
        if not (past / "checkpoint.sqlite").exists():
            continue
        with SqliteSaver.from_conn_string(str(past / "checkpoint.sqlite")) as saver:
            saver.serde = serializer
            saved = saver.get_tuple({"configurable": {"thread_id": past.name}})
        if saved and (old := saved.checkpoint["channel_values"]["ticket"]).code_files:
            ticket = ticket.model_copy(update={"code_files": old.code_files, "trace": ticket.trace or old.trace})
    return ticket


def history_block(history: History) -> str:
    """The whole summary, for the model that links the Problems of a Réouverture to the original ones."""
    problems = "\n".join(f"{i}. {p.model_dump_json(exclude_none=True)}" for i, p in enumerate(history.problems, start=1))
    replies = "\n\n".join(f"<reply>\n{reply}\n</reply>" for reply in history.replies)
    return f"<history>\n{problems}\n\n{replies}\n</history>"


def earlier_answer(history: History | None, problem: Problem) -> str:
    """What was already found and answered about one Problem. Empty for a Problem that does not come from the original Ticket."""
    if history is None or not isinstance(problem, ReopenedProblem) or problem.origin is None:
        return ""
    known = history.problems[problem.origin - 1].model_dump_json(exclude_none=True)
    return f"\n\n<earlier_problem>\n{known}\n</earlier_problem>\n\n<earlier_reply>\n{history.replies[-1]}\n</earlier_reply>"
