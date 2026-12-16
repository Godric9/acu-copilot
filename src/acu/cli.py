import argparse
import sys
from contextlib import contextmanager
from pathlib import Path

import ollama
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import ValidationError

from acu.graph import build_graph
from acu.journal import Journal
from acu.model import ModelClient
from acu.netiquette import Violation
from acu.schemas import Decision, Diagnostic, Draft, NetiquetteReview, Problem, Ticket
from acu.ticket import read_ticket

# The only classes a checkpoint may rebuild: without this list, LangGraph loads any class named in the file.
STATE_TYPES = [
    (c.__module__, c.__name__)
    for c in (Ticket, Violation, NetiquetteReview, Problem, Diagnostic, Draft, Decision)
]
OUTPUTS = [
    "checkpoint.sqlite", "checkpoint.sqlite-wal", "checkpoint.sqlite-shm", "journal.jsonl", "journal.md",
    "netiquette_review.json", "problems.json", "proposal.md", "decision.json", "draft.md", "rejection.md",
]


def ticket_dir(ticket_id: str, out: Path, variant: str, run: int) -> Path:
    """Return <out>/<variant>/run<run>/<ticket id>, so runs and variants never overwrite each other."""
    return out / variant / f"run{run}" / ticket_id


@contextmanager
def open_graph(out_dir: Path, out: Path, variant: str, run: int, auto_approve: bool, chat):
    """Open the graph of one Ticket with its saved state, and render the Journal on the way out, even after a crash."""
    ticket_id = out_dir.name
    client = ModelClient(out / "costs.csv", variant=variant, run=run, chat=chat)
    journal = Journal(out_dir / "journal.jsonl", ticket_id)
    with SqliteSaver.from_conn_string(str(out_dir / "checkpoint.sqlite")) as saver:
        saver.serde = JsonPlusSerializer(allowed_msgpack_modules=STATE_TYPES)
        try:
            yield build_graph(client, journal, auto_approve, saver), {"configurable": {"thread_id": ticket_id}}
        finally:
            if journal.path.exists():
                journal.write_markdown()


def process_ticket(
    ticket: Ticket, out: Path, variant: str = "base", run: int = 1, chat=ollama.chat, auto_approve: bool = False
) -> dict:
    """
    Process one Ticket and return the graph state.

    The graph stops before the final Draft and waits for resume_ticket(), unless the
    Ticket breaks the Netiquette or auto_approve is set (evaluation campaigns).
    costs.csv is shared in <out>: its rows carry variant and run.
    """
    out_dir = ticket_dir(ticket.id, out, variant, run)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in OUTPUTS:  # a rerun replaces its outputs: an old draft.md would look validated
        (out_dir / name).unlink(missing_ok=True)
    state = {
        "ticket": ticket, "violations": [], "review": None, "problems": [], "diagnostics": [],
        "draft": None, "decision": None, "out_dir": out_dir,
    }
    with open_graph(out_dir, out, variant, run, auto_approve, chat) as (graph, config):
        return graph.invoke(state, config)


def resume_ticket(
    ticket_id: str, decision: Decision | None, out: Path, variant: str = "base", run: int = 1, chat=ollama.chat
) -> dict:
    """
    Resume a pending Ticket with the Decision of the Assistant and return the final state.

    Without a Decision, return the pending state and change nothing.

    Raises:
        ValueError: the Ticket is unknown, or it is not waiting for a Decision.
    """
    out_dir = ticket_dir(ticket_id, out, variant, run)
    if not (out_dir / "checkpoint.sqlite").exists():  # connecting would create an empty file
        raise ValueError(f"aucun Ticket traité dans {out_dir}")
    with open_graph(out_dir, out, variant, run, False, chat) as (graph, config):
        snapshot = graph.get_state(config)
        if snapshot.next != ("validate",):
            raise ValueError(f"{ticket_id} n'attend pas de décision : il est déjà décidé, rejeté ou interrompu")
        if decision is None:
            return snapshot.values
        # out_dir again: the Ticket may have been processed from another folder, or in the container.
        return graph.invoke(Command(resume=decision, update={"out_dir": out_dir}), config)


