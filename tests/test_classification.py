"""Seam 1: the Ticket is split into Problems, and each Category gets its own answer."""

import csv
import json

import pytest

from acu.cli import process_ticket
from acu.model import MAX_ATTEMPTS
from acu.nodes.draft import PERMANENCE, REDIRECTION
from acu.ticket import failed_tests, read_ticket
from test_process_ticket import DIAGNOSTIC, DRAFT, REVIEW_OK, TICKET, FakeServer

# A question without attachments: valid, a notation question needs neither code nor trace.
NO_ATTACHMENT = """From: Xavier Login <xavier.login@epita.fr>
To: assistants@tickets.example
Subject: [MY_STRREV][NOTATION] Nombre de tests pour valider
MIME-Version: 1.0
Content-Type: text/plain; charset=utf-8
Content-Transfer-Encoding: 8bit

Bonjour,

Combien de tests faut-il passer pour valider l'exercice ?

Merci d'avance.
""" + "\n-- \nXavier Login\nING1 - PSC\n"  # the "-- " separator keeps its space


def problem(category, failed_test=None, format_only=False, summary="Une question"):
    return {"summary": summary, "category": category, "failed_test": failed_test, "format_only": format_only}


def classify(*problems):
    return json.dumps({"problems": list(problems)})


def run(tmp_path, mail_path, *answers):
    server = FakeServer(*answers)
    ticket = read_ticket(mail_path)
    state = process_ticket(ticket, tmp_path / "runs", chat=server, auto_approve=True)
    out_dir = tmp_path / "runs" / "base" / "run1" / ticket.id
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    with (tmp_path / "runs" / "costs.csv").open() as f:
        costs = list(csv.DictReader(f))
    return state, server, out_dir, events, costs


@pytest.fixture
def no_attachment(tmp_path):
    path = tmp_path / "T-200.eml"
    path.write_text(NO_ATTACHMENT, encoding="utf-8")
    return path


@pytest.mark.parametrize("category, answer", [("notation", REDIRECTION), ("out_of_scope", PERMANENCE)])
def test_question_without_debugging_gets_a_fixed_answer(tmp_path, no_attachment, category, answer):
    state, server, out_dir, events, costs = run(tmp_path, no_attachment, REVIEW_OK, classify(problem(category)))

    assert state["violations"] == []
    assert (out_dir / "draft.md").read_text().strip() == answer
    # No Diagnostic and no draft call: the classify router goes straight to the Draft
    assert [e["step"] for e in events] == ["read", "netiquette", "netiquette_review", "classify", "draft", "prepare", "validate", "write"]
    assert [r["notes"] for r in costs] == ["step=netiquette_review think=false", "step=classify think=false"]
    [saved] = json.loads((out_dir / "problems.json").read_text())
    assert saved["category"] == category and saved["diagnostic"] is None


def test_format_failure_is_not_debugged(tmp_path):
    answers = (REVIEW_OK, classify(problem("trace", "three_chars", format_only=True)))
    state, server, out_dir, events, costs = run(tmp_path, TICKET, *answers)

    draft = (out_dir / "draft.md").read_text()
    assert "three_chars" in draft and "formateur" in draft
    assert len(server.requests) == 2 and "diagnose" not in [e["step"] for e in events]


