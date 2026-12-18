"""Cost tables and figures of the report, from the files of a campaign: python -m acu.figures <folder>."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from math import comb
from statistics import mean

from acu.campaign import read_costs
from acu.process import CONFIGURATIONS

# Colors that stay distinct for color-blind readers, in this order only.
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, GREY, GRID = "#191919", "#666666", "#e7e7e7"
# Tokens alone are misleading: a call stopped by the time limit reports 0 tokens after 300 s of compute.
MEASURES = {"tokens": "Tokens par Ticket", "compute_s": "Calcul du modèle par Ticket (s)"}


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


def sign_test(better: int, worse: int) -> float:
    """Two-sided exact sign test: the chance of a split at least this uneven if both variants were equal. Ties are left out."""
    n = better + worse
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(better, worse) + 1)) / 2**n) if n else 1.0


def compare_variants(rows: list[dict]) -> str:
    """
    Each variant against the previous one, Ticket by Ticket, in Markdown.

    The runs of one Ticket are not independent, so the unit is the Ticket: its mean over the runs.
    """
    measures = {"success": "Succès", "bugs_found": "Bugs localisés", "error_types_found": "Types de bug justes"}
    value = {"True": 1, "False": 0}
    means = defaultdict(lambda: defaultdict(list))
    for row in rows:
        means[row["variant"]][row["ticket_id"]].append(row)
    variants = list(variants_of(rows))
    lines = []
    for before, after in zip(variants, variants[1:]):
        tickets = sorted(means[before].keys() & means[after].keys())
        for measure, label in measures.items():
            better = worse = 0
            for ticket in tickets:
                a, b = (mean(float(value.get(r[measure], r[measure])) for r in means[v][ticket]) for v in (before, after))
                better += b > a
                worse += b < a
            lines.append([f"{before} → {after}", label, better, worse, len(tickets) - better - worse, f"{sign_test(better, worse):.2f}"])
    text = "\n# Comparaisons Ticket par Ticket\n\nChaque variante contre la précédente. Un Ticket compte une fois, avec sa moyenne sur les lancers. "
    text += "p est le test des signes exact, bilatéral : au-dessus de 0,05, l'écart peut venir du hasard.\n\n"
    return text + markdown_table(["Comparaison", "Mesure", "Tickets meilleurs", "Tickets moins bons", "Tickets égaux", "p"], lines)


def draw_figures(rows: list[dict], calls: list[dict], metrics: dict, out: Path) -> None:
    import matplotlib  # a development dependency: the image that processes Tickets does not have it

    matplotlib.use("Agg")  # files only, no window
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.size": 10, "text.color": INK, "axes.labelcolor": GREY, "xtick.color": GREY, "ytick.color": GREY,
        "axes.edgecolor": "#c2c2c2", "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True,
        "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8, "axes.grid": True, "figure.constrained_layout.use": True,
        "axes.titlesize": 11, "axes.titlelocation": "left", "savefig.dpi": 200, "legend.frameon": False,
    })  # fmt: skip
    variants = variants_of(rows)
    if len(variants) > len(COLORS):
        raise ValueError(f"{len(variants)} variantes : {len(COLORS)} au plus sur une figure")
    costs = {v: cost_per_ticket(rows, calls, v) for v in variants}
    names = [f"{v}\n({n} lancer{'s' if n > 1 else ''})" for v, n in variants.items()]
    places = range(1, len(variants) + 1)

    def save(figure, name: str) -> None:
        figure.savefig(out / f"{name}.png")
        plt.close(figure)

    figure, axis = plt.subplots(figsize=(max(4.5, 1.5 * len(variants)), 3.6))
    success = [metrics[v]["success_rate"] for v in variants]
    values = [100 * s["mean"] for s in success]
    axis.errorbar(places, values, yerr=[float("nan") if s["std"] is None else 100 * s["std"] for s in success], fmt="o", color=COLORS[0], markersize=8, capsize=5)
    for x, value in zip(places, values):
        axis.annotate(f"{value:.0f} %", (x, value), xytext=(10, 0), textcoords="offset points", va="center")
    axis.set(title="Taux de succès (± écart-type entre lancers)", ylabel="Tickets réussis (%)", ylim=(0, 100), xlim=(0.5, len(variants) + 0.7))
    axis.set_xticks(places, names)
    save(figure, "succes")

    figure, axes = plt.subplots(1, 2, figsize=(max(8, 2.2 * len(variants)), 3.8))
    for axis, (measure, title) in zip(axes, MEASURES.items()):
        data = [[t[measure] for t in costs[v]] for v in variants]
        axis.boxplot(
            data, widths=0.4, showfliers=False, patch_artist=True, boxprops={"facecolor": "#cce3fd", "edgecolor": COLORS[0]},
            medianprops={"color": INK, "linewidth": 2}, whiskerprops={"color": COLORS[0]}, capprops={"color": COLORS[0]},
        )
        for x, points in zip(places, data):  # every Ticket beside its box, outliers included
            axis.scatter([x + 0.32] * len(points), points, s=14, color=COLORS[0], alpha=0.35, linewidths=0)
        axis.set(title=title, ylim=(0, None), xlim=(0.5, len(variants) + 0.6))
        axis.set_xticks(places, names)
    figure.supxlabel("Un point = un Ticket, moyenne de ses lancers", fontsize=9, color=GREY)
    save(figure, "boxplots")

    # The same calls twice: how many there are, then how much compute they take.
    figure, axes = plt.subplots(len(variants), 2, figsize=(9, 1 + 1.8 * len(variants)), sharex=True, sharey="col", squeeze=False)
    durations = {v: [int(c["latency_ms"]) / 1000 for c in calls if c["variant"] == v] for v in variants}
    longest = max((d for values in durations.values() for d in values), default=0)
    bins = [longest / 30 * i for i in range(31)] if longest else [0, 1]
    for (left, right), (variant, runs) in zip(axes, variants.items()):
        values = durations[variant]
        left.hist(values, bins=bins, weights=[1 / runs] * len(values), color=COLORS[0], rwidth=0.85)
        right.hist(values, bins=bins, weights=[d / 60 / runs for d in values], color=COLORS[0], rwidth=0.85)
        left.set_title(f"{variant} : appels par lancer")
        right.set_title(f"{variant} : calcul par lancer (min)")
    figure.supxlabel("Durée d'un appel au modèle (s)", fontsize=10, color=GREY)
    save(figure, "histogrammes")

    figure, axes = plt.subplots(1, 2, figsize=(9, 3.8))
    for axis, (measure, label, factor) in zip(axes, [("tokens", "Tokens cumulés (milliers)", 1 / 1000), ("compute_s", "Calcul cumulé (min)", 1 / 60)]):
        for color, (variant, table) in zip(COLORS, costs.items()):
            total, curve = 0, [0]
            for value in sorted((t[measure] for t in table), reverse=True):
                total += value * factor
                curve.append(total)
            axis.plot(range(len(curve)), curve, color=color, linewidth=2, label=variant)
        axis.set(title=label, xlabel="Tickets, du plus coûteux au moins coûteux", ylim=(0, None), xlim=(0, None))
    axes[0].legend(loc="lower right")
    save(figure, "cumul")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m acu.figures", description="Tableaux de coûts et figures d'une campagne")
    parser.add_argument("folder", type=Path, help="dossier avec results.csv, metrics.json et costs.csv")
    folder = parser.parse_args(argv).folder
    try:
        rows, calls = read_campaign(folder)
        metrics = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
        out = folder / "figures"
        out.mkdir(exist_ok=True)
        (out / "couts.md").write_text(cost_tables(rows, calls, metrics) + compare_variants(rows), encoding="utf-8")
        draw_figures(rows, calls, metrics, out)
    except (OSError, ValueError) as e:
        parser.error(str(e))
    print(f"Tableaux et figures : {out}")


if __name__ == "__main__":
    main()
