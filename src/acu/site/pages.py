"""
The HTML of the demonstration site. Every function takes plain data and returns text.

Student and model text is untrusted: every value goes through escape(). The site also
forbids inline scripts (see server.HEADERS), so a forgotten escape could not run code.
"""

import json
import re
from difflib import SequenceMatcher
from datetime import datetime
from html import escape
from urllib.parse import quote
from xml.etree import ElementTree

from acu.campaign import METRICS
from acu.evaluate import ExpectedProblem
from acu.folder import Contents, ProblemRecord
from acu.journal import STATES
from acu.model import MODEL
from acu.netiquette import FUZZY_RULES, split_subject
from acu.nodes.critique import verdict
from acu.schemas import Diagnostic, Ticket
from acu.site.progress import CODE, LABELS, graph_svg, moment, node_of, shape, step_name
from acu.ticket import failed_tests

SETS = {"exemples": "Exemples", "reouvertures": "Réouvertures", "dev": "Jeu de réglage", "tickets": "Jeu de mesure"}
AGENTS = {
    "base": "lit le mail et le code, puis répond",
    "tools": "compile et exécute le code avant de répondre",
    "critique": "exécute le code, puis relit sa propre réponse",
    "planner": "comme critique, avec un plan choisi par le modèle",
    "memory": "comme planner, avec les cas déjà validés",
}
CATEGORIES = {"trace": "Test échoué", "code": "Question sur le code", "notation": "Notation", "out_of_scope": "Hors périmètre"}
SITUATIONS = {"waiting": "à valider", "decided": "traité", "rejected": "rejet nétiquette", "stopped": "interrompu", "running": "en cours"}
FIGURES = {
    "succes": "Taux de succès par agent",
    "cumul": "Tokens et calcul cumulés par agent",
    "boxplots": "Tokens et calcul par Ticket et par agent",
    "histogrammes": "Durée des appels au modèle par agent",
}
LOWER_IS_BETTER = {"leak_rate", "tokens_per_ticket", "compute_s_per_ticket"}
COMPARED = ("success_rate", "category_rate", "location_rate", "leak_rate", "tokens_per_ticket", "compute_s_per_ticket")
CHECKS = {"category": "Catégorie", "test": "Test échoué nommé", "located": "Bug localisé", "error_type": "Type de bug"}
SPEEDS = (1, 2, 5, 10, 20, 50, 100, 200)  # a replay lasts about 12 seconds

# 24 x 24 outlines, drawn with the color of the text around them.
ICONS = {
    "ok": "M5 12.5l4.5 4.5L19 7.5", "retry": "M4 12a8 8 0 1 0 2.5-5.8M4 4v4.5h4.5", "partial": "M12 4L2.8 20h18.4zM12 10v4.5M12 17.2v.1",
    "error": "M6 6l12 12M18 6L6 18", "back": "M14.5 5.5L8 12l6.5 6.5", "next": "M9.5 5.5L16 12l-6.5 6.5",
}  # fmt: skip
C_TOKENS = re.compile(
    r"(?P<note>/\*.*?(?:\*/|\Z)|//[^\n]*)|(?P<text>\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|\b\d[\w.]*)"
    r"|(?P<word>\b(?:if|else|for|while|do|switch|case|default|break|continue|return|goto|sizeof|struct|enum|union|typedef|static|const"
    r"|extern|unsigned|signed|void|char|short|int|long|float|double|size_t|ssize_t|bool|NULL)\b|^[ \t]*\#[ \t]*\w+)",
    re.DOTALL | re.MULTILINE,
)


def link(*parts: str, **query: str) -> str:
    path = "/" + "/".join(quote(part, safe="") for part in parts)
    return escape(path + ("?" + "&".join(f"{k}={quote(str(v))}" for k, v in query.items()) if query else ""))


def icon(name: str, label: str = "") -> str:
    """An outline, and what it means for a screen reader."""
    said = f'<span class="said-only">{escape(label)}</span>' if label else ""
    return f'<svg class="icon {name}" viewBox="0 0 24 24" aria-hidden="true"><path d="{ICONS[name]}"/></svg>{said}'


def duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest:02d} s" if minutes else f"{rest} s"


def layout(title: str, body: str, current: str, inbox: str = "", bare: bool = False) -> str:
    """A page of the site. A bare page has only its body: no pages on the side, nothing to skip."""
    tabs = "".join(
        f'<a href="{path}"{" aria-current=page" if name == current else ""}>{name}</a>' for path, name in (("/tickets", "Tickets"), ("/resultats", "Rapport"))
    )
    return (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(title)}, ACU Copilot</title><link rel="icon" href="/static/icon.svg" type="image/svg+xml">'
        '<link rel="preload" href="/static/source-sans.woff2" as="font" type="font/woff2" crossorigin>'
        '<link rel="stylesheet" href="/static/site.css"><script src="/static/site.js" defer></script></head><body>'
        + (body if bare else '<a class="skip" href="#main">Aller au contenu</a>'
        f'<header class="top"><a class="brand" href="/">ACU Copilot</a><button type="button" class="find" aria-haspopup="dialog">Aller à<kbd>Ctrl K</kbd></button><nav aria-label="Pages">{tabs}</nav><p>{MODEL}, sur cette machine</p></header>'
        f'{inbox}<main id="main">{body}</main>')
        + "</body></html>"
    )


# --- what the student sent -------------------------------------------------


def reflow(text: str) -> str:
    """
    Join the lines a mail client cut at a fixed width, so the mail fits any column.

    A line is joined to the previous one when it starts with a lowercase letter and the previous one does not end a
    sentence or look like code. Blank lines, greetings, lists and code keep their own lines.
    """
    lines: list[str] = []
    for line in text.strip().splitlines():
        before = lines[-1] if lines else ""
        if before.strip() and line[:1].islower() and not before.rstrip().endswith((".", "!", "?", ":", ";", "{", "}", ",")) and not before.startswith((" ", "\t", "-", "*")):
            lines[-1] = f"{before.rstrip()} {line.strip()}"
        else:
            lines.append(line)
    return "\n".join(lines)


def letter_html(text: str) -> str:
    """A mail: its paragraphs and lists kept, the lines cut by the mail client joined again."""
    return f'<p class="sheet letter">{escape(reflow(text))}</p>'


def subject_html(subject: str) -> str:
    """A subject as the inbox shows it: its tags as chips, then its summary."""
    tags, summary = split_subject(subject)
    chips = "".join(f'<span class="tag">{escape(t)}</span>' for t in re.findall(r"\[([^\]]*)\]", tags))
    return chips + escape(summary or subject)


def c_lines(code: str) -> list[str]:
    """The code as HTML, line by line: comments, literals and keywords are marked. A comment can cover several lines."""
    parts, end = [], 0
    for token in C_TOKENS.finditer(code):
        parts.append(escape(code[end : token.start()]))
        parts.append("\n".join(f'<span class="c-{token.lastgroup}">{escape(piece)}</span>' for piece in token[0].split("\n")))
        end = token.end()
    return "".join([*parts, escape(code[end:])]).split("\n")


