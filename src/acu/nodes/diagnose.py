from acu.journal import Journal
from acu.model import ModelClient
from acu.prompts import load_prompt
from acu.schemas import Diagnostic
from acu.state import TicketState
from acu.ticket import numerate


def make_diagnose_node(client: ModelClient, journal: Journal):
    """Build the node that asks the model where the bug is, with the client and journal it needs."""

    def diagnose(state: TicketState) -> dict:
        ticket = state["ticket"]
        name, code = next(iter(ticket.code_files.items()))  # V0: read_ticket checks there is exactly one .c
        messages = [
            {"role": "system", "content": load_prompt("diagnose")},
            {
                "role": "user",
                "content": f"File: {name}\n\n<code>\n{numerate(code)}\n</code>\n\n<trace>\n{ticket.trace}\n</trace>",
            },
        ]
        result = client.call(messages, Diagnostic, ticket.id, "diagnose", think=True)

        if result.status == "ok":
            d = result.value
            journal.event("diagnose", "ok", result.call_id, f"{d.function}, ligne {d.line}, {d.error_type}")
        else:
            # First line only: a ValidationError can quote the model's whole answer.
            journal.event("diagnose", "error", result.call_id, f"{result.status} : {result.error.splitlines()[0]}")
        return {"diagnostic": result.value}

    return diagnose
