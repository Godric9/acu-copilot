"""Seam 1 with the critique: a refused Draft is rewritten, a bounded number of times. Fake model, fake MCP server."""

import json

import pytest

from acu.cli import main, process_ticket
from acu.graph import missing_parts
from acu.model import MAX_ATTEMPTS
from acu.nodes.critique import MAX_REVISIONS
from acu.nodes.draft import DRAFT_FALLBACK, REDIRECTION
from acu.process import resume_ticket
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import classify, problem
from test_investigate import COMPILED, ToolServer
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, TICKET
from test_tools import FakeSandbox

START = [REVIEW_OK, CLASSIFY_TRACE, "done", json.dumps(DIAGNOSTIC)]  # "done": the model runs no test program


def draft(message):
    return json.dumps({"message": message})


def verdict(gives_fix=False, grounded=True, reason="Cite « len - 1 - i »."):
    return json.dumps({"reason": reason, "gives_fix": gives_fix, "grounded": grounded})


LEAK = draft("Dans my_strrev, j doit valoir len - 1 - i.")  # no forbidden word: only the model can see it


def run(tmp_path, *answers, auto_approve=True):
    server = ToolServer(*answers)
    state = process_ticket(
        read_ticket(TICKET), tmp_path, "critique", chat=server, auto_approve=auto_approve,
        tools=ToolClient(FakeSandbox(COMPILED).server),
    )
    assert server.answers == []
    out_dir = tmp_path / "critique" / "run1" / "T-001"
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    return state, server, out_dir, [(e["status"], e["summary"]) for e in events if e["step"] in ("draft", "critique")]


def test_accepted_draft_is_kept(tmp_path):
    state, server, out_dir, events = run(tmp_path, *START, json.dumps(DRAFT), verdict())

    assert state["draft"].message == DRAFT["message"] and state["revisions"] == 0
    assert events[-1] == ("ok", "problème 1 : accepté")
    request = server.requests[-1]
    assert DRAFT["message"] in request["messages"][1]["content"] and request["think"] is False
    assert DIAGNOSTIC["explanation"] not in json.dumps(request["messages"])


def test_refused_draft_is_rewritten(tmp_path):
    state, server, out_dir, events = run(tmp_path, *START, LEAK, verdict(gives_fix=True), json.dumps(DRAFT), verdict())

    assert state["draft"].message == DRAFT["message"] and state["revisions"] == 1
    assert missing_parts(state) == []
    assert [summary.split(" : ", 1)[1] for _, summary in events] == [
        "brouillon de 42 caractères", "refusé, donne la correction", "brouillon de 67 caractères", "accepté",
    ]
    assert events[2][1].startswith("révision 1, problème 1")
    assert "Critique du Brouillon | faite" in (out_dir / "journal.md").read_text()

    # The rewrite gets the old reply and a fixed feedback. The model's reason quotes the fix: it stays out.
    question = server.requests[-2]["messages"][1]["content"]
    assert "<previous_reply>" in question and "Décris seulement" in question
    assert "Cite « len" not in question


def test_revisions_are_bounded(tmp_path, capsys):
    rounds = [LEAK, verdict(gives_fix=True, reason="Donne l'indice.")] * (MAX_REVISIONS + 1)
    state, server, out_dir, events = run(tmp_path, *START, *rounds, auto_approve=False)

    assert state["revisions"] == MAX_REVISIONS
    assert missing_parts(state) == ["Brouillon du problème 1, refusé par la critique"]
    # The Assistant sees the warning and the reason, and the verdict survives the pause
    main(["review", "T-001", "--out", str(tmp_path), "--variant", "critique"])
    screen = capsys.readouterr().out
    assert "RÉSULTAT PARTIEL" in screen and "refusé, donne la correction ; Donne l'indice." in screen
    assert resume_ticket("T-001", None, tmp_path, "critique")["critiques"] == state["critiques"]
    [saved] = json.loads((out_dir / "problems.json").read_text())
    assert saved["critique"]["gives_fix"] is True


@pytest.mark.parametrize("message, fault", [
    ("Dans my_strrev, écris :\n```c\nint i = 0;\ni++;\n```", "donne la correction"),
    ("Dans my_strrev, il faut plutôt partir de len - 1.", "donne la correction"),
    ("Que vaut j au premier tour ?", "ne suit pas le Diagnostic"),
])
def test_facts_are_checked_without_the_model(tmp_path, message, fault):
    state, server, out_dir, events = run(tmp_path, *START, draft(message), json.dumps(DRAFT), verdict())

    assert events[1] == ("ok", f"problème 1 : refusé, {fault}, sans appel au modèle")
    assert state["draft"].message == DRAFT["message"]


def test_failed_critique_keeps_the_draft(tmp_path):
    state, server, out_dir, events = run(tmp_path, *START, json.dumps(DRAFT), *["not json"] * MAX_ATTEMPTS)

    assert state["draft"].message == DRAFT["message"]
    assert missing_parts(state) == ["critique du Brouillon du problème 1"]


def test_failed_draft_is_not_reviewed(tmp_path):
    state, server, out_dir, events = run(tmp_path, *START, *["not json"] * MAX_ATTEMPTS)

    assert state["draft"].message == DRAFT_FALLBACK and state["critiques"] == [None]
    assert missing_parts(state) == ["rédaction du Brouillon"]


def test_only_the_refused_reply_is_rewritten(tmp_path):
    two = classify(problem("notation", summary="Combien de tests"), problem("trace", "three_chars", summary="Sortie vide"))
    start = [REVIEW_OK, two, "done", json.dumps(DIAGNOSTIC)]
    state, *_ = run(tmp_path, *start, LEAK, verdict(gives_fix=True), json.dumps(DRAFT), verdict())

    assert state["critiques"][0] is None
    assert state["draft"].message == f"Problème 1 : Combien de tests\n{REDIRECTION}\n\nProblème 2 : Sortie vide\n{DRAFT['message']}"