def code_html(code: str, notes: list[Diagnostic], truths: list[ExpectedProblem] = (), after: str = "", name: str = "") -> str:
    """
    The code with its line numbers, and each Diagnostic written in red under the line it names.

    The annotated truth, when there is one, is written in blue. <after> is the node that finds the Diagnostic.
    """
    rows = []
    code = "\n".join(code.splitlines())  # the same lines as numerate(), which the model reads
    for number, line in enumerate(c_lines(code), start=1):
        here = [d for d in notes if d.line == number]
        expected = [p for p in truths if p.line == number]
        kind = " bug" if here else " truth" if expected else ""
        rows.append(f'<div class="line{kind}" data-after="{after if here else ""}"><i>{number}</i><code>{line}</code></div>')
        rows += [
            f'<div class="note bug" data-after="{after}"><i></i><p><b>{escape(d.error_type)}</b> {escape(d.explanation)}</p></div>' for d in here
        ]
        rows += [f'<div class="note truth"><i></i><p><b>Réponse attendue</b> {escape(p.error_type)}, {escape(p.function)}</p></div>' for p in expected]
    listing = f'<div class="sheet listing" tabindex="0" role="region" aria-label="Code">{"".join(rows)}</div>'
    if not name:
        return listing
    count = len(code.split("\n"))
    bar = (
        f'<p class="file-bar"><b>{escape(name)}</b><span>{count} ligne{"s" if count > 1 else ""}</span>'
        f'<button type="button" class="copy" data-copy="{escape(code)}">Copier</button></p>'
    )
    return f'<div class="file">{bar}{listing}</div>'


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
    head = "<tr><th>Test échoué</th><th>Attendu</th><th>Obtenu</th></tr>"
    table = f'<div class="sheet"><table class="tests">{head}{"".join(rows)}</table></div>' if rows else ""
    passed = [c.get("name", "") for c in cases if c.get("name", "") not in failing]
    return table + (f'<p class="meta">Tests réussis : {escape(", ".join(passed))}</p>' if passed else "")


def is_pinned(diagnostic: Diagnostic, ticket: Ticket) -> bool:
    """Whether the line named by the Diagnostic exists in the code of the student."""
    return 1 <= diagnostic.line <= len(ticket.code_files.get(diagnostic.file, "").splitlines())


def sent_html(ticket: Ticket, records: list[ProblemRecord], configuration: str, earlier: bool = False, truths: list[ExpectedProblem] = ()) -> str:
    """The mail, each file and the trace, one tab each. The tab that shows a bug opens first."""
    found = [r.diagnostic for r in records if r.diagnostic and is_pinned(r.diagnostic, ticket)]
    after = node_of("diagnose", configuration)
    note = '<p class="meta">Mail sans pièce jointe : ce code vient du mail précédent</p>' if earlier else ""
    panels = {"Mail": letter_html(ticket.body)}
    for name, code in ticket.code_files.items():
        panels[name] = note + code_html(code, [d for d in found if d.file == name], [p for p in truths if p.file == name], after, name)
    if ticket.trace:
        table = tests_html(ticket.trace)
        panels["Trace"] = f'{table}<details{"" if table else " open"}><summary>Trace complète</summary><pre class="sheet">{escape(ticket.trace)}</pre></details>'
    opened = next((d.file for d in found), next((p.file for p in truths if p.file in ticket.code_files), "Mail"))
    tabs = "".join(
        f'<input type="radio" name="sent" id="sent-{i}"{" checked" if name == opened else ""}><label for="sent-{i}">{escape(name)}</label>'
        f'<div class="panel">{html}</div>'
        for i, (name, html) in enumerate(panels.items())
    )
    return f'<section class="sent"><h2>Ce que l\'élève a envoyé</h2><div class="tabs">{tabs}</div></section>'


# --- what the Agent did ----------------------------------------------------


def problem_html(number: int, record: ProblemRecord, ticket: Ticket, configuration: str) -> str:
    p = record.problem
    test = f", {p.failed_test}" if p.failed_test else ""
    parts = [f"<h3>Problème {number} : {escape(CATEGORIES[p.category].lower() + test)}</h3><p>{escape(p.summary)}</p>"]
    if p.is_waiting():
        parts.append("<p>Problème annexe, sans lien avec le Ticket d'origine : il n'est pas traité</p>")
    elif origin := getattr(p, "origin", None):
        parts.append(f"<p>Suite du problème {origin} du Ticket d'origine</p>")
    if d := record.diagnostic:
        said = f'<p class="where">{escape(d.file)}, ligne {d.line}, {escape(d.function)}</p>'
        if not is_pinned(d, ticket):  # otherwise the explanation is written in the code
            said += f"<p>{escape(d.error_type)} : {escape(d.explanation)}</p>"
        parts.append(f'<div data-after="{node_of("diagnose", configuration)}">{said}</div>')
    if critique := record.critique:
        parts.append(f'<p data-after="critique">Critique : {verdict(critique)}. {escape(critique.reason)}</p>')
    return f'<section class="problem" data-after="classify">{"".join(parts)}</section>'


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.?!])\s+", text.strip()) if s]


def revision_html(revision: dict) -> str:
    """A Draft refused by the Critique, then rewritten, as a diff of sentences: what went out, what came in, what stayed."""
    before, after = sentences(revision["before"]), sentences(revision["after"])
    rows, gone, new = [], 0, 0
    for op, i, j, k, m in SequenceMatcher(a=before, b=after, autojunk=False).get_opcodes():
        if op == "equal":
            rows += [f'<li class="same"><span class="sign" aria-hidden="true"></span><span>{escape(t)}</span></li>' for t in before[i:j]]
            continue
        rows += [f'<li class="del"><span class="sign" aria-hidden="true">−</span><del>{escape(t)}</del></li>' for t in before[i:j]]
        rows += [f'<li class="ins"><span class="sign" aria-hidden="true">+</span><ins>{escape(t)}</ins></li>' for t in after[k:m]]
        gone, new = gone + j - i, new + m - k
    critique = revision["critique"]
    count = f'{gone} phrase{"s" if gone > 1 else ""} retirée{"s" if gone > 1 else ""}, {new} ajoutée{"s" if new > 1 else ""}'
    return (
        f'<section class="revision" data-after="critique"><h3>Problème {revision["problem"]}, révision {revision["round"]}</h3>'
        f'<p class="rule">Critique : {verdict(critique)}. {escape(critique.reason)}</p>'
        f'<div class="diff"><p class="diff-head"><b>Brouillon</b><span>{count}</span></p><ol>{"".join(rows)}</ol></div></section>'
    )


def step_row(e: dict, time: str, facts: str = "") -> str:
    """
    One event as a card on a rail: what ran, who did it, what it said, when.

    A step with a model call is the model's; the Assistant decides in validate; everything else is code.
    """
    kind = "human" if e["step"] in ("validate", "side") else "model" if e.get("call_id") else "code"
    return (
        f'<li class="{kind} {e["status"]}"><span class="rail">{icon(e["status"], STATES[e["status"]])}</span><div class="card">'
        f'<p><b>{escape(step_name(e["step"]))}</b><em class="kind">{SHORT[kind]}</em><time>{time}</time></p>'
        f'<span>{escape(e["summary"] or "")}{f"<small>{facts}</small>" if facts else ""}</span></div></li>'
    )


