from acu.journal import Journal
from acu.model import ModelClient
from acu.prompts import load_prompt
from acu.schemas import Draft
from acu.state import TicketState
from acu.ticket import numerate

FALLBACK_DRAFT = Draft(message="Diagnostic automatique indisponible : ticket à traiter à la main.")


def make_draft_node(client: ModelClient, journal: Journal):
    """Build the node that writes the hint-only reply to the student."""

    def draft(state: TicketState) -> dict:
        ticket = state["ticket"]
        diagnostic = state["diagnostic"]

        # Graceful degradation: without a Diagnostic, no model call, a fixed draft for the Assistant.
        if diagnostic is None:
            journal.event("draft", "partial", None, "pas de Diagnostic : brouillon de repli, sans appel au modèle")
            return {"draft": FALLBACK_DRAFT}

        name, code = next(iter(ticket.code_files.items()))
        # The explanation is left out: it often holds the fix, and the draft copied it 3 times out of 3.
        location = diagnostic.model_dump_json(indent=2, exclude={"explanation"})
        messages = [
            {"role": "system", "content": load_prompt("draft")},
            {
                "role": "user",
                "content": f"<diagnostic>\n{location}\n</diagnostic>\n\n<code file=\"{name}\">\n{numerate(code)}\n</code>",
            },
        ]
        result = client.call(messages, Draft, ticket.id, "draft", think=False)

        if result.status == "ok":
            journal.event("draft", "ok", result.call_id, f"brouillon de {len(result.value.message)} caractères")
            return {"draft": result.value}
        journal.event(
            "draft", "partial", result.call_id, f"{result.status} : {result.error.splitlines()[0]} ; brouillon de repli"
        )
        return {"draft": FALLBACK_DRAFT}

    return draft
