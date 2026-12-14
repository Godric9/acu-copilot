"""Seam 1: process a Ticket end to end, with a fake model server that replays scripted answers."""

import csv
import json
from pathlib import Path

from acu.cli import process_ticket
from acu.model import COST_COLUMNS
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
    state = process_ticket(read_ticket(TICKET), tmp_path, chat=server)
    out_dir = tmp_path / "base" / "run1" / "T-001"
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    with (tmp_path / "costs.csv").open() as f:
        costs = list(csv.DictReader(f))
    return state, server, out_dir, events, costs


def test_ticket_processed_end_to_end(tmp_path):
    state, server, out_dir, events, costs = run(tmp_path, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))

    # Diagnostic and Draft, in the state and on disk
    assert state["diagnostic"].line == 18 and state["diagnostic"].error_type == "off-by-one"
    assert json.loads((out_dir / "diagnostic.json").read_text())["function"] == "my_strrev"
    assert (out_dir / "draft.md").read_text().strip() == DRAFT["message"]

    # What the model received: numbered code, the trace, the schema; the draft never sees the explanation
    diagnose_request, draft_request = server.requests
    assert "  18 | " in diagnose_request["messages"][1]["content"]
    assert "<trace>" in diagnose_request["messages"][1]["content"]
    assert '"error_type"' in diagnose_request["messages"][0]["content"]
    assert diagnose_request["think"] is True and draft_request["think"] is False
    assert "len - 1 - i" not in json.dumps(draft_request["messages"])

    # One cost row per model call, the 13 columns, total = prompt + completion
    assert len(costs) == 2
    assert list(costs[0]) == COST_COLUMNS
    assert all(int(r["total_tokens"]) == int(r["prompt_tokens"]) + int(r["completion_tokens"]) for r in costs)
    assert {r["variant"] for r in costs} == {"base"} and {r["run"] for r in costs} == {"1"}

    # One Journal event per step, linked to the cost rows by call_id
    assert [(e["step"], e["status"]) for e in events] == [
        ("read", "ok"), ("netiquette", "ok"), ("diagnose", "ok"), ("draft", "ok"), ("write", "ok")
    ]
    assert [e["call_id"] for e in events if e["call_id"]] == [r["call_id"] for r in costs]


def test_server_down_gives_partial_result(tmp_path):
    state, server, out_dir, events, costs = run(tmp_path, ConnectionError("refused"))

    assert state["diagnostic"] is None
    assert (out_dir / "diagnostic.json").read_text() == "null"
    assert "à la main" in (out_dir / "draft.md").read_text()
    assert [(e["step"], e["status"]) for e in events] == [
        ("read", "ok"), ("netiquette", "ok"), ("diagnose", "error"), ("draft", "partial"), ("write", "ok")
    ]
    # The failed call is logged; the fallback draft makes no call
    assert len(server.requests) == 1
    assert [r["status"] for r in costs] == ["error"]


def test_invalid_json_from_model(tmp_path):
    state, server, out_dir, events, costs = run(tmp_path, "not json", json.dumps(DRAFT))

    assert state["diagnostic"] is None
    assert [r["status"] for r in costs] == ["invalid_json"]
    assert events[2]["status"] == "error" and events[3]["status"] == "partial"


def test_rerun_replaces_the_journal(tmp_path):
    run(tmp_path, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    _, _, _, events, costs = run(tmp_path, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))

    assert len(events) == 5   # not 10: the Journal describes the last run only
    assert len(costs) == 4    # costs keep both runs: every call was paid for