SHORT = {"model": "modèle", "code": "code", "human": "Assistant"}


def steps_html(events: list[dict], doing: str = "") -> str:
    """
    One card per event, with the time since the first one: the Journal is in UTC, not in local time.

    While the Agent works, <doing> names the step that runs: it gets an open card at the end, and the browser counts its time.
    """
    times = [datetime.fromisoformat(e["timestamp"]) for e in events]
    rows = "".join(step_row(e, duration((time - times[0]).total_seconds())) for e, time in zip(events, times))
    if doing:
        rows += (
            f'<li class="running"><span class="rail"><i class="spin" aria-hidden="true"></i></span><div class="card">'
            f'<p><b>{escape(doing)}</b><em class="kind">en cours</em><time class="clock">0 s</time></p><span class="thinking">L\'agent travaille</span></div></li>'
        )
    return f'<ol class="steps{" live" if doing else ""}">{rows}</ol>'


# --- the plan of the Agent, as a list of tasks ------------------------------

# The words of step_label in acu.nodes.plan: the Journal holds the plan only as these lines.
PLANNED = re.compile(r"étape (\d+) : (\w+), problème (\d+)")
ACTIONS = {
    "compile_code": ("Compiler le code", "code", "bac à sable"),
    "run_tests": ("Lancer les tests", "code", "bac à sable"),
    "check_style": ("Vérifier le style", "code", "bac à sable"),
    "diagnose": ("Chercher la ligne fautive", "model", "modèle"),
}
PLAN_STATES = {"done": "faite", "failed": "en erreur", "current": "en cours", "waiting": "à faire"}
MARKS = {
    "done": '<circle cx="12" cy="12" r="9"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
    "failed": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5l5 5M14.5 9.5l-5 5"/>',
    "current": '<circle cx="12" cy="12" r="9" stroke-dasharray="3.2 3"/><circle class="dot" cx="12" cy="12" r="2.5"/>',
    "waiting": '<circle cx="12" cy="12" r="9"/>',
}


def mark(status: str) -> str:
    """The round mark of a task: every state draws it, and the browser shows the one of the current state."""
    drawn = "".join(f'<g class="{name}">{shape}</g>' for name, shape in MARKS.items())
    return f'<svg class="mark" viewBox="0 0 24 24" aria-hidden="true">{drawn}</svg><span class="said-only">{PLAN_STATES[status]}</span>'


def plan_html(events: list[dict], running: bool) -> str:
    """
    The plan that the Agent chose, one task per Problem, with each step done or still to do.

    It is read from the Journal, so the live view, the page after the processing and the replay show the same plan.
    Each step keeps the number of events after which it was planned and done: the replay uses them.
    """
    planned, done = {}, {}
    for count, e in enumerate(events, start=1):
        found = PLANNED.fullmatch(e["summary"] or "")
        if found and e["step"] == "plan":
            planned[int(found[1])] = (found[2], int(found[3]), count)
        elif found and e["step"] == "execute":
            done[int(found[1])] = ("done" if e["status"] == "ok" else "failed", count)
    if not planned:
        return ""
    open_steps = [n for n in sorted(planned) if n not in done]
    current = open_steps[0] if running and open_steps and events[-1]["step"] in ("plan", "execute") else None
    tasks: dict[int, list[str]] = {}
    statuses: dict[int, list[str]] = {}
    for n in sorted(planned):
        action, problem, at = planned[n]
        status, finished = done.get(n, ("current" if n == current else "waiting", 0))
        label, kind, tool = ACTIONS.get(action, (action, "code", ""))
        statuses.setdefault(problem, []).append(status)
        tasks.setdefault(problem, []).append(
            f'<li data-step="{n}" data-status="{status}" data-planned="{at}" data-done="{finished}" data-final="{status}">'
            f'{mark(status)}<span>{escape(label)}</span><em class="tool {kind}">{tool}</em></li>'
        )
    rows = []
    for problem, steps in tasks.items():
        seen = statuses[problem]
        status = "failed" if "failed" in seen else "done" if set(seen) == {"done"} else "current" if "current" in seen else "waiting"
        rows.append(
            f'<li class="task" data-problem="{problem}" data-status="{status}"><details open><summary>{mark(status)}<b>Problème {problem}</b>'
            f'<span class="pill">{PLAN_STATES[status]}</span></summary><ol class="subtasks">{"".join(steps)}</ol></details></li>'
        )
    finished, total = sum(n in done for n in planned), len(planned)
    return (
        f'<section class="plan" aria-label="Plan de l\'agent" data-planned="{min(at for *_, at in planned.values())}">'
        f'<div class="plan-head"><h3>Plan de l\'agent</h3><p class="count">{finished} étape{"s" if finished > 1 else ""} faite{"s" if finished > 1 else ""} sur {total}</p></div>'
        f'<div class="bar" role="progressbar" aria-label="Étapes faites" aria-valuemin="0" aria-valuemax="{total}" aria-valuenow="{finished}"><i></i></div>'
        f'<ol class="tasks">{"".join(rows)}</ol></section>'
    )


ROLES = {
    "read": "lit le mail, le code joint et la trace de la moulinette",
    "netiquette": "vérifie les règles de forme du mail qu'un programme peut contrôler",
    "netiquette_review": "juge les règles de forme qui demandent de lire le mail",
    "classify": "range chaque Problème dans une Catégorie",
    "plan": "choisit les étapes à suivre pour chaque Problème",
    "execute": "suit le plan : compile, exécute, puis cherche la ligne fautive",
    "investigate": "compile et exécute le code de l'élève dans un conteneur isolé",
    "diagnose": "cherche la ligne fautive et le type de bug",
    "recall": "cherche des cas proches déjà validés par un Assistant",
    "draft": "écrit un indice qui mène l'élève à la ligne, sans donner la correction",
    "critique": "relit le Brouillon et le refuse s'il donne la correction",
    "prepare": "range le Brouillon et les Problèmes pour l'Assistant",
    "validate": "l'Assistant valide, modifie ou rejette le Brouillon",
    "write": "écrit la réponse envoyée à l'élève",
    "reject": "répond que le mail ne respecte pas la nétiquette",
}
WHO = {"model": "Appel au modèle", "code": "Code", "human": "Décision humaine"}


