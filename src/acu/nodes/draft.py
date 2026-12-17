from acu.history import earlier_answer
from acu.journal import Journal
from acu.memory import ValidatedCase, cases_block
from acu.model import ModelClient
from acu.nodes.diagnose import style_violations
from acu.prompts import load_prompt
from acu.schemas import Critique, Diagnostic, Draft, Problem, Ticket
from acu.state import TicketState
from acu.style import RULES, Violation
from acu.ticket import numerate

FALLBACK = "Diagnostic automatique indisponible : problème à traiter à la main."
DRAFT_FALLBACK = "Rédaction automatique indisponible : le Diagnostic est fait, la réponse est à écrire à la main."
MAX_PLACES = 3  # per coding style rule
REDIRECTION = (
    "Cette question porte sur la notation : elle ne relève pas des assistants. "
    "Pose-la au responsable d'atelier."
)
PERMANENCE = (
    "Un ticket sert à signaler une erreur précise, visible dans ta trace ou dans ton code. "
    "Pour cette question, passe en permanence : un assistant t'y aidera."
)

NEW_TICKET = (
    "Ce problème n'a pas de lien avec ton ticket d'origine : un ticket ne traite qu'un sujet. "
    "Ouvre un nouveau ticket pour celui-ci, avec ta trace et ton code."
)


def format_hint(problem: Problem) -> str:
    """A format failure needs no debugging: the student runs the formatter."""
    test = f"Le test {problem.failed_test}" if problem.failed_test else "Le test de format"
    return f"{test} ne vérifie que la mise en forme de ton code. Lance le formateur sur ton fichier, puis relance la moulinette."


def style_hint(problem: Problem, violations: list[Violation]) -> str:
    """Cite each broken rule by its identifier and its places. The student reads the rule in the official document."""
    lines = [f"Le test {problem.failed_test} vérifie le coding style, pas le résultat de ton code. Voici ce que j'ai trouvé :"]
    for rule, meaning in RULES.items():
        places = [f"{v.file} ligne {v.line}" for v in violations if v.rule == rule]
        if places:
            more = f" et {len(places) - MAX_PLACES} autres" if len(places) > MAX_PLACES else ""
            lines.append(f"- {rule} ({meaning}) : {', '.join(places[:MAX_PLACES])}{more}")
    lines.append("Cherche chaque règle par son identifiant dans le document de coding style, puis relance la moulinette.")
    return "\n".join(lines)


def hint_context(ticket: Ticket, diagnostic: Diagnostic) -> str:
    """What the model reads to write a reply, and to review it: the Diagnostic and the code."""
    # The diagnosed file, or the first one if the model named a file that is not attached.
    name = diagnostic.file if diagnostic.file in ticket.code_files else next(iter(ticket.code_files))
    # The explanation is left out: it often holds the fix, and the draft copied it 3 times out of 3.
    location = diagnostic.model_dump_json(indent=2, exclude={"explanation"})
    return f'<diagnostic>\n{location}\n</diagnostic>\n\n<code file="{name}">\n{numerate(ticket.code_files[name])}\n</code>'


def feedback(critique: Critique, diagnostic: Diagnostic) -> str:
    """What the refused reply must change. A fixed text: the reason of the critique can hold the fix, and the draft would copy it."""
    faults = []
    if critique.gives_fix:
        faults.append("Ta réponse donne la correction. Décris seulement ce que fait le code actuel, puis pose une question.")
    if not critique.grounded:
        faults.append(f"Ta réponse ne suit pas le Diagnostic. Parle de la fonction {diagnostic.function}, autour de la ligne {diagnostic.line}.")
    return "\n".join(faults)


