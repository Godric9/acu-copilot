from langgraph.types import interrupt

from acu.journal import Journal
from acu.schemas import Decision
from acu.state import TicketState

ACTIONS = {"approve": "Brouillon validé", "edit": "Brouillon modifié", "reject": "Brouillon rejeté"}


def make_validate_node(journal: Journal, auto_approve: bool):
    """
    Build the node that waits for the Assistant: no Draft is final without a Decision.

    "treat_side" is not final: it sends the Problèmes annexes to the Diagnostic, and the graph comes back here.
    """

    def validate(state: TicketState) -> dict:
        if auto_approve:
            decision = Decision(action="approve", comment="validation automatique, sans relecture humaine")
        else:
            # On resume this node runs again from its first line: do nothing with an effect above interrupt().
            decision = interrupt("En attente de la décision de l'Assistant")
        if decision.action == "treat_side":
            problems = [p.model_copy(update={"treat": True}) if p.is_waiting() else p for p in state["problems"]]
            chosen = [i for i, p in enumerate(state["problems"]) if p.is_waiting()]
            journal.event("side", "ok", summary=f"à traiter maintenant : {', '.join(f'problème {i + 1}' for i in chosen)}")
            # Only their replies are erased: the steps that follow skip what is already done.
            replies = ["" if i in chosen else reply for i, reply in enumerate(state["replies"])]
            return {"problems": problems, "replies": replies, "revisions": 0, "decision": None}
        comment = f" : {decision.comment}" if decision.comment else ""
        journal.event("validate", "ok", summary=ACTIONS[decision.action] + comment)
        return {"decision": decision}

    return validate
