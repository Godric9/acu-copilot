"""Seam 1: process a Ticket end to end, with a fake model server that replays scripted answers."""

import csv
import json
from pathlib import Path

import httpx
import pytest

from acu.cli import process_ticket
from acu.model import COST_COLUMNS, FALLBACK_MODEL, MAX_ATTEMPTS, MODEL
from acu.ticket import read_ticket

TICKET = Path(__file__).parent.parent / "data" / "exemples" / "T-001.eml"

DIAGNOSTIC = {
    "file": "my_strrev.c",
    "function": "my_strrev",
    "line": 18,
    "explanation": "j starts at len, so the fix is len - 1 - i",
    "error_type": "off-by-one",
}
DRAFT = {"message": "Regarde le calcul de j dans my_strrev. Que vaut j au premier tour ?"}


def review(**broken):
    """The model's verdict on every fuzzy rule: respected, except the ones given with their reason."""
    rules = ("F01", "F02", "F03", "F04", "F05")
    return json.dumps({rule: {"reason": broken.get(rule, "Conforme."), "respected": rule not in broken} for rule in rules})


REVIEW_OK = review()
CLASSIFY_TRACE = json.dumps({"problems": [
    {"summary": "Sortie vide sur trois tests", "category": "trace", "failed_test": "three_chars", "format_only": False},
]})
REVIEW_F04 = review(F04="Le message dit « réponds vite ».")


