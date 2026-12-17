from acu.journal import Journal
from acu.leak import has_code_block, prescription
from acu.model import ModelClient
from acu.nodes.diagnose import style_violations
from acu.nodes.draft import DRAFT_FALLBACK, hint_context
from acu.prompts import load_prompt
from acu.schemas import Critique, Diagnostic, Ticket
from acu.state import TicketState

MAX_REVISIONS = 2  # a Draft still refused after that goes to the Assistant, with a warning


def check_facts(reply: str, diagnostic: Diagnostic) -> Critique | None:
    """Refuse what needs no judgement, without a model call. None means that the model must read the reply."""
    if has_code_block(reply):
        return Critique(reason="La réponse contient plusieurs lignes de code.", gives_fix=True, grounded=True)
    if words := prescription(reply):
        return Critique(reason=f"La réponse dit ce que le code devrait faire : « {words} ».", gives_fix=True, grounded=True)
    if diagnostic.function not in reply:
        return Critique(reason="La réponse ne nomme pas la fonction du Diagnostic.", gives_fix=False, grounded=False)
    return None


def written_by_model(state: TicketState) -> list[bool]:
    """For each Problem, whether the model wrote the reply. A fixed text needs no review."""
    return [
        diagnostic is not None and reply != DRAFT_FALLBACK and not style_violations(state["tool_runs"], i)
        for i, (diagnostic, reply) in enumerate(zip(state["diagnostics"], state["replies"]), start=1)
    ]


def verdict(critique: Critique) -> str:
    faults = []
    if critique.gives_fix:
        faults.append("donne la correction")
    if not critique.grounded:
        faults.append("ne suit pas le Diagnostic")
    return f"refusé, {' et '.join(faults)}" if faults else "accepté"


def make_critique_node(client: ModelClient, journal: Journal):
    """Build the node that reviews the replies written by the model, one verdict per Problem."""

    def review(ticket: Ticket, diagnostic: Diagnostic, reply: str, label: str) -> Critique | None:
        if critique := check_facts(reply, diagnostic):
            journal.event("critique", "ok", None, f"{label} : {verdict(critique)}, sans appel au modèle")
            return critique
        messages = [
            {"role": "system", "content": load_prompt("critique")},
            {"role": "user", "content": f"{hint_context(ticket, diagnostic)}\n\n<reply>\n{reply}\n</reply>"},
        ]
        result = client.call(messages, Critique, ticket.id, "critique", think=False)
        if result.status == "ok":
            journal.event("critique", "ok", result.call_id, f"{label} : {verdict(result.value)}")
            return result.value
        journal.event("critique", "partial", result.call_id, f"{label} : {result.status} ; Brouillon non relu")
        return None

    def critique(state: TicketState) -> dict:
        critiques = list(state["critiques"]) or [None] * len(state["problems"])
        for i, (written, diagnostic, reply) in enumerate(zip(written_by_model(state), state["diagnostics"], state["replies"])):
            if not written:
                critiques[i] = None
            elif critiques[i] is None or not critiques[i].accepted:
                critiques[i] = review(state["ticket"], diagnostic, reply, f"problème {i + 1}")
        return {"critiques": critiques}

    return critique


def after_critique(state: TicketState) -> str:
    """Send the Draft back while a reply is refused, at most MAX_REVISIONS times."""
    refused = any(c and not c.accepted for c in state["critiques"])
    return "draft" if refused and state["revisions"] < MAX_REVISIONS else "prepare"
