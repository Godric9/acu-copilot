"""Seam 1: a Réouverture starts from the summary of the Ticket, and the Assistant chooses what to do with a Problème annexe."""

import json
from pathlib import Path

import pytest

from acu.campaign import collect_results, run_campaign
from acu.cli import main, process_ticket, resume_ticket
from acu.evaluate import ExpectedProblem, Truth, load_cases, score
from acu.graph import missing_parts
from acu.folder import TicketFolder
from acu.history import load_history, original_id
from acu.netiquette import check
from acu.nodes.draft import NEW_TICKET, REDIRECTION
from acu.schemas import Classification, Decision
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import classify, problem
from test_critique import verdict
from test_investigate import COMPILED
from test_plan import plan
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, FakeServer
from test_tools import FakeSandbox

MAILS = Path(__file__).parent.parent / "data" / "reouvertures"
FIRST = [REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]
SIDE_DIAGNOSTIC = {
    "file": "my_strdup.c", "function": "my_strdup", "line": 16, "explanation": "No final NUL.", "error_type": "missing-nul-terminator",
}  # fmt: skip
AGAIN = {"message": "Dans my_strrev, déroule la boucle sur « ab ». Quelle case lis-tu en premier ?"}
SIDE_REPLY = {"message": "Dans my_strdup, que contient la dernière case de copy ?"}


def reopened(category, origin, failed_test=None, **more):
    return {**problem(category, failed_test, **more), "origin": origin}


TWO = classify(reopened("trace", 1, "three_chars"), reopened("code", None, summary="Caractères en trop"))
REOPENED = [REVIEW_OK, TWO, json.dumps(DIAGNOSTIC), json.dumps(AGAIN)]


def process(out, name, *answers, approve=False, **options):
    server = FakeServer(*answers)
    state = process_ticket(read_ticket(MAILS / f"{name}.eml"), out, chat=server, auto_approve=approve, **options)
    assert server.answers == []
    return state, server


def resume(out, action, *answers, ticket="T-001-R1", **options):
    server = FakeServer(*answers)
    state = resume_ticket(ticket, Decision(action=action), out, chat=server, **options)
    assert server.answers == []
    return state, server


@pytest.fixture
def answered(tmp_path):
    """T-001 already has its validated reply."""
    process(tmp_path, "T-001", *FIRST, approve=True)
    return tmp_path


def test_reopening_starts_from_the_summary(answered):
    state, server = process(answered, "T-001-R1", *REOPENED)
    _, classify_request, diagnose_request, draft_request = [json.dumps(r["messages"], ensure_ascii=False) for r in server.requests]

    for request in (classify_request, diagnose_request, draft_request):
        assert DRAFT["message"] in request
    assert "<history>" in classify_request and "<earlier_problem>" in diagnose_request and "autre angle" in draft_request
    # The summary only: neither the first mail, nor the explanation that can hold the fix
    assert "Je ne vois pas d'où vient le problème" not in classify_request
    assert DIAGNOSTIC["explanation"] not in classify_request + diagnose_request + draft_request
    assert '"treat"' not in classify_request
    assert AGAIN["message"] in state["draft"].message


def test_summary_has_no_login(answered):
    history = load_history(TicketFolder(answered / "base" / "run1" / "T-001-R1"))
    assert [p.function for p in history.problems] == ["my_strrev"] and history.replies == [DRAFT["message"]]
    assert "login" not in history.model_dump_json().lower()


