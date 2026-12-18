"""
Short-term memory: what was already answered to a Ticket, for its Réouverture.

T-001-R1 is the first Réouverture of T-001. Its history is read from the output folders
of T-001, found by Ticket id: no login, no mail, no code and no trace is kept here.
"""


from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel

from acu.folder import REOPENING, TicketFolder
from acu.schemas import Category, ErrorType, Problem, ReopenedProblem, Ticket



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


def load_history(folder: TicketFolder) -> History | None:
    """
    Build the summary for the Réouverture whose outputs go in this folder. No model call.

    None when the original Ticket has no validated reply in this variant and run.
    """
    earlier = folder.earlier()
    if not earlier or earlier[0].ticket_id != original_id(folder.ticket_id):
        return None
    known, replies = [], []
    for past in earlier:
        contents = past.read()
        for record in contents.problems:
            p = record.problem
            origin = p.origin if isinstance(p, ReopenedProblem) else None
            if isinstance(p, ReopenedProblem) and p.is_side and not p.treat:
                continue  # a Problème annexe sent to a new Ticket
            place = record.diagnostic.model_dump() if record.diagnostic else {}
            problem = KnownProblem(
                summary=p.summary, category=p.category, failed_test=p.failed_test,
                **{key: place.get(key) for key in ("file", "function", "line", "error_type")},
            )  # fmt: skip
            if 1 <= (origin or 0) <= len(known):
                known[origin - 1] = problem
            else:
                known.append(problem)
        replies.append(contents.draft)
    return History(problems=known, replies=replies)


def with_earlier_files(ticket: Ticket, folder: TicketFolder, serializer) -> Ticket:
    """
    Return the Ticket with the code of the last mail that had some, when this one attaches no .c file.

    "I do not understand your answer" comes without attachment, and the code is still the one to read.
    The old trace comes along only if there is no new one.
    """
    for past in reversed(folder.earlier()):
        if ticket.code_files:
            break
        if not past.checkpoint.exists():
            continue
        with SqliteSaver.from_conn_string(str(past.checkpoint)) as saver:
            saver.serde = serializer
            saved = saver.get_tuple({"configurable": {"thread_id": past.ticket_id}})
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
