"""The demonstration site, driven through HTTP, with a fake model server."""

import html
import json
import re
import shutil
import threading
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from acu.campaign import collect_results, run_campaign, summarize, write_results
from acu.evaluate import load_cases
from acu.netiquette import check
from acu.folder import ProblemRecord, TicketFolder
from acu.schemas import Critique, Diagnostic, Problem
from acu.site import pages
from acu.site.server import create_app, next_node, revisions
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import classify, problem
from test_critique import LEAK, START, run, verdict
from test_investigate import COMPILED, ToolServer
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, FakeServer
from test_reopening import REOPENED, SIDE_DIAGNOSTIC, SIDE_REPLY
from test_tools import FakeSandbox

DATA = Path(__file__).parent.parent / "data"
FIRST = [REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]
HERE = {"origin": "http://localhost"}
T001 = "/tickets/exemples/T-001"


class Visitor:
    """Opens pages and sends forms as a browser does."""

    def __init__(self, tmp_path, *answers, server=FakeServer, data=DATA):
        self.app = create_app(out=tmp_path / "demo", data=data, roots=(tmp_path / "runs",), chat=server(*answers))
        self.client = TestClient(self.app, base_url="http://localhost")

    def get(self, address) -> str:
        return html.unescape(self.client.get(address).text)

    def post(self, address, agent="base", **form):
        answer = self.client.post(f"{address}?agent={agent}", data=form, headers=HERE)
        for job in self.app.state.site.jobs.values():
            job.exception(timeout=20)
        return answer

    def process(self, address=T001, agent="base") -> str:
        assert self.post(f"{address}/traiter", agent).status_code == 200
        return self.get(f"{address}?agent={agent}")


def output(tmp_path, name, ticket="T-001", agent="base") -> Path:
    return tmp_path / "demo" / agent / "run1" / ticket / name


def test_process_then_validate(tmp_path):
    visitor = Visitor(tmp_path, *FIRST)
    assert "pas encore traité" in visitor.get(f"{T001}?agent=base")
    page = visitor.process()
    assert DRAFT["message"] in page and "my_strrev.c, ligne 18" in page and 'data-node="validate" data-state="active"' in page
    assert "base : à valider" in visitor.get("/tickets?jeu=exemples")
    visitor.post(f"{T001}/decision", action="send", message=DRAFT["message"])
    assert json.loads(output(tmp_path, "decision.json").read_text())["action"] == "approve"
    assert "Réponse validée" in visitor.get(f"{T001}?agent=base") and "base : traité" in visitor.get("/tickets?jeu=exemples")
    done = visitor.client.post(f"{T001}/decision?agent=base", data={"action": "send", "message": "x"}, headers=HERE, follow_redirects=False)
    assert done.status_code == 422  # already decided
    page = visitor.get(f"{T001}?agent=base&fait=1")
    assert 'class="alert done fresh"' in page and '<a class="button main" href="/tickets/exemples/T-002?agent=base">Ticket suivant</a>' in page


def test_each_node_of_the_graph_tells_what_it_did(tmp_path):
    page = Visitor(tmp_path, *FIRST).process()
    diagnose = re.search(r'<section class="detail" id="etape-diagnose".*?</section>', page).group()
    assert "ligne 18" in diagnose and "tokens" in diagnose and "Appel au modèle" in diagnose
    assert "Étape pas encore passée" in re.search(r'id="etape-write".*?</section>', page).group()
    assert 'aria-controls="etape-diagnose"' in page


def test_the_tickets_of_the_set_stay_beside_the_open_one(tmp_path):
    inbox = re.search(r'<nav class="inbox".*?</nav>', Visitor(tmp_path).get(f"{T001}?agent=critique")).group()
    assert 'href="/tickets/exemples/T-002?agent=critique"' in inbox and re.search(r'T-001\?agent=critique" aria-current=page', inbox)


