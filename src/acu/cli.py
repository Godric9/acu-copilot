import argparse
import sys
from pathlib import Path

import ollama

from acu.graph import build_graph
from acu.journal import Journal
from acu.model import ModelClient
from acu.schemas import Ticket
from acu.ticket import read_ticket


def process_ticket(ticket: Ticket, out: Path, variant: str = "base", run: int = 1, chat=ollama.chat) -> dict:
    """
    Process one Ticket end to end and return the final graph state.

    Outputs go to <out>/<variant>/run<run>/<ticket id>/, so runs and variants never
    overwrite each other. costs.csv is shared in <out>: its rows carry variant and run.
    """
    out_dir = out / variant / f"run{run}" / ticket.id
    journal_path = out_dir / "journal.jsonl"
    journal_path.unlink(missing_ok=True)  # a rerun replaces its outputs, the Journal included
    client = ModelClient(out / "costs.csv", variant=variant, run=run, chat=chat)
    journal = Journal(journal_path, ticket.id)
    graph = build_graph(client, journal)
    return graph.invoke({"ticket": ticket, "violations": [], "review": None, "problems": [], "diagnostics": [], "draft": None, "out_dir": out_dir})


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="acu", description="ACU, Assistant Copilot Unit")
    commands = parser.add_subparsers(dest="command", required=True)
    process = commands.add_parser("process", help="traite un Ticket")
    process.add_argument("ticket", type=Path, help="fichier .eml du Ticket ; le code (.c) et la trace (.xml) en pièces jointes, si besoin")
    process.add_argument("--out", type=Path, default=Path("runs"), help="dossier des sorties (défaut : runs)")
    process.add_argument("--variant", default="base", help="configuration mesurée (défaut : base)")
    process.add_argument("--run", type=int, default=1, help="numéro du lancer (défaut : 1)")
    args = parser.parse_args(argv)

    # Trust boundary: a Ticket comes from a student, refuse it before any model call.
    try:
        ticket = read_ticket(args.ticket)
    except (OSError, ValueError) as e:
        sys.exit(f"Ticket invalide ({args.ticket}) : {e}")

    state = process_ticket(ticket, args.out, args.variant, args.run)

    if state["violations"]:
        print(f"Rejet nétiquette : {', '.join(v.rule for v in state['violations'])}")
        print(f"Message    : {state['out_dir'] / 'rejection.md'}")
        print(f"Journal    : {state['out_dir'] / 'journal.jsonl'}")
        return
    review = state["review"]
    if review is None:
        print("Nétiquette : revue indisponible, à vérifier à la main")
    else:
        failed = ", ".join(f.rule for f in review.failures)
        print(f"Nétiquette : à relire ({failed})" if failed else "Nétiquette : rien à signaler")
    for i, (p, d) in enumerate(zip(state["problems"], state["diagnostics"]), start=1):
        test = f" ({p.failed_test})" if p.failed_test else ""
        if d:
            outcome = f"{d.function}, ligne {d.line}, {d.error_type}"
        elif p.needs_diagnostic():
            outcome = "Diagnostic indisponible"
        else:
            outcome = {"notation": "Redirection", "out_of_scope": "rappel des permanences"}.get(p.category, "format")
        print(f"Problème {i} : {p.category}{test}, {outcome}")
    print(f"Brouillon  : {state['out_dir'] / 'draft.md'}")
    print(f"Journal    : {state['out_dir'] / 'journal.jsonl'}")