def print_ticket(state: dict) -> None:
    """Print the validation screen: the Netiquette to check, the Problems with their Diagnostic, and the Draft."""
    review = state["review"]
    if review is None:
        print("Nétiquette : revue indisponible, à vérifier à la main")
    elif not review.failures:
        print("Nétiquette : rien à signaler")
    else:
        print("Nétiquette : à relire")
        for f in review.failures:
            print(f"  {f.rule} : {f.reason}")
    for i, (p, d) in enumerate(zip(state["problems"], state["diagnostics"]), start=1):
        test = f" ({p.failed_test})" if p.failed_test else ""
        if d:
            outcome = f"{d.file}, {d.function}, ligne {d.line}, {d.error_type}"
        elif p.needs_diagnostic():
            outcome = "Diagnostic indisponible"
        else:
            outcome = {"notation": "Redirection", "out_of_scope": "rappel des permanences"}.get(p.category, "format")
        print(f"Problème {i} : {p.category}{test}, {outcome}")
        print(f"  Question   : {p.summary}")
        if d:
            print(f"  Diagnostic : {d.explanation}")
    print(f"\n--- Brouillon ---\n{state['draft'].message}\n-----------------\n")


def main(argv: list[str] | None = None) -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", type=Path, default=Path("runs"), help="dossier des sorties (défaut : runs)")
    common.add_argument("--variant", default="base", help="configuration mesurée (défaut : base)")
    common.add_argument("--run", type=int, default=1, help="numéro du lancer (défaut : 1)")

    parser = argparse.ArgumentParser(prog="acu", description="ACU, Assistant Copilot Unit")
    commands = parser.add_subparsers(dest="command", required=True)
    process = commands.add_parser("process", parents=[common], help="traite un Ticket, puis attend la décision de l'Assistant")
    process.add_argument("ticket", type=Path, help="fichier .eml du Ticket ; le code (.c) et la trace (.xml) en pièces jointes, si besoin")
    process.add_argument("--auto-approve", action="store_true", help="valide sans relecture humaine (campagnes)")
    review = commands.add_parser("review", parents=[common], help="montre un Ticket en attente, ou le reprend avec une décision")
    review.add_argument("ticket", help="identifiant du Ticket, par exemple T-001")
    action = review.add_mutually_exclusive_group()
    action.add_argument("--approve", action="store_true", help="valide le Brouillon tel quel")
    action.add_argument("--edit", type=Path, metavar="FICHIER", help="remplace le Brouillon par le texte de ce fichier")
    action.add_argument("--reject", metavar="COMMENTAIRE", help="rejette le Brouillon, avec la raison")
    args = parser.parse_args(argv)
    if args.command == "process":
        run_process(args)
    else:
        run_review(args)


def run_process(args: argparse.Namespace) -> None:
    # Trust boundary: a Ticket comes from a student, refuse it before any model call.
    try:
        ticket = read_ticket(args.ticket)
    except (OSError, ValueError) as e:
        sys.exit(f"Ticket invalide ({args.ticket}) : {e}")

    state = process_ticket(ticket, args.out, args.variant, args.run, auto_approve=args.auto_approve)
    out_dir = state["out_dir"]
    if state["violations"]:
        print(f"Rejet nétiquette : {', '.join(v.rule for v in state['violations'])}")
        print(f"Message    : {out_dir / 'rejection.md'}")
    else:
        print_ticket(state)
        if state["decision"]:
            print(f"Validé automatiquement : {out_dir / 'draft.md'}")
        else:
            print_choices(args, ticket.id, out_dir)
    print(f"Journal    : {out_dir / 'journal.md'}")


def print_choices(args: argparse.Namespace, ticket_id: str, out_dir: Path) -> None:
    command = f"acu review {ticket_id} --out {args.out} --variant {args.variant} --run {args.run}"
    print("En attente de ta décision :")
    print(f"  {command} --approve")
    print(f"  {command} --edit FICHIER        (pars de {out_dir / 'proposal.md'})")
    print(f'  {command} --reject "raison"')


def run_review(args: argparse.Namespace) -> None:
    try:
        if args.approve:
            decision = Decision(action="approve")
        elif args.edit:
            decision = Decision(action="edit", message=args.edit.read_text(encoding="utf-8"))
        elif args.reject is not None:
            decision = Decision(action="reject", comment=args.reject)
        else:
            decision = None
        state = resume_ticket(args.ticket, decision, args.out, args.variant, args.run)
    except ValidationError as e:
        sys.exit(f"Décision refusée : {e.errors()[0]['msg'].removeprefix('Value error, ')}")
    except (OSError, ValueError) as e:
        sys.exit(f"Reprise impossible : {e}")

    out_dir = ticket_dir(args.ticket, args.out, args.variant, args.run)
    if decision is None:
        print_ticket(state)
        print_choices(args, args.ticket, out_dir)
    elif decision.action == "reject":
        print(f"Brouillon rejeté, rien à envoyer : {out_dir / 'decision.json'}")
    else:
        print(f"Réponse finale : {out_dir / 'draft.md'}")
    print(f"Journal    : {out_dir / 'journal.md'}")