def test_the_plan_is_a_list_of_tasks_that_fills_up(tmp_path):
    def event(step, summary, status="ok"):
        return {"timestamp": "2026-12-18T10:00:00+00:00", "step": step, "status": status, "summary": summary}

    planned = [event("plan", f"étape {n} : {action}, problème {p}") for n, action, p in ((1, "compile_code", 1), (2, "diagnose", 1), (3, "diagnose", 2))]
    events = [event("read", "lu"), *planned, event("execute", "étape 1 : compile_code, problème 1")]
    plan = pages.plan_html(events, running=True)
    assert re.findall(r'data-step="(\d)" data-status="(\w+)"', plan) == [("1", "done"), ("2", "current"), ("3", "waiting")]
    assert re.findall(r'data-problem="(\d)" data-status="(\w+)"', plan) == [("1", "current"), ("2", "waiting")]
    assert "1 étape faite sur 3" in plan and 'data-planned="2"' in plan and 'data-done="5"' in plan
    stopped = pages.plan_html([*events, event("execute", "étape 2 : diagnose, problème 1", "error")], running=False)
    assert re.findall(r'data-problem="(\d)" data-status="(\w+)"', stopped) == [("1", "failed"), ("2", "waiting")]
    assert pages.plan_html([event("read", "lu"), event("plan", "rien à déboguer, aucune étape")], running=False) == ""


def test_the_first_page_names_the_project(tmp_path):
    page = Visitor(tmp_path).get("/")
    assert '<a class="splash" href="/tickets">' in page and "<h1>ACU</h1>" in page and 'src="/static/field.js"' in page
    assert '<canvas class="field" aria-hidden="true">' in page and '<header class="top">' not in page


def test_a_draft_refused_by_the_critique_is_shown_beside_the_rewritten_one(tmp_path):
    *_, out_dir, _ = run(tmp_path, *START[:3], json.dumps(DIAGNOSTIC), LEAK, verdict(gives_fix=True), json.dumps(DRAFT), verdict())
    found = revisions(TicketFolder(out_dir))
    assert [(r["problem"], r["round"], r["before"], r["after"]) for r in found] == [(1, 1, json.loads(LEAK)["message"], DRAFT["message"])]
    shown = pages.revision_html(found[0])
    assert f"<del>{html.escape(json.loads(LEAK)['message'])}</del>" in shown and "refusé, donne la correction" in shown
    assert revisions(TicketFolder(tmp_path / "nothing")) == []


def test_a_changed_draft_is_an_edit(tmp_path):
    visitor = Visitor(tmp_path, *FIRST)
    visitor.process()
    visitor.post(f"{T001}/decision", action="send", message="Relis ta boucle.\r\nQue vaut j ?")
    assert json.loads(output(tmp_path, "decision.json").read_text())["action"] == "edit"
    assert output(tmp_path, "draft.md").read_text() == "Relis ta boucle.\nQue vaut j ?\n"


def test_a_refused_decision_keeps_the_text(tmp_path):
    visitor = Visitor(tmp_path, *FIRST)
    visitor.process()
    answer = visitor.post(f"{T001}/decision", action="reject", comment="")
    assert answer.status_code == 422 and "commentaire" in answer.text
    answer = visitor.post(f"{T001}/decision", action="perdu", message="Mon texte")
    assert answer.status_code == 422 and "Mon texte" in answer.text and not output(tmp_path, "decision.json").exists()


def test_a_decision_without_a_draft_is_refused(tmp_path):
    answer = Visitor(tmp_path).post(f"{T001}/decision", action="send", message="x")
    assert answer.status_code == 422 and "aucun Ticket traité" in answer.text


def test_side_problem_treated_from_the_site(tmp_path):
    first, again = "/tickets/reouvertures/T-001", "/tickets/reouvertures/T-001-R1"
    visitor = Visitor(tmp_path, *FIRST, *REOPENED, json.dumps(SIDE_DIAGNOSTIC), json.dumps(SIDE_REPLY))
    assert "traite et valide d'abord" in visitor.get(f"{again}?agent=base")
    visitor.process(first)
    visitor.post(f"{first}/decision", action="send", message=DRAFT["message"])
    page = visitor.process(again)
    assert "Problème annexe, sans lien" in page and "Traiter le Problème annexe" in page
    visitor.post(f"{again}/decision", action="treat_side")
    page = visitor.get(f"{again}?agent=base")
    assert SIDE_REPLY["message"] in page and "Traiter le Problème annexe" not in page


