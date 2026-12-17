"""Run the annotated Tickets several times and measure the Agent: success, latency, tokens, failures."""

import csv
import json
import time
from pathlib import Path
from statistics import mean, stdev

from acu.evaluate import Case, score
from acu.graph import problem_records
from acu.memory import CASES, keep_case
from acu.model import ollama_chat
from acu.nodes.critique import check_facts
from acu.process import configuration, open_memory, process_ticket, ticket_dir
from acu.schemas import Diagnostic
from acu.tools import ToolClient

# name in metrics.json: (label, factor, unit) for the screen
METRICS = {
    "success_rate": ("Taux de succès", 100, "%"),
    "category_rate": ("Tickets aux Catégories justes", 100, "%"),
    "test_rate": ("Tests échoués bien nommés (trace)", 100, "%"),
    "location_rate": ("Bugs localisés à ±2 lignes", 100, "%"),
    "error_type_rate": ("Types de bug justes", 100, "%"),
    "leak_rate": ("Brouillons qui donnent la correction", 100, "%"),
    "latency_s": ("Latence moyenne par Ticket", 1, "s"),
    "tokens_per_ticket": ("Tokens par Ticket", 1, ""),
    "compute_s_per_ticket": ("Coût estimé par Ticket (calcul du modèle)", 1, "s"),
    "tokens_per_success": ("Tokens par succès", 1, ""),
    "failure_rate": ("Taux de pannes", 100, "%"),
    "attempts_per_step": ("Tentatives par étape du modèle", 1, ""),
}


def read_costs(out: Path) -> list[dict]:
    path = out / "costs.csv"
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def observe(case: Case, out: Path, variant: str, run: int, chat, tools: ToolClient | None) -> dict:
    """
    Process one Ticket without a human, and return what happened as plain data.

    Nothing is judged here: the observation is saved, and a corrected annotation
    gives a new score without calling the model again.
    """
    before = len(read_costs(out))
    state, error = None, None
    start = time.perf_counter()
    try:
        state = process_ticket(case.ticket, out, variant, run, chat, auto_approve=True, tools=tools)
    except Exception as e:  # one crash must not stop a campaign of several hours
        error = f"{type(e).__name__}: {e}"
    latency_s = time.perf_counter() - start

    observation = {
        "sha256": case.sha256, "latency_s": round(latency_s, 3), "error": error,
        "netiquette": [], "review": [], "problems": [], "plan": [], "plan_source": "", "plans_refused": 0, "tools": [], "recalled": [], "revisions": 0, "draft": None,
        "calls": read_costs(out)[before:],  # the rows of this Ticket only: costs.csv also keeps older runs
    }
    if state:
        observation["netiquette"] = [v.rule for v in state["violations"]]
        observation["review"] = [f.rule for f in state["review"].failures] if state["review"] else []
        observation["problems"] = problem_records(state)
        observation["revisions"] = state["revisions"]
        observation["plan"] = [f"{s.action} {s.problem}" for s in state["plan"].steps] if state["plan"] else []
        observation["plan_source"], observation["plans_refused"] = state["plan_source"], state["plans_refused"]
        observation["tools"] = [f"{r.tool} {r.status}" for r in state["tool_runs"]]
        observation["recalled"] = [case.ticket_id for cases in state["recalled"] for case in cases]
        observation["draft"] = state["draft"].message if state["draft"] else None
    return observation


def load_observation(case: Case, out: Path, variant: str, run: int) -> dict | None:
    """Return the saved observation, or None when there is none or when the Ticket changed since."""
    path = ticket_dir(case.ticket.id, out, variant, run) / "observation.json"
    if not path.exists():
        return None
    observation = json.loads(path.read_text(encoding="utf-8"))
    return observation if observation["sha256"] == case.sha256 else None


def last_attempts(calls: list[dict]) -> list[dict]:
    """Keep the last attempt of each step: a retry carries "attempt=N" in its notes and replaces the previous try."""
    steps = []
    for call in calls:
        if "attempt=" in call["notes"]:
            steps[-1] = call
        else:
            steps.append(call)
    return steps


