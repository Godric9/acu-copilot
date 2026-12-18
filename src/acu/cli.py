import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from acu.campaign import collect_results, fill_memory, print_summary, run_campaign, summarize, write_results
from acu.evaluate import load_cases
from acu.folder import TicketFolder
from acu.graph import missing_parts
from acu.memory import FILE
from acu.nodes.classify import origin_label
from acu.nodes.critique import verdict
from acu.process import configuration, process_ticket, resume_ticket
from acu.schemas import Decision, ReopenedProblem
from acu.ticket import read_ticket


VARIANTS = (
    "base, tools (exécute le code), critique (tools, puis relecture du Brouillon), planner (critique, avec un plan choisi par le modèle) "
    "ou memory (planner, avec les cas déjà validés) ; défaut : base"
)


def variant_name(text: str) -> str:
    try:
        configuration(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
    return text


def print_ticket(state: dict) -> None:
    """Print the validation screen: the Netiquette to check, the Problems with their Diagnostic, and the Draft."""
    if missing := missing_parts(state):
        print(f"RÉSULTAT PARTIEL, à reprendre à la main : {', '.join(missing)}")
    review = state["review"]
    if review is None:
        print("Nétiquette : revue indisponible, à vérifier à la main")
    elif not review.failures:
        print("Nétiquette : rien à signaler")
    else:
        print("Nétiquette : à relire")
        for f in review.failures:
            print(f"  {f.rule} : {f.reason}")
    if plan := state["plan"]:
        steps = ", ".join(f"{s.action} {s.problem}" for s in plan.steps)
        print(f"Plan : {steps or 'aucune étape'} ; {plan.reason}")
    critiques = state["critiques"] or [None] * len(state["problems"])
    for i, (p, d, c) in enumerate(zip(state["problems"], state["diagnostics"], critiques), start=1):
        test = f" ({p.failed_test})" if p.failed_test else ""
        if d:
            outcome = f"{d.file}, {d.function}, ligne {d.line}, {d.error_type}"
        elif p.is_waiting():
            outcome = "PROBLÈME ANNEXE, invitation à ouvrir un nouveau Ticket"
        elif p.needs_diagnostic():
            outcome = "Diagnostic indisponible"
        else:
            outcome = {"notation": "Redirection", "out_of_scope": "rappel des permanences"}.get(p.category, "format")
        print(f"Problème {i} : {p.category}{test}, {outcome}")
        print(f"  Question   : {p.summary}")
        if isinstance(p, ReopenedProblem):
            print(f"  Historique : {origin_label(p)}")
        if d:
            print(f"  Diagnostic : {d.explanation}")
        if c:
            print(f"  Critique   : {verdict(c)} ; {c.reason}")
    print(f"\n--- Brouillon ---\n{state['draft'].message}\n-----------------\n")


def main(argv: list[str] | None = None) -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", type=Path, default=Path("runs"), help="dossier des sorties (défaut : runs)")
    common.add_argument("--variant", type=variant_name, default="base", help=VARIANTS)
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
    action.add_argument("--treat-side", action="store_true", help="Réouverture : traite maintenant les Problèmes annexes, puis attend une nouvelle décision")
    campaign = commands.add_parser("campaign", help="traite un jeu de Tickets annotés plusieurs fois et mesure l'Agent")
    campaign.add_argument("folder", type=Path, help="dossier des Tickets : un .eml et un .json de même nom par Ticket")
    campaign.add_argument("--out", type=Path, default=Path("runs"), help="dossier des sorties (défaut : runs)")
    campaign.add_argument("--variant", type=variant_name, default="base", help=VARIANTS)
    campaign.add_argument("--runs", type=int, default=3, help="nombre de lancers (défaut : 3)")
    fill = commands.add_parser("fill-memory", help="remplit la mémoire long terme avec les bonnes réponses d'une autre campagne")
    fill.add_argument("folder", type=Path, help="dossier des Tickets annotés, différent du jeu de mesure")
    fill.add_argument("--source", type=Path, required=True, help="dossier des sorties de la campagne faite sur ces Tickets")
    fill.add_argument("--out", type=Path, default=Path("runs"), help="dossier des sorties qui reçoit la mémoire (défaut : runs)")
    site = commands.add_parser("site", help="ouvre le site de démonstration, sur cette machine seulement")
    site.add_argument("--out", type=Path, default=Path("runs/demo"), help="dossier des sorties (défaut : runs/demo, à part des campagnes)")
    site.add_argument("--host", default="127.0.0.1", help="adresse d'écoute ; 0.0.0.0 seulement dans un conteneur (défaut : 127.0.0.1)")
    site.add_argument("--port", type=int, default=8501, help="port (défaut : 8501)")
    args = parser.parse_args(argv)
    {"process": run_process, "review": run_review, "campaign": run_evaluation, "fill-memory": run_fill_memory, "site": run_site}[args.command](args)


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
            print_choices(args, state, out_dir)
    print(f"Journal    : {out_dir / 'journal.md'}")


def print_choices(args: argparse.Namespace, state: dict, out_dir: Path) -> None:
    command = f"acu review {state['ticket'].id} --out {args.out} --variant {args.variant} --run {args.run}"
    print("En attente de ta décision :")
    print(f"  {command} --approve")
    print(f"  {command} --edit FICHIER        (pars de {out_dir / 'proposal.md'})")
    print(f'  {command} --reject "raison"')
    if any(p.is_waiting() for p in state["problems"]):
        print(f"  {command} --treat-side          (traite le Problème annexe ici ; --approve propose un nouveau Ticket)")


def run_review(args: argparse.Namespace) -> None:
    try:
        if args.approve:
            decision = Decision(action="approve")
        elif args.edit:
            decision = Decision(action="edit", message=args.edit.read_text(encoding="utf-8"))
        elif args.treat_side:
            decision = Decision(action="treat_side")
        elif args.reject is not None:
            decision = Decision(action="reject", comment=args.reject)
        else:
            decision = None
        state = resume_ticket(args.ticket, decision, args.out, args.variant, args.run)
    except ValidationError as e:
        sys.exit(f"Décision refusée : {e.errors()[0]['msg'].removeprefix('Value error, ')}")
    except (OSError, ValueError) as e:
        sys.exit(f"Reprise impossible : {e}")

    out_dir = TicketFolder.at(args.out, args.variant, args.run, args.ticket).path
    if state["decision"] is None:  # still waiting: nothing was decided, or the Problèmes annexes were just treated
        print_ticket(state)
        print_choices(args, state, out_dir)
    elif state["decision"].action == "reject":
        print(f"Brouillon rejeté, rien à envoyer : {out_dir / 'decision.json'}")
    else:
        print(f"Réponse finale : {out_dir / 'draft.md'}")
    print(f"Journal    : {out_dir / 'journal.md'}")


def run_evaluation(args: argparse.Namespace) -> None:
    try:
        # The whole set is checked first: a wrong annotation must not stop the campaign after an hour.
        cases = load_cases(args.folder)
        run_campaign(cases, args.out, args.variant, args.runs)
    except (OSError, ValueError) as e:  # ConnectionError is an OSError
        sys.exit(f"Campagne arrêtée : {e}\nCe qui est déjà mesuré est gardé : la même commande reprend où elle s'est arrêtée.")

    rows = collect_results(cases, args.out)
    if not rows:
        sys.exit("Aucun lancer complet à mesurer")
    summary = summarize(rows)
    write_results(rows, summary, args.out)
    print_summary(summary)
    print(f"\nDétail   : {args.out / 'results.csv'}\nMétriques : {args.out / 'metrics.json'}")


def run_fill_memory(args: argparse.Namespace) -> None:
    try:
        kept = fill_memory(load_cases(args.folder), args.source, args.out)
    except (OSError, ValueError) as e:
        sys.exit(f"Mémoire non remplie : {e}")
    if not kept:
        sys.exit(f"Aucune bonne réponse à garder dans {args.source}")
    print(f"{kept} cas gardés dans {args.out / FILE}")


def run_site(args: argparse.Namespace) -> None:
    # Imported here: the other commands do not need a web server.
    import uvicorn

    from acu.site.server import create_app

    print(f"Site ouvert sur http://localhost:{args.port} (Ctrl+C pour arrêter)", flush=True)
    uvicorn.run(create_app(args.out), host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=2)
