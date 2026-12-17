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
from acu.history import original_id, with_earlier_files
from acu.journal import RARE_STEPS, STATES, STEPS
from acu.model import ollama_chat
from acu.netiquette import FUZZY_RULES
from acu.process import CONFIGURATIONS, process_ticket, resume_ticket, serializer, ticket_dir
from acu.schemas import Critique, Decision, Ticket
from acu.ticket import failed_tests, read_ticket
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
ICONS = {"ok": "check", "retry": "replay", "partial": "warning", "error": "close"}  # names of Material Symbols
STYLE = Path(__file__).with_suffix(".css")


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


def icon_html(status: str, label: str = "") -> str:
    """An icon, and what it means for a screen reader."""
    return f'<span><span class="acu-icon {status}" aria-hidden="true">{ICONS[status]}</span><span class="acu-said">{label or STATES[status]}</span></span>'


def letter_html(text: str) -> str:
    """A mail, with its own line breaks."""
    return f'<p class="acu-sheet acu-text">{escape(text.strip())}</p>'


def code_html(code: str, notes: list[dict]) -> str:
    """The code with its line numbers in the margin, and each Diagnostic written under the line it names."""
    rows = []
    for number, line in enumerate(code.splitlines(), start=1):
        here = [d for d in notes if d["line"] == number]
        rows.append(f'<div{" class=bug" if here else ""}><i>{number}</i><code>{escape(line)}</code></div>')
        rows += [f'<div class="note"><i></i><p><b>{escape(d["error_type"])}</b><br>{escape(d["explanation"])}</p></div>' for d in here]
    return f'<div class="acu-code" tabindex="0" role="region" aria-label="Code">{"".join(rows)}</div>'


def steps_html(events: list[dict]) -> str:
    """One line per step, with the time since the first one: the Journal is in UTC, not in local time."""
    cells = []
    times = [datetime.fromisoformat(e["timestamp"]) for e in events]
    for e, time in zip(events, times):
        name = STEPS.get(e["step"]) or RARE_STEPS[e["step"]]
        cells.append(
            f'{icon_html(e["status"])}<span>{escape(name)}</span><span class="what">{escape(e["summary"] or "")}</span>'
            f'<span class="time">{(time - times[0]).total_seconds():.0f} s</span>'
        )
    return f'<div class="acu-steps">{"".join(cells)}</div>'


def tests_html(trace: str) -> str:
    """What each failed test expected and got, then the names of the others. Empty when the trace does not parse."""
    failing = failed_tests(trace)
    try:
        cases = list(ElementTree.fromstring(trace).iter("testcase"))
    except ElementTree.ParseError:
        return ""
    rows = []
    for case in (c for c in cases if c.get("name", "") in failing):
        said = " ".join("".join(case.itertext()).split())
        name = f'<td>{escape(case.get("name", ""))}</td>'
        if values := re.search(r"Expected: (.*), Got: (.*)", said):
            expected, got = (escape(v.strip("` ")) or "vide" for v in values.groups())
            rows.append(f'<tr>{name}<td>{expected}</td><td class="got">{got}</td></tr>')
        else:
            rows.append(f'<tr>{name}<td colspan="2" class="got">{escape(said)}</td></tr>')
    table = f'<table class="acu-tests"><tr><th>Test échoué</th><th>Attendu</th><th>Obtenu</th></tr>{"".join(rows)}</table>' if rows else ""
    passed = [c.get("name", "") for c in cases if c.get("name", "") not in failing]
    return table + (f'<p class="acu-meta">Tests réussis : {escape(", ".join(passed))}</p>' if passed else "")


def is_pinned(diagnostic: dict, ticket: Ticket) -> bool:
    """Whether the line named by the Diagnostic exists in the code of the student."""
    return 1 <= diagnostic["line"] <= len(ticket.code_files.get(diagnostic["file"], "").splitlines())


def problem_html(number: int, record: dict, ticket: Ticket) -> str:
    test = f", {record['failed_test']}" if record["failed_test"] else ""
    parts = [f"<h3>Problème {number} : {escape(CATEGORIES[record['category']].lower() + test)}</h3><p>{escape(record['summary'])}</p>"]
    if is_waiting(record):
        parts.append("<p>Problème annexe, sans lien avec le Ticket d'origine : il n'est pas traité</p>")
    elif record.get("origin"):
        parts.append(f"<p>Suite du problème {record['origin']} du Ticket d'origine</p>")
    if d := record["diagnostic"]:
        parts.append(f'<p class="where">{escape(d["file"])}, ligne {d["line"]}, {escape(d["function"])}</p>')
        if not is_pinned(d, ticket):  # otherwise the explanation is written in the code
            parts.append(f"<p>{escape(d['error_type'])} : {escape(d['explanation'])}</p>")
    if record["critique"]:
        critique = Critique(**record["critique"])
        parts.append(f"<p>Critique : {verdict(critique)}. {escape(critique.reason)}</p>")
    return f'<section class="acu-problem">{"".join(parts)}</section>'