def test_a_reopening_without_attachment_shows_the_earlier_code(tmp_path):
    visitor = Visitor(tmp_path, REVIEW_OK, classify(problem("notation")))
    again = "/tickets/reouvertures/T-272-R1?agent=base"
    assert 'aria-label="Code"' not in visitor.get(again)
    visitor.process("/tickets/reouvertures/T-272")
    page = visitor.get("/tickets/reouvertures/T-272?agent=base")
    visitor.post("/tickets/reouvertures/T-272/decision", action="send", message=re.search(r"<textarea[^>]*>\n(.*?)</textarea>", page, re.S)[1])
    assert "ce code vient du mail précédent" in visitor.get(again)


def test_critique_is_the_default_agent(tmp_path, monkeypatch):
    monkeypatch.setattr("acu.process.ToolClient", lambda: ToolClient(FakeSandbox(COMPILED).server))
    visitor = Visitor(tmp_path, *START, json.dumps(DRAFT), verdict(reason="La réponse pose une question."), server=ToolServer)
    assert "avec l'agent critique" in visitor.get(T001)
    assert "Critique : accepté. La réponse" in visitor.process(agent="critique")


def test_netiquette_rejection(tmp_path):
    page = Visitor(tmp_path).process("/tickets/exemples/T-002")
    assert "Rejet nétiquette" in page and 'data-node="reject" data-state="ok"' in page and "<textarea" not in page


def test_a_crash_is_shown(tmp_path, monkeypatch):
    def broken(*args, **options):
        raise RuntimeError("disque plein")

    monkeypatch.setattr("acu.site.server.process_ticket", broken)
    assert "disque plein" in Visitor(tmp_path).process()


def test_the_live_view_follows_the_agent(tmp_path):
    """The model waits until the stream has shown that "netiquette_review" runs: the node comes from the checkpoint."""
    go, answers = threading.Event(), FakeServer(*FIRST)

    def slow(**request):
        go.wait(timeout=10)
        return answers(**request)

    visitor = Visitor(tmp_path, server=lambda: slow)
    visitor.client.post(f"{T001}/traiter?agent=base", headers=HERE, follow_redirects=False)
    site = visitor.app.state.site
    folder = TicketFolder(output(tmp_path, ""))
    while next_node(folder, "base") != "netiquette_review":
        assert site.is_busy(folder)
    assert "data-live=" in visitor.get(f"{T001}?agent=base")
    refused = visitor.client.post(f"{T001}/decision?agent=base", data={"action": "send", "message": "x"}, headers=HERE)
    assert refused.status_code == 422 and "en cours de traitement" in refused.text
    threading.Timer(1, go.set).start()
    sent = visitor.client.get(f"{T001}/direct?agent=base").text
    moments = [json.loads(line[6:]) for line in sent.splitlines() if line.startswith("data: {")]
    assert moments[0]["nodes"]["netiquette_review"] == "active" and moments[0]["doing"] and "<li class=" in moments[0]["steps"]
    assert sent.endswith("event: done\ndata: \n\n")


def test_forms_from_another_site_are_refused(tmp_path):
    visitor = Visitor(tmp_path)
    for headers in ({}, {"origin": "http://evil.example"}, {"origin": "null"}):
        assert visitor.client.post(f"{T001}/traiter?agent=base", headers=headers).status_code == 403
    assert not visitor.app.state.site.jobs
    assert visitor.client.get("/", headers={"host": "evil.example"}).status_code == 400


def test_unknown_addresses(tmp_path):
    visitor = Visitor(tmp_path)
    for address in ("/tickets/exemples/T-999", "/tickets/..%2f/T-001", f"{T001}?agent=x", "/tickets?jeu=x", "/resultats/runs/x", "/nulle-part"):
        assert visitor.client.get(address).status_code == 404, address


def test_security_headers(tmp_path):
    answer = Visitor(tmp_path).client.get("/")
    assert "script-src 'self'" in answer.headers["content-security-policy"]
    assert not re.search(r"<script(?![^>]* src=)|\son\w+=|\sstyle=", answer.text)


