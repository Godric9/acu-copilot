"""Seam 1 with the planner: the model proposes a plan, the code checks it, then runs it step by step."""

import json

import pytest

from acu.cli import main, process_ticket
from acu.graph import missing_parts
from acu.journal import render_journal
from acu.model import MAX_ATTEMPTS
from acu.nodes.plan import MAX_PLANS, check_plan, with_diagnoses
from acu.schemas import ExecutionPlan
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import NO_ATTACHMENT, classify, problem
from test_critique import verdict
from test_investigate import COMPILED, CRASH, ToolServer, test_code
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, TICKET
from test_tools import FakeSandbox

END = [json.dumps(DRAFT), verdict()]
FULL = ["compile_code", "run_tests", "diagnose"]


def plan(*steps):
    """A plan of the model: "compile_code" means on Problem 1, ("compile_code", 2) on Problem 2. The code adds diagnose."""
    pairs = [s if isinstance(s, tuple) else (s, 1) for s in steps]
    return json.dumps({"reason": "Il suffit de lire.", "steps": [{"action": a, "problem": n} for a, n in pairs]})


def run(tmp_path, sandbox, *answers, path=TICKET, auto_approve=True):
    server = ToolServer(*answers)
    state = process_ticket(
        read_ticket(path), tmp_path, "planner", chat=server, auto_approve=auto_approve, tools=ToolClient(sandbox.server)
    )
    assert server.answers == [] and sandbox.results == []
    out_dir = tmp_path / "planner" / "run1" / path.stem
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    return state, server, out_dir, [(e["step"], e["status"], e["summary"]) for e in events if e["step"] in ("plan", "execute")]


def test_short_plan_never_calls_the_sandbox(tmp_path):
    sandbox = FakeSandbox()
    state, server, out_dir, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, plan(), json.dumps(DIAGNOSTIC), *END)

    assert sandbox.calls == [] and state["diagnostics"][0].line == 18
    step = "étape 1 : diagnose, problème 1"
    assert events == [("plan", "ok", step), ("execute", "ok", step)]
    question = server.requests[2]["messages"][1]["content"]
    assert "Problème 1" in question and "my_strrev.c (" in question and "<trace>" in question


def test_full_plan_runs_in_order(tmp_path):
    sandbox = FakeSandbox(COMPILED, CRASH)
    answers = [plan("compile_code", "run_tests"), test_code("int main(void)\n{}"), "done", json.dumps(DIAGNOSTIC)]
    state, server, out_dir, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, *answers, *END)

    assert [name for name, *_ in sandbox.calls] == ["compile_code", "run_test"]
    assert '<execution tool="run_test" status="crash">' in server.requests[5]["messages"][1]["content"]
    assert [summary for step, _, summary in events if step == "execute"] == [
        f"étape {i} : {action}, problème 1" for i, action in enumerate(FULL, start=1)
    ]
    assert missing_parts(state) == []


@pytest.mark.parametrize("action", ["delete_files", "check_style", "diagnose"])
def test_action_out_of_the_list_is_refused_before_anything_runs(tmp_path, action):
    sandbox = FakeSandbox()
    attack = plan(action)
    state, server, _, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, attack, plan(), json.dumps(DIAGNOSTIC), *END)

    assert events[0][:2] == ("plan", "retry") and sandbox.calls == []
    assert [s.action for s in state["plan"].steps] == ["diagnose"]


def test_model_gets_the_errors_of_its_plan(tmp_path):
    sandbox = FakeSandbox()
    answers = [plan("run_tests"), plan(), json.dumps(DIAGNOSTIC)]
    state, server, _, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, *answers, *END)

    second = server.requests[3]["messages"][1]["content"]
    assert "demande compile_code avant, pour le même problème" in second
    assert (state["plan_source"], state["plans_refused"]) == ("model", 1)
    assert "rien n'est exécuté" in events[0][2] and sandbox.calls == []


@pytest.mark.parametrize("bad, refused", [
    ([plan("run_tests")] * MAX_PLANS, MAX_PLANS),  # always the same mistake
    (["not json"] * MAX_ATTEMPTS, 0),
])
def test_without_a_valid_plan_the_fixed_one_runs(tmp_path, bad, refused):
    sandbox = FakeSandbox(COMPILED)
    state, server, _, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, *bad, "done", json.dumps(DIAGNOSTIC), *END)

    assert [s.action for s in state["plan"].steps] == FULL and state["diagnostics"][0].line == 18
    assert ("plan", "partial", "plan fixe à la place") in events
    assert (state["plan_source"], state["plans_refused"]) == ("fixed", refused)


