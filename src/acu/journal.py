import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, get_args

EventStatus = Literal["ok", "retry", "partial", "error"]

# The planned steps, in order, with the name a third party reads.
STEPS = {
    "read": "Lecture du Ticket",
    "netiquette": "Nétiquette, règles formelles",
    "netiquette_review": "Nétiquette, règles floues",
    "classify": "Classification en Problèmes",
    "plan": "Planification",
    "execute": "Exécution du plan",
    "investigate": "Exécution dans la sandbox",
    "diagnose": "Diagnostic",
    "recall": "Recherche de cas validés",
    "draft": "Rédaction du Brouillon",
    "critique": "Critique du Brouillon",
    "prepare": "Préparation de la validation",
    "validate": "Validation par l'Assistant",
    "write": "Écriture finale",
}
RARE_STEPS = {"reject": "Rejet nétiquette", "side": "Problème annexe, choix de l'Assistant"}  # shown only when they happen
STATES = {"ok": "faite", "retry": "nouvel essai", "partial": "faite, résultat partiel", "error": "échec"}


def render_journal(ticket_id: str, events: list[dict]) -> str:
    """
    Render the Journal as Markdown: one row per event, then the steps still to do.

    Meant for a graph that is paused or finished: the first step after the last
    event is the one in progress, and an earlier step without event was not needed.
    The steps of a plan that are not done yet are listed one by one.
    """
    planned = list(STEPS)
    if any(e["step"] == "reject" for e in events):  # the Rejet nétiquette ends the processing
        planned = ["read", "netiquette", "reject"]
    logged = [e["step"] for e in events]
    if "side" in logged:
        planned.insert(planned.index("classify") + 1, "side")
    last = max((planned.index(step) for step in logged), default=-1)

    # The steps of the plan (acu.nodes.plan.step_label), without those already done.
    done = [e["summary"] for e in events if e["step"] == "execute"]
    left = [e["summary"] for e in events if e["step"] == "plan" and e["summary"].startswith("étape ") and e["summary"] not in done]

    rows = []
    for i, step in enumerate(planned):
        name = STEPS.get(step) or RARE_STEPS[step]
        for e in (e for e in events if e["step"] == step):
            # A summary can quote the model: keep it on one line, inside its cell.
            summary = " ".join((e["summary"] or "").split()).replace("|", "\\|")
            rows.append((name, STATES[e["status"]], e["timestamp"][11:19], summary, e["call_id"] or ""))
        if step == "execute" and left:
            rows += [(name, "en cours" if summary == left[0] else "à faire", "", summary, "") for summary in left]
        elif step not in logged:
            state = "non nécessaire" if i < last else "en cours" if i == last + 1 and not left else "à faire"
            rows.append((name, state, "", "", ""))
    header = ("Étape", "État", "Heure (UTC)", "Résultat", "Appel au modèle")
    table = "\n".join("| " + " | ".join(row) + " |" for row in [header, ("---",) * 5, *rows])
    return f"# Journal de traitement : {ticket_id}\n\n{table}\n"


class Journal:
    """
    Processing log of one Ticket, written for a third party who audits the Agent.

    One JSON object per line (JSONL), appended and never rewritten: a crash keeps
    every event written so far, and each line reads on its own. An event holds a
    one-sentence summary, never the student's code or message.
    """

    def __init__(self, path: Path, ticket_id: str):
        self.path = path
        self.ticket_id = ticket_id

    def event(
        self,
        step: str,
        status: EventStatus,
        call_id: str | None = None,
        summary: str | None = None,
    ) -> None:
        """
        Append one event to the Journal.

        Args:
            step: The workflow step: a key of STEPS or RARE_STEPS.
            status: "ok", "retry" (a failed model call, tried again), "partial" or "error".
            call_id: The model call behind this step, the same id as in costs.csv.
            summary: One sentence on what went in and what came out.
        """
        # Literal is only checked by the editor: a typo like "OK" would break the analysis later.
        if status not in get_args(EventStatus):
            raise ValueError(f"Unknown event status: {status!r}")
        # A step missing from STEPS has no place in the Markdown render: fail here, where the new node is tested.
        if step not in STEPS and step not in RARE_STEPS:
            raise ValueError(f"Unknown step: {step!r}")

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "ticket_id": self.ticket_id,
            "step": step,
            "status": status,
            "call_id": call_id,
            "summary": summary,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def write_markdown(self) -> None:
        """Write journal.md next to the JSONL file, from the events logged so far."""
        events = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
        self.path.with_suffix(".md").write_text(render_journal(self.ticket_id, events), encoding="utf-8")