def details_html(events: list[dict], configuration: str, calls: dict[str, dict], states: dict[str, str]) -> str:
    """
    What happened at each node, shown when the node is chosen on the graph.

    The time of a step is the time since the event before it. <calls> are the rows of costs.csv, by call id.
    """
    times = [datetime.fromisoformat(e["timestamp"]) for e in events]
    sections = []
    for node in shape(configuration)[0]:
        rows = []
        for i, e in enumerate(events):
            if node_of(e["step"], configuration) != node:
                continue
            call = calls.get(e["call_id"] or "")
            facts = (
                f'{int(call["total_tokens"])} tokens, {escape(call["model"])}, réponse en {duration(int(call["latency_ms"]) / 1000)}' if call else ""
            )
            took = (times[i] - times[i - 1]).total_seconds() if i else 0
            rows.append(step_row(e, duration(took), facts))
        if not rows:
            rows.append(f'<li class="none">{"Étape sautée dans ce traitement" if states.get(node) == "skipped" else "Étape pas encore passée"}</li>')
        kind = "code" if node in CODE else "human" if node == "validate" else "model"
        sections.append(
            f'<section class="detail" id="etape-{node}" aria-label="Étape {LABELS[node]}" hidden><h3>{LABELS[node]}</h3>'
            f'<p class="role"><span class="{kind}">{WHO[kind]}</span> {escape(ROLES[node])}</p><ol class="steps">{"".join(rows)}</ol></section>'
        )
    return "".join(sections)


def player_html(moments: list[dict]) -> str:
    """The controls that show a past processing again. It always says that it is a replay, and how fast."""
    total = moments[-1]["at"]
    speed = next((s for s in SPEEDS if s >= total / 12), SPEEDS[-1])
    choices = [(s, f"×{s}") for s in (1, 10, 50) if s != speed] + [(speed, f"auto, ×{speed}")]
    speeds = "".join(f'<button type="button" data-speed="{s}" aria-pressed="{str(s == speed).lower()}">{label}</button>' for s, label in sorted(choices))
    return (
        f'<div class="player" data-moments="{escape(json.dumps(moments, ensure_ascii=False))}" data-speed="{speed}">'
        '<button type="button" class="play">Revoir le traitement</button>'
        f'<div class="track"><input type="range" min="0" max="{total}" step="any" value="{total}" aria-label="Moment du traitement"><div class="ticks" aria-hidden="true"></div></div>'
        f'<output>{duration(total)}</output><p class="said">{escape(moments[-1]["said"])}</p>'
        f'<div class="note"><p class="meta">Rejeu d\'un traitement enregistré, vitesse <span class="speed">×{speed}</span></p>'
        f'<div class="speeds" role="group" aria-label="Vitesse du rejeu">{speeds}</div></div></div>'
    )


def agent_html(configuration: str, now: dict, controls: str, below: str, reopened: bool = False, details: str = "", plan: str = "") -> str:
    """The band with the graph: what starts the Agent above, the live line or the replay below. A node opens its <details>, the plan follows."""
    key = '<p class="key"><span class="model">appel au modèle</span><span class="code">code</span><span class="human">décision humaine</span></p>'
    drawing = f'<div class="scroll" tabindex="0" role="region" aria-label="Graphe de l\'agent">{graph_svg(configuration, now, reopened, bool(details))}</div>'
    hint = '<p class="hint">Choisir une étape du graphe pour voir ce qu\'elle a fait</p>' if details else ""
    return f'<section class="agent" aria-labelledby="agent-titre"><h2 class="said-only" id="agent-titre">Traitement par l\'agent</h2><div class="controls">{controls}{key}</div>{drawing}{hint}<div id="details">{details}</div><div id="plan">{plan}</div>{below}</section>'


def agents_html(address: tuple[str, ...], current: str) -> str:
    """The choice of the Agent. Each one has its own address, so a link opens the same view."""
    links = "".join(f'<a href="{link(*address, agent=name)}"{" aria-current=true" if name == current else ""}>{name}</a>' for name in AGENTS)
    return f'<div class="choose"><nav class="choice" aria-label="Choix de l\'agent">{links}</nav><p>{AGENTS[current]}</p></div>'


def decision_html(action: str, proposal: str, records: list[ProblemRecord], typed: str | None, rejecting: bool) -> str:
    """The Draft, editable, and the choices of the Assistant."""
    side = '<button name="action" value="treat_side">Traiter le Problème annexe</button>' if any(r.problem.is_waiting() for r in records) else ""
    return (
        f'<form class="decision" method="post" action="{action}" data-after="draft"><label for="message">Brouillon, modifiable avant l\'envoi</label>'
        f'<textarea id="message" name="message" rows="7" data-proposal="{escape(proposal)}">\n{escape(proposal if typed is None else typed)}</textarea>'
        f'<div class="buttons"><button class="main" name="action" value="send"><span class="label">Valider la réponse</span><kbd>Ctrl ↵</kbd></button>{side}</div>'
        '<p class="keys"><kbd>Ctrl</kbd> ou <kbd>⌘</kbd> + <kbd>Entrée</kbd> valide, <kbd>R</kbd> rejette</p></form>'
        f'<details class="reject" data-after="draft"{" open" if rejecting else ""}><summary>Rejeter la réponse <kbd>R</kbd></summary><form method="post" action="{action}">'
        '<label for="comment">Raison du rejet</label><input id="comment" name="comment" required autocomplete="off">'
        '<button name="action" value="reject">Rejeter</button></form></details>'
    )


def work_html(
    ticket: Ticket, configuration: str, state: str, contents: Contents, events: list[dict], action: str, crash: str = "", typed: str | None = None, error: str = "",
    revisions: list[dict] = (), following: str | None = None, fresh: bool = False,
) -> str:  # fmt: skip
    """What the Agent found and answered, and what the Assistant has to do now. <contents> is the Dossier du Ticket."""
    records = contents.problems
    parts = []
    if crash:
        parts.append(f'<p class="alert error" role="alert">{icon("error")}Le traitement s\'est arrêté : {escape(crash)}</p>')
    if error:
        parts.append(f'<p class="alert error" role="alert">{icon("error")}Décision refusée : {escape(error)}</p>')
    if state == "new" and not crash:
        parts.append(f'<p class="alert">Ce Ticket n\'est pas encore traité avec l\'agent {configuration}</p>')
    if state == "running":
        parts.append('<p class="alert">La réponse s\'affichera ici</p>')
    if state == "stopped" and not crash:
        parts.append(f'<p class="alert">{icon("partial")}Le traitement s\'est interrompu avant le Brouillon</p>')
    if state == "rejected":
        parts.append(f'<p class="alert">{icon("error")}Rejet nétiquette : aucun appel au modèle, l\'élève doit renvoyer son Ticket</p>{letter_html(contents.rejection)}')
    if state in ("waiting", "decided"):
        parts += [
            f'<p class="alert">{icon("partial")}{escape(e["summary"].capitalize())}</p>' for e in events if e["step"] == "prepare" and e["status"] == "partial"
        ]
        parts += [
            f'<p class="rule">Nétiquette à relire, {escape(f.rule)} : {escape(FUZZY_RULES[f.rule])}<br>{escape(f.reason)}</p>'
            for f in (contents.review.failures if contents.review else [])
        ]
        parts += [problem_html(number, record, ticket, configuration) for number, record in enumerate(records, start=1)]
        parts += [revision_html(revision) for revision in revisions]
    if state == "waiting":
        parts.append(decision_html(action, contents.proposal, records, typed, rejecting=bool(error) and typed is None))
    if state == "decided":
        go = f'<a class="button main" href="{following}">Ticket suivant</a>' if following else ""
        done = f' class="alert done{" fresh" if fresh else ""}" role="status"'
        if contents.decision.action == "reject":
            parts.append(f'<p{done}>{icon("error")}<span>Brouillon rejeté, rien à envoyer. Raison : {escape(contents.decision.comment or "")}</span>{go}</p>')
        else:
            parts.append(f'<div data-after="draft"><p{done}>{icon("ok")}<span>Réponse validée, prête à envoyer</span>{go}</p>{letter_html(contents.draft)}</div>')
    return f'<section class="work"><h2>Ce que l\'agent a fait</h2>{"".join(parts)}</section>'


