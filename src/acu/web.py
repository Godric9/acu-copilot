"""
Web page for the Assistant: process one Ticket, follow the Journal live, decide about the Draft.

It calls the same functions as the CLI and shows the files they write. Student and model text
is untrusted: it is escaped (HTML, Markdown), or shown by widgets that render neither.
"""

import json
import re
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from html import escape
from pathlib import Path
from xml.etree import ElementTree

import streamlit as st

from acu.campaign import read_costs
from acu.history import original_id
from acu.journal import RARE_STEPS, STEPS
from acu.model import ollama_chat
from acu.netiquette import FUZZY_RULES
from acu.process import CONFIGURATIONS, process_ticket, resume_ticket, ticket_dir
from acu.schemas import Critique, Decision, Ticket
from acu.ticket import failed_tests, numerate, read_ticket
from acu.nodes.critique import verdict

OUT = Path("runs/demo")  # apart from the campaigns: processing a Ticket again erases its outputs
DATA = Path("data")
FOLDERS = {"exemples": "Exemples", "reouvertures": "Réouvertures", "dev": "Jeu de réglage", "tickets": "Jeu de mesure"}
VARIANTS = {
    "base": "base : lit le code",
    "tools": "tools : exécute aussi le code",
    "critique": "critique : relit aussi sa réponse",
    "planner": "planner : choisit aussi ses étapes",
}
CATEGORIES = {"trace": "Test échoué", "code": "Question sur le code", "notation": "Notation", "out_of_scope": "Hors périmètre"}
MARKS = {"ok": "✓", "retry": "↻", "partial": "!", "error": "✕"}
STYLE = """
<style>
.stMainBlockContainer { padding: 2.5rem 2.5rem 3rem; }
.acu-subject { font-size: 1.7rem; font-weight: 650; line-height: 1.25; margin: 0; overflow-wrap: anywhere; }
.acu-sender { color: #5b6a76; margin: .25rem 0 .5rem; }
.acu-letter { background: #fff; border: 1px solid #d5dde1; border-radius: 4px; padding: 1rem 1.2rem; line-height: 1.55; font-size: .92rem;
  white-space: pre-wrap; overflow-wrap: anywhere; }
.acu-code, .acu-steps { font-size: .84rem; line-height: 1.55; }
.acu-code { background: #fff; border: 1px solid #d5dde1; border-radius: 4px; overflow-x: auto; padding: .5rem 0;
  font-family: "Source Code Pro", monospace; }
.acu-code div { white-space: pre; padding: 0 .9rem; border-left: 4px solid transparent; min-width: max-content; }
.acu-code .bug { background: #fbe9ea; border-left-color: #c8323c; }
.acu-steps { display: grid; grid-template-columns: 1.4rem 4.6rem minmax(9rem, auto) 1fr; gap: .25rem .6rem; }
.acu-steps .time { color: #5b6a76; font-variant-numeric: tabular-nums; }
.acu-steps .what { color: #44525e; overflow-wrap: anywhere; }
.acu-steps .ok { color: #2e7d4f; } .acu-steps .retry, .acu-steps .partial { color: #9a6112; } .acu-steps .error { color: #c8323c; }
.acu-tests { display: flex; flex-wrap: wrap; gap: .35rem; font-family: "Source Code Pro", monospace; font-size: .8rem; }
.acu-tests span { padding: .15rem .5rem; border-radius: 3px; background: #e3f1e8; color: #1f5c39; }
.acu-tests .failed { background: #fbe9ea; color: #96212a; }
@media (max-width: 640px) { .acu-steps { grid-template-columns: 1.4rem 1fr; } .acu-steps .time { display: none; } .acu-steps .what { grid-column: 2; } }
</style>
"""


@st.cache_resource
def worker() -> tuple[ThreadPoolExecutor, dict[Path, Future]]:
    """One Ticket at a time: two would share the model and slow each other down. Shared by every tab of the browser."""
    return ThreadPoolExecutor(max_workers=1), {}


