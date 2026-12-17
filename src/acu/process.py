import re
from contextlib import contextmanager, nullcontext
from pathlib import Path

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.sqlite import SqliteStore
from langgraph.types import Command

from acu.graph import build_graph
from acu.history import History, KnownProblem, load_history, with_earlier_files
from acu.journal import Journal
from acu.memory import FILE, ValidatedCase
from acu.model import ModelClient, ollama_chat
from acu.netiquette import Violation
from acu.schemas import Critique, Decision, Diagnostic, Draft, NetiquetteReview, Plan, PlanStep, Problem, ReopenedProblem, Ticket, ToolRun
from acu.tools import ToolClient

# The only classes a checkpoint may rebuild: without this list, LangGraph loads any class named in the file.
STATE_TYPES = [
    (c.__module__, c.__name__)
    for c in (
        Ticket, Violation, NetiquetteReview, Problem, Diagnostic, Draft, Critique, Decision, ToolRun, Plan, PlanStep,
        ReopenedProblem, History, KnownProblem, ValidatedCase,
    )
]
# The configurations to compare. Each one adds a pattern to the previous one.
CONFIGURATIONS = ("base", "tools", "critique", "planner", "memory")
OUTPUTS = [
    "checkpoint.sqlite", "checkpoint.sqlite-wal", "checkpoint.sqlite-shm", "journal.jsonl", "journal.md",
    "netiquette_review.json", "problems.json", "proposal.md", "decision.json", "draft.md", "rejection.md", "observation.json",
]


def configuration(variant: str) -> str:
    """
    Return the configuration named by a variant: "tools" for "tools" and for "tools-prompt2".

    Raises:
        ValueError: no such configuration. A typo would measure the wrong one under a new name.
    """
    match = re.fullmatch(r"([a-z]+)(-\w+)?", variant)
    if not match or match[1] not in CONFIGURATIONS:
        raise ValueError(f"variante inconnue : {variant} (attendu : {' ou '.join(CONFIGURATIONS)}, puis -nom si besoin)")
    return match[1]


def ticket_dir(ticket_id: str, out: Path, variant: str, run: int) -> Path:
    """Return <out>/<variant>/run<run>/<ticket id>, so runs and variants never overwrite each other."""
    return out / variant / f"run{run}" / ticket_id


def serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=STATE_TYPES)


@contextmanager
def open_memory(out: Path):
    """Open the long-term memory of an output folder, shared by its variants and its runs."""
    out.mkdir(parents=True, exist_ok=True)
    with SqliteStore.from_conn_string(str(out / FILE)) as store:
        store.setup()
        yield store


@contextmanager
def open_graph(out_dir: Path, out: Path, variant: str, run: int, auto_approve: bool, chat, tools: ToolClient | None):
    """Open the graph of one Ticket with its saved state, and render the Journal on the way out, even after a crash."""
    ticket_id = out_dir.name
    journal = Journal(out_dir / "journal.jsonl", ticket_id)
    # Nothing connects to the sandbox before the first tool call.
    level = CONFIGURATIONS.index(configuration(variant))
    tools = (tools or ToolClient()) if level >= CONFIGURATIONS.index("tools") else None
    critique = level >= CONFIGURATIONS.index("critique")
    planner = level >= CONFIGURATIONS.index("planner")
    memory = level >= CONFIGURATIONS.index("memory")
    client = ModelClient(out / "costs.csv", journal, variant=variant, run=run, chat=chat)
    with SqliteSaver.from_conn_string(str(out_dir / "checkpoint.sqlite")) as saver, (
        open_memory(out) if memory or not auto_approve else nullcontext()
    ) as store:
        saver.serde = serializer()
        try:
            graph = build_graph(client, journal, auto_approve, saver, tools, critique, planner, store, memory)
            yield graph, {"configurable": {"thread_id": ticket_id}}
        finally:
            if journal.path.exists():
                journal.write_markdown()


def process_ticket(
    ticket: Ticket,
    out: Path,
    variant: str = "base",
    run: int = 1,
    chat=ollama_chat,
    auto_approve: bool = False,
    tools: ToolClient | None = None,
) -> dict:
    """
    Process one Ticket and return the graph state.

    The graph stops before the final Draft and waits for resume_ticket(), unless the
    Ticket breaks the Netiquette or auto_approve is set (evaluation campaigns).
    The "tools" variants run the student's code in the sandbox before the Diagnostic.
    The "critique" variants do the same, and review the Draft before the Assistant reads it.
    The "planner" variants do the same, but the model plans which steps look for the bugs.
    The "memory" variants do the same, and write their hints from validated cases close to the bug.
    The Réouverture T-001-R1 starts from the summary of T-001, found in the same variant and run.
    costs.csv is shared in <out>: its rows carry variant and run.
    """
    out_dir = ticket_dir(ticket.id, out, variant, run)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in OUTPUTS:  # a rerun replaces its outputs: an old draft.md would look validated
        (out_dir / name).unlink(missing_ok=True)
    state = {
        "ticket": with_earlier_files(ticket, out_dir, serializer()), "history": load_history(out_dir), "violations": [], "review": None, "problems": [],
        "plan": None, "plan_source": "", "plans_refused": 0, "steps_done": 0, "tool_runs": [], "diagnostics": [],
        "recalled": [], "replies": [], "critiques": [], "revisions": 0, "draft": None, "decision": None, "out_dir": out_dir,
    }
    with open_graph(out_dir, out, variant, run, auto_approve, chat, tools) as (graph, config):
        return graph.invoke(state, config)


def resume_ticket(
    ticket_id: str,
    decision: Decision | None,
    out: Path,
    variant: str = "base",
    run: int = 1,
    chat=ollama_chat,
    tools: ToolClient | None = None,
) -> dict:
    """
    Resume a pending Ticket with the Decision of the Assistant and return the final state.

    Without a Decision, return the pending state and change nothing. With treat_side, the
    Problèmes annexes are treated and the Ticket waits for another Decision.

    Raises:
        ValueError: the Ticket is unknown, or it is not waiting for a Decision.
    """
    out_dir = ticket_dir(ticket_id, out, variant, run)
    if not (out_dir / "checkpoint.sqlite").exists():  # connecting would create an empty file
        raise ValueError(f"aucun Ticket traité dans {out_dir}")
    with open_graph(out_dir, out, variant, run, False, chat, tools) as (graph, config):
        snapshot = graph.get_state(config)
        if snapshot.next != ("validate",):
            raise ValueError(f"{ticket_id} n'attend pas de décision : il est déjà décidé, rejeté ou interrompu")
        if decision is None:
            return snapshot.values
        if decision.action == "treat_side" and not any(p.is_waiting() for p in snapshot.values["problems"]):
            raise ValueError(f"{ticket_id} n'a pas de Problème annexe à traiter")
        # out_dir again: the Ticket may have been processed from another folder, or in the container.
        return graph.invoke(Command(resume=decision, update={"out_dir": out_dir}), config)
