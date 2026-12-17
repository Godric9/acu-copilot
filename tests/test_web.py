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
        app.sidebar.selectbox[1].select(path).run()
        return app.sidebar.selectbox[2].select(variant).run()

    return open_it


def press(app, label):
    next(b for b in app.button if b.label == label).click().run()
    for job in web.worker()[1].values():
        job.exception(timeout=20)
    app.run()
    assert not app.exception
    return app


def folder(tmp_path, name) -> Path:
    return tmp_path / "base" / "run1" / name


def test_process_then_validate(tmp_path, open_page):
    app = press(open_page("exemples", "T-001", *FIRST), "Traiter le Ticket")
    assert app.text_area[0].value == DRAFT["message"]
    assert any("my_strrev, ligne 18" in c.value for c in app.code)
    press(app, "Valider la réponse")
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
    assert any("Problème annexe" in w.value for w in app.warning)
    press(app, "Traiter l'annexe")
    assert SIDE_REPLY["message"] in app.text_area[0].value
    assert "Traiter l'annexe" not in [b.label for b in app.button]


def test_critique_is_the_default_agent(tmp_path, open_page, monkeypatch):
    monkeypatch.setattr("acu.process.ToolClient", lambda: ToolClient(FakeSandbox(COMPILED).server))
    answers = [*START, json.dumps(DRAFT), verdict(reason="La réponse pose une question.")]
    app = open_page("exemples", "T-001", *answers, variant="critique", server=ToolServer)
    assert AppTest.from_string("from acu.web import page\npage()").run().sidebar.selectbox[2].value == "critique"
    press(app, "Traiter le Ticket")
    assert any(t.value.startswith("Critique : accepté. La réponse") for t in app.text)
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


def test_untrusted_text_is_escaped():
    attack = "<img src=x onerror=alert(1)>"
    event = {"status": "ok", "timestamp": "2026-12-17T10:00:00.000+00:00", "step": "classify", "summary": attack}
    trace = '<testsuite><testcase name="&lt;img src=x&gt;"/></testsuite>'
    for html in (web.code_html(attack, {1}), web.steps_html([event]), web.tests_html(trace)):
        assert "<img" not in html and "&lt;img" in html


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
