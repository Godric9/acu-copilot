"""
Long-term memory: the replies an Assistant has validated, kept from one Ticket to the next.

History (acu.history) is about one Ticket and its Réouvertures. This base is shared by every
Ticket of an output folder: <out>/memory.sqlite. A case holds no login, no mail, no student
code, and no explanation of the Diagnostic, which often gives the fix.
"""

import re
from email.utils import parseaddr

from langgraph.store.base import BaseStore
from pydantic import BaseModel

from acu.history import original_id
from acu.netiquette import split_subject
from acu.schemas import Diagnostic, ErrorType, Ticket

FILE = "memory.sqlite"
CASES = ("cases",)  # the namespace of the cases in the store
MAX_CASES = 2


class ValidatedCase(BaseModel):
    """One bug already answered, with the reply its Assistant validated."""

    ticket_id: str
    exercise: str
    function: str
    error_type: ErrorType
    reply: str


def exercise_of(ticket: Ticket) -> str:
    """The first tag of the subject: "MY_STRREV" for "[MY_STRREV][MOULINETTE] Sortie vide"."""
    tags, _ = split_subject(ticket.subject)
    return tags.partition("]")[0].lstrip("[").upper()


def without_names(text: str, sender: str) -> str:
    """Remove the name, the login and the address of the student: an Assistant may write them in a reply."""
    name, address = parseaddr(sender)
    login = address.partition("@")[0]
    words = {address, login, name, *name.split(), *login.split(".")}
    for word in sorted((w for w in words if len(w) > 2), key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", "[élève]", text, flags=re.IGNORECASE)
    return text


def keep_case(store: BaseStore, ticket: Ticket, number: int, diagnostic: Diagnostic, reply: str) -> None:
    """Save the validated reply to one Problem. A Ticket validated again replaces its case."""
    case = ValidatedCase(
        ticket_id=ticket.id, exercise=exercise_of(ticket), function=diagnostic.function,
        error_type=diagnostic.error_type, reply=without_names(reply, ticket.sender),
    )  # fmt: skip
    store.put(CASES, f"{ticket.id}#{number}", case.model_dump())


def similar_cases(store: BaseStore, ticket: Ticket, diagnostic: Diagnostic) -> list[ValidatedCase]:
    """
    Return the cases with the same error type, at most MAX_CASES: same exercise first, then same function, then the newest.

    "other" says nothing about the bug, so it also needs the same exercise. The Ticket itself
    and its Réouvertures are left out: their replies are the history, not another student's.
    """
    family = original_id(ticket.id) or ticket.id
    exercise = exercise_of(ticket)
    found = []
    for item in store.search(CASES, filter={"error_type": diagnostic.error_type}, limit=1000):
        case = ValidatedCase(**item.value)
        same = bool(exercise) and case.exercise == exercise
        if (original_id(case.ticket_id) or case.ticket_id) == family or (diagnostic.error_type == "other" and not same):
            continue
        found.append(((same, case.function == diagnostic.function, item.updated_at), case))
    return [case for _, case in sorted(found, key=lambda pair: pair[0], reverse=True)[:MAX_CASES]]


def cases_block(cases: list[ValidatedCase]) -> str:
    """The cases as the model reads them, without the Ticket they come from. Empty without any case."""
    if not cases:
        return ""
    replies = "\n".join(f'<case function="{c.function}" error_type="{c.error_type}">\n{c.reply}\n</case>' for c in cases)
    return f"\n\n<validated_cases>\n{replies}\n</validated_cases>"
