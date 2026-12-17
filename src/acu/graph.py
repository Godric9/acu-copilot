import json

from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore

from acu.history import original_id
from acu.journal import Journal
from acu.model import ModelClient
from acu.memory import keep_case
from acu.netiquette import check, rejection_message
from acu.nodes.classify import FALLBACK_PROBLEM, make_classify_node
from acu.nodes.critique import after_critique, make_critique_node, written_by_model
from acu.nodes.diagnose import make_diagnose_node
from acu.nodes.draft import DRAFT_FALLBACK, make_draft_node
from acu.nodes.investigate import make_investigate_node
from acu.nodes.netiquette_review import make_netiquette_review_node
from acu.nodes.plan import after_plan, make_execute_node, make_plan_node
from acu.nodes.recall import make_recall_node
from acu.nodes.validate import make_validate_node
from acu.state import TicketState
from acu.tools import ToolClient


def make_read_node(journal: Journal):
    """Build the node that records what came in. The CLI has already read and validated the Ticket."""

    def read(state: TicketState) -> dict:
        ticket = state["ticket"]
        files = ", ".join(f"{name} ({len(code.splitlines())} lignes)" for name, code in ticket.code_files.items())
        trace = "une trace" if ticket.trace else "pas de trace"
        journal.event("read", "ok", summary=f"{files or 'aucun fichier .c'} ; {trace}")
        if original := original_id(ticket.id):
            if history := state["history"]:
                summary = f"Réouverture de {original} : {len(history.problems)} problème(s) et {len(history.replies)} réponse(s) résumés"
                journal.event("read", "ok", summary=summary)
            else:
                journal.event("read", "partial", summary=f"Réouverture de {original} : aucune réponse validée, traitée comme un nouveau Ticket")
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


def after_validate(state: TicketState) -> str:
    """Write the final Decision, or treat the Problèmes annexes first when the Assistant asks for it."""
    return "write" if state["decision"] else after_classify(state)


def missing_parts(state: TicketState) -> list[str]:
    """Name what the Agent could not do, so the Assistant knows where to take over. Empty for a complete result."""
    missing = []
    if original_id(state["ticket"].id) and state["history"] is None:
        missing.append("historique du Ticket d'origine")
    if state["review"] is None:
        missing.append("revue de la nétiquette")
    if state["problems"] == [FALLBACK_PROBLEM]:
        missing.append("classification")
    if any(run.status == "unreachable" for run in state["tool_runs"]):
        missing.append("exécution du code")
    for i, (problem, diagnostic) in enumerate(zip(state["problems"], state["diagnostics"]), start=1):
        if problem.needs_diagnostic() and diagnostic is None:
            missing.append(f"Diagnostic du problème {i}")
    if DRAFT_FALLBACK in state["draft"].message:
        missing.append("rédaction du Brouillon")
    for i, (written, critique) in enumerate(zip(written_by_model(state), state["critiques"]), start=1):
        if critique and not critique.accepted:
            missing.append(f"Brouillon du problème {i}, refusé par la critique")
        elif critique is None and written:
            missing.append(f"critique du Brouillon du problème {i}")
    return missing


def problem_records(state: TicketState) -> list[dict]:
    """Each Problem with its Diagnostic and its critique, null when not needed or failed: every run has the same keys."""
    critiques = state["critiques"] or [None] * len(state["problems"])
    return [
        {**p.model_dump(), "diagnostic": d.model_dump() if d else None, "critique": c.model_dump() if c else None}
        for p, d, c in zip(state["problems"], state["diagnostics"], critiques)
    ]


def make_prepare_node(journal: Journal):
    """Build the node that writes what the Assistant reads before deciding. Nothing here is a final reply."""

    def prepare(state: TicketState) -> dict:
        out_dir = state["out_dir"]
        out_dir.mkdir(parents=True, exist_ok=True)
        review = state["review"]
        (out_dir / "netiquette_review.json").write_text(
            review.model_dump_json(indent=2) if review else "null", encoding="utf-8"
        )
        (out_dir / "problems.json").write_text(json.dumps(problem_records(state), indent=2, ensure_ascii=False), encoding="utf-8")
        (out_dir / "proposal.md").write_text(state["draft"].message + "\n", encoding="utf-8")
        if missing := missing_parts(state):
            journal.event("prepare", "partial", summary=f"résultat partiel, à reprendre à la main : {', '.join(missing)}")
        else:
            journal.event("prepare", "ok", summary="netiquette_review.json, problems.json et proposal.md écrits")
        return {}

    return prepare


def validated_replies(state: TicketState, message: str) -> list[tuple[int, str]]:
    """
    The replies worth keeping in the long-term memory, each with the number of its Problem.

    Only about a Diagnostic: the other replies are fixed texts. When the Assistant rewrote a message
    about several Problems, only the parts they left as they were can be told apart.
    """
    alone = len(state["problems"]) == 1
    return [
        (i, message if alone else reply)
        for i, (diagnostic, reply) in enumerate(zip(state["diagnostics"], state["replies"]), start=1)
        if diagnostic and diagnostic.error_type != "coding-style" and (alone or reply in message) and DRAFT_FALLBACK not in (message if alone else reply)
    ]


