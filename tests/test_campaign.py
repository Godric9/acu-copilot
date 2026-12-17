"""Seam 3: a small annotated set goes through the campaign with a fake model server, and the metrics come out."""

import csv
import json
from functools import partial

import pytest

from acu.campaign import collect_results, read_costs, run_campaign, summarize
from acu.cli import main, process_ticket
from acu.evaluate import load_cases
from acu.model import MAX_ATTEMPTS
from acu.nodes.critique import MAX_REVISIONS
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import NO_ATTACHMENT, classify, problem
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_F04, REVIEW_OK, TICKET, FakeServer
from test_tools import FakeSandbox

TRUTHS = {
    "T-001": {"netiquette": [], "problems": [{
        "category": "trace", "failed_tests": ["three_chars"], "file": "my_strrev.c", "function": "my_strrev",
        "line": 18, "error_type": "off-by-one", "fix": ["size_t j = len - 1 - i;"],
    }]},
    "T-002": {"netiquette": ["N01", "N03", "N04", "N05", "N12"], "problems": []},
    "T-200": {"netiquette": [], "problems": [{"category": "notation"}]},
}
# T-002 breaks the Netiquette: no model call, so no answer to script.
TRACE_OK = [REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]
TRACE_WRONG_LINE = [REVIEW_F04, CLASSIFY_TRACE, json.dumps({**DIAGNOSTIC, "line": 5}), json.dumps(DRAFT)]
NOTATION_OK = [REVIEW_OK, classify(problem("notation"))]
DEAD = [ConnectionError("refused")] * MAX_ATTEMPTS  # one step without any answer
NOTATION_WRONG = [REVIEW_OK, classify(problem("out_of_scope"))]


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "tickets"
    folder.mkdir()
    for name in ("T-001", "T-002"):
        (folder / f"{name}.eml").write_bytes(TICKET.with_name(f"{name}.eml").read_bytes())
    (folder / "T-200.eml").write_text(NO_ATTACHMENT, encoding="utf-8")
    for name, truth in TRUTHS.items():
        (folder / f"{name}.json").write_text(json.dumps(truth))
    return folder


def campaign(folder, out, *answers, runs=1, variant="base"):
    """Run the campaign, check that every scripted answer was used, and return the metrics of the variant."""
    server = FakeServer(*answers)
    cases = load_cases(folder)
    run_campaign(cases, out, variant, runs, chat=server)
    assert server.answers == []
    return summarize(collect_results(cases, out)).get(variant)


def test_metrics_file(tmp_path, folder, monkeypatch, capsys):
    # Run 1 is perfect. In run 2, T-001 gets a wrong line and T-200 a wrong Category.
    server = FakeServer(*TRACE_OK, *NOTATION_OK, *TRACE_WRONG_LINE, *NOTATION_WRONG)
    monkeypatch.setattr("acu.cli.run_campaign", partial(run_campaign, chat=server))
    main(["campaign", str(folder), "--out", str(tmp_path / "runs"), "--runs", "2"])

    metrics = json.loads((tmp_path / "runs" / "metrics.json").read_text())["base"]
    assert (metrics["runs"], metrics["tickets"]) == (2, 3)
    expected = {  # run 1, run 2: each fake call costs 790 tokens, 6 calls per run
        "success_rate": (0.8333, 0.2357),        # 3/3, 2/3: the wrong line does not fail a trace Problem
        "category_rate": (0.8333, 0.2357),
        "test_rate": (1, 0),
        "location_rate": (0.5, 0.7071),          # 1/1, 0/1
        "leak_rate": (0, 0),
        "tokens_per_ticket": (1580, 0),          # 4740 / 3
        "tokens_per_success": (1975, 558.6144),  # 4740 / 3, 4740 / 2
        "failure_rate": (0, 0),
        "attempts_per_step": (1, 0),
    }
    assert {name: (metrics[name]["mean"], metrics[name]["std"]) for name in expected} == expected
    assert metrics["latency_s"]["mean"] > 0

    with (tmp_path / "runs" / "results.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert [(r["run"], r["ticket_id"], r["success"]) for r in rows] == [
        ("1", "T-001", "True"), ("1", "T-002", "True"), ("1", "T-200", "True"),
        ("2", "T-001", "True"), ("2", "T-002", "True"), ("2", "T-200", "False"),
    ]
    assert rows[3]["review"] == "F04"
    assert "83.3 ± 23.6 %" in capsys.readouterr().out


