"""The web page, driven as a user would, with a fake model server."""

import json
from pathlib import Path

import pytest

pytest.importorskip("streamlit", reason="uv run --group web pytest")
from streamlit.testing.v1 import AppTest

import acu.web as web
from acu.tools import ToolClient
from test_classification import classify, problem
from test_critique import START, verdict
from test_investigate import COMPILED, ToolServer
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, FakeServer
from test_reopening import REOPENED, SIDE_DIAGNOSTIC, SIDE_REPLY
from test_tools import FakeSandbox

FIRST = [REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]


@pytest.fixture
def open_page(tmp_path, monkeypatch):
    """Return a function that opens the page on one Ticket, with the base variant and scripted answers."""
    web.worker.clear()
    monkeypatch.setattr(web, "OUT", tmp_path)

    def open_it(folder, name, *answers, variant="base", server=FakeServer):
        monkeypatch.setattr(web, "ollama_chat", server(*answers))
        app = AppTest.from_string("from acu.web import page\npage()", default_timeout=20).run()
        app.sidebar.selectbox[0].select(folder).run()
        path = next(p for p in (web.DATA / folder).glob("*.eml") if p.stem == name)
        app.sidebar.radio[0].set_value(path).run()
        return app.selectbox(key="agent").select(variant).run()

    return open_it


def press(app, label):
    next(b for b in app.button if b.label == label).click().run()
    for job in web.worker()[1].values():
        job.exception(timeout=20)
    app.run()
    assert not app.exception
    return app


def html(app) -> str:
    return " ".join(e.proto.body for e in app.get("html"))


def folder(tmp_path, name) -> Path:
    return tmp_path / "base" / "run1" / name


def test_process_then_validate(tmp_path, open_page):
    app = press(open_page("exemples", "T-001", *FIRST), "Traiter le Ticket")
    assert app.text_area[0].value == DRAFT["message"]
    assert "my_strrev.c, ligne 18" in html(app)
    assert app.sidebar.radio[0].proto.captions[0] == "à valider"
    press(app, "Valider la réponse")
    assert app.sidebar.radio[0].proto.captions[0] == "traité"
    assert (folder(tmp_path, "T-001") / "draft.md").read_text().strip() == DRAFT["message"]
    assert any("validée" in s.value for s in app.success)


def test_a_changed_draft_is_an_edit(tmp_path, open_page):
    app = press(open_page("exemples", "T-001", *FIRST), "Traiter le Ticket")
    app.text_area[0].set_value("Relis ta boucle.").run()
    press(app, "Valider ma version")
    assert json.loads((folder(tmp_path, "T-001") / "decision.json").read_text())["action"] == "edit"
    assert (folder(tmp_path, "T-001") / "draft.md").read_text() == "Relis ta boucle.\n"


def test_reject_needs_a_reason(tmp_path, open_page):
    app = press(open_page("exemples", "T-001", *FIRST), "Traiter le Ticket")
    next(b for b in app.button if b.label == "Rejeter").click().run()
    assert "commentaire" in app.error[0].value and not (folder(tmp_path, "T-001") / "decision.json").exists()


def test_side_problem_treated_from_the_page(tmp_path, open_page):
    app = press(open_page("reouvertures", "T-001", *FIRST), "Traiter le Ticket")
    press(app, "Valider la réponse")
    app = press(open_page("reouvertures", "T-001-R1", *REOPENED, json.dumps(SIDE_DIAGNOSTIC), json.dumps(SIDE_REPLY)), "Traiter le Ticket")
    assert "Problème annexe, sans lien" in html(app)
    press(app, "Traiter le Problème annexe")
    assert SIDE_REPLY["message"] in app.text_area[0].value
    assert "Traiter le Problème annexe" not in [b.label for b in app.button]


def test_a_reopening_without_attachment_shows_the_earlier_code(tmp_path, open_page):
    body = open_page("reouvertures", "T-272-R1")
    assert 'class="acu-code"' not in html(body)
    first = press(open_page("reouvertures", "T-272", REVIEW_OK, classify(problem("notation"))), "Traiter le Ticket")
    press(first, "Valider la réponse")
    assert "ce code vient du mail précédent" in html(open_page("reouvertures", "T-272-R1"))


def test_critique_is_the_default_agent(tmp_path, open_page, monkeypatch):
    monkeypatch.setattr("acu.process.ToolClient", lambda: ToolClient(FakeSandbox(COMPILED).server))
    answers = [*START, json.dumps(DRAFT), verdict(reason="La réponse pose une question.")]
    app = open_page("exemples", "T-001", *answers, variant="critique", server=ToolServer)
    assert AppTest.from_string("from acu.web import page\npage()").run().selectbox(key="agent").value == "critique"
    press(app, "Traiter le Ticket")
    assert "Critique : accepté. La réponse" in html(app)
    press(app, "Valider la réponse")
    assert (tmp_path / "critique" / "run1" / "T-001" / "draft.md").exists()


def test_netiquette_rejection(open_page):
    app = press(open_page("exemples", "T-002"), "Traiter le Ticket")
    assert "Rejet nétiquette" in app.error[0].value and not app.text_area