def make_write_node(journal: Journal, store: BaseStore | None = None):
    """
    Build the node that records the Decision, and writes the final draft.md unless the Assistant rejected it.

    With a store, the validated replies also feed the long-term memory.
    """

    def write(state: TicketState) -> dict:
        out_dir, decision = state["out_dir"], state["decision"]
        (out_dir / "decision.json").write_text(decision.model_dump_json(indent=2), encoding="utf-8")
        if decision.action == "reject":
            journal.event("write", "ok", summary="decision.json écrit, aucun Brouillon final")
            return {}
        message = decision.message if decision.action == "edit" else state["draft"].message
        (out_dir / "draft.md").write_text(message.rstrip("\n") + "\n", encoding="utf-8")
        cases = validated_replies(state, message) if store is not None else []
        for number, reply in cases:
            keep_case(store, state["ticket"], number, state["diagnostics"][number - 1], reply)
        kept = f" ; {len(cases)} cas gardé(s) en mémoire" if cases else ""
        journal.event("write", "ok", summary=f"decision.json et draft.md écrits{kept}")
        return {}

    return write


def build_graph(
    client: ModelClient,
    journal: Journal,
    auto_approve: bool = False,
    checkpointer=None,
    tools: ToolClient | None = None,
    critique: bool = False,
    planner: bool = False,
    store: BaseStore | None = None,
    memory: bool = False,
):
    """
    Wire the workflow. Two branches: the formal Netiquette check, then whether any Problem needs a Diagnostic.

    START -> read -> netiquette -> netiquette_review -> classify -> diagnose -> draft -> prepare -> validate -> write -> END
                     netiquette -> reject -> END          classify -> draft

    With tools, investigate runs the student's code in the sandbox just before diagnose.
    With critique, the Draft is reviewed before prepare, and goes back to draft while it is refused (bounded).
    With planner, the model chooses the steps between classify and draft: plan, then execute once per step.
    With memory, recall looks in the store for validated cases close to the Diagnostic, just before draft.
    Without memory, the store is only fed, and only by a human Decision: a campaign validates everything.
    The Netiquette, the critique and the validation are not in the plan: the model cannot skip them.

    In a Réouverture, validate can send the Problèmes annexes back to the step after classify.

    validate pauses the graph until the Assistant decides. The pause needs a checkpointer, auto_approve does not.
    """
    graph = StateGraph(TicketState)
    graph.add_node("read", make_read_node(journal))
    graph.add_node("netiquette", make_netiquette_node(journal))
    graph.add_node("reject", make_reject_node(journal))
    graph.add_node("netiquette_review", make_netiquette_review_node(client, journal))
    graph.add_node("classify", make_classify_node(client, journal))
    graph.add_node("draft", make_draft_node(client, journal))
    graph.add_node("prepare", make_prepare_node(journal))
    graph.add_node("validate", make_validate_node(journal, auto_approve))
    graph.add_node("write", make_write_node(journal, None if auto_approve else store))

    graph.add_edge(START, "read")
    graph.add_edge("read", "netiquette")
    graph.add_conditional_edges("netiquette", after_netiquette, ["reject", "netiquette_review"])
    graph.add_edge("reject", END)
    graph.add_edge("netiquette_review", "classify")
    before_draft = "recall" if memory else "draft"
    if memory:
        graph.add_node("recall", make_recall_node(store, journal))
        graph.add_edge("recall", "draft")
    before_diagnose = "plan" if planner else "investigate" if tools else "diagnose"
    if planner:
        graph.add_node("plan", make_plan_node(client, journal))
        graph.add_node("execute", make_execute_node(client, tools, journal))
        graph.add_edge("classify", "plan")
        graph.add_conditional_edges("plan", after_plan, {"execute": "execute", "draft": before_draft})
        graph.add_conditional_edges("execute", after_plan, {"execute": "execute", "draft": before_draft})
    else:
        graph.add_node("diagnose", make_diagnose_node(client, journal))
        if tools:
            graph.add_node("investigate", make_investigate_node(client, tools, journal))
            graph.add_edge("investigate", "diagnose")
        graph.add_conditional_edges("classify", after_classify, {"diagnose": before_diagnose, "draft": before_draft})
        graph.add_edge("diagnose", before_draft)
    if critique:
        graph.add_node("critique", make_critique_node(client, journal))
        graph.add_edge("draft", "critique")
        graph.add_conditional_edges("critique", after_critique, ["draft", "prepare"])
    else:
        graph.add_edge("draft", "prepare")
    graph.add_edge("prepare", "validate")
    graph.add_conditional_edges("validate", after_validate, {"write": "write", "diagnose": before_diagnose, "draft": before_draft})
    graph.add_edge("write", END)
    return graph.compile(checkpointer=checkpointer)