def results_html(metrics: dict) -> str:
    """The best variant of a campaign, compared with the first one."""
    first, best = next(iter(metrics)), max(metrics, key=lambda v: metrics[v]["success_rate"]["mean"])
    cells = []
    for label, key, scale, unit in (
        ("Tickets réussis", "success_rate", 100, " %"),
        ("Tokens par Ticket", "tokens_per_ticket", 1, ""),
        ("Calcul par Ticket", "compute_s_per_ticket", 1, " s"),
    ):
        value, reference = (f"{metrics[v][key]['mean'] * scale:.0f}{unit}" for v in (best, first))
        cells.append(f"<div><dt>{label}</dt><dd>{value}{f'<small>{reference} avec {escape(first)}</small>' if best != first else ''}</dd></div>")
    size = f"{metrics[best]['tickets']} Tickets, lancers : {metrics[best]['runs']}"
    return f'<h2 class="acu-part">Meilleur agent : {escape(best)}</h2><p class="acu-meta">{size}</p><dl class="acu-figures">{"".join(cells)}</dl>'


def show_mail(ticket: Ticket, records: list[dict], earlier: bool) -> None:
    """What the student sent. Once a line is found, the code opens first, with the Diagnostic under that line."""
    st.html('<h2 class="acu-part">Ce que l\'élève a envoyé</h2>')
    found = [r["diagnostic"] for r in records if r["diagnostic"] and is_pinned(r["diagnostic"], ticket)]
    names = ["Mail", *map(plain, ticket.code_files), *(["Trace"] if ticket.trace else [])]
    opened = plain(found[0]["file"]) if found else "Mail"
    tabs = st.tabs(names, default=opened, key=f"sent-{ticket.id}-{opened}")  # a new key applies the new default
    with tabs[0]:
        st.html(letter_html(ticket.body))
    for tab, (name, code) in zip(tabs[1:], ticket.code_files.items()):
        with tab:
            if earlier:
                st.html('<p class="acu-meta">Mail sans pièce jointe : ce code vient du mail précédent</p>')
            st.html(code_html(code, [d for d in found if d["file"] == name]))
    if ticket.trace:
        with tabs[-1]:
            table = tests_html(ticket.trace)
            if table:
                st.html(table)
            with st.expander("Trace complète", expanded=not table):
                st.code(ticket.trace, language=None, wrap_lines=True)


def show_cost(folder: Path, events: list[dict]) -> None:
    ids = {e["call_id"] for e in events if e["call_id"]}
    calls = [c for c in read_costs(OUT) if c["call_id"] in ids]
    tokens, seconds = sum(int(c["total_tokens"]) for c in calls), sum(int(c["latency_ms"]) for c in calls) / 1000
    st.caption(f"{len(calls)} appels au modèle local, {tokens} tokens, {seconds:.0f} s de calcul, fichiers dans {folder}")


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
    text = st.text_area("Brouillon, modifiable avant l'envoi", proposal, height="content", key=f"draft-{folder}-{hash(proposal)}")
    changed = text.strip() != proposal
    choices = st.container(horizontal=True)
    if choices.button("Valider ma version" if changed else "Valider la réponse", type="primary"):
        decide(ticket_id, variant, "edit", message=text) if changed else decide(ticket_id, variant, "approve")
    if any(is_waiting(r) for r in records) and choices.button("Traiter le Problème annexe"):
        decide(ticket_id, variant, "treat_side")
    with choices.popover("Rejeter la réponse"):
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
        st.info("L'agent travaille, compte une à trois minutes avec le modèle local", icon=":material/hourglass_top:")
    else:
        st.info("En attente : un autre Ticket est en cours de traitement", icon=":material/hourglass_top:")
    st.html(steps_html(events))