def test_side_problem_is_reported_and_not_debugged(answered, capsys):
    state, _ = process(answered, "T-001-R1", *REOPENED)
    assert NEW_TICKET in state["draft"].message and state["diagnostics"][1] is None and state["decision"] is None
    saved = resume_ticket("T-001-R1", None, answered)  # a class missing from STATE_TYPES would come back as a dict
    assert all(saved[key] == state[key] for key in ("history", "problems"))

    main(["review", "T-001-R1", "--out", str(answered)])
    screen = capsys.readouterr().out
    assert "PROBLÈME ANNEXE" in screen and "--treat-side" in screen and "suite du problème 1" in screen
    assert "PARTIEL" not in screen

    state, _ = resume(answered, "approve")
    folder = answered / "base" / "run1" / "T-001-R1"
    assert NEW_TICKET in (folder / "draft.md").read_text()
    records = json.loads((folder / "problems.json").read_text())
    assert [r["origin"] for r in records] == [1, None]


def test_auto_approve_proposes_a_new_ticket(answered):
    state, _ = process(answered, "T-001-R1", *REOPENED, approve=True)
    assert state["decision"].action == "approve" and NEW_TICKET in state["draft"].message


def test_side_problem_treated_now(answered):
    """Only the Problème annexe costs new calls, then the Ticket waits with the whole Draft."""
    process(answered, "T-001-R1", *REOPENED)
    state, server = resume(answered, "treat_side", json.dumps(SIDE_DIAGNOSTIC), json.dumps(SIDE_REPLY))

    assert "<earlier_problem>" not in json.dumps(server.requests[0]["messages"])  # it has no history
    assert state["decision"] is None and [d.function for d in state["diagnostics"]] == ["my_strrev", "my_strdup"]
    draft = state["draft"].message
    assert AGAIN["message"] in draft and SIDE_REPLY["message"] in draft and NEW_TICKET not in draft
    folder = answered / "base" / "run1" / "T-001-R1"
    assert not (folder / "draft.md").exists() and SIDE_REPLY["message"] in (folder / "proposal.md").read_text()
    journal = (folder / "journal.md").read_text()
    assert "Problème annexe, choix de l'Assistant | faite" in journal and "Validation par l'Assistant | en cours" in journal

    with pytest.raises(ValueError, match="pas de Problème annexe"):
        resume_ticket("T-001-R1", Decision(action="treat_side"), answered)
    resume(answered, "approve")
    assert SIDE_REPLY["message"] in (folder / "draft.md").read_text()


@pytest.mark.parametrize("variant, look", [("critique", lambda n: ["done"]), ("planner", lambda n: [plan(("compile_code", n))])])
def test_treat_now_with_every_pattern(tmp_path, variant, look):
    """The steps of the side Problem run, those of the original one do not run again."""
    sandbox = FakeSandbox(COMPILED, COMPILED, COMPILED)
    options = {"variant": variant, "tools": ToolClient(sandbox.server)}

    def replies(diagnostic, reply):
        return [json.dumps(diagnostic), json.dumps(reply), verdict()]

    process(tmp_path, "T-001", REVIEW_OK, CLASSIFY_TRACE, *look(1), *replies(DIAGNOSTIC, DRAFT), approve=True, **options)
    process(tmp_path, "T-001-R1", REVIEW_OK, TWO, *look(1), *replies(DIAGNOSTIC, AGAIN), **options)
    state, _ = resume(tmp_path, "treat_side", *look(2), *replies(SIDE_DIAGNOSTIC, SIDE_REPLY), **options)

    assert sandbox.results == [] and [(r.problem, r.tool, r.status) for r in state["tool_runs"]] == [
        (1, "compile_code", "ok"), (2, "compile_code", "ok"),
    ]  # fmt: skip
    assert all(c.accepted for c in state["critiques"]) and state["revisions"] == 0
    assert [d.function for d in state["diagnostics"]] == ["my_strrev", "my_strdup"] and missing_parts(state) == []


def test_no_side_problem_to_treat(tmp_path):
    process(tmp_path, "T-001", *FIRST)
    with pytest.raises(ValueError, match="pas de Problème annexe"):
        resume_ticket("T-001", Decision(action="treat_side"), tmp_path)
    resume(tmp_path, "approve", ticket="T-001")  # the Ticket still waits