def journal_html(events: list[dict], cost: str, opened: bool, doing: str = "") -> str:
    """The Journal. While the Agent works, the browser fills the same list; closed, its title says how long it took."""
    took = (datetime.fromisoformat(events[-1]["timestamp"]) - datetime.fromisoformat(events[0]["timestamp"])).total_seconds() if events else 0
    folded = f'<span class="folded">{len(events)} étape{"s" if len(events) > 1 else ""}, {duration(took)}</span>' if events and not doing else ""
    return (
        f'<details class="journal"{" open" if opened else ""}><summary>Journal de traitement{folded}</summary>'
        f'<div id="steps">{steps_html(events, doing)}</div><p class="meta">{escape(cost)}</p></details>'
    )


# --- pages -----------------------------------------------------------------


def head_html(crumbs: list[tuple[str, str]], title: str, meta: str, before: str | None = None, following: str | None = None) -> str:
    """Where the page is, its title, and the links to its neighbors."""
    trail = "".join(f'<a href="{href}">{escape(name)}</a>' if href else f"<span>{escape(name)}</span>" for name, href in crumbs)
    near = ""
    if before or following:
        sides = (("back", "Précédent", before, "K"), ("next", "Suivant", following, "J"))
        near = "".join(f'<a href="{href}" data-key="{key.lower()}" title="Touche {key}">{icon(name)}{label}</a>' for name, label, href, key in sides if href)
        near = f'<nav class="near" aria-label="Tickets voisins">{near}</nav>'
    return f'<div class="head"><div><p class="crumbs">{trail}</p><h1>{subject_html(title)}</h1><p class="meta">{escape(meta)}</p></div>{near}</div>'


def inbox_html(name: str, rows: list[dict], current: str, agent: str) -> str:
    """The Tickets of the set beside the open one, like the messages of a mail client. The state is the one of this Agent."""
    links = []
    for row in rows:
        state = row["states"].get(agent)
        mark = f'<em class="state {state}">{SITUATIONS[state]}</em>' if state else ""
        here = " aria-current=page" if row["id"] == current else ""
        links.append(
            f'<a href="{link("tickets", name, row["id"], agent=agent)}"{here}><b>{escape(row["id"])}</b>'
            f'<span>{escape(split_subject(row["subject"])[1] or row["subject"])}</span><small>{escape(", ".join(row["files"]) or "sans pièce jointe")}</small>{mark}</a>'
        )
    return f'<nav class="inbox" aria-label="Tickets du jeu"><h2>{SETS[name]}</h2>{"".join(links)}</nav>'


def tickets_page(sets: list[str], current: str, rows: list[dict]) -> str:
    """The list of a set. Each row: id, subject, files, and the Agents that processed the Ticket."""
    choice = "".join(f'<a href="/tickets?jeu={name}"{" aria-current=true" if name == current else ""}>{SETS[name]}</a>' for name in sets)
    items = []
    for row in rows:
        states = "".join(
            f'<a class="state {state}" href="{link("tickets", current, row["id"], agent=agent)}">{agent} : {SITUATIONS[state]}</a>'
            for agent, state in row["states"].items()
        )
        items.append(
            f'<li><a class="open" href="{link("tickets", current, row["id"])}"><b>{escape(row["id"])}</b><span>{escape(row["subject"])}</span></a>'
            f'<span class="files">{escape(", ".join(row["files"]) or "sans pièce jointe")}</span><span class="states">{states}</span></li>'
        )
    filtering = '<input type="search" id="filter" placeholder="Filtrer, par exemple segfault" aria-label="Filtrer les Tickets">' if len(rows) > 10 else ""
    body = (
        '<div class="head"><div><h1>Tickets de la piscine C</h1><p class="lead">L\'agent lit le mail, exécute le code, trouve la ligne fautive '
        "et propose un indice. Un Assistant valide chaque réponse.</p></div></div>"
        f'<div class="filters"><nav class="choice" aria-label="Jeu de Tickets">{choice}</nav>{filtering}</div>'
        f'<ul class="tickets">{"".join(items)}</ul><p id="nothing" class="alert" hidden>Aucun Ticket ne correspond à ce filtre</p>'
    )
    return layout("Tickets", body, "Tickets")


INBOX = ("exemples", "reouvertures")  # the Tickets of the demo; the other sets are measured in the report
VIEWS = {"a_traiter": "À traiter", "a_valider": "À valider", "reouverts": "Réouverts", "traites": "Traités"}
DEFAULT_AGENT = "planner"


def view_of(state: str, reopened: bool) -> str:
    """Where a Ticket waits in the inbox: a Réouverture stays apart until it is answered."""
    if state in ("decided", "rejected"):
        return "traites"
    if reopened:
        return "reouverts"
    return "a_valider" if state == "waiting" else "a_traiter"


def avatar_html(name: str) -> str:
    """The initials of a sender, in the tint of the human: the name follows, so a screen reader skips them."""
    initials = "".join(word[0] for word in name.split()[:2]).upper() or "?"
    return f'<span class="avatar" aria-hidden="true">{escape(initials)}</span>'


EMPTY = {  # what an empty view means, and where to go next
    "a_traiter": ("Boîte à jour", "Aucun nouveau Ticket : l'agent a déjà pris en charge tout ce qui est arrivé.", "a_valider"),
    "a_valider": ("Aucun Brouillon en attente", "Chaque réponse préparée par l'agent a reçu une décision.", "traites"),
    "reouverts": ("Aucune Réouverture", "Aucun élève n'a rouvert de Ticket.", "a_traiter"),
    "traites": ("Rien de traité pour l'instant", "Les Tickets validés ou rejetés arrivent ici.", "a_traiter"),
}


def empty_html(view: str, counts: dict[str, int], agent: str) -> str:
    """An empty view says it is done, and points to the next view that has Tickets."""
    title, text, nearby = EMPTY[view]
    mark = icon("ok") if view != "traites" else ""
    go = f'<a href="{link("tickets", agent=agent, vue=nearby)}">{VIEWS[nearby]} ({counts[nearby]})</a>' if counts.get(nearby) else ""
    return f'<div class="empty">{mark}<p><b>{title}</b><span>{text}</span></p>{go}</div>'