@pytest.fixture
def campaign(tmp_path):
    """A campaign of one run on two Tickets: a wrong line in T-001, a Rejet nétiquette for T-002."""
    data = tmp_path / "data" / "tickets"
    data.mkdir(parents=True)
    for source in (DATA / "reouvertures" / "T-001.eml", DATA / "reouvertures" / "T-001.json", DATA / "exemples" / "T-002.eml"):
        shutil.copy(source, data)
    rules = [violation.rule for violation in check(read_ticket(data / "T-002.eml"))]
    (data / "T-002.json").write_text(json.dumps({"netiquette": rules, "problems": []}))
    cases = load_cases(data)
    folder = tmp_path / "runs" / "essai"
    wrong = json.dumps({**DIAGNOSTIC, "line": 5, "function": "my_strlen"})
    run_campaign(cases, folder, "base", 1, chat=FakeServer(REVIEW_OK, CLASSIFY_TRACE, wrong, json.dumps(DRAFT)))
    rows = collect_results(cases, folder)
    write_results(rows, summarize(rows), folder)
    return Visitor(tmp_path, data=data.parent)


def test_results_lead_to_the_processing(campaign):
    page = campaign.get("/resultats")
    assert "base est la meilleure variante" in page and '<nav class="toc"' in page and 'href="/tickets?jeu=tickets"' in page and 'href="/resultats/runs/essai/base/T-001"' in page
    page = campaign.get("/resultats/runs/essai/base/T-001")
    assert "Réponse attendue" in page and "Bug localisé : my_strrev.c" in page and 'class="icon error"' in page and "data-moments=" in page
    assert "Rejet" in campaign.get("/resultats/runs/essai/base/T-002")
    for address in ("base/T-999", "perdu/T-001", "base/T-001?lancer=2", "base/T-001?lancer=x"):
        assert campaign.client.get(f"/resultats/runs/essai/{address}").status_code == 404


def test_two_variants_side_by_side(campaign, tmp_path):
    folder, cases = tmp_path / "runs" / "essai", load_cases(tmp_path / "data" / "tickets")
    run_campaign(cases, folder, "base-tri", 1, chat=FakeServer(REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)))
    rows = collect_results(cases, folder)
    write_results(rows, summarize(rows), folder)
    assert 'href="/resultats/runs/essai/comparer/T-001?a=base&amp;b=base-tri&amp;lancer=1"' in campaign.client.get("/resultats/runs/essai/base/T-001").text
    page = campaign.get("/resultats/runs/essai/comparer/T-001?a=base&b=base-tri&lancer=1")
    assert 'role="button"' not in page and page.count('class="graph"') == 2 and "échoué" in page and "réussi" in page and page.count(DRAFT["message"]) == 2
    for query in ("a=perdu", "lancer=2", "b=base&lancer=x"):
        assert campaign.client.get(f"/resultats/runs/essai/comparer/T-001?{query}").status_code == 404


def test_without_outputs_the_marks_have_no_link(campaign, tmp_path):
    (tmp_path / "runs/essai/base/run1/T-001/observation.json").unlink()
    page = campaign.get("/resultats/runs/essai")
    assert "base/T-001" not in page and "T-001, base : " in page
    assert "ne sont pas sur cette machine" in campaign.get("/resultats/runs/essai/base/T-001")


def test_no_campaign_yet(tmp_path):
    assert "Aucune campagne" in Visitor(tmp_path).get("/resultats")


# --- HTML ------------------------------------------------------------------


def test_untrusted_text_is_escaped():
    attack = '"><img src=x onerror=alert(1)>'
    event = {"status": "ok", "timestamp": "2026-12-17T10:00:00.000+00:00", "step": "classify", "summary": attack}
    trace = """<t><testcase name="&lt;img src=x&gt;"><failure>&lt;img src=x&gt;</failure></testcase>
        <testcase name="b"><failure>Expected: 1, Got: &lt;img src=x&gt;</failure></testcase><testcase name="&lt;img 2&gt;"/></t>"""
    ticket = read_ticket(DATA / "exemples" / "T-001.eml").model_copy(update={"code_files": {attack: attack}, "body": attack, "trace": trace})
    diagnostic = Diagnostic.model_construct(file=attack, function=attack, line=9, error_type=attack, explanation=attack)  # not a real error type
    problem = Problem(category="code", failed_test=attack, summary=attack, format_only=False)
    record = ProblemRecord(problem, diagnostic, Critique(reason=attack, gives_fix=False, grounded=True))
    moments = [{"at": 1.0, "said": attack}]
    for text in (
        pages.letter_html(attack), pages.code_html(attack, [diagnostic.model_copy(update={"line": 1})]), pages.code_html(f"/* {attack} */ \"{attack}\"", []),
        pages.steps_html([event]), pages.tests_html(trace), pages.problem_html(1, record, ticket, "base"), pages.sent_html(ticket, [record], "base"),
        pages.player_html(moments), pages.decision_html("/x", attack, [], attack, False), pages.head_html([(attack, "")], attack, attack),
        pages.tickets_page(["exemples"], "exemples", [{"id": attack, "subject": attack, "files": [attack], "states": {"base": "waiting"}}]),
        pages.journal_html([event], attack, True),
    ):  # fmt: skip
        assert "<img" not in text and "&lt;img" in text