def test_code_problem_is_diagnosed(tmp_path):
    answers = (REVIEW_OK, classify(problem("code")), json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    state, server, out_dir, events, costs = run(tmp_path, TICKET, *answers)

    assert state["diagnostics"][0].function == "my_strrev"
    assert "failed test: aucun test précis" in server.requests[2]["messages"][1]["content"]
    assert (out_dir / "draft.md").read_text().strip() == DRAFT["message"]


def test_ticket_with_several_problems(tmp_path):
    answers = (
        REVIEW_OK,
        classify(problem("trace", "three_chars", summary="Sortie vide"), problem("notation", summary="Combien de tests")),
        json.dumps(DIAGNOSTIC),
        json.dumps(DRAFT),
    )
    state, server, out_dir, events, costs = run(tmp_path, TICKET, *answers)

    # One Diagnostic for the trace problem only, then one draft call
    assert [d is not None for d in state["diagnostics"]] == [True, False]
    assert [r["notes"].split()[0] for r in costs] == [
        "step=netiquette_review", "step=classify", "step=diagnose", "step=draft",
    ]
    # The replies are joined in one Draft, one part per Problem
    draft = (out_dir / "draft.md").read_text()
    assert f"Problème 1 : Sortie vide\n{DRAFT['message']}" in draft
    assert f"Problème 2 : Combien de tests\n{REDIRECTION}" in draft
    assert [p["category"] for p in json.loads((out_dir / "problems.json").read_text())] == ["trace", "notation"]


def test_test_name_not_in_the_trace_is_dropped(tmp_path):
    answers = (REVIEW_OK, classify(problem("trace", "invented_test")), json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    state, server, out_dir, events, costs = run(tmp_path, TICKET, *answers)

    assert state["problems"][0].failed_test is None
    assert events[3]["status"] == "partial" and "invented_test" in events[3]["summary"]


def test_trace_problem_without_failing_test_becomes_code(tmp_path, no_attachment):
    state, server, out_dir, events, costs = run(tmp_path, no_attachment, REVIEW_OK, classify(problem("trace", "invented_test")))

    [found] = state["problems"]
    assert (found.category, found.failed_test) == ("code", None)
    assert "invented_test" in events[3]["summary"] and "reclassé code" in events[3]["summary"]


def test_format_failure_without_trace_is_still_not_debugged(tmp_path, no_attachment):
    state, *_ = run(tmp_path, no_attachment, REVIEW_OK, classify(problem("trace", format_only=True)))

    assert state["problems"][0].category == "trace"
    assert state["violations"] == [] and "formateur" in state["draft"].message


def test_unknown_category_falls_back_to_one_code_problem(tmp_path):
    answers = (REVIEW_OK, *[classify(problem("hors périmètre"))] * MAX_ATTEMPTS, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    state, server, out_dir, events, costs = run(tmp_path, TICKET, *answers)

    assert costs[1]["status"] == "invalid_json"
    assert "partial" in [e["status"] for e in events if e["step"] == "classify"]
    assert [p.category for p in state["problems"]] == ["code"]
    assert state["diagnostics"][0] is not None  # as in V0: the Ticket is still debugged


def test_code_problem_without_code_makes_no_call(tmp_path, no_attachment):
    state, server, out_dir, events, costs = run(tmp_path, no_attachment, REVIEW_OK, classify(problem("code")))

    assert len(server.requests) == 2
    assert ("diagnose", "error") in [(e["step"], e["status"]) for e in events]
    assert "à la main" in (out_dir / "draft.md").read_text()


def test_failed_tests_reads_the_trace():
    ticket = read_ticket(TICKET)
    assert failed_tests(ticket.trace) == {"three_chars", "even_length", "hello_word"}
    assert failed_tests("not xml") == set()


def test_two_traces_are_refused(tmp_path):
    mail = TICKET.read_text(encoding="utf-8")
    trace_part = "--acu-boundary\nContent-Type: text/xml" + mail.split("--acu-boundary\nContent-Type: text/xml", 1)[1]
    path = tmp_path / "T-201.eml"
    path.write_text(mail.replace("--acu-boundary--\n", "") + trace_part, encoding="utf-8")
    with pytest.raises(ValueError, match="more than one"):
        read_ticket(path)


def test_router_skips_the_diagnose_node():
    """The diagnose node would skip these Problems anyway; the router keeps the branch visible in the graph."""
    from acu.graph import after_classify
    from acu.schemas import Problem

    no_debug = [Problem(**problem("notation")), Problem(**problem("trace", "t", format_only=True))]
    assert after_classify({"problems": no_debug}) == "draft"
    assert after_classify({"problems": [*no_debug, Problem(**problem("code"))]}) == "diagnose"


def test_too_many_problems_fall_back_to_one(tmp_path):
    """A mail must not decide how many thinking calls run: more than 5 problems is an invalid answer."""
    answers = (REVIEW_OK, classify(*[problem("code")] * 6), json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    state, server, out_dir, events, costs = run(tmp_path, TICKET, *answers)

    assert costs[1]["status"] == "invalid_json" and len(state["problems"]) == 1
