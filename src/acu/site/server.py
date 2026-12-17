"""
The demonstration site: process one Ticket, follow the Agent live, decide about the Draft, read a campaign.

It calls the same functions as the CLI and shows the files they write. It listens on this
machine only, has no account, and processes one Ticket at a time.
"""

import csv
import hashlib
import json
import sqlite3
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qsl, quote

from langgraph.checkpoint.sqlite import SqliteSaver
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from acu.campaign import read_costs
from acu.evaluate import Truth, match_problems, score
from acu.history import original_id, with_earlier_files
from acu.model import ollama_chat
from acu.process import configuration, process_ticket, resume_ticket, serializer, ticket_dir
from acu.schemas import Decision, Ticket
from acu.site import pages
from acu.site.progress import agent_graph, moment, replay
from acu.ticket import read_ticket

HEADERS = {
    # No inline script and no other site: a forgotten escape could show text, not run code.
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; "
    "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-cache",
}


class Guard:
    """Refuse a form sent by another site, and add the security headers to every answer."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(HEADERS)
            await send(message)

        request = Request(scope)
        own = f"{request.url.scheme}://{request.url.netloc}"
        refused = request.method not in ("GET", "HEAD") and request.headers.get("origin") != own
        app = PlainTextResponse("Formulaire refusé : il ne vient pas de ce site", 403) if refused else self.app
        await app(scope, receive, send_with_headers)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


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


def next_node(folder: Path, variant: str) -> str | None:
    """
    The node that runs now, read in the checkpoint of LangGraph. None when it cannot be known yet.

    The connection is read only: looking must not disturb the Agent that writes.
    """
    try:
        with closing(sqlite3.connect(f"file:{quote(str(folder / 'checkpoint.sqlite'))}?mode=ro", uri=True, check_same_thread=False)) as connection:
            saver = SqliteSaver(connection)
            saver.serde = serializer()
            following = agent_graph(configuration(variant), saver).get_state({"configurable": {"thread_id": folder.name}}).next
    except sqlite3.Error:
        return None
    return following[0] if following else None


@cache
def read_once(path: Path, modified: int) -> Ticket:
    return read_ticket(path)


def ticket_at(path: Path) -> Ticket:
    """The Ticket of a file, read again only when the file changes."""
    return read_once(path, path.stat().st_mtime_ns)


def neighbors(names: list[str], name: str) -> tuple[str | None, str | None]:
    i = names.index(name)
    return names[i - 1] if i else None, names[i + 1] if i + 1 < len(names) else None


class Site:
    """
    The routes, and the Ticket being processed.

    Every name in an address is looked up in a list of what exists. None is joined to a path as it comes.
    """

    def __init__(self, out: Path, data: Path, roots: tuple[Path, ...], chat):
        self.out, self.data, self.roots, self.chat = out, data, roots, chat
        # One at a time: two Tickets would share the model and slow each other down.
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.jobs: dict[Path, Future] = {}
        self.lock = Lock()

    # --- work ---

    def start(self, folder: Path, work, *args, **options) -> None:
        """Run the work in the background, unless this Ticket is already being processed."""
        with self.lock:
            if not self.is_busy(folder):
                self.jobs[folder] = self.executor.submit(work, *args, **options)

    def is_busy(self, folder: Path) -> bool:
        return folder in self.jobs and not self.jobs[folder].done()

    def state(self, folder: Path) -> str:
        return "running" if self.is_busy(folder) else situation(folder)

    # --- lookups ---

    def sets(self) -> dict[str, dict[str, Path]]:
        """The Tickets of each set, by id."""
        found = {name: {p.stem: p for p in sorted((self.data / name).glob("*.eml"), key=lambda p: p.stem)} for name in pages.SETS}
        return {name: paths for name, paths in found.items() if paths}

    def asked(self, request: Request) -> tuple[str, dict[str, Path], Path, str, Path]:
        """The set, its Tickets, the file, the Agent and the output folder that the address names."""
        name, ticket_id = request.path_params["set"], request.path_params["ticket"]
        agent = request.query_params.get("agent", "critique")
        paths = self.sets().get(name, {})
        if ticket_id not in paths or agent not in pages.AGENTS:
            raise HTTPException(404)
        return name, paths, paths[ticket_id], agent, ticket_dir(ticket_id, self.out, agent, 1)

    def campaigns(self) -> dict[str, Path]:
        """The measured campaigns, the one with the most results first."""
        found = [p.parent for root in self.roots for p in root.glob("*/results.csv") if (p.parent / "metrics.json").exists()]
        found.sort(key=lambda folder: (folder / "results.csv").stat().st_size, reverse=True)
        return {f"{folder.parent.name}/{folder.name}": folder for folder in found}

    def campaign(self, request: Request) -> tuple[str, Path, list[dict]]:
        name = "{root}/{name}".format(**request.path_params)
        folder = self.campaigns().get(name)
        if not folder:
            raise HTTPException(404)
        with (folder / "results.csv").open(encoding="utf-8", newline="") as f:
            return name, folder, list(csv.DictReader(f))

    def original(self, observation: dict, ticket_id: str) -> tuple[Ticket, Truth] | None:
        """The Ticket of an observation with its annotation, if the mail has not changed since."""
        for paths in self.sets().values():
            path = paths.get(ticket_id)
            if path and path.with_suffix(".json").exists() and hashlib.sha256(path.read_bytes()).hexdigest() == observation["sha256"]:
                return ticket_at(path), Truth.model_validate_json(path.with_suffix(".json").read_text(encoding="utf-8"))
        return None

    # --- Tickets ---

    def tickets(self, request: Request) -> Response:
        sets = self.sets()
        current = request.query_params.get("jeu", next(iter(sets), ""))
        if current not in sets:
            raise HTTPException(404)
        rows = []
        for ticket_id, path in sets[current].items():
            ticket = ticket_at(path)
            states = {agent: self.state(ticket_dir(ticket_id, self.out, agent, 1)) for agent in pages.AGENTS}
            files = [*ticket.code_files, *(["trace"] if ticket.trace else [])]
            rows.append({"id": ticket_id, "subject": ticket.subject, "files": files, "states": {a: s for a, s in states.items() if s != "new"}})
        return HTMLResponse(pages.tickets_page(list(sets), current, rows))

    def ticket(self, request: Request) -> Response:
        return self.ticket_page(request)

    def ticket_page(self, request: Request, typed: str | None = None, error: str = "") -> Response:
        """One Ticket. After a refused Decision, the page comes back with the reason and the text that was typed."""
        name, paths, path, agent, folder = self.asked(request)
        sent, state, job = ticket_at(path), self.state(folder), self.jobs.get(folder)
        ticket = with_earlier_files(sent, folder, serializer())  # the code that the Agent reads
        events = read_events(folder) if state != "new" else []
        records = (read_json(folder / "problems.json") or []) if state in ("waiting", "decided") else []
        outputs = {
            "events": events, "records": records, "review": read_json(folder / "netiquette_review.json"), "decision": read_json(folder / "decision.json"),
            "proposal": read_text(folder / "proposal.md"), "draft": read_text(folder / "draft.md"), "rejection": read_text(folder / "rejection.md"),
        }  # fmt: skip
        crash = str(job.exception()) if job and job.done() and job.exception() else ""
        address = ("tickets", name, path.stem)

        original = original_id(path.stem)
        warning = ""
        if original and not (folder.with_name(original) / "draft.md").exists():
            first = f'<a href="{pages.link("tickets", name, original, agent=agent)}">{original}</a>'
            warning = f'<p class="alert">{pages.icon("partial")}<span>Réouverture : traite et valide d\'abord {first} avec le même agent</span></p>'

        if state == "running":
            now = moment(events, agent, None)
            below = f'<div class="live" data-live="{pages.link(*address, "direct", agent=agent)}"><p class="doing" role="status">L\'agent démarre</p><p class="said"></p></div>'
        elif events:
            moments = replay(events, agent, waiting=state == "waiting")
            now, below = moments[-1], pages.player_html(moments)
        else:
            now, below = moment([], agent, None), ""
        again = state != "new"
        controls = pages.agents_html(address, agent) + (
            f'<form method="post" action="{pages.link(*address, "traiter", agent=agent)}"><button{"" if again else " class=main"}{" disabled" if state == "running" else ""}>'
            f"{'Traiter à nouveau' if again else 'Traiter le Ticket'}</button></form>"
        )
        before, following = (pages.link("tickets", name, n, agent=agent) if n else None for n in neighbors(list(paths), path.stem))
        body = (
            pages.head_html([("Tickets", "/"), (pages.SETS[name], f"/?jeu={name}"), (path.stem, "")], ticket.subject, f"{path.stem}, de {ticket.sender}", before, following)
            + warning
            + pages.agent_html(agent, now, controls, below, bool(original))
            + f'<div class="split">{pages.sent_html(ticket, records, agent, earlier=ticket != sent)}'
            + pages.work_html(ticket, agent, state, outputs, pages.link(*address, "decision", agent=agent), crash, typed, error)
            + "</div>"
            + (pages.journal_html(events, self.cost(folder, events), state in ("rejected", "stopped")) if state != "new" else "")
        )
        return HTMLResponse(pages.layout(path.stem, body, "Tickets"), status_code=422 if error else 200)

    def cost(self, folder: Path, events: list[dict]) -> str:
        ids = {e["call_id"] for e in events if e["call_id"]}
        calls = [c for c in read_costs(self.out) if c["call_id"] in ids]
        tokens, seconds = sum(int(c["total_tokens"]) for c in calls), sum(int(c["latency_ms"]) for c in calls) / 1000
        return f"{len(calls)} appels au modèle, {tokens} tokens, {pages.duration(seconds)} de calcul, fichiers dans {folder}"

    def process(self, request: Request) -> Response:
        name, _, path, agent, folder = self.asked(request)
        self.start(folder, process_ticket, ticket_at(path), self.out, agent, chat=self.chat)
        return self.back(name, path.stem, agent)

    def back(self, name: str, ticket_id: str, agent: str) -> Response:
        return RedirectResponse(f"/tickets/{name}/{quote(ticket_id)}?agent={agent}", 303)

    async def decision(self, request: Request) -> Response:
        form = dict(parse_qsl((await request.body()).decode("utf-8", "replace"), keep_blank_values=True))
        return await run_in_threadpool(self.decide, request, form)

    def decide(self, request: Request, form: dict[str, str]) -> Response:
        """Send the Decision. Only treat_side calls the model again, so it runs in the background."""
        name, _, path, agent, folder = self.asked(request)
        typed = form.get("message", "").replace("\r\n", "\n").strip() if "message" in form else None  # a browser sends \r\n
        action = form.get("action", "")
        try:
            if self.is_busy(folder):
                raise ValueError("ce Ticket est en cours de traitement")
            if action == "send":
                decision = Decision(action="approve") if typed == read_text(folder / "proposal.md") else Decision(action="edit", message=typed or "")
            elif action == "reject":
                decision = Decision(action="reject", comment=form.get("comment", ""))
            elif action == "treat_side":
                decision = Decision(action="treat_side")
            else:
                raise ValueError("action inconnue")
            if action == "treat_side":
                self.start(folder, resume_ticket, path.stem, decision, self.out, agent, chat=self.chat)
            else:
                resume_ticket(path.stem, decision, self.out, agent)
        except ValueError as e:  # a pydantic ValidationError is one too
            reason = e.errors()[0]["msg"].removeprefix("Value error, ") if hasattr(e, "errors") else str(e)
            return self.ticket_page(request, typed, reason)
        return self.back(name, path.stem, agent)

    def live(self, request: Request) -> Response:
        """The Agent at work, as server-sent events: one message each time something changes, then "done"."""
        *_, agent, folder = self.asked(request)

        def messages():
            shown = None
            while self.is_busy(folder):
                waiting = not self.jobs[folder].running()
                events = [] if waiting else read_events(folder)
                active = None if waiting else next_node(folder, agent)
                if (waiting, len(events), active) != shown:
                    shown = (waiting, len(events), active)
                    since = (datetime.now(timezone.utc) - datetime.fromisoformat(events[-1]["timestamp"])).total_seconds() if events else 0
                    now = {**moment(events, agent, active), "waiting": waiting, "since": since, "steps": pages.steps_html(events)}
                    yield f"data: {json.dumps(now)}\n\n"
                else:
                    yield ": \n\n"  # a closed page is only noticed when something is sent
                time.sleep(0.4)
            yield "event: done\ndata: \n\n"

        return StreamingResponse(messages(), media_type="text/event-stream")

    # --- campaigns ---

    def results(self, request: Request) -> Response:
        campaigns = self.campaigns()
        if not campaigns:
            return HTMLResponse(pages.results_page([], "", {}, "", []))
        return RedirectResponse(f"/resultats/{quote(next(iter(campaigns)))}")

    def results_of(self, request: Request) -> Response:
        name, folder, rows = self.campaign(request)
        opened = {(r["variant"], r["ticket_id"]) for r in rows if (ticket_dir(r["ticket_id"], folder, r["variant"], int(r["run"])) / "observation.json").exists()}
        figures = [f for f in pages.FIGURES if (folder / "figures" / f"{f}.png").exists()]
        marks = pages.marks_html(rows, ("resultats", *name.split("/")), opened)
        return HTMLResponse(pages.results_page(list(self.campaigns()), name, read_json(folder / "metrics.json"), marks, figures))

    def figure(self, request: Request) -> Response:
        _, folder, _ = self.campaign(request)
        path = folder / "figures" / f"{request.path_params['figure']}.png"
        if request.path_params["figure"] not in pages.FIGURES or not path.exists():
            raise HTTPException(404)
        return FileResponse(path)

    def outcome(self, request: Request) -> Response:
        """One Ticket of a campaign. Without a number, the first run that failed."""
        name, folder, rows = self.campaign(request)
        variant, ticket_id = request.path_params["variant"], request.path_params["ticket"]
        runs = {int(r["run"]): r["success"] == "True" for r in rows if (r["variant"], r["ticket_id"]) == (variant, ticket_id)}
        chosen = request.query_params.get("lancer") or next((str(n) for n, ok in runs.items() if not ok), "1")
        if chosen not in map(str, runs):
            raise HTTPException(404)
        source = ticket_dir(ticket_id, folder, variant, int(chosen))
        observation = read_json(source / "observation.json")
        found = self.original(observation, ticket_id) if observation else None
        if not found:
            raise HTTPException(404, "Les sorties de ce lancer ne sont pas sur cette machine, ou le Ticket a changé depuis")
        ticket, truth = found
        events = read_events(source)
        agent = configuration(variant)
        checks = pages.checks_html(
            truth.problems, match_problems(truth.problems, observation["problems"], observation["draft"] or ""), len(observation["problems"]),
            (truth.netiquette, observation["netiquette"]), bool(score(truth, observation)["leaks_found"]),
        )  # fmt: skip
        ids = sorted({r["ticket_id"] for r in rows if r["variant"] == variant})
        near = tuple(pages.link("resultats", *name.split("/"), variant, n) if n else None for n in neighbors(ids, ticket_id))
        address = (*name.split("/"), variant, ticket_id)
        return HTMLResponse(
            pages.outcome_page(ticket, address, agent, runs, int(chosen), events, replay(events, agent) if events else [], observation, truth.problems, checks, near)
        )


def not_found(request: Request, error: HTTPException) -> Response:
    reason = error.detail if error.detail != "Not Found" else "Cette page n'existe pas"
    body = f'<h1>Page introuvable</h1><p class="lead">{pages.escape(reason)}. <a href="/">Retour aux Tickets</a></p>'
    return HTMLResponse(pages.layout("Page introuvable", body, ""), error.status_code)


def create_app(out: Path = Path("runs/demo"), data: Path = Path("data"), roots: tuple[Path, ...] = (Path("runs"), Path("results")), chat=ollama_chat) -> Starlette:
    """<out> is apart from the campaigns: processing a Ticket again erases its outputs."""
    site = Site(out, data, roots, chat)
    ticket, campaign = "/tickets/{set}/{ticket}", "/resultats/{root}/{name}"
    app = Starlette(
        routes=[
            Route("/", site.tickets),
            Route(ticket, site.ticket),
            Route(f"{ticket}/traiter", site.process, methods=["POST"]),
            Route(f"{ticket}/decision", site.decision, methods=["POST"]),
            Route(f"{ticket}/direct", site.live),
            Route("/resultats", site.results),
            Route(campaign, site.results_of),
            Route(f"{campaign}/figures/{{figure}}.png", site.figure),
            Route(f"{campaign}/{{variant}}/{{ticket}}", site.outcome),
            Mount("/static", StaticFiles(directory=Path(__file__).with_name("static"))),
        ],
        # The list of hosts stops a foreign name that resolves to this machine (DNS rebinding).
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"]), Middleware(Guard)],
        exception_handlers={404: not_found},
    )
    app.state.site = site
    return app