def start(folder: Path, work, *args, **options) -> None:
    """Run the work in the background, unless this Ticket is already being processed."""
    executor, jobs = worker()
    if folder not in jobs or jobs[folder].done():
        jobs[folder] = executor.submit(work, *args, **options)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def read_events(folder: Path) -> list[dict]:
    """The events of the Journal so far. The last line may be half written: it is read next time."""
    path = folder / "journal.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    return [json.loads(line) for line in lines if line.endswith("\n")]


def situation(folder: Path) -> str:
    """Where the Ticket stands, from its output files."""
    for name, value in (("rejection.md", "rejected"), ("decision.json", "decided"), ("proposal.md", "waiting"), ("journal.jsonl", "stopped")):
        if (folder / name).exists():
            return value
    return "new"


def is_waiting(record: dict) -> bool:
    """The same rule as ReopenedProblem.is_waiting, on a line of problems.json."""
    return record.get("origin", 1) is None and not record["treat"] and record["category"] in ("code", "trace")


def plain(text: str) -> str:
    """Keep the text as it is in a widget that renders Markdown."""
    return re.sub(r"([\\`*_{}\[\]()<>#$:~|!])", r"\\\1", text)


def letter_html(text: str) -> str:
    """A mail, with its own line breaks."""
    return f'<div class="acu-letter">{escape(text.strip())}</div>'


def code_html(code: str, bugs: set[int]) -> str:
    lines = [
        f'<div{" class=bug" if number in bugs else ""}>{escape(line)}</div>' for number, line in enumerate(numerate(code).splitlines(), start=1)
    ]
    return f'<div class="acu-code">{"".join(lines)}</div>'


def steps_html(events: list[dict]) -> str:
    """One line per step, with the time since the first one: the Journal is in UTC, not in local time."""
    cells = []
    times = [datetime.fromisoformat(e["timestamp"]) for e in events]
    for e, time in zip(events, times):
        name = STEPS.get(e["step"]) or RARE_STEPS[e["step"]]
        cells.append(
            f'<span class="{e["status"]}">{MARKS[e["status"]]}</span><span class="time">{(time - times[0]).total_seconds():.0f} s</span>'
            f'<span>{escape(name)}</span><span class="what">{escape(e["summary"] or "")}</span>'
        )
    return f'<div class="acu-steps">{"".join(cells)}</div>'


def tests_html(trace: str) -> str:
    """The tests of the moulinette, the failed ones first. Empty when the trace does not parse."""
    failing = failed_tests(trace)
    try:
        names = [case.get("name", "") for case in ElementTree.fromstring(trace).iter("testcase")]
    except ElementTree.ParseError:
        return ""
    chips = [f'<span{" class=failed" if n in failing else ""}>{"✕" if n in failing else "✓"} {escape(n)}</span>' for n in names]
    return f'<div class="acu-tests">{"".join(sorted(chips, key=lambda chip: "failed" not in chip))}</div>'


def show_mail(ticket: Ticket, records: list[dict]) -> None:
    """What the student sent, with the lines named by the Diagnostics marked in the code."""
    st.markdown("#### Ce que l'élève a envoyé")
    tabs = st.tabs(["Mail", *map(plain, ticket.code_files), *(["Trace"] if ticket.trace else [])])
    with tabs[0]:
        st.html(letter_html(ticket.body))
    found = [r["diagnostic"] for r in records if r["diagnostic"]]
    for tab, (name, code) in zip(tabs[1:], ticket.code_files.items()):
        with tab:
            st.html(code_html(code, {d["line"] for d in found if d["file"] == name}))
    if ticket.trace:
        with tabs[-1]:
            st.html(tests_html(ticket.trace))
            st.code(ticket.trace, language="xml", wrap_lines=True)


