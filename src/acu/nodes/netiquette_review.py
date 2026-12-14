from acu.journal import Journal
from acu.model import ModelClient
from acu.netiquette import FUZZY_RULES, split_subject
from acu.prompts import load_prompt
from acu.schemas import NetiquetteReview
from acu.state import TicketState


def make_netiquette_review_node(client: ModelClient, journal: Journal):
    """Build the node that asks the model to judge the fuzzy Netiquette rules, for the Assistant."""

    rules = "\n".join(f"- {rule_id}: {text}" for rule_id, text in FUZZY_RULES.items())
    system = load_prompt("netiquette_review").replace("{rules}", rules)

    def netiquette_review(state: TicketState) -> dict:
        ticket = state["ticket"]
        # The tags are already checked by N01: the model judges the summary alone, or it counts the tags as keywords.
        tags, summary = split_subject(ticket.subject)
        messages = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": f"<tags>{tags}</tags>\n<summary>{summary}</summary>\n\n<body>\n{ticket.body}\n</body>",
            },
        ]
        result = client.call(messages, NetiquetteReview, ticket.id, "netiquette_review", think=False)

        if result.status != "ok":
            # No review is not a Rejet: the Ticket goes on, the Assistant checks the form by hand.
            journal.event("netiquette_review", "error", result.call_id, f"{result.status} : {result.error.splitlines()[0]}")
            return {"review": None}
        rules_failed = ", ".join(f.rule for f in result.value.failures)
        journal.event("netiquette_review", "ok", result.call_id, f"à relire : {rules_failed}" if rules_failed else "rien à signaler")
        return {"review": result.value}

    return netiquette_review
