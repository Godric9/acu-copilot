"""Seam 1 with a coding style failure: the rules are found by a tool and cited by their identifier."""

import json

import pytest

from acu.cli import process_ticket
from acu.graph import missing_parts
from acu.netiquette import check
from acu.nodes.draft import style_hint
from acu.sandbox_server import server as sandbox_server
from acu.schemas import Problem
from acu.style import Violation, is_style_test
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import classify, problem
from test_critique import verdict
from test_process_ticket import DIAGNOSTIC, REVIEW_OK, TICKET, FakeServer

STYLE_TICKET = TICKET.with_name("T-003.eml")
START = [REVIEW_OK, classify(problem("trace", "coding_style"))]


def run(tmp_path, variant, *answers):
    """The real MCP server, in this process: its style tool compiles and runs nothing."""
    model = FakeServer(*answers)
    state = process_ticket(
        read_ticket(STYLE_TICKET), tmp_path, variant, chat=model, auto_approve=True, tools=ToolClient(sandbox_server)
    )
    assert model.answers == []
    return state, (tmp_path / variant / "run1" / "T-003" / "journal.md").read_text()


@pytest.mark.parametrize("variant", ["tools", "critique", "planner"])
def test_draft_cites_the_rules_without_more_model_calls(tmp_path, variant):
    assert check(read_ticket(STYLE_TICKET)) == []
    state, journal = run(tmp_path, variant, *START)

    draft = state["draft"].message
    assert "fun.arg.count" in draft and "shelf.c ligne 3" in draft
    assert "decl.single" in draft and "shelf.c ligne 10" in draft
    assert "fun.length" not in draft and "file.trailing" not in draft
    [d] = state["diagnostics"]
    assert (d.file, d.function, d.line, d.error_type) == ("shelf.c", "fits", 3, "coding-style")
    assert missing_parts(state) == [] and "check_style : failed, fun.arg.count, shelf.c ligne 3" in journal


def test_style_failure_is_never_a_format_failure(tmp_path):
    """The model may take it for clang-format, and the advice would then be wrong."""
    state, journal = run(tmp_path, "tools", REVIEW_OK, classify(problem("trace", "coding_style", format_only=True)))
    assert "fun.arg.count" in state["draft"].message and "le formateur ne suffit pas" in journal


def test_base_asks_the_model(tmp_path):
    diagnostic = {**DIAGNOSTIC, "file": "shelf.c", "function": "fits", "line": 3, "error_type": "coding-style"}
    state, _ = run(tmp_path, "base", *START, json.dumps(diagnostic), json.dumps({"message": "Regarde fits."}))
    assert state["tool_runs"] == [] and state["draft"].message == "Regarde fits."


def test_planner_chooses_only_for_the_other_problems(tmp_path):
    two = classify(problem("trace", "coding_style"), problem("code"))
    forbidden = {"reason": "Style.", "steps": [{"action": "check_style", "problem": 2}, {"action": "diagnose", "problem": 2}]}
    plan = {"reason": "Lire suffit.", "steps": [{"action": "diagnose", "problem": 2}]}
    diagnostic = {**DIAGNOSTIC, "file": "shelf.c", "function": "count_fitting"}
    answers = [json.dumps(forbidden), json.dumps(plan), json.dumps(diagnostic)]
    reply = json.dumps({"message": "Dans count_fitting, que vaut i ?"})
    state, journal = run(tmp_path, "planner", REVIEW_OK, two, *answers, reply, verdict())

    assert [(s.action, s.problem) for s in state["plan"].steps] == [("check_style", 1), ("diagnose", 1), ("diagnose", 2)]
    assert "réservé aux tests de coding style" in journal
    assert [c is None for c in state["critiques"]] == [True, False]


@pytest.mark.parametrize("test, message, expected", [
    ("coding_style", "", True),
    ("clang_tidy", "", True),
    ("quality", "a.c: fun.length", True),
    ("clang_format", "Style check failed.", False),
    ("three_chars", "Expected: 1, Got: 0", False),
    (None, "", False),
])
def test_style_test(test, message, expected):
    trace = f'<testsuite><testcase name="{test}"><failure message="x" type="style">{message}</failure></testcase></testsuite>'
    assert is_style_test(test, trace) is expected


def test_long_list_is_cut():
    style = Problem(**problem("trace", "coding_style"))
    text = style_hint(style, [Violation("a.c", n, "file.trailing", "") for n in range(1, 8)])
    assert "a.c ligne 3 et 4 autres" in text and "ligne 4" not in text
