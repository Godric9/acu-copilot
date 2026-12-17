from acu.history import history_block
from acu.journal import Journal
from acu.model import ModelClient
from acu.netiquette import split_subject
from acu.prompts import load_prompt
from acu.schemas import Classification, Problem, ReopenedClassification, ReopenedProblem
from acu.state import TicketState
from acu.style import is_style_test
from acu.ticket import failed_tests

# Without a classification, the Ticket is handled as in V0: one problem, debugged.
FALLBACK_PROBLEM = Problem(
    summary="Ticket non classé : traité comme un seul problème de code",
    category="code",
    failed_test=None,
    format_only=False,
)


def origin_label(problem: ReopenedProblem) -> str:
    return "Problème annexe" if problem.is_side else f"suite du problème {problem.origin}"


def make_classify_node(client: ModelClient, journal: Journal):
    """Build the node that splits the Ticket into Problems and gives each one a Category."""

    def classify(state: TicketState) -> dict:
        ticket = state["ticket"]
        _, summary = split_subject(ticket.subject)
        # Computed from the XML, not read by the model: it picked a passing test 2 times out of 3.
        failing = failed_tests(ticket.trace)
        history = state["history"]
        # Another schema for a Réouverture: the prompt of the other Tickets stays the same.
        schema, system, context = Classification, load_prompt("classify"), ""
        if history:
            schema = ReopenedClassification
            system += load_prompt("classify_reopened")
            context = f"{history_block(history)}\n\n"
        messages = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": (
                    f"{context}<summary>{summary}</summary>\n\n<body>\n{ticket.body}\n</body>\n\n"
                    f"<failed_tests>{', '.join(sorted(failing)) or 'none'}</failed_tests>\n\n<trace>\n{ticket.trace}\n</trace>"
                ),
            },
        ]
        result = client.call(messages, schema, ticket.id, "classify", think=False)

        if result.status != "ok":
            journal.event("classify", "partial", result.call_id, f"{result.status} ; un seul problème de code par défaut")
            return {"problems": [FALLBACK_PROBLEM], "diagnostics": [None]}

        # Trust boundary: the model may still name a test that does not fail, or invent one.
        problems = []
        notes = []
        for p in result.value.problems:
            if p.failed_test is not None and p.failed_test not in failing:
                notes.append(f"test inconnu de la trace ignoré : {p.failed_test}")
                p = p.model_copy(update={"failed_test": None})
            if p.format_only and is_style_test(p.failed_test, ticket.trace):
                notes.append("échec de coding style : le formateur ne suffit pas")
                p = p.model_copy(update={"format_only": False})
            if p.category == "trace" and not failing and not p.format_only:
                notes.append("aucun test échoué dans la trace : reclassé code")
                p = p.model_copy(update={"category": "code"})
            if isinstance(p, ReopenedProblem):
                if p.origin is not None and not 1 <= p.origin <= len(history.problems):
                    notes.append(f"problème d'origine {p.origin} inconnu : traité comme annexe")
                    p = p.model_copy(update={"origin": None})
                p = p.model_copy(update={"treat": False})  # only the Assistant decides
            problems.append(p)

        labels = ", ".join(
            p.category + (f" ({p.failed_test})" if p.failed_test else "") + (" format" if p.format_only else "")
            + (f" ({origin_label(p)})" if isinstance(p, ReopenedProblem) else "")
            for p in problems
        )
        journal.event("classify", "partial" if notes else "ok", result.call_id, " ; ".join([labels, *notes]))
        return {"problems": problems, "diagnostics": [None] * len(problems)}

    return classify