def make_draft_node(client: ModelClient, journal: Journal):
    """
    Build the node that writes the reply to the student: one part per Problem, joined in one Draft.

    After a critique, it runs again and rewrites only the refused parts.
    """

    def hint(
        ticket: Ticket, diagnostic: Diagnostic, earlier: str, cases: list[ValidatedCase], label: str, refused: tuple[str, Critique] | None = None
    ) -> str:
        """Ask the model for a hint-only reply about one Diagnostic; fall back to a fixed text."""
        system, question = load_prompt("draft"), hint_context(ticket, diagnostic)
        if earlier:
            system += load_prompt("draft_reopened")
            question += earlier
        if cases:
            system += load_prompt("draft_memory")
            question += cases_block(cases)
        if refused:
            reply, critique = refused
            system += load_prompt("draft_revision")
            question += (
                f"\n\n<previous_reply>\n{reply}\n</previous_reply>\n\n<critique>\n{feedback(critique, diagnostic)}\n</critique>"
            )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
        result = client.call(messages, Draft, ticket.id, "draft", think=False)
        if result.status == "ok":
            journal.event("draft", "ok", result.call_id, f"{label} : brouillon de {len(result.value.message)} caractères")
            return result.value.message
        journal.event("draft", "partial", result.call_id, f"{label} : {result.status} : {result.error.splitlines()[0]} ; texte de repli")
        return DRAFT_FALLBACK

    def recalled(state: TicketState, number: int) -> list[ValidatedCase]:
        cases = state.get("recalled")  # missing from a Ticket that was waiting before the memory existed
        return cases[number - 1] if cases else []

    def first_reply(state: TicketState, number: int) -> str:
        """The model writes only about a Diagnostic: every other Problem gets a fixed text."""
        problem, diagnostic = state["problems"][number - 1], state["diagnostics"][number - 1]
        violations = style_violations(state["tool_runs"], number)
        label = f"problème {number}"
        if problem.category == "notation":
            journal.event("draft", "ok", None, f"{label} : Redirection, sans appel au modèle")
            return REDIRECTION
        if problem.category == "out_of_scope":
            journal.event("draft", "ok", None, f"{label} : rappel des permanences, sans appel au modèle")
            return PERMANENCE
        if problem.is_waiting():
            journal.event("draft", "ok", None, f"{label} : Problème annexe, invitation à ouvrir un nouveau Ticket, sans appel au modèle")
            return NEW_TICKET
        if problem.format_only:
            journal.event("draft", "ok", None, f"{label} : format, sans appel au modèle")
            return format_hint(problem)
        if diagnostic is None:
            # Graceful degradation: without a Diagnostic, no model call, a fixed text for the Assistant.
            journal.event("draft", "partial", None, f"{label} : pas de Diagnostic, texte de repli")
            return FALLBACK
        if violations:
            journal.event("draft", "ok", None, f"{label} : règles de coding style citées, sans appel au modèle")
            return style_hint(problem, violations)
        return hint(state["ticket"], diagnostic, earlier_answer(state["history"], problem), recalled(state, number), label)

    def draft(state: TicketState) -> dict:
        problems = state["problems"]
        critiques = state["critiques"] or [None] * len(problems)
        revisions = state["revisions"] + any(c and not c.accepted for c in critiques)
        replies = []
        for i, (problem, diagnostic, critique) in enumerate(zip(problems, state["diagnostics"], critiques), start=1):
            reply = state["replies"][i - 1] if state["replies"] else ""
            if not reply:
                reply = first_reply(state, i)
            elif critique and not critique.accepted:
                earlier = earlier_answer(state["history"], problem)
                reply = hint(state["ticket"], diagnostic, earlier, recalled(state, i), f"révision {revisions}, problème {i}", (reply, critique))
            replies.append(reply)

        if len(replies) == 1:
            message = replies[0]
        else:
            message = "\n\n".join(
                f"Problème {i} : {p.summary}\n{reply}" for i, (p, reply) in enumerate(zip(problems, replies), start=1)
            )
        return {"replies": replies, "revisions": revisions, "draft": Draft(message=message)}

    return draft