def test_a_crash_is_shown(open_page, monkeypatch):
    def broken(*args, **options):
        raise RuntimeError("disque plein")

    monkeypatch.setattr(web, "process_ticket", broken)
    app = press(open_page("exemples", "T-001"), "Traiter le Ticket")
    assert "disque plein" in app.error[0].value


def test_untrusted_text_is_escaped(tmp_path):
    attack = "<img src=x onerror=alert(1)>"
    event = {"status": "ok", "timestamp": "2026-12-17T10:00:00.000+00:00", "step": "classify", "summary": attack}
    trace = '''<t><testcase name="&lt;img src=x&gt;"><failure>&lt;img src=x&gt;</failure></testcase>
        <testcase name="b"><failure>Expected: 1, Got: &lt;img src=x&gt;</failure></testcase><testcase name="&lt;img 2&gt;"/></t>'''
    ticket = web.read_ticket(web.DATA / "exemples" / "T-001.eml")
    diagnostic = {"file": attack, "function": attack, "line": 1, "error_type": attack, "explanation": attack}
    record = {"category": "code", "failed_test": attack, "summary": attack, "diagnostic": diagnostic,
              "critique": {"reason": attack, "gives_fix": False, "grounded": True}}  # fmt: skip
    for text in (
        web.letter_html(attack), web.code_html(attack, [diagnostic]), web.steps_html([event]), web.tests_html(trace),
        web.problem_html(1, record, ticket),
    ):  # fmt: skip
        assert "<img" not in text and "&lt;img" in text


def test_the_note_is_written_under_its_line():
    diagnostic = {"file": "a.c", "function": "f", "line": 2, "error_type": "off-by-one", "explanation": "Trop loin."}
    rows = web.code_html("int a;\nint b;\nint c;", [diagnostic]).split("<div")
    assert "int b;" in rows[3] and "class=bug" in rows[3] and "Trop loin." in rows[4] and "int c;" in rows[5]


def test_a_line_out_of_the_code_is_not_lost():
    ticket = web.read_ticket(web.DATA / "exemples" / "T-001.eml")
    diagnostic = {"file": "my_strrev.c", "function": "f", "line": 999, "error_type": "other", "explanation": "Ailleurs."}
    record = {"category": "code", "failed_test": None, "summary": "x", "diagnostic": diagnostic, "critique": None}
    assert "Ailleurs." in web.problem_html(1, record, ticket)


def test_trace_table():
    trace = "<t><testcase name='a'><failure>x.c:3: Expected: `cba`, Got: `` </failure></testcase><testcase name='b'/></t>"
    assert "<td>cba</td><td class=\"got\">vide</td>" in web.tests_html(trace) and "Tests réussis : b" in web.tests_html(trace)
    assert web.tests_html("<cassé") == ""


def test_steps_ahead():
    def ahead(variant, *steps):
        return web.steps_ahead([{"step": step} for step in steps], variant)

    assert ahead("base", "read", "netiquette", "classify") == [
        "Diagnostic", "Rédaction du Brouillon", "Préparation de la validation", "Validation par l'Assistant",
    ]  # fmt: skip
    assert "Critique du Brouillon" in ahead("critique", "draft") and ahead("critique", "critique", "draft")[0] == "Préparation de la validation"
    assert ahead("base", "read", "prepare", "validate", "side")[0] == "Diagnostic"
    assert "à faire" in web.steps_html([], ahead("base"))
    assert set(web.UNUSED) == set(web.CONFIGURATIONS)


def test_marks_count_the_successful_runs():
    rows = [{"variant": v, "ticket_id": t, "success": str(ok)} for v, t, ok in (
        ("base", "T-1", True), ("base", "T-1", True), ("base", "T-2", False), ("base", "T-2", True), ("<b>", "T-2", False))]  # fmt: skip
    text = web.marks_html(rows)
    assert text.index("T-2") < text.index("T-1")  # the hardest first
    assert 'class="m3" title="T-1, base : 2 sur 2">2<' in text and 'class="m0" title="T-2, &lt;b&gt; : 0 sur 1">0<' in text
    assert 'title="T-1, &lt;b&gt; : 0 sur 0"><' in text and "<b>" not in text


def test_results_compare_with_the_first_variant():
    def metrics(success):
        values = {"success_rate": success, "location_rate": 0.7, "tokens_per_ticket": 5000, "compute_s_per_ticket": 100}
        return {"tickets": 37, "runs": 3, **{k: {"mean": v, "std": 0} for k, v in values.items()}}

    text = web.results_html({"base": metrics(0.676), "base-tri": metrics(0.919), "x": metrics(0.5)})
    assert "Meilleur agent : base-tri" in text and "92 %" in text and "68 % avec base" in text
    assert " avec " not in web.results_html({"base": metrics(0.676)})


def test_markdown_is_escaped():
    assert web.plain("![x](http://a) **b**") == r"\!\[x\]\(http\://a\) \*\*b\*\*"


def test_waiting_rule_is_the_same_as_in_the_graph():
    from acu.schemas import ReopenedProblem

    for category in ("code", "trace", "notation", "out_of_scope"):
        for origin in (None, 1):
            for treat in (False, True):
                p = ReopenedProblem(**problem(category), origin=origin, treat=treat)
                assert web.is_waiting(p.model_dump()) == p.is_waiting()
    assert not web.is_waiting(json.loads(classify(problem("code")))["problems"][0])