def show_work(ticket: Ticket, variant: str, folder: Path, records: list[dict]) -> None:
    """What the Agent did, and what the Assistant has to do now."""
    st.html('<h2 class="acu-part">Ce que l\'agent a fait</h2>')
    job = worker()[1].get(folder)
    if job and not job.done():
        show_progress(folder, job)
        return
    if job and job.exception():
        st.error(f"Le traitement s'est arrêté : {plain(str(job.exception()))}")
    now, events = situation(folder), read_events(folder)
    if now == "new":
        st.info("Ce Ticket n'est pas encore traité avec cet agent : lance-le depuis le menu de gauche")
        return
    if now == "stopped" and not (job and job.exception()):
        st.warning("Le traitement s'est interrompu avant le Brouillon : relance-le depuis le menu de gauche", icon=":material/warning:")

    if now == "rejected":
        st.error("Rejet nétiquette : aucun appel au modèle, l'élève doit renvoyer son Ticket", icon=":material/block:")
        st.html(letter_html((folder / "rejection.md").read_text(encoding="utf-8")))
    for e in events:
        if e["step"] == "prepare" and e["status"] == "partial":
            st.warning(plain(e["summary"].capitalize()), icon=":material/warning:")
    review = read_json(folder / "netiquette_review.json")
    for failure in review["failures"] if review else []:
        rule = f"Nétiquette à relire, {failure['rule']} : {FUZZY_RULES[failure['rule']]}"
        st.html(f'<p class="acu-text">{escape(rule)}<br>{escape(failure["reason"])}</p>')
    if records:
        st.html("".join(problem_html(number, record, ticket) for number, record in enumerate(records, start=1)))
    if now == "waiting":
        show_decision(ticket.id, variant, folder, records)
    if now == "decided":
        decision = read_json(folder / "decision.json")
        if decision["action"] == "reject":
            st.error("Brouillon rejeté, rien à envoyer", icon=":material/block:")
            st.html(f'<p class="acu-text">Raison : {escape(decision["comment"])}</p>')
        else:
            st.success("Réponse validée, prête à envoyer", icon=":material/check:")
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
    if metrics := read_json(folder.parent / "metrics.json"):
        st.html(results_html(metrics))
    left, right = st.columns([3, 2], gap="medium")
    detail = st.expander("Durée des appels et tableaux de coûts")
    for place, name, alt in (
        (left, "succes", "Taux de succès par agent"),
        (right, "cumul", "Tokens et calcul cumulés par agent"),
        (right, "boxplots", "Tokens et calcul par Ticket et par agent"),
        (detail, "histogrammes", "Durée des appels au modèle par agent"),
    ):
        if (folder / f"{name}.png").exists():
            place.image(str(folder / f"{name}.png"), alt=alt)
    detail.markdown((folder / "couts.md").read_text(encoding="utf-8"))


def page() -> None:
    st.set_page_config(page_title="ACU Copilot", layout="wide")
    st.html(STYLE)
    with st.sidebar:
        st.html('<p class="acu-brand">ACU Copilot</p>')
        folders = [name for name in FOLDERS if any((DATA / name).glob("*.eml"))]
        chosen = st.selectbox("Jeu de Tickets", folders, format_func=FOLDERS.get)
        path = st.selectbox("Ticket", sorted((DATA / chosen).glob("*.eml"), key=lambda p: p.stem), format_func=lambda p: p.stem)
        variant = st.selectbox("Agent", CONFIGURATIONS, index=CONFIGURATIONS.index("critique"), format_func=VARIANTS.get)
    sent = read_ticket(path)
    folder = ticket_dir(sent.id, OUT, variant, 1)
    ticket = with_earlier_files(sent, folder, serializer())  # the code the Agent reads
    job = worker()[1].get(folder)
    with st.sidebar:
        original = original_id(ticket.id)
        if original and not (folder.with_name(original) / "draft.md").exists():
            st.warning(f"Réouverture : traite et valide d'abord {original} avec le même agent")
        again = situation(folder) != "new"
        if st.button(
            "Traiter à nouveau" if again else "Traiter le Ticket", type="secondary" if again else "primary",
            disabled=bool(job and not job.done()), width="stretch",
        ):  # fmt: skip
            start(folder, process_ticket, sent, OUT, variant, chat=ollama_chat)
            st.rerun()

    work, results = st.tabs(["Ticket", "Résultats"])
    with work:
        st.html(
            f'<header class="acu-head"><h1 class="acu-subject">{escape(ticket.subject)}</h1>'
            f'<p class="acu-meta">{escape(ticket.id)}, de {escape(ticket.sender)}</p></header>'
        )
        records = read_json(folder / "problems.json") or []
        left, right = st.columns(2, gap="medium")
        with left:
            show_mail(ticket, records, earlier=ticket != sent)
        with right:
            show_work(ticket, variant, folder, records)
    with results:
        show_results()
