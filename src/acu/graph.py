from langgraph.graph import END, START, StateGraph

from acu.journal import Journal
from acu.model import ModelClient
from acu.nodes.diagnose import make_diagnose_node
from acu.nodes.draft import make_draft_node
from acu.state import TicketState


def make_read_node(journal: Journal):
    """Build the node that records what came in. The CLI has already read and validated the Ticket."""

    def read(state: TicketState) -> dict:
        ticket = state["ticket"]
        name, code = next(iter(ticket.code_files.items()))
        journal.event("read", "ok", summary=f"{name} ({len(code.splitlines())} lignes) et une trace")
        return {}

    return read


def make_write_node(journal: Journal):
    """Build the node that writes the outputs for the Assistant: diagnostic.json and draft.md."""

    def write(state: TicketState) -> dict:
        out_dir = state["out_dir"]
        out_dir.mkdir(parents=True, exist_ok=True)
        diagnostic = state["diagnostic"]
        # "null" when the Diagnostic failed: every run has the same files, which simplifies the campaign.
        (out_dir / "diagnostic.json").write_text(
            diagnostic.model_dump_json(indent=2) if diagnostic else "null", encoding="utf-8"
        )
        (out_dir / "draft.md").write_text(state["draft"].message + "\n", encoding="utf-8")
        journal.event("write", "ok", summary=f"diagnostic.json et draft.md écrits dans {out_dir}")
        return {}

    return write


def build_graph(client: ModelClient, journal: Journal):
    """
    Wire the V0 workflow: a fixed chain, no condition yet.

    START -> read -> diagnose -> draft -> write -> END
    """
    graph = StateGraph(TicketState)
    graph.add_node("read", make_read_node(journal))
    graph.add_node("diagnose", make_diagnose_node(client, journal))
    graph.add_node("draft", make_draft_node(client, journal))
    graph.add_node("write", make_write_node(journal))

    graph.add_edge(START, "read")
    graph.add_edge("read", "diagnose")
    graph.add_edge("diagnose", "draft")
    graph.add_edge("draft", "write")
    graph.add_edge("write", END)
    return graph.compile()