def test_the_note_is_written_under_its_line():
    diagnostic = Diagnostic(file="a.c", function="f", line=2, error_type="off-by-one", explanation="Trop loin.")
    rows = pages.code_html("int a;\nint b;\nint c;", [diagnostic]).split("<div")
    assert " b;" in rows[3] and "line bug" in rows[3] and "Trop loin." in rows[4] and " c;" in rows[5]


def test_c_lines_keep_the_lines_and_the_text():
    code = 'int a; /* un\ndeux */\nchar *s = "/* non */"; // fin\n#include <x.h>\nreturn 0;'
    lines = pages.c_lines(code)
    assert [html.unescape(re.sub(r"<[^>]+>", "", line)) for line in lines] == code.split("\n")
    assert lines[1].startswith('<span class="c-note">deux') and '<span class="c-text">&quot;/* non */&quot;</span>' in lines[2]


def test_a_line_out_of_the_code_is_not_lost():
    ticket = read_ticket(DATA / "exemples" / "T-001.eml")
    diagnostic = Diagnostic(file="my_strrev.c", function="f", line=999, error_type="other", explanation="Ailleurs.")
    record = ProblemRecord(Problem(category="code", failed_test=None, summary="x", format_only=False), diagnostic)
    assert "Ailleurs." in pages.problem_html(1, record, ticket, "base")


def test_trace_table():
    trace = "<t><testcase name='a'><failure>x.c:3: Expected: `cba`, Got: `` </failure></testcase><testcase name='b'/></t>"
    assert "<td>cba</td><td class=\"got\">vide</td>" in pages.tests_html(trace) and "Tests réussis : b" in pages.tests_html(trace)
    assert pages.tests_html("<cassé") == ""


def test_marks_count_the_successful_runs():
    rows = [{"variant": v, "ticket_id": t, "success": str(ok)} for v, t, ok in (
        ("base", "T-1", True), ("base", "T-1", True), ("base", "T-2", False), ("base", "T-2", True), ("<b>", "T-2", False))]  # fmt: skip
    text = pages.marks_html(rows, ("resultats", "runs", "x"), {("base", "T-1")})
    assert text.index("T-2") < text.index("T-1")  # the hardest first
    assert '<a class="m3" href="/resultats/runs/x/base/T-1" title="T-1, base : 2 sur 2" aria-label="T-1, base : 2 sur 2"></a>' in text  # full: no number
    assert '<span class="m0" title="T-2, &lt;b&gt; : 0 sur 1">0<' in text and '<th scope="row">&lt;b&gt;</th>' in text
    assert 'class="rate" data-part="0.750"><b>75 %</b>' in text and "Montrer les" not in text  # T-1 is not run by every variant: not folded


def test_the_key_figures_compare_with_the_first_variant():
    metrics = {"base": {"success_rate": {"mean": 0.5}, "compute_s_per_ticket": {"mean": 100.0}}, "tri": {"success_rate": {"mean": 0.75}, "compute_s_per_ticket": {"mean": 120.0}}}
    text = pages.figures_html(metrics, "tri")
    assert "<b>75 %</b>" in text and "+25 pts contre base" in text and 'class="change better"' in text
    assert "+20 % contre base" in text and 'class="change worse"' in text  # a dearer Ticket is worse
    assert "variante de départ" in pages.figures_html(metrics, "base")