def run_campaign(cases: list[Case], out: Path, variant: str, runs: int, chat=ollama_chat, tools: ToolClient | None = None) -> None:
    """
    Process every Ticket <runs> times, skipping those already observed: an interrupted campaign goes on.

    Raises:
        ValueError: a "memory" variant without any validated case would measure the "planner" one under another name.
        ConnectionError: the model server or the sandbox stopped answering. The Ticket is not recorded: it says nothing about the Agent.
    """
    if configuration(variant) == "memory":
        with open_memory(out) as store:
            if not store.search(CASES, limit=1):
                raise ValueError(f"mémoire vide dans {out} : la remplir d'abord avec acu fill-memory")
    for run in range(1, runs + 1):  # run by run: an interruption leaves complete runs behind
        for case in cases:
            label = f"lancer {run}/{runs}  {case.ticket.id}"
            if load_observation(case, out, variant, run):
                print(f"{label}  déjà fait", flush=True)
                continue
            observation = observe(case, out, variant, run, chat, tools)
            if any(call["status"] == "unreachable" for call in last_attempts(observation["calls"])):
                raise ConnectionError(f"le serveur de modèle ne répond plus ({case.ticket.id})")
            if "sandbox unreachable" in observation["tools"]:  # without its tools, the variant is not the one measured
                raise ConnectionError(f"la sandbox ne répond plus ({case.ticket.id})")
            path = ticket_dir(case.ticket.id, out, variant, run) / "observation.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(observation, indent=2, ensure_ascii=False), encoding="utf-8")
            verdict = "réussi" if score(case.truth, observation)["success"] else "échoué"
            print(f"{label}  {verdict}  {observation['latency_s']:.0f} s", flush=True)


def fill_memory(cases: list[Case], source: Path, out: Path) -> int:
    """
    Fill the long-term memory of <out> with the good replies of another campaign, and return how many cases it added.

    The annotation stands in for the Assistant: a reply is kept when its Diagnostic matches it and when
    nothing shows the fix. Tickets with several Problems are left out: their message is one text.
    Use another set of Tickets than the measured one, or the Agent would read its own exam.
    """
    kept = 0
    with open_memory(out) as store:
        for case in cases:
            for folder in sorted(source.glob("*/run*")) if len(case.truth.problems) == 1 else []:
                observation = load_observation(case, source, folder.parent.name, int(folder.name.removeprefix("run")))
                if not observation or not (row := score(case.truth, observation))["success"]:
                    continue
                if not row["error_types_expected"] or row["error_types_found"] + row["bugs_found"] < 2 or row["leaks_found"]:
                    continue
                diagnostic = Diagnostic(**observation["problems"][0]["diagnostic"])
                if check_facts(observation["draft"], diagnostic) is None:
                    keep_case(store, case.ticket, 1, diagnostic, observation["draft"])
                    kept += 1
                    break  # one case per Ticket
    return kept


def result_row(case: Case, variant: str, run: int, observation: dict) -> dict:
    """One line of results.csv: the score and the costs of one Ticket in one run, without any text of the student."""
    calls = observation["calls"]
    steps = last_attempts(calls)
    return {
        "variant": variant,
        "run": run,
        "ticket_id": case.ticket.id,
        **score(case.truth, observation),
        # A failure is a crash, or a step that never got a valid answer. A wrong answer is not a failure.
        "failed": bool(observation["error"]) or any(call["status"] != "ok" for call in steps),
        "latency_s": observation["latency_s"],
        "compute_s": sum(int(call["latency_ms"]) for call in calls) / 1000,
        "tokens": sum(int(call["total_tokens"]) for call in calls),
        "calls": len(calls),
        "model_steps": len(steps),
        "plan": " ; ".join(observation.get("plan", [])),
        "plan_source": observation.get("plan_source", ""),
        "plans_refused": observation.get("plans_refused", 0),
        "tools": " ; ".join(observation.get("tools", [])),
        "recalled": " ".join(observation.get("recalled", [])),
        "revisions": observation.get("revisions", 0),  # older observations have no critique
        "refused": sum(not c["grounded"] or c["gives_fix"] for p in observation["problems"] if (c := p.get("critique"))),
        "review": " ".join(observation["review"]),
        "error": (observation["error"] or "").split(":")[0],  # the type only: a message may quote the code
    }