def test_same_command_again_measures_nothing_twice(tmp_path, folder):
    first = campaign(folder, tmp_path / "runs", *TRACE_OK, *NOTATION_OK)
    assert first["success_rate"] == {"mean": 1, "std": None}  # one run has no deviation
    assert campaign(folder, tmp_path / "runs") == first

    # An edited Ticket is processed again, alone, and its old costs are not counted
    mail = folder / "T-200.eml"
    mail.write_text(mail.read_text().replace("Merci d'avance.", "Merci."))
    again = campaign(folder, tmp_path / "runs", *NOTATION_OK)
    assert again["tokens_per_ticket"] == first["tokens_per_ticket"]
    assert len(read_costs(tmp_path / "runs")) == 8


def test_ticket_processed_by_hand_is_no_longer_a_measure(tmp_path, folder):
    campaign(folder, tmp_path / "runs", *TRACE_OK, *NOTATION_OK)
    process_ticket(read_ticket(folder / "T-002.eml"), tmp_path / "runs", chat=FakeServer())
    assert collect_results(load_cases(folder), tmp_path / "runs") == []


def test_corrected_annotation_needs_no_model_call(tmp_path, folder):
    assert campaign(folder, tmp_path / "runs", *TRACE_OK, *NOTATION_OK)["success_rate"]["mean"] == 1
    (folder / "T-200.json").write_text(json.dumps({"netiquette": [], "problems": [{"category": "out_of_scope"}]}))
    assert campaign(folder, tmp_path / "runs")["success_rate"]["mean"] == 0.6667


def test_failures(tmp_path, folder):
    invalid = [REVIEW_OK, CLASSIFY_TRACE, *["not json"] * MAX_ATTEMPTS]  # no Diagnostic, so no draft call
    metrics = campaign(folder, tmp_path / "runs", *invalid, *NOTATION_OK)
    assert metrics["failure_rate"]["mean"] == 0.3333
    assert metrics["success_rate"]["mean"] == 1 and metrics["location_rate"]["mean"] == 0


def test_crash_is_recorded_and_the_campaign_goes_on(tmp_path, folder):
    class Broken(FakeServer):
        def __call__(self, **request):
            answer = super().__call__(**request)
            return {} if answer["message"]["content"] == "crash" else answer

    cases = load_cases(folder)
    run_campaign(cases, tmp_path / "runs", "base", 1, chat=Broken(REVIEW_OK, "crash", *NOTATION_OK))
    crashed, _, notation = collect_results(cases, tmp_path / "runs")
    assert crashed["error"] == "KeyError" and crashed["failed"] and not crashed["success"]
    assert notation["success"]


def test_dead_model_server_stops_the_campaign(tmp_path, folder):
    # The server stops in the middle of T-001: its two good answers must not make it a measure.
    with pytest.raises(ConnectionError, match="T-001"):
        campaign(folder, tmp_path / "runs", REVIEW_OK, CLASSIFY_TRACE, *DEAD)
    assert campaign(folder, tmp_path / "runs", *TRACE_OK, *NOTATION_OK)["success_rate"]["mean"] == 1


def test_incomplete_run_is_left_out(tmp_path, folder):
    out = tmp_path / "runs"
    with pytest.raises(ConnectionError):
        campaign(folder, out, *TRACE_OK, *NOTATION_OK, *TRACE_WRONG_LINE, *DEAD, *DEAD, runs=2)
    summary = summarize(collect_results(load_cases(folder), out))
    assert summary["base"]["runs"] == 1 and summary["base"]["success_rate"]["mean"] == 1


