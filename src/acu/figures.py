"""Cost tables of the report, from the files of a campaign: python -m acu.figures <folder>."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from acu.campaign import read_costs
from acu.process import CONFIGURATIONS


def read_campaign(folder: Path) -> tuple[list[dict], list[dict]]:
    """
    Return the lines of results.csv, and the model calls they count.

    costs.csv also holds the calls of unfinished runs, and of a Ticket that was interrupted
    then processed again. They are left out: the calls of a result are the last ones logged.
    """
    with (folder / "results.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    logged = defaultdict(list)
    for call in read_costs(folder):
        logged[call["variant"], call["run"], call["scenario_id"]].append(call)
    calls = []
    for row in rows:
        key, count = (row["variant"], row["run"], row["ticket_id"]), int(row["calls"])
        if len(logged[key]) < count:
            raise ValueError(f"costs.csv ne contient pas tous les appels de {' '.join(key)}")
        calls += logged[key][len(logged[key]) - count :]
    return rows, calls


def variants_of(rows: list[dict]) -> dict[str, int]:
    """Each variant and its number of runs, from the simplest architecture to the richest."""
    runs = defaultdict(set)
    for row in rows:
        runs[row["variant"]].add(row["run"])
    order = sorted(runs, key=lambda v: (CONFIGURATIONS.index(v.split("-")[0]), v))
    return {variant: len(runs[variant]) for variant in order}


def cost_per_ticket(rows: list[dict], calls: list[dict], variant: str) -> list[dict]:
    """One line per Ticket, the most tokens first. Costs are means over the runs, so variants with more runs compare fairly."""
    by_ticket = defaultdict(list)
    for row in rows:
        if row["variant"] == variant:
            by_ticket[row["ticket_id"]].append(row)
    timeouts = [c["scenario_id"] for c in calls if c["variant"] == variant and c["status"] == "timeout"]
    table = [
        {
            "ticket": ticket,
            "tokens": mean(int(r["tokens"]) for r in group),
            "compute_s": mean(float(r["compute_s"]) for r in group),
            "calls": mean(int(r["calls"]) for r in group),
            "timeouts": timeouts.count(ticket),
            "successes": sum(r["success"] == "True" for r in group),
            "runs": len(group),
        }
        for ticket, group in by_ticket.items()
    ]
    return sorted(table, key=lambda line: (-line["tokens"], line["ticket"]))


def markdown_table(header: list[str], lines: list[list]) -> str:
    rule = ["---", *["---:"] * (len(header) - 1)]
    return "\n".join("| " + " | ".join(map(str, line)) + " |" for line in [header, rule, *lines]) + "\n"


def with_deviation(metric: dict, factor: float = 1, digits: int = 0) -> str:
    if metric["mean"] is None:
        return "non défini"
    deviation = "" if metric["std"] is None else f" ± {metric['std'] * factor:.{digits}f}"
    return f"{metric['mean'] * factor:.{digits}f}{deviation}"


def cost_tables(rows: list[dict], calls: list[dict], metrics: dict) -> str:
    """The tables of the report, in Markdown: variants, steps of the model, then Tickets sorted by tokens."""
    variants = variants_of(rows)
    costs = {v: cost_per_ticket(rows, calls, v) for v in variants}
    text = "# Coûts\n\nMoyenne ± écart-type entre lancers. Le temps de calcul est la durée des appels au modèle, essais ratés compris. "
    text += "Un appel arrêté par le délai maximal compte 0 token : lire les tokens avec le temps de calcul.\n\n"
    text += markdown_table(
        ["Variante", "Lancers", "Succès (%)", "Tokens par Ticket", "Calcul par Ticket (s)", "Tokens par succès", "Calcul par lancer (h)"],
        [
            [
                v, runs, with_deviation(metrics[v]["success_rate"], 100, 1), with_deviation(metrics[v]["tokens_per_ticket"]),
                with_deviation(metrics[v]["compute_s_per_ticket"]), with_deviation(metrics[v]["tokens_per_success"]),
                f"{sum(t['compute_s'] for t in costs[v]) / 3600:.1f}",
            ]
            for v, runs in variants.items()
        ],
    )
    for variant, runs in variants.items():
        steps = defaultdict(list)
        for call in calls:
            if call["variant"] == variant:
                steps[call["notes"].split()[0].removeprefix("step=")].append(call)
        seconds = {step: sum(int(c["latency_ms"]) for c in group) / 1000 for step, group in steps.items()}
        text += f"\n## {variant} : étapes du modèle, par lancer\n\n" + markdown_table(
            ["Étape", "Appels", "Délais dépassés", "Tokens", "Calcul (min)", "Part du calcul (%)"],
            [
                [
                    step, f"{len(steps[step]) / runs:.1f}", f"{sum(c['status'] == 'timeout' for c in steps[step]) / runs:.1f}",
                    f"{sum(int(c['total_tokens']) for c in steps[step]) / runs:.0f}", f"{seconds[step] / runs / 60:.1f}",
                    f"{100 * seconds[step] / sum(seconds.values()):.0f}",
                ]
                for step in sorted(steps, key=seconds.get, reverse=True)
            ],
        )
        text += f"\n## {variant} : Tickets triés par tokens\n\n" + markdown_table(
            ["Ticket", "Tokens", "Calcul (s)", "Appels", "Délais dépassés (total)", "Réussites"],
            [
                [t["ticket"], f"{t['tokens']:.0f}", f"{t['compute_s']:.0f}", f"{t['calls']:.1f}", t["timeouts"], f"{t['successes']}/{t['runs']}"]
                for t in costs[variant]
            ],
        )
    return text


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m acu.figures", description="Tableaux de coûts d'une campagne")
    parser.add_argument("folder", type=Path, help="dossier avec results.csv, metrics.json et costs.csv")
    folder = parser.parse_args(argv).folder
    try:
        rows, calls = read_campaign(folder)
        metrics = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
        out = folder / "figures"
        out.mkdir(exist_ok=True)
        (out / "couts.md").write_text(cost_tables(rows, calls, metrics), encoding="utf-8")
    except (OSError, ValueError) as e:
        parser.error(str(e))
    print(f"Tableaux : {out}")


if __name__ == "__main__":
    main()