def show_problem(number: int, record: dict) -> None:
    with st.container(border=True):
        test = f" : {record['failed_test']}" if record["failed_test"] else ""
        st.text(f"Problème {number}. {CATEGORIES[record['category']]}{test}")
        st.text(record["summary"])
        if is_waiting(record):
            st.warning("Problème annexe, sans lien avec le Ticket d'origine. Il n'est pas traité.")
        elif record.get("origin"):
            st.caption(f"Suite du problème {record['origin']} du Ticket d'origine")
        if d := record["diagnostic"]:
            st.code(f"{d['file']}, {d['function']}, ligne {d['line']}, {d['error_type']}", language=None, wrap_lines=True)
            with st.expander("Explication, pour l'Assistant seulement"):
                st.text(d["explanation"])
        if record["critique"]:
            critique = Critique(**record["critique"])
            st.text(f"Critique : {verdict(critique)}. {critique.reason}")


def show_cost(folder: Path, events: list[dict]) -> None:
    ids = {e["call_id"] for e in events if e["call_id"]}
    calls = [c for c in read_costs(OUT) if c["call_id"] in ids]
    tokens, seconds = sum(int(c["total_tokens"]) for c in calls), sum(int(c["latency_ms"]) for c in calls) / 1000
    st.caption(f"{len(calls)} appels au modèle local, {tokens} tokens, {seconds:.0f} s de calcul. Fichiers : {folder}")


def decide(ticket_id: str, variant: str, action: str, **details) -> None:
    """Send the Decision. Only treat_side calls the model again, so it runs in the background."""
    try:
        decision = Decision(action=action, **details)
        if action == "treat_side":
            start(ticket_dir(ticket_id, OUT, variant, 1), resume_ticket, ticket_id, decision, OUT, variant, chat=ollama_chat)
        else:
            resume_ticket(ticket_id, decision, OUT, variant)
    except ValueError as e:  # a pydantic ValidationError is one too
        reason = e.errors()[0]["msg"].removeprefix("Value error, ") if hasattr(e, "errors") else str(e)
        st.error(f"Décision refusée : {plain(reason)}")
    else:
        st.rerun()


def show_decision(ticket_id: str, variant: str, folder: Path, records: list[dict]) -> None:
    """The Draft, editable, and the choices of the Assistant."""
    proposal = (folder / "proposal.md").read_text(encoding="utf-8").strip()
    # The key follows the text: a Draft rewritten by the Agent must replace the old one on screen.
    text = st.text_area("Brouillon, modifiable avant l'envoi", proposal, height=260, key=f"draft-{folder}-{hash(proposal)}")
    changed = text.strip() != proposal
    validate, side, reject = st.columns(3)
    if validate.button("Valider ma version" if changed else "Valider la réponse", type="primary", width="stretch"):
        decide(ticket_id, variant, "edit", message=text) if changed else decide(ticket_id, variant, "approve")
    if any(is_waiting(r) for r in records) and side.button("Traiter l'annexe", width="stretch"):
        decide(ticket_id, variant, "treat_side")
    with reject.popover("Rejeter la réponse", width="stretch"):
        comment = st.text_input("Raison du rejet", key=f"reject-{folder}")
        if st.button("Rejeter"):
            decide(ticket_id, variant, "reject", comment=comment)


@st.fragment(run_every=1.0)
def show_progress(folder: Path, job: Future) -> None:
    """Follow the Journal while the Agent works, then draw the whole page again."""
    if job.done():
        st.rerun()
    events = read_events(folder)
    if job.running():
        st.info("L'agent travaille. Compte une à trois minutes avec le modèle local.")
    else:
        st.info("En attente : un autre Ticket est en cours de traitement.")
    st.html(steps_html(events))


