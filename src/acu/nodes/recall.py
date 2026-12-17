from langgraph.store.base import BaseStore

from acu.journal import Journal
from acu.memory import exercise_of, similar_cases
from acu.state import TicketState


def make_recall_node(store: BaseStore, journal: Journal):
    """
    Build the node that looks for validated cases close to each Diagnostic, without any model call.

    It runs after the Diagnostic: a case changes how the hint is written, never where the bug is.
    """

    def recall(state: TicketState) -> dict:
        ticket = state["ticket"]
        recalled = list(state["recalled"]) or [[] for _ in state["problems"]]
        searched = False
        for i, diagnostic in enumerate(state["diagnostics"]):
            answered = bool(state["replies"] and state["replies"][i])  # the Assistant has just asked for a Problème annexe
            if diagnostic is None or diagnostic.error_type == "coding-style" or answered:
                continue
            searched = True
            recalled[i] = similar_cases(store, ticket, diagnostic)
            names = [f"{c.ticket_id}{' (même exercice)' if c.exercise == exercise_of(ticket) else ''}" for c in recalled[i]]
            journal.event("recall", "ok", summary=f"problème {i + 1}, {diagnostic.error_type} : {', '.join(names) or 'aucun cas validé'}")
        if not searched:
            journal.event("recall", "ok", summary="aucun bug à comparer")
        return {"recalled": recalled}

    return recall
