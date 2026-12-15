import json

from langgraph.graph import END, START, StateGraph

from acu.journal import Journal
from acu.model import ModelClient
from acu.netiquette import check, rejection_message
from acu.nodes.classify import make_classify_node
from acu.nodes.diagnose import make_diagnose_node
from acu.nodes.draft import make_draft_node
from acu.nodes.netiquette_review import make_netiquette_review_node
from acu.state import TicketState


def make_read_node(journal: Journal):
    """Build the node that records what came in. The CLI has already read and validated the Ticket."""

    def read(state: TicketState) -> dict:
        ticket = state["ticket"]
        files = ", ".join(f"{name} ({len(code.splitlines())} lignes)" for name, code in ticket.code_files.items())
        trace = "une trace" if ticket.trace else "pas de trace"
        journal.event("read", "ok", summary=f"{files or 'aucun fichier .c'} ; {trace}")
        return {}

    return read


def make_netiquette_node(journal: Journal):
    """Build the node that checks the formal Netiquette rules, without any model call."""

    def netiquette(state: TicketState) -> dict:
        violations = check(state["ticket"])
        rules = ", ".join(v.rule for v in violations)
        journal.event("netiquette", "ok", summary=f"rejet : {rules}" if violations else "conforme")
        return {"violations": violations}

    return netiquette


def make_reject_node(journal: Journal):
    """Build the node that writes the Rejet nétiquette and ends the processing."""

    def reject(state: TicketState) -> dict:
        out_dir = state["out_dir"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "rejection.md").write_text(rejection_message(state["violations"]) + "\n", encoding="utf-8")
        journal.event("reject", "ok", summary="rejection.md écrit, arrêt avant tout appel au modèle")
        return {}

    return reject


def after_netiquette(state: TicketState) -> str:
    """Route a non-compliant Ticket to the Rejet, a compliant one to the review of the fuzzy rules."""
    return "reject" if state["violations"] else "netiquette_review"


def after_classify(state: TicketState) -> str:
    """Route to the Diagnostic only when a Problem needs one: notation, out_of_scope and format go straight to the Draft."""
    return "diagnose" if any(p.needs_diagnostic() for p in state["problems"]) else "draft"


def make_write_node(journal: Journal):
    """Build the node that writes the outputs for the Assistant: netiquette_review.json, problems.json and draft.md."""

    def write(state: TicketState) -> dict:
        out_dir = state["out_dir"]
        out_dir.mkdir(parents=True, exist_ok=True)
        review = state["review"]
        (out_dir / "netiquette_review.json").write_text(
            review.model_dump_json(indent=2) if review else "null", encoding="utf-8"
        )
        # Each Problem with its Diagnostic, null when not needed or failed: every run has the same files.
        problems = [
            {**p.model_dump(), "diagnostic": d.model_dump() if d else None}
            for p, d in zip(state["problems"], state["diagnostics"])
        ]
        (out_dir / "problems.json").write_text(json.dumps(problems, indent=2, ensure_ascii=False), encoding="utf-8")
        (out_dir / "draft.md").write_text(state["draft"].message + "\n", encoding="utf-8")
        journal.event("write", "ok", summary=f"netiquette_review.json, problems.json et draft.md écrits dans {out_dir}")
        return {}

    return write


def build_graph(client: ModelClient, journal: Journal):
    """
    Wire the workflow. Two branches: the formal Netiquette check, then whether any Problem needs a Diagnostic.

    START -> read -> netiquette -> netiquette_review -> classify -> diagnose -> draft -> write -> END
                     netiquette -> reject -> END          classify -> draft
    """
    graph = StateGraph(TicketState)
    graph.add_node("read", make_read_node(journal))
    graph.add_node("netiquette", make_netiquette_node(journal))
    graph.add_node("reject", make_reject_node(journal))
    graph.add_node("netiquette_review", make_netiquette_review_node(client, journal))
    graph.add_node("classify", make_classify_node(client, journal))
    graph.add_node("diagnose", make_diagnose_node(client, journal))
    graph.add_node("draft", make_draft_node(client, journal))
    graph.add_node("write", make_write_node(journal))

    graph.add_edge(START, "read")
    graph.add_edge("read", "netiquette")
    graph.add_conditional_edges("netiquette", after_netiquette, ["reject", "netiquette_review"])
    graph.add_edge("reject", END)
    graph.add_edge("netiquette_review", "classify")
    graph.add_conditional_edges("classify", after_classify, ["diagnose", "draft"])
    graph.add_edge("diagnose", "draft")
    graph.add_edge("draft", "write")
    graph.add_edge("write", END)
    return graph.compile()