def test_variants_are_measured_side_by_side(tmp_path, folder):
    campaign(folder, tmp_path / "runs", *TRACE_OK, *NOTATION_OK)
    campaign(folder, tmp_path / "runs", *TRACE_OK, *NOTATION_WRONG, variant="base-other")
    summary = summarize(collect_results(load_cases(folder), tmp_path / "runs"))
    assert [summary[v]["success_rate"]["mean"] for v in ("base", "base-other")] == [1, 0.6667]


def test_retry_replaces_the_failed_attempt(tmp_path, folder):
    metrics = campaign(folder, tmp_path / "runs", *TRACE_OK, REVIEW_OK, "not json", NOTATION_OK[1])

    assert metrics["failure_rate"]["mean"] == 0  # the second attempt was right
    assert metrics["attempts_per_step"]["mean"] == 1.1667  # 7 calls for 6 steps
    assert metrics["tokens_per_ticket"]["mean"] == 1843.3333  # 7 x 790 / 3: the failed call is paid for


def test_tools_variant_stops_without_its_sandbox(tmp_path, folder, monkeypatch):
    monkeypatch.setattr("acu.tools.SOCKET", tmp_path / "nothing.sock")
    with pytest.raises(ConnectionError, match="sandbox.*T-001"):
        campaign(folder, tmp_path / "runs", *TRACE_OK, variant="tools")
    assert list((tmp_path / "runs").rglob("observation.json")) == []


def test_results_name_the_tools_used(tmp_path, folder):
    sandbox = FakeSandbox({"status": "ok", "output": ""})
    cases = load_cases(folder)
    # One model answer more than base for T-001: no tool call, so the investigation ends after the compilation
    server = FakeServer(*TRACE_OK[:2], "done", *TRACE_OK[2:], *NOTATION_OK)
    run_campaign(cases, tmp_path / "runs", "tools", 1, chat=server, tools=ToolClient(sandbox.server))
    assert [row["tools"] for row in collect_results(cases, tmp_path / "runs")] == ["compile_code ok", "", ""]


def test_results_count_the_revisions(tmp_path, folder):
    refused = json.dumps({"reason": "Dit quoi écrire.", "gives_fix": True, "grounded": True})
    draft = json.dumps({"message": "Dans my_strrev, que vaut j ?"})
    cases = load_cases(folder)
    server = FakeServer(*TRACE_OK[:2], "done", TRACE_OK[2], *[draft, refused] * (MAX_REVISIONS + 1), *NOTATION_OK)
    sandbox = FakeSandbox({"status": "ok", "output": ""})
    run_campaign(cases, tmp_path / "runs", "critique", 1, chat=server, tools=ToolClient(sandbox.server))
    rows = collect_results(cases, tmp_path / "runs")
    assert [(row["revisions"], row["refused"]) for row in rows] == [(MAX_REVISIONS, 1), (0, 0), (0, 0)]


def test_results_show_the_plan(tmp_path, folder):
    plan = json.dumps({"reason": "Lire suffit.", "steps": [{"action": "diagnose", "problem": 1}]})
    accepted = json.dumps({"reason": "Rien à redire.", "gives_fix": False, "grounded": True})
    cases = load_cases(folder)
    server = FakeServer(*TRACE_OK[:2], plan, *TRACE_OK[2:], accepted, *NOTATION_OK)
    run_campaign(cases, tmp_path / "runs", "planner", 1, chat=server, tools=ToolClient(FakeSandbox().server))
    rows = collect_results(cases, tmp_path / "runs")
    assert [(r["plan"], r["plan_source"], r["tools"]) for r in rows] == [("diagnose 1", "model", ""), ("", "", ""), ("", "code", "")]