def show_work(ticket: Ticket, variant: str, folder: Path, records: list[dict]) -> None:
    """What the Agent did, and what the Assistant has to do now."""
    st.markdown("#### Ce que l'agent a fait")
    job = worker()[1].get(folder)
    if job and not job.done():
        show_progress(folder, job)
        return
    if job and job.exception():
        st.error(f"Le traitement s'est arrêté : {plain(str(job.exception()))}")
    now, events = situation(folder), read_events(folder)
    if now == "new":
        st.info("Ce Ticket n'est pas encore traité avec cet agent. Lance-le depuis le menu de gauche.")
        return
    if now == "stopped" and not (job and job.exception()):
        st.warning("Le traitement s'est interrompu avant le Brouillon. Relance-le depuis le menu de gauche.")

    if now == "rejected":
        st.error("Rejet nétiquette : aucun appel au modèle, l'élève doit renvoyer son Ticket.")
        st.html(letter_html((folder / "rejection.md").read_text(encoding="utf-8")))
    for e in events:
        if e["step"] == "prepare" and e["status"] == "partial":
            st.warning(plain(e["summary"].capitalize()))
    review = read_json(folder / "netiquette_review.json")
    for failure in review["failures"] if review else []:
        st.text(f"Nétiquette à relire, {failure['rule']} : {FUZZY_RULES[failure['rule']]}\n{failure['reason']}")
    for number, record in enumerate(records, start=1):
        show_problem(number, record)
    if now == "waiting":
        show_decision(ticket.id, variant, folder, records)
    if now == "decided":
        decision = read_json(folder / "decision.json")
        if decision["action"] == "reject":
            st.error("Brouillon rejeté, rien à envoyer.")
            st.text(f"Raison : {decision['comment']}")
        else:
            st.success("Réponse validée, prête à envoyer.")
            st.html(letter_html((folder / "draft.md").read_text(encoding="utf-8")))
    with st.expander("Journal de traitement", expanded=now in ("rejected", "stopped")):
        st.html(steps_html(events))
        show_cost(folder, events)


def show_results() -> None:
    """The figures of a campaign, as written by acu.figures."""
    folders = sorted(p.parent for root in ("results", "runs") for p in Path(root).glob("*/figures/couts.md"))
    if not folders:
        st.info("Aucune figure. Après une campagne, lance : uv run python -m acu.figures runs/campagne")
        return
    folder = st.selectbox("Campagne", folders, format_func=lambda f: str(f.parent))
    columns = st.columns(2)
    for i, name in enumerate(("succes", "boxplots", "histogrammes", "cumul")):
        if (folder / f"{name}.png").exists():
            columns[i % 2].image(str(folder / f"{name}.png"))
    with st.expander("Tableaux de coûts"):
        st.markdown((folder / "couts.md").read_text(encoding="utf-8"))


def page() -> None:
    st.set_page_config(page_title="ACU Copilot", layout="wide")
    with st.sidebar:
        st.title("ACU Copilot", anchor=False)
        folders = [name for name in FOLDERS if any((DATA / name).glob("*.eml"))]
        chosen = st.selectbox("Tickets", folders, format_func=FOLDERS.get)
        path = st.selectbox("Ticket", sorted((DATA / chosen).glob("*.eml"), key=lambda p: p.stem), format_func=lambda p: p.stem)
        variant = st.selectbox("Agent", CONFIGURATIONS, index=CONFIGURATIONS.index("critique"), format_func=VARIANTS.get)
    ticket = read_ticket(path)
    folder = ticket_dir(ticket.id, OUT, variant, 1)
    job = worker()[1].get(folder)
    with st.sidebar:
        original = original_id(ticket.id)
        if original and not (folder.with_name(original) / "draft.md").exists():
            st.warning(f"Réouverture : traite et valide d'abord {original} avec le même agent.")
        again = situation(folder) != "new"
        if st.button(
            "Traiter à nouveau" if again else "Traiter le Ticket", type="secondary" if again else "primary",
            disabled=bool(job and not job.done()), width="stretch",
        ):  # fmt: skip
            start(folder, process_ticket, ticket, OUT, variant, chat=ollama_chat)
            st.rerun()

    work, results = st.tabs(["Ticket", "Résultats"])
    with work:
        st.html(
            f'{STYLE}<h1 class="acu-subject">{escape(ticket.subject)}</h1>'
            f'<p class="acu-sender">{escape(ticket.id)}, de {escape(ticket.sender)}</p>'
        )
        records = read_json(folder / "problems.json") or []
        left, right = st.columns(2, gap="medium")
        with left:
            show_mail(ticket, records)
        with right:
            show_work(ticket, variant, folder, records)
    with results:
        show_results()