def inbox_page(agent: str, view: str, rows: list[dict]) -> str:
    """
    The inbox of the Assistant: the Tickets just received, by what they wait for, for one Agent.

    A new Ticket is processed from here; a running one says what the Agent does; a click opens the Ticket.
    """
    counts = {name: sum(r["view"] == name for r in rows) for name in VIEWS}
    tabs = "".join(
        f'<a href="{link("tickets", agent=agent, vue=name)}"{" aria-current=true" if name == view else ""}>{label}'
        f'<span class="count">{counts[name]}</span></a>' for name, label in VIEWS.items()
    )
    agents = "".join(f'<a href="{link("tickets", agent=name, vue=view)}"{" aria-current=true" if name == agent else ""}>{name}</a>' for name in AGENTS)
    items = []
    for row in (r for r in rows if r["view"] == view):
        address = ("tickets", row["set"], row["id"])
        origin = f'<span class="tag reopened">Réouverture de {escape(row["original"])}</span>' if row["original"] else ""
        state = row["state"]
        if state in ("new", "stopped"):
            act = f'<form method="post" action="{link(*address, "traiter", agent=agent, depuis="boite")}"><button class="main">Traiter</button></form>'
        elif state == "running":
            act = f'<p class="doing" data-live="{link(*address, "direct", agent=agent)}">L\'agent travaille</p>'
        else:
            act = f'<a class="state {state}" href="{link(*address, agent=agent)}">{SITUATIONS.get(state, state)}</a>'
        items.append(
            f'<li class="mail {state}"><a class="open" href="{link(*address, agent=agent)}"><b>{escape(row["id"])}</b>'
            f'<span class="from">{avatar_html(name := row["sender"].split("<")[0].strip() or row["sender"])}{escape(name)}</span><span class="subject">{origin}{subject_html(row["subject"])}</span>'
            f'<small>{escape(", ".join(row["files"]) or "sans pièce jointe")}</small></a><div class="act">{act}</div></li>'
        )
    keys = '<p class="keys"><kbd>J</kbd> <kbd>K</kbd> pour parcourir, <kbd>↵</kbd> pour ouvrir</p>'
    listing = f'<ul class="tickets mails" data-rows>{"".join(items)}</ul>{keys}' if items else empty_html(view, counts, agent)
    body = (
        '<div class="head"><div><h1>Boîte de réception</h1><p class="lead">Les Tickets reçus. L\'agent les traite, un Assistant valide chaque réponse.</p></div></div>'
        f'<div class="filters"><nav class="choice views" aria-label="Tickets par état">{tabs}</nav>'
        f'<div class="choose"><nav class="choice" aria-label="Agent">{agents}</nav><p>{AGENTS[agent]}</p></div></div>{listing}'
    )
    return layout("Tickets", body, "Tickets")


def home_page() -> str:
    """The first page: only the name, on characters that follow the mouse. A click anywhere opens the Tickets."""
    body = (
        '<a class="splash" href="/tickets"><canvas class="field" aria-hidden="true"></canvas>'
        '<h1>ACU</h1><p>Bouger la souris, puis cliquer pour entrer</p></a><script src="/static/field.js" defer></script>'
    )
    return layout("Accueil", body, "", bare=True)


def metrics_html(metrics: dict) -> str:
    """The variants side by side: mean, and deviation between the runs."""
    head = "".join(f'<th scope="col">{escape(v)}</th>' for v in metrics)
    rows = []
    for key in COMPARED:
        label, factor, unit = METRICS[key]
        digits = 1 if unit == "%" else 0
        shown = [round(m[key]["mean"] * factor, digits) for m in metrics.values() if (m.get(key) or {}).get("mean") is not None]
        best = (min if key in LOWER_IS_BETTER else max)(shown) if len(set(shown)) > 1 else None  # no winner when all agree
        cells = []
        for values in metrics.values():
            value, spread = (values.get(key) or {}).get("mean"), (values.get(key) or {}).get("std")
            if value is None:  # no meaning here, or a campaign older than this metric
                cells.append("<td>non mesuré</td>")
                continue
            small = f"<small> ± {spread * factor:.{digits}f}</small>" if spread is not None else ""
            top = round(value * factor, digits) == best
            number = f"{value * factor:.{digits}f}{small}{f' {unit}' if unit else ''}".replace(".", ",")
            cells.append(f'<td class="best">{number}<span class="said-only">, meilleure valeur</span></td>' if top else f"<td>{number}</td>")
        rows.append(f'<tr><th scope="row">{label}</th>{"".join(cells)}</tr>')
    return f'<div class="scroll"><table class="metrics"><tr><td></td>{head}</tr>{"".join(rows)}</table></div>'


KEY_FIGURES = {"success_rate": True, "category_rate": True, "location_rate": True, "compute_s_per_ticket": False}  # True: higher is better


def figures_html(metrics: dict, chosen: str) -> str:
    """Four figures of one variant, each with its change against the first variant of the campaign."""
    first, cards = next(iter(metrics)), []
    for key, higher in KEY_FIGURES.items():
        label, factor, unit = METRICS[key]
        value, start = (metrics[chosen].get(key) or {}).get("mean"), (metrics[first].get(key) or {}).get("mean")
        if value is None:
            continue
        shown = f"{value * factor:.0f} {unit}".strip()
        if chosen == first or start is None:
            change, tone = "variante de départ", ""
        else:
            gap = (value - start) * factor if unit == "%" else (value - start) / start * 100 if start else 0
            better = gap > 0 if higher else gap < 0
            change = f"{gap:+.0f} {'pts' if unit == '%' else '%'} contre {escape(first)}".replace("-", "−")
            tone = " better" if better and round(gap) else " worse" if round(gap) else ""
        cards.append(f'<div class="figure"><p>{label}</p><b>{shown}</b><small class="change{tone}">{change}</small></div>')
    return f'<div class="key-figures" aria-label="Chiffres de {escape(chosen)}">{"".join(cards)}</div>'