class FakeServer:
    """Stands in for ollama.chat: returns the scripted answers in order and records every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, **request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"message": {"content": answer}, "prompt_eval_count": 700, "eval_count": 90}


def run(tmp_path, *answers):
    server = FakeServer(*answers)
    state = process_ticket(read_ticket(TICKET), tmp_path, chat=server, auto_approve=True)
    out_dir = tmp_path / "base" / "run1" / "T-001"
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    with (tmp_path / "costs.csv").open() as f:
        costs = list(csv.DictReader(f))
    return state, server, out_dir, events, costs


def test_ticket_processed_end_to_end(tmp_path):
    state, server, out_dir, events, costs = run(tmp_path, REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))

    # Diagnostic and Draft, in the state and on disk
    [d] = state["diagnostics"]
    assert d.line == 18 and d.error_type == "off-by-one"
    [problem] = json.loads((out_dir / "problems.json").read_text())
    assert problem["category"] == "trace" and problem["failed_test"] == "three_chars"
    assert problem["diagnostic"]["function"] == "my_strrev"
    assert (out_dir / "draft.md").read_text().strip() == DRAFT["message"]

    # What the model received: numbered code, the trace, the schema; the draft never sees the explanation
    review_request, classify_request, diagnose_request, draft_request = server.requests
    assert "<body>" in review_request["messages"][1]["content"] and "F05" in review_request["messages"][0]["content"]
    assert "my_strrev(char *s)" not in json.dumps(review_request["messages"])  # the form only, never the code
    assert "<trace>" in classify_request["messages"][1]["content"] and classify_request["think"] is False
    assert "my_strrev(char *s)" not in json.dumps(classify_request["messages"])  # the question, not the code
    assert "failed test: three_chars" in diagnose_request["messages"][1]["content"]
    assert "  18 | " in diagnose_request["messages"][1]["content"]
    assert "<trace>" in diagnose_request["messages"][1]["content"]
    assert '"error_type"' in diagnose_request["messages"][0]["content"]
    assert diagnose_request["think"] is True and draft_request["think"] is False
    assert "len - 1 - i" not in json.dumps(draft_request["messages"])

    # One cost row per model call, the 13 columns, total = prompt + completion
    assert len(costs) == 4
    assert list(costs[0]) == COST_COLUMNS
    assert all(int(r["total_tokens"]) == int(r["prompt_tokens"]) + int(r["completion_tokens"]) for r in costs)
    assert {r["variant"] for r in costs} == {"base"} and {r["run"] for r in costs} == {"1"}

    # One Journal event per step, linked to the cost rows by call_id
    assert [(e["step"], e["status"]) for e in events] == [
        ("read", "ok"), ("netiquette", "ok"), ("netiquette_review", "ok"),
        ("classify", "ok"), ("diagnose", "ok"), ("draft", "ok"),
        ("prepare", "ok"), ("validate", "ok"), ("write", "ok"),
    ]
    assert [e["call_id"] for e in events if e["call_id"]] == [r["call_id"] for r in costs]


def test_server_down_gives_partial_result(tmp_path):
    down = ConnectionError("refused")
    state, server, out_dir, events, costs = run(tmp_path, *[down] * 3 * MAX_ATTEMPTS)

    # No classification: one code problem by default, as in V0, and its Diagnostic fails too
    assert state["review"] is None and state["diagnostics"] == [None]
    assert (out_dir / "netiquette_review.json").read_text() == "null"
    [problem] = json.loads((out_dir / "problems.json").read_text())
    assert problem["category"] == "code" and problem["diagnostic"] is None
    assert "à la main" in (out_dir / "draft.md").read_text()
    assert [(e["step"], e["status"]) for e in events if e["status"] != "retry"] == [
        ("read", "ok"), ("netiquette", "ok"), ("netiquette_review", "error"),
        ("classify", "partial"), ("diagnose", "error"), ("draft", "partial"),
        ("prepare", "partial"), ("validate", "ok"), ("write", "ok"),
    ]
    missing = "résultat partiel, à reprendre à la main : revue de la nétiquette, classification, Diagnostic du problème 1"
    assert events[-3]["summary"] == missing
    # The failed calls are logged; the fallback draft makes no call
    assert len(server.requests) == 3 * MAX_ATTEMPTS
    assert [r["status"] for r in costs] == ["unreachable"] * 3 * MAX_ATTEMPTS


@pytest.mark.parametrize("failure, status", [
    (httpx.ReadTimeout("timed out"), "timeout"), (RuntimeError("500"), "error"), ("not json", "invalid_json"),
])
def test_failed_call_is_tried_again(tmp_path, failure, status):
    state, server, out_dir, events, costs = run(
        tmp_path, REVIEW_OK, CLASSIFY_TRACE, failure, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)
    )
    # The second attempt is right: the Ticket ends as if nothing happened
    assert state["diagnostics"][0].line == 18
    assert (out_dir / "draft.md").read_text().strip() == DRAFT["message"]

    # Both attempts are paid for, and the Journal shows them in order, each with its own call
    first, second = costs[2:4]
    assert (first["status"], first["notes"]) == (status, "step=diagnose think=true")
    assert (second["status"], second["notes"]) == ("ok", "step=diagnose think=true attempt=2")
    assert [(e["status"], e["call_id"]) for e in events if e["step"] == "diagnose"] == [
        ("retry", first["call_id"]), ("ok", second["call_id"]),
    ]
    assert "nouvel essai" in (out_dir / "journal.md").read_text()


def test_last_attempt_goes_to_the_fallback_model(tmp_path):
    failures = [httpx.ReadTimeout("timed out")] * (MAX_ATTEMPTS - 1)
    state, server, out_dir, events, costs = run(
        tmp_path, REVIEW_OK, CLASSIFY_TRACE, *failures, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)
    )
    assert state["diagnostics"][0].line == 18
    diagnose = [(r["model"], r["status"]) for r in costs if "step=diagnose" in r["notes"]]
    assert diagnose == [(MODEL, "timeout"), (MODEL, "timeout"), (FALLBACK_MODEL, "ok")]
    # The fallback model cannot reason, and the next step starts again with the main model
    assert [(r["model"], r["think"]) for r in server.requests[2:]] == [
        (MODEL, True), (MODEL, True), (FALLBACK_MODEL, False), (MODEL, False),
    ]


def test_no_diagnostic_after_the_last_attempt(tmp_path):
    state, server, out_dir, events, costs = run(tmp_path, REVIEW_OK, CLASSIFY_TRACE, *["not json"] * MAX_ATTEMPTS)

    assert state["diagnostics"] == [None] and server.answers == []
    assert [r["status"] for r in costs[2:]] == ["invalid_json"] * MAX_ATTEMPTS  # no Diagnostic, so the draft makes no call
    assert [e["status"] for e in events if e["step"] == "diagnose"] == ["retry"] * (MAX_ATTEMPTS - 1) + ["error"]
    assert [e["status"] for e in events if e["step"] == "draft"] == ["partial"]


def test_rerun_replaces_the_journal(tmp_path):
    run(tmp_path, REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    _, _, _, events, costs = run(tmp_path, REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))

    assert len(events) == 9   # not 18: the Journal describes the last run only
    assert len(costs) == 8    # costs keep both runs: every call was paid for


def test_fuzzy_rule_failure_goes_to_the_assistant(tmp_path):
    state, server, out_dir, events, costs = run(tmp_path, REVIEW_F04, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))

    # Flagged for the Assistant, in the Journal and on disk...
    assert [f.rule for f in state["review"].failures] == ["F04"]
    assert json.loads((out_dir / "netiquette_review.json").read_text())["failures"][0]["rule"] == "F04"
    assert events[2]["summary"] == "à relire : F04"
    # ...but never a Rejet: the Ticket goes on to the Diagnostic and the Draft
    assert state["violations"] == [] and not (out_dir / "rejection.md").exists()
    assert (out_dir / "draft.md").read_text().strip() == DRAFT["message"]


def test_review_without_a_verdict_on_every_rule_is_invalid(tmp_path):
    """A list of broken rules, the old format, is refused: the Ticket still goes on."""
    bad_review = json.dumps({"failures": [{"rule": "F01", "reason": "une phrase"}]})
    state, server, out_dir, events, costs = run(
        tmp_path, *[bad_review] * MAX_ATTEMPTS, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)
    )

    assert state["review"] is None and costs[0]["status"] == "invalid_json"
    assert state["diagnostics"][0] is not None


def test_quote_rule_is_ignored_without_a_quote(tmp_path):
    review_f05 = review(F05="Il n'y a pas de citation.")
    state, *_ = run(tmp_path, review_f05, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    assert state["review"].failures == []