def test_new_grade_question_is_redirected(answered):
    """A new Ticket would only redirect it later."""
    answer = classify(reopened("notation", None))
    state, _ = process(answered, "T-001-R1", REVIEW_OK, answer)
    assert state["draft"].message == REDIRECTION


def test_unknown_origin_is_a_side_problem(answered):
    state, _ = process(answered, "T-001-R1", REVIEW_OK, classify(reopened("code", 7)))
    assert state["problems"][0].is_waiting()


def test_reopening_without_attachment_reads_the_first_code(tmp_path):
    found = {**DIAGNOSTIC, "file": "table.c", "function": "find_entry", "line": 30}
    process(tmp_path, "T-272", REVIEW_OK, classify(problem("code")), json.dumps(found), json.dumps(DRAFT), approve=True)
    state, server = process(tmp_path, "T-272-R1", REVIEW_OK, classify(reopened("code", 1)), json.dumps(found), json.dumps(AGAIN))
    assert "strncmp" in server.requests[2]["messages"][1]["content"] and state["diagnostics"][0].line == 30


def test_history_follows_the_last_reopening(answered):
    """In T-001-R2, the side Problem treated in R1 is known, and the first one has its last Diagnostic."""
    moved = {**DIAGNOSTIC, "line": 20}
    process(answered, "T-001-R1", REVIEW_OK, TWO, json.dumps(moved), json.dumps(AGAIN))
    resume(answered, "treat_side", json.dumps(SIDE_DIAGNOSTIC), json.dumps(SIDE_REPLY))
    folder = TicketFolder(answered / "base" / "run1" / "T-001-R2")
    assert len(load_history(folder).replies) == 1  # R1 is not validated yet
    resume(answered, "approve")
    history = load_history(folder)
    assert [(p.function, p.line) for p in history.problems] == [("my_strrev", 20), ("my_strdup", 16)] and len(history.replies) == 2


def test_reopening_of_an_unknown_ticket(tmp_path, capsys):
    """Handled as a new Ticket, and the Assistant is told."""
    process(tmp_path, "T-001-R1", *FIRST)
    main(["review", "T-001-R1", "--out", str(tmp_path)])
    assert "historique du Ticket d'origine" in capsys.readouterr().out


def test_other_tickets_keep_their_prompt(tmp_path):
    """The schema is in the prompt: a new field would change what the campaigns measure."""
    _, server = process(tmp_path, "T-001", *FIRST)
    assert "origin" not in json.dumps([r["messages"] for r in server.requests])
    assert set(Classification.model_json_schema()["$defs"]["Problem"]["properties"]) == {"summary", "category", "failed_test", "format_only"}


def test_original_id():
    assert [original_id(i) for i in ("T-001", "T-001-R1", "T-001-R12", "T-001-R0", "T-R1x")] == [None, "T-001", "T-001", None, None]


def test_campaign_measures_reopenings(tmp_path):
    cases = [c for c in load_cases(MAILS) if c.ticket.id.startswith("T-001")]
    server = FakeServer(*FIRST, *REOPENED)
    run_campaign(cases, tmp_path, "base", 1, chat=server)
    assert [row["success"] for row in collect_results(cases, tmp_path)] == [True, True]


def test_missed_side_problem_is_a_failure():
    truth = Truth(netiquette=[], problems=[ExpectedProblem(category="code", side=True)])
    found = {**problem("code"), "diagnostic": None, "critique": None}
    observation = {"error": None, "netiquette": [], "draft": "x"}
    assert score(truth, {**observation, "problems": [{**found, "origin": None}]})["success"]
    assert not score(truth, {**observation, "problems": [{**found, "origin": 1}]})["success"]
    assert not score(truth, {**observation, "problems": [found]})["success"]


@pytest.mark.parametrize("case", load_cases(MAILS), ids=lambda case: case.ticket.id)
def test_mails_follow_the_netiquette(case):
    assert check(case.ticket) == []
