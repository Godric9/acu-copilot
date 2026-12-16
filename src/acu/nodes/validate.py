from langgraph.types import interrupt

from acu.journal import Journal
from acu.schemas import Decision
from acu.state import TicketState

ACTIONS = {"approve": "Brouillon validé", "edit": "Brouillon modifié", "reject": "Brouillon rejeté"}


def make_validate_node(journal: Journal, auto_approve: bool):
    """Build the node that waits for the Assistant: no Draft is final without a Decision."""

    def validate(state: TicketState) -> dict:
        if auto_approve:
            decision = Decision(action="approve", comment="validation automatique, sans relecture humaine")
        else:
            # On resume this node runs again from its first line: do nothing with an effect above interrupt().
            decision = interrupt("En attente de la décision de l'Assistant")
        comment = f" : {decision.comment}" if decision.comment else ""
        journal.event("validate", "ok", summary=ACTIONS[decision.action] + comment)
        return {"decision": decision}

    return validate