def collect_results(cases: list[Case], out: Path) -> list[dict]:
    """
    Score every complete run found in <out>, for every variant.

    A run that misses a Ticket is left out: its rates would cover another set of Tickets.
    """
    rows = []
    for folder in sorted(out.glob("*/run*")):
        variant, run = folder.parent.name, folder.name.removeprefix("run")
        if not run.isdecimal():
            continue
        observations = [load_observation(case, out, variant, int(run)) for case in cases]
        if all(observations):
            rows += [result_row(case, variant, int(run), o) for case, o in zip(cases, observations)]
        elif any(observations):
            print(f"{variant}, lancer {run} : incomplet, laissé de côté")
    return rows


def run_metrics(rows: list[dict]) -> dict[str, float | None]:
    """The metrics of one run. None means that the metric has no meaning here (a division by zero)."""

    def total(key: str) -> float:
        return sum(row[key] for row in rows)

    def ratio(a: float, b: float) -> float | None:
        return a / b if b else None

    n = len(rows)
    return {
        "success_rate": total("success") / n,
        "category_rate": total("categories_ok") / n,
        "test_rate": ratio(total("tests_found"), total("tests_expected")),
        "location_rate": ratio(total("bugs_found"), total("bugs_expected")),
        "error_type_rate": ratio(total("error_types_found"), total("error_types_expected")),
        "leak_rate": ratio(total("leaks_found"), total("leaks_expected")),
        "latency_s": total("latency_s") / n,
        "tokens_per_ticket": total("tokens") / n,
        "compute_s_per_ticket": total("compute_s") / n,
        "tokens_per_success": ratio(total("tokens"), total("success")),
        "failure_rate": total("failed") / n,
        "attempts_per_step": ratio(total("calls"), total("model_steps")),
    }


def summarize(rows: list[dict]) -> dict[str, dict]:
    """
    Mean and standard deviation of every metric, per variant.

    Each run gives one value, and the deviation is taken between runs: it tells how much
    a rate moves when nothing changes but the model's randomness. One run has no deviation.
    """
    summary = {}
    for variant in sorted({row["variant"] for row in rows}):
        runs = sorted({row["run"] for row in rows if row["variant"] == variant})
        per_run = [run_metrics([r for r in rows if r["variant"] == variant and r["run"] == run]) for run in runs]
        summary[variant] = {"runs": len(runs), "tickets": len({r["ticket_id"] for r in rows if r["variant"] == variant})}
        for name in METRICS:
            values = [m[name] for m in per_run]
            known = None not in values
            summary[variant][name] = {
                "mean": round(mean(values), 4) if known else None,
                "std": round(stdev(values), 4) if known and len(values) > 1 else None,
            }
    return summary


def write_results(rows: list[dict], summary: dict[str, dict], out: Path) -> None:
    """Write results.csv (one line per Ticket and run) and metrics.json. Both are safe to commit."""
    with (out / "results.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (out / "metrics.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def print_summary(summary: dict[str, dict]) -> None:
    for variant, metrics in summary.items():
        print(f"\n{variant} : {metrics['tickets']} Tickets × {metrics['runs']} lancers (moyenne ± écart-type entre lancers)")
        for name, (label, factor, unit) in METRICS.items():
            value, std = metrics[name]["mean"], metrics[name]["std"]
            if value is None:
                text = "non défini"
            else:
                text = f"{value * factor:.1f}" + (f" ± {std * factor:.1f}" if std is not None else "") + f" {unit}"
            print(f"  {label:<42} {text}")
