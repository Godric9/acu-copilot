"""The Dossier du Ticket: written by the graph, read by everything else, through TicketFolder only."""

import json

from acu.folder import ProblemRecord, TicketFolder
from acu.schemas import Critique, Decision, Diagnostic, NetiquetteReview, Problem, ReopenedProblem

PROBLEM = Problem(summary="Le test de split échoue.", category="trace", failed_test="split_basic", format_only=False)
DIAGNOSTIC = Diagnostic(file="split.c", function="split", line=12, error_type="off-by-one", explanation="La boucle s'arrête trop tôt.")
CRITIQUE = Critique(reason="Aucune phrase ne dit quoi écrire.", gives_fix=False, grounded=True)
SIDE = ReopenedProblem(summary="Mon free plante.", category="code", failed_test=None, format_only=False, origin=None)


def test_a_folder_is_read_back_as_it_was_written(tmp_path):
    folder = TicketFolder.at(tmp_path, "critique", 2, "T-001")
    assert folder.path == tmp_path / "critique" / "run2" / "T-001" and folder.ticket_id == "T-001"
    assert folder.read().status == "new" and folder.read().problems == []

    folder.journal().event("read", "ok", summary="lu")
    assert folder.status() == "stopped"

    review = NetiquetteReview(failures=[])
    folder.write_proposal(review, [ProblemRecord(PROBLEM, DIAGNOSTIC, CRITIQUE)], "Regarde la ligne 12.")
    contents = folder.read()
    assert (contents.status, contents.review, contents.proposal) == ("waiting", review, "Regarde la ligne 12.")
    assert contents.problems == [ProblemRecord(PROBLEM, DIAGNOSTIC, CRITIQUE)]

    folder.write_decision(Decision(action="edit", message="Autre texte."), "Autre texte.")
    contents = folder.read()
    assert (contents.status, contents.decision.action, contents.draft) == ("decided", "edit", "Autre texte.")


def test_a_rejected_draft_leaves_no_final_reply(tmp_path):
    folder = TicketFolder(tmp_path / "T-001")
    folder.write_decision(Decision(action="reject", comment="Trop vague."), None)
    assert folder.read().draft == "" and not (folder.path / "draft.md").exists()


def test_a_rejet_netiquette_wins_over_everything(tmp_path):
    folder = TicketFolder(tmp_path / "T-001")
    folder.journal().event("read", "ok")
    folder.write_rejection("Ticket refusé : objet manquant.")
    assert folder.read().status == "rejected" and folder.read().rejection == "Ticket refusé : objet manquant."


def test_a_half_written_event_waits_for_the_next_read(tmp_path):
    folder = TicketFolder(tmp_path / "T-001")
    folder.journal().event("read", "ok")
    with (folder.path / "journal.jsonl").open("a") as f:
        f.write('{"step": "netiq')
    assert [e["step"] for e in folder.events()] == ["read"]


def test_an_observation_of_a_changed_ticket_is_ignored(tmp_path):
    folder = TicketFolder(tmp_path / "T-001")
    assert folder.observation() is None
    folder.write_observation({"sha256": "abc", "problems": []})
    assert folder.observation("abc") == folder.observation() == {"sha256": "abc", "problems": []}
    assert folder.observation("other") is None


def test_clear_removes_only_the_outputs(tmp_path):
    folder = TicketFolder(tmp_path / "T-001")
    folder.write_proposal(None, [], "x")
    (folder.path / "notes.txt").write_text("à garder")
    folder.clear()
    assert [p.name for p in folder.path.iterdir()] == ["notes.txt"]


def test_earlier_folders_are_those_with_a_validated_reply(tmp_path):
    for name in ("T-001", "T-001-R1", "T-001-R2"):
        TicketFolder(tmp_path / name).write_proposal(None, [], "x")
    TicketFolder(tmp_path / "T-001").write_decision(Decision(action="approve"), "Indice.")
    assert TicketFolder(tmp_path / "T-001-R2").earlier() == [TicketFolder(tmp_path / "T-001")]
    assert TicketFolder(tmp_path / "T-001").earlier() == []


def test_a_line_of_problems_json_keeps_its_kind_and_its_keys(tmp_path):
    side = ProblemRecord(SIDE)
    assert ProblemRecord.from_line(side.line()) == side and ProblemRecord.from_line(side.line()).problem.is_waiting()
    assert list(ProblemRecord(PROBLEM).line()) == ["summary", "category", "failed_test", "format_only", "diagnostic", "critique"]
    old = {k: v for k, v in ProblemRecord(PROBLEM, DIAGNOSTIC).line().items() if k != "critique"}  # campaigns before the critique
    assert ProblemRecord.from_line(json.loads(json.dumps(old))) == ProblemRecord(PROBLEM, DIAGNOSTIC)
