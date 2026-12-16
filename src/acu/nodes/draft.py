from acu.journal import Journal
from acu.model import ModelClient
from acu.prompts import load_prompt
from acu.schemas import Diagnostic, Draft, Problem, Ticket
from acu.state import TicketState
from acu.ticket import numerate

FALLBACK = "Diagnostic automatique indisponible : problème à traiter à la main."
DRAFT_FALLBACK = "Rédaction automatique indisponible : le Diagnostic est fait, la réponse est à écrire à la main."
REDIRECTION = (
    "Cette question porte sur la notation : elle ne relève pas des assistants. "
    "Pose-la au responsable d'atelier."
)
PERMANENCE = (
    "Un ticket sert à signaler une erreur précise, visible dans ta trace ou dans ton code. "
    "Pour cette question, passe en permanence : un assistant t'y aidera."
)


def format_hint(problem: Problem) -> str:
    """A format failure needs no debugging: the student runs the formatter."""
    test = f"Le test {problem.failed_test}" if problem.failed_test else "Le test de format"
    return f"{test} ne vérifie que la mise en forme de ton code. Lance le formateur sur ton fichier, puis relance la moulinette."


def make_draft_node(client: ModelClient, journal: Journal):
    """Build the node that writes the reply to the student: one part per Problem, joined in one Draft."""

    def hint(ticket: Ticket, diagnostic: Diagnostic, label: str) -> str:
        """Ask the model for a hint-only reply about one Diagnostic; fall back to a fixed text."""
        # The diagnosed file, or the first one if the model named a file that is not attached.
        name = diagnostic.file if diagnostic.file in ticket.code_files else next(iter(ticket.code_files))
        # The explanation is left out: it often holds the fix, and the draft copied it 3 times out of 3.
        location = diagnostic.model_dump_json(indent=2, exclude={"explanation"})
        messages = [
            {"role": "system", "content": load_prompt("draft")},
            {
                "role": "user",
                "content": f"<diagnostic>\n{location}\n</diagnostic>\n\n<code file=\"{name}\">\n{numerate(ticket.code_files[name])}\n</code>",
            },
        ]
        result = client.call(messages, Draft, ticket.id, "draft", think=False)
        if result.status == "ok":
            journal.event("draft", "ok", result.call_id, f"{label} : brouillon de {len(result.value.message)} caractères")
            return result.value.message
        journal.event("draft", "partial", result.call_id, f"{label} : {result.status} : {result.error.splitlines()[0]} ; texte de repli")
        return DRAFT_FALLBACK

    def draft(state: TicketState) -> dict:
        ticket = state["ticket"]
        parts = []
        for i, (problem, diagnostic) in enumerate(zip(state["problems"], state["diagnostics"])):
            label = f"problème {i + 1}"
            if problem.category == "notation":
                text = REDIRECTION
                journal.event("draft", "ok", None, f"{label} : Redirection, sans appel au modèle")
            elif problem.category == "out_of_scope":
                text = PERMANENCE
                journal.event("draft", "ok", None, f"{label} : rappel des permanences, sans appel au modèle")
            elif problem.format_only:
                text = format_hint(problem)
                journal.event("draft", "ok", None, f"{label} : format, sans appel au modèle")
            elif diagnostic is None:
                # Graceful degradation: without a Diagnostic, no model call, a fixed text for the Assistant.
                text = FALLBACK
                journal.event("draft", "partial", None, f"{label} : pas de Diagnostic, texte de repli")
            else:
                text = hint(ticket, diagnostic, label)
            parts.append((problem, text))

        if len(parts) == 1:
            message = parts[0][1]
        else:
            message = "\n\n".join(f"Problème {i} : {p.summary}\n{text}" for i, (p, text) in enumerate(parts, start=1))
        return {"draft": Draft(message=message)}

    return draft