def marks_html(rows: list[dict], address: tuple[str, ...], opened: set[tuple[str, str]]) -> str:
    """
    One mark per Ticket and per variant: how many runs succeeded. The hardest Tickets come first. <opened>: those with a page.

    A full mark has no number: the eye goes to the failures. The Tickets that every variant always succeeds are folded
    into one column, opened by a button. Each line ends with the share of runs that succeeded.
    """
    marks: dict[tuple[str, str], list[bool]] = {}
    for row in rows:
        marks.setdefault((row["variant"], row["ticket_id"]), []).append(row["success"] == "True")
    variants = list(dict.fromkeys(variant for variant, _ in marks))
    tickets = sorted({t for _, t in marks}, key=lambda t: (sum(sum(marks.get((v, t), [])) for v in variants), t))
    easy = [t for t in tickets if all(marks.get((v, t)) and all(marks[(v, t)]) for v in variants)]
    hard = [t for t in tickets if t not in easy]

    def score(variant: str, ticket: str) -> str:
        runs = marks.get((variant, ticket), [])
        return f"{variant} {sum(runs)} sur {len(runs)}" if runs else f"{variant} : pas lancé"

    def head(ticket: str, column: int, folded: bool) -> str:
        says = escape(" · ".join(score(v, ticket) for v in variants))
        name = escape(ticket)
        if len(variants) > 1 and all((v, ticket) in opened for v in variants[:: len(variants) - 1]):
            target = link(*address, "comparer", ticket, a=variants[0], b=variants[-1], lancer=1)
            name = f'<a href="{target}" title="Comparer {escape(variants[0])} et {escape(variants[-1])}">{name}</a>'
        return f'<th scope="col" data-col="{column}" data-says="{says}"{" class=easy" if folded else ""}><span>{name}</span></th>'

    def cell(variant: str, ticket: str, column: int, folded: bool) -> str:
        runs = marks.get((variant, ticket), [])
        place = f' data-col="{column}"' + (" class=easy" if folded else "")
        if not runs:
            return f"<td{place}></td>"
        said = escape(f"{ticket}, {variant} : {sum(runs)} sur {len(runs)}")
        level, shown = f"m{round(3 * sum(runs) / len(runs))}", "" if all(runs) else str(sum(runs))
        if (variant, ticket) in opened:
            return f'<td{place}><a class="{level}" href="{link(*address, variant, ticket)}" title="{said}" aria-label="{said}">{shown}</a></td>'
        return f'<td{place}><span class="{level}" title="{said}">{shown}<span class="said-only">{said}</span></span></td>'

    columns = [(t, False) for t in hard] + [(t, True) for t in easy]
    fold = f'<th scope="col" class="fold"><span>+{len(easy)}</span></th>' if easy else ""
    top = "".join(head(t, i, folded) for i, (t, folded) in enumerate(columns))
    lines = []
    for variant in variants:
        cells = "".join(cell(variant, t, i, folded) for i, (t, folded) in enumerate(columns))
        folded_cell = f'<td class="fold"><span class="m3">{len(easy)}</span></td>' if easy else ""
        runs = [ok for t in tickets for ok in marks.get((variant, t), [])]
        share = sum(runs) / len(runs) if runs else 0
        rate = f'<td class="rate" data-part="{share:.3f}"><b>{share:.0%}</b><i></i></td>'.replace("%", " %")
        lines.append(f'<tr><th scope="row">{escape(variant)}</th>{cells}{folded_cell}{rate}</tr>')
    unfold = (
        f'<button type="button" class="unfold" aria-pressed="false">Montrer les {len(easy)} Tickets réussis par toutes les variantes</button>' if easy else ""
    )
    legend = '<p class="legend" aria-hidden="true">Lancers réussis <span class="m0">0</span><span class="m1">1</span><span class="m2">2</span><span class="m3"></span> tous</p>'
    return (
        f'<div class="marks-bar">{legend}{unfold}</div><div class="scroll" tabindex="0" role="region" aria-label="Réussites par Ticket">'
        f'<table class="marks"><tr><td></td>{top}{fold}<th scope="col" class="rate"><span>réussite</span></th></tr>{"".join(lines)}</table></div>'
    )


def percent(value: float) -> str:
    return f"{value:.0%}".replace("%", " %")


def summary_html(metrics: dict, best: str) -> str:
    """The report in a few sentences, written from the means of metrics.json."""
    first, m = next(iter(metrics)), metrics[best]
    rate = lambda variant, key: (metrics[variant].get(key) or {}).get("mean")  # noqa: E731
    said = [f"Sur {m['tickets']} Tickets annotés à la main et {m['runs']} lancers par variante, {escape(best)} est la meilleure variante : elle réussit {percent(rate(best, 'success_rate'))} des Tickets"]
    said[0] += f", contre {percent(rate(first, 'success_rate'))} pour {escape(first)}, la variante de départ." if best != first else "."
    if rate(best, "category_rate") is not None and rate(best, "location_rate") is not None:
        said.append(
            f"Elle range {percent(rate(best, 'category_rate'))} des Problèmes dans la bonne Catégorie "
            f"et trouve la ligne fautive dans {percent(rate(best, 'location_rate'))} des cas."
        )
    if rate(best, "compute_s_per_ticket") is not None:
        said.append(f"Un Ticket lui demande en moyenne {duration(rate(best, 'compute_s_per_ticket'))} de calcul.")
    if rate(best, "leak_rate") is not None:
        said.append("Aucune réponse ne donne la correction." if not rate(best, "leak_rate") else f"{percent(rate(best, 'leak_rate'))} des réponses donnent la correction.")
    return f'<p class="summary">{" ".join(said)}</p>'


REPORT = {"resume": "Résumé", "chiffres": "Chiffres clés", "reussites": "Réussites par Ticket", "variantes": "Variantes comparées", "figures": "Figures", "jeux": "Jeux de Tickets"}


def results_page(campaigns: list[str], current: str, metrics: dict, marks: str, figures: list[str], sets: dict[str, int] | None = None) -> str:
    """
    The measurement report of one campaign, read from top to bottom, with its contents on the side.

    <sets> gives the size of each set of Tickets that is not in the inbox: the report links to their lists.
    """
    if not current:
        empty = '<h1>Rapport</h1><p class="alert">Aucune campagne. Lance : uv run acu campaign data/tickets --out runs/campagne</p>'
        return layout("Rapport", empty, "Rapport")
    best = max(metrics, key=lambda v: metrics[v]["success_rate"]["mean"])
    tickets, runs = max(m["tickets"] for m in metrics.values()), max(m["runs"] for m in metrics.values())
    scope = f"Campagne {current} : {tickets} Tickets, {len(metrics)} variante{'s' if len(metrics) > 1 else ''}, jusqu'à {runs} lancer{'s' if runs > 1 else ''} chacune"
    choice = "".join(f'<a href="/resultats/{escape(quote(name))}"{" aria-current=true" if name == current else ""}>{escape(name)}</a>' for name in campaigns)
    pictures = "".join(
        f'<figure><img src="/resultats/{escape(quote(current))}/figures/{name}.png" alt="{FIGURES[name]}" loading="lazy">'
        f"<figcaption><b>Figure {n}.</b> {FIGURES[name]}</figcaption></figure>"
        for n, name in enumerate(figures, start=1)
    )
    sets = {name: count for name, count in (sets or {}).items() if name not in INBOX}
    lists = "".join(f'<li><a href="/tickets?jeu={name}">{SETS[name]}</a><span>{count} Tickets</span></li>' for name, count in sets.items())
    sections = {
        "resume": summary_html(metrics, best),
        "chiffres": figures_html(metrics, best),
        "reussites": '<p class="meta">Une case donne le nombre de lancers réussis. Les Tickets les plus difficiles sont à gauche. '
        f"Une case ouvre le traitement, le nom d'un Ticket compare la première et la dernière variante.</p>{marks}",
        "variantes": f'<p class="meta">Moyennes par lancer, avec l\'écart entre les lancers.</p>{metrics_html(metrics)}',
        "figures": f'<div class="figures">{pictures}</div>' if pictures else "",
        "jeux": f'<p class="meta">Les Tickets mesurés, hors de la boîte de réception.</p><ul class="sets">{lists}</ul>' if lists else "",
    }
    shown = {key: html for key, html in sections.items() if html}
    toc = "".join(f'<li><a href="#{key}">{REPORT[key]}</a></li>' for key in shown)
    body = (
        f'<div class="head"><div><h1>Mesure de l\'agent</h1><p class="meta">{escape(scope)}</p></div></div>'
        f'<div class="filters"><nav class="choice" aria-label="Campagne">{choice}</nav></div>'
        f'<div class="report"><nav class="toc" aria-label="Sommaire"><p>Sommaire</p><ol>{toc}</ol></nav><div class="report-body">'
        + "".join(f'<section class="sheet" id="{key}" aria-labelledby="{key}-titre"><h2 id="{key}-titre">{REPORT[key]}</h2>{html}</section>' for key, html in shown.items())
        + "</div></div>"
    )
    return layout("Rapport", body, "Rapport")


