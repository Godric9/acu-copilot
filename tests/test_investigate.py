"""Seam 1 with the sandbox: the code is run before the Diagnostic. Fake model, fake MCP server."""

import csv
import json

import pytest

from acu.cli import main, process_ticket
from acu.nodes.investigate import MAX_ROUNDS
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import NO_ATTACHMENT, classify, problem
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, TICKET, FakeServer
from test_tools import FakeSandbox

COMPILED = {"status": "ok", "output": ""}
CRASH = {"status": "crash", "output": "ERROR: AddressSanitizer: heap-buffer-overflow\n    in my_strrev my_strrev.c:22\n"}
END = [json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]


class ToolServer(FakeServer):
    """A FakeServer that can also answer with tool calls: a list of (name, arguments)."""

    def __call__(self, **request):
        response = super().__call__(**request)
        content = response["message"]["content"]
        if isinstance(content, list):
            calls = [{"function": {"name": name, "arguments": arguments}} for name, arguments in content]
            response["message"] = {"content": "", "tool_calls": calls}
        return response


def test_code(text):
    return [("run_test", {"test_code": text})]


test_code.__test__ = False


def run(tmp_path, sandbox, *answers, path=TICKET):
    server = ToolServer(*answers)
    state = process_ticket(
        read_ticket(path), tmp_path, "tools", chat=server, auto_approve=True, tools=ToolClient(sandbox.server)
    )
    out_dir = tmp_path / "tools" / "run1" / path.stem
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    assert server.answers == [] and sandbox.results == []
    return state, server, out_dir, [e for e in events if e["step"] == "investigate"]


def test_code_runs_before_the_diagnostic(tmp_path):
    sandbox = FakeSandbox(COMPILED, CRASH)
    state, server, out_dir, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, test_code("int main(void)\n{}"), "done", *END)

    # The student's own files are sent, for the compilation then for the program of the model
    files = read_ticket(TICKET).code_files
    assert sandbox.calls == [("compile_code", files), ("run_test", files, "int main(void)\n{}")]

    # The model reads the result, then the Diagnostic gets both executions
    second_choice, diagnose = server.requests[3], server.requests[4]
    assert second_choice["messages"][-1]["role"] == "tool" and "my_strrev.c:22" in second_choice["messages"][-1]["content"]
    assert '<execution tool="run_test" status="crash">' in diagnose["messages"][1]["content"]
    assert "int main(void)\n{}" in diagnose["messages"][1]["content"]
    assert state["diagnostics"][0].line == 18

    # The Journal names each tool, its result and the line, never the code
    assert [e["summary"] for e in events] == [
        "problème 1 : compile_code : ok",
        "problème 1 : run_test (programme de 2 lignes) : crash, heap-buffer-overflow, my_strrev.c ligne 22",
        "problème 1 : fin de l'enquête",
    ]
    with (tmp_path / "costs.csv").open() as f:
        calls = [r["call_id"] for r in csv.DictReader(f) if "step=investigate" in r["notes"]]
    assert [e["call_id"] for e in events] == [None, *calls]
    assert "Exécution dans la sandbox | faite" in (out_dir / "journal.md").read_text()


def test_diagnostic_ignores_the_programs_that_do_not_compile(tmp_path):
    sandbox = FakeSandbox(COMPILED, {"status": "compile_error", "output": "acu_test.c:1: error"}, CRASH)
    answers = [test_code("broken"), test_code("int main(void) {}"), "done"]
    _, server, _, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, *answers, *END)
    assert "acu_test.c:1: error" in json.dumps(server.requests[3]["messages"])  # the model can fix its program
    assert "broken" not in json.dumps(server.requests[5]["messages"]) and len(events) == 4


def test_tool_out_of_the_list_is_refused(tmp_path):
    sandbox = FakeSandbox(COMPILED)
    attack = [("delete_files", {"path": "/"})]
    state, server, _, events = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, attack, "done", *END)

    assert [name for name, *_ in sandbox.calls] == ["compile_code"]
    assert (events[1]["status"], events[1]["summary"]) == ("partial", "problème 1 : delete_files : refused")
    assert "delete_files" not in json.dumps(server.requests[4]["messages"])  # nothing to learn for the Diagnostic
    assert state["diagnostics"][0] is not None


@pytest.mark.parametrize("answers, runs", [
    ([test_code(f"int v = {i};") for i in range(MAX_ROUNDS)], MAX_ROUNDS),  # never says it is done
    ([test_code("int v;"), test_code("int v;")], 1),  # asks for the same program again
])
def test_investigation_is_bounded(tmp_path, answers, runs):
    sandbox = FakeSandbox(COMPILED, *[COMPILED] * runs)
    state, *_ = run(tmp_path, sandbox, REVIEW_OK, CLASSIFY_TRACE, *answers, *END)
    assert len(state["tool_runs"]) == 1 + runs and state["diagnostics"][0] is not None


def test_format_failure_runs_nothing(tmp_path):
    sandbox = FakeSandbox()
    run(tmp_path, sandbox, REVIEW_OK, classify(problem("trace", "three_chars", format_only=True)))
    assert sandbox.calls == []


def test_ticket_without_code_runs_nothing(tmp_path):
    path = tmp_path / "T-200.eml"
    path.write_text(NO_ATTACHMENT, encoding="utf-8")
    sandbox = FakeSandbox()
    run(tmp_path, sandbox, REVIEW_OK, classify(problem("code")), path=path)
    assert sandbox.calls == []


def test_dead_sandbox_leaves_a_partial_result(tmp_path, monkeypatch):
    monkeypatch.setattr("acu.tools.SOCKET", tmp_path / "nothing.sock")
    server = ToolServer(REVIEW_OK, CLASSIFY_TRACE, *END)
    state = process_ticket(read_ticket(TICKET), tmp_path, "tools", chat=server, auto_approve=True)

    assert state["diagnostics"][0].line == 18  # from the code alone, as in the base variant
    assert "<execution" not in json.dumps(server.requests[2]["messages"])
    journal = (tmp_path / "tools" / "run1" / "T-001" / "journal.md").read_text()
    assert "résultat partiel, à reprendre à la main : exécution du code" in journal


def test_base_never_talks_to_the_sandbox(tmp_path):
    sandbox = FakeSandbox()
    server = ToolServer(REVIEW_OK, CLASSIFY_TRACE, *END)
    process_ticket(read_ticket(TICKET), tmp_path, chat=server, auto_approve=True, tools=ToolClient(sandbox.server))
    assert sandbox.calls == [] and len(server.requests) == 4
    assert "<execution" not in json.dumps(server.requests[2]["messages"])


@pytest.mark.parametrize("variant", ["tool", "outils", "../base", "base/x"])
def test_unknown_variant_is_refused(tmp_path, variant, capsys):
    with pytest.raises(SystemExit):
        main(["process", str(TICKET), "--out", str(tmp_path), "--variant", variant])
    assert "variante inconnue" in capsys.readouterr().err and list(tmp_path.iterdir()) == []