@pytest.mark.parametrize("steps, error", [
    ([("compile_code", 3), ("compile_code", 1), ("run_tests", 3)], None),  # Problems may be mixed
    ([], None),  # reading may be enough
    ([("compile_code", 2)], "problème inconnu"),  # Problem 2 has no bug to find
    ([("compile_code", 1), ("compile_code", 1)], "déjà dans le plan"),
    ([("compile_code", 1), ("run_tests", 3)], "demande compile_code"),
])
def test_check_plan(steps, error):
    numbers = [1, 3]
    errors = check_plan(ExecutionPlan(reason="", steps=[{"action": a, "problem": n} for a, n in steps]), numbers)
    assert errors == [] if error is None else any(error in e for e in errors)


def test_the_code_adds_one_diagnose_per_problem():
    chosen = ExecutionPlan(reason="", steps=[{"action": a, "problem": n} for a, n in [("compile_code", 3), ("compile_code", 1), ("run_tests", 3)]])
    assert [(s.action, s.problem) for s in with_diagnoses(chosen, [1, 2, 3]).steps] == [
        ("diagnose", 2), ("compile_code", 3), ("compile_code", 1), ("diagnose", 1), ("run_tests", 3), ("diagnose", 3),
    ]  # fmt: skip


def test_each_problem_has_its_own_steps(tmp_path):
    three = classify(problem("notation"), problem("trace", "three_chars"), problem("code"))
    sandbox = FakeSandbox(COMPILED)
    answers = [three, plan(("compile_code", 3)), json.dumps(DIAGNOSTIC), json.dumps({**DIAGNOSTIC, "line": 3})]
    state, server, *_ = run(tmp_path, sandbox, REVIEW_OK, *answers, json.dumps(DRAFT), json.dumps(DRAFT), verdict(), verdict())

    assert [d and d.line for d in state["diagnostics"]] == [None, 18, 3]
    assert "<execution" not in server.requests[3]["messages"][1]["content"]  # the compilation was for Problem 3
    assert "<execution" in server.requests[4]["messages"][1]["content"]


def test_nothing_to_debug_needs_no_plan_from_the_model(tmp_path):
    path = tmp_path / "T-200.eml"
    path.write_text(NO_ATTACHMENT, encoding="utf-8")
    state, _, _, events = run(tmp_path, FakeSandbox(), REVIEW_OK, classify(problem("notation")), path=path)
    assert events == [("plan", "ok", "rien à déboguer, aucune étape")] and state["plan"].steps == []


def test_dead_sandbox_leaves_a_partial_result(tmp_path, monkeypatch):
    monkeypatch.setattr("acu.tools.SOCKET", tmp_path / "nothing.sock")
    server = ToolServer(REVIEW_OK, CLASSIFY_TRACE, plan("compile_code", "run_tests"), json.dumps(DIAGNOSTIC), *END)
    state = process_ticket(read_ticket(TICKET), tmp_path, "planner", chat=server, auto_approve=True)

    assert state["diagnostics"][0].line == 18 and missing_parts(state) == ["exécution du code"]


def test_screen_and_saved_state(tmp_path, capsys, caplog):
    run(tmp_path, FakeSandbox(), REVIEW_OK, CLASSIFY_TRACE, plan(), json.dumps(DIAGNOSTIC), *END, auto_approve=False)
    main(["review", "T-001", "--out", str(tmp_path), "--variant", "planner"])
    assert "Plan : diagnose 1 ; Il suffit de lire." in capsys.readouterr().out
    assert "deserializ" not in caplog.text.lower()


def test_journal_shows_the_steps_left():
    """As after a crash in the second step: its sandbox event is there, but the step is not done."""
    steps = [f"étape {i} : {action}, problème 1" for i, action in enumerate(FULL, start=1)]
    logged = [("classify", "trace"), *[("plan", s) for s in steps], ("investigate", "compile_code : ok"), ("execute", steps[0]), ("investigate", "run_test : ok")]
    events = [{"step": s, "status": "ok", "timestamp": "2026-12-17T10:00:00", "summary": t, "call_id": None} for s, t in logged]
    rows = [line.split(" | ") for line in render_journal("T-001", events).splitlines()]

    assert [(r[1], r[3]) for r in rows if r[0] == "| Exécution du plan"] == [
        ("faite", steps[0]), ("en cours", steps[1]), ("à faire", steps[2]),
    ]
    assert [r[1] for r in rows if r[0] in ("| Diagnostic", "| Rédaction du Brouillon")] == ["à faire", "à faire"]