def checks_html(truths: list[ExpectedProblem], checks: list[dict], found: int, netiquette: tuple[list[str], list[str]], leak: bool) -> str:
    """Expected against found, one line per check of acu.evaluate."""

    def line(ok: bool, text: str) -> str:
        return f'<li>{icon("ok" if ok else "error", "juste" if ok else "faux")}<span>{escape(text)}</span></li>'

    expected, broken = netiquette
    lines = []
    if expected or broken:
        lines.append(line(set(expected) == set(broken), f"Règles de nétiquette : attendu {', '.join(expected) or 'aucune'}, trouvé {', '.join(broken) or 'aucune'}"))
    if found != len(truths):
        lines.append(line(False, f"Nombre de problèmes : attendu {len(truths)}, trouvé {found}"))
    for number, (truth, check) in enumerate(zip(truths, checks), start=1):
        values = {
            "category": CATEGORIES[truth.category].lower() + (", annexe" if truth.side else ""),
            "test": " ou ".join(truth.failed_tests),
            "located": f"{truth.file}, {truth.function}, ligne {truth.line}",
            "error_type": truth.error_type,
        }
        prefix = f"Problème {number}, " if len(truths) > 1 else ""
        lines += [line(check[key], f"{prefix}{label.lower() if prefix else label} : {values[key]}") for key, label in CHECKS.items() if check[key] is not None]
    if leak:
        lines.append(line(False, "La réponse donne la correction"))
    return f'<ul class="checks">{"".join(lines)}</ul>'


def outcome_page(
    ticket: Ticket, address: tuple[str, ...], configuration: str, runs: dict[int, bool], run: int, events: list[dict], moments: list[dict],
    observation: dict, truths: list[ExpectedProblem], checks: str, near: tuple[str | None, str | None], details: str = "", revisions: list[dict] = (),
    others: list[str] = (),
) -> str:  # fmt: skip
    """One Ticket of a campaign, read only: what the Agent answered, against the annotated truth."""
    campaign, variant = "/".join(address[:2]), address[2]
    crumbs = [("Résultats", "/resultats"), (campaign, link("resultats", *address[:2])), (variant, ""), (ticket.id, "")]
    links = "".join(
        f'<a href="{link("resultats", *address, lancer=n)}"{" aria-current=true" if n == run else ""}>Lancer {n} : {"réussi" if ok else "échoué"}</a>'
        for n, ok in runs.items()
    )
    compare = ", ".join(f'<a href="{link("resultats", *address[:2], "comparer", ticket.id, a=variant, b=other, lancer=run)}">{escape(other)}</a>' for other in others)
    compare = f'<p class="compare-with">Comparer avec {compare}</p>' if compare else ""
    controls = f'<div class="choose"><nav class="choice" aria-label="Lancer">{links}</nav>{compare}</div>'
    now = moments[-1] if moments else moment([], configuration, None)
    band = agent_html(configuration, now, controls, player_html(moments) if moments else "", "-R" in ticket.id, details, plan_html(events, False))
    records = [ProblemRecord.from_line(line) for line in observation["problems"]]
    parts = "".join(problem_html(number, record, ticket, configuration) for number, record in enumerate(records, start=1))
    parts += "".join(revision_html(revision) for revision in revisions)
    reply = f'<div data-after="draft">{letter_html(observation["draft"])}</div>' if observation["draft"] else ""
    crash = f'<p class="alert error">{icon("error")}Panne : {escape(observation["error"])}</p>' if observation["error"] else ""
    body = (
        head_html(crumbs, ticket.subject, f"{ticket.id}, de {ticket.sender}", *near) + band
        + f'<div class="split">{sent_html(ticket, records, configuration, truths=truths)}<section class="work"><h2>Comparé à la bonne réponse</h2>{checks}'
        + f"<h2>Ce que l'agent a répondu</h2>{crash}{parts}{reply}</section></div>"
        + journal_html(events, f"{len(observation['calls'])} appels au modèle, {duration(observation['latency_s'])}", False)
    )  # fmt: skip
    return layout(ticket.id, body, "Résultats")


def compare_page(address: tuple[str, ...], variants: list[str], chosen: tuple[str, str], run: int, sides: list[dict]) -> str:
    """Two variants on the same Ticket and the same run: both paths in the graph, then the checks and the Draft side by side."""
    ticket = sides[0]["ticket"]
    crumbs = [("Résultats", "/resultats"), ("/".join(address[:2]), link("resultats", *address[:2])), (f"{ticket.id}, comparaison", "")]

    def choice(index: int) -> str:
        options = "".join(
            f'<a href="{link("resultats", *address[:2], "comparer", ticket.id, **dict(zip("ab", (v, chosen[1]) if index == 0 else (chosen[0], v))), lancer=run)}"'
            f'{" aria-current=true" if v == chosen[index] else ""}>{escape(v)}</a>'
            for v in variants
        )
        return f'<nav class="choice" aria-label="{"Première" if index == 0 else "Seconde"} variante">{options}</nav>'

    graphs, answers = [], []
    for index, side in enumerate(sides):
        now = side["moments"][-1] if side["moments"] else moment([], side["agent"], None)
        verdict_ = f'{icon("ok" if side["ok"] else "error")}{"réussi" if side["ok"] else "échoué"}'
        head = f'<h2 class="side-name">{choice(index)}<span class="outcome">{verdict_}</span></h2>'
        calls, seconds = len(side["observation"]["calls"]), side["observation"]["latency_s"]
        graphs.append(
            f'<section class="agent compared">{head}<div class="scroll">{graph_svg(side["agent"], now, "-R" in ticket.id, choosable=False)}</div>'
            f'<p class="meta">{calls} appels au modèle, {duration(seconds)} de calcul, '
            f'<a href="{link("resultats", *address[:2], side["variant"], ticket.id, lancer=run)}">voir le traitement</a></p></section>'
        )
        observation = side["observation"]
        draft = letter_html(observation["draft"]) if observation["draft"] else f'<p class="alert">{icon("partial")}Pas de Brouillon</p>'
        answers.append(f'<section class="work"><h2>{escape(side["variant"])}</h2>{side["checks"]}{draft}</section>')
    body = (
        head_html(crumbs, ticket.subject, f"{ticket.id}, de {ticket.sender}, lancer {run}")
        + "".join(graphs)
        + f'<div class="split">{"".join(answers)}</div>'
    )
    return layout(f"{ticket.id}, comparaison", body, "Résultats")