def test_the_tickets_that_always_succeed_are_folded():
    rows = [{"variant": v, "ticket_id": t, "success": str(ok)} for v, t, ok in (
        ("base", "T-1", True), ("tri", "T-1", True), ("base", "T-2", False), ("tri", "T-2", True))]  # fmt: skip
    text = pages.marks_html(rows, ("resultats", "runs", "x"), {("base", "T-2"), ("tri", "T-2")})
    assert 'data-col="1" class=easy' in text and "Montrer les 1 Tickets" in text and '<td class="fold"><span class="m3">1</span></td>' in text
    assert 'href="/resultats/runs/x/comparer/T-2?a=base&amp;b=tri&amp;lancer=1"' in text and 'data-says="base 0 sur 1 · tri 1 sur 1"' in text



def test_the_inbox_sorts_the_demo_tickets_by_what_they_wait_for(tmp_path):
    visitor = Visitor(tmp_path, *FIRST)
    page = visitor.get("/tickets?agent=base")
    assert "Boîte de réception" in page and 'action="/tickets/exemples/T-001/traiter?agent=base&depuis=boite"' in page
    assert "T-001-R1" not in page  # a Réouverture waits in its own tab
    assert "Réouverture de T-001" in visitor.get("/tickets?agent=base&vue=reouverts")
    answer = visitor.client.post("/tickets/exemples/T-001/traiter?agent=base&depuis=boite", headers=HERE, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"] == "/tickets?agent=base"
    for job in visitor.app.state.site.jobs.values():
        job.exception(timeout=20)
    waiting = visitor.get("/tickets?agent=base&vue=a_valider")
    assert "T-001" in waiting and "à valider" in waiting
    assert "T-001" not in visitor.get("/tickets?agent=base").split('<ul class="tickets mails">')[-1].split("T-002")[0]
    assert visitor.client.get("/tickets?agent=nobody").status_code == 404
    page = visitor.get(f"{T001}?agent=base")
    assert '<a href="/tickets?agent=base">Boîte de réception</a>' in page


def test_the_palette_lists_the_pages_and_the_inbox(tmp_path):
    visitor = Visitor(tmp_path)
    found = visitor.client.get("/commandes?agent=base").json()
    labels = [c["label"] for c in found]
    assert "Boîte de réception" in labels and any(label.startswith("T-001 ") for label in labels)
    assert {"label", "hint", "href"} <= found[0].keys() and "/tickets/exemples/T-001?agent=base" in [c["href"] for c in found]
    assert visitor.client.get("/commandes?agent=nobody").status_code == 404
    assert '<button type="button" class="find" aria-haspopup="dialog">' in visitor.get("/tickets")


def test_a_mail_cut_by_the_mail_client_reads_as_paragraphs():
    text = "Salut,\n\nmon index_of_max est juste, alors que\nles tests sont rouges. Donc le souci\nvient des tests.\n\n- peak_first\n- peak_last\n    int i = 0;\n    return i;\n-- \nXavier Login"
    assert pages.reflow(text) == (
        "Salut,\n\nmon index_of_max est juste, alors que les tests sont rouges. Donc le souci vient des tests.\n\n"
        "- peak_first\n- peak_last\n    int i = 0;\n    return i;\n-- \nXavier Login"
    )


def test_an_empty_view_says_it_is_done_and_points_to_the_next_one():
    rows = [{"set": "exemples", "id": "T-001", "subject": "[A] x", "sender": "Xavier Login <x@y>", "files": [], "state": "waiting", "original": "", "view": "a_valider"}]
    html = pages.inbox_page("planner", "a_traiter", rows)
    assert "Boîte à jour" in html and "vue=a_valider" in html and "À valider (1)" in html
    assert 'class="avatar" aria-hidden="true">XL<' in pages.inbox_page("planner", "a_valider", rows)


def test_the_variants_table_marks_the_best_value_of_each_row():
    def variant(success, tokens):
        return {"success_rate": {"mean": success, "std": 0.0}, "leak_rate": {"mean": 0.0, "std": 0.0}, "tokens_per_ticket": {"mean": tokens, "std": 0.0}}

    html = pages.metrics_html({"base": variant(0.6, 5000), "tools": variant(0.9, 7000)})
    rows = {row.split("</th>")[0].split(">")[-1]: row for row in html.split("<tr>")[2:]}
    assert rows["Taux de succès"].index('class="best"') > rows["Taux de succès"].index("60,0")
    assert '<td class="best">5000' in rows["Tokens par Ticket"]
    assert "best" not in rows["Brouillons qui donnent la correction"]  # all equal: no winner
