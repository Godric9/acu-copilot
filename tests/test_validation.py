"""Seam 1: the Ticket waits for the Assistant, who approves, edits or rejects the Draft."""

import json

import pytest

from acu.cli import main, process_ticket, resume_ticket
from acu.model import MAX_ATTEMPTS
from acu.schemas import Decision
from acu.ticket import read_ticket
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_F04, TICKET, FakeServer

REJECTED_TICKET = TICKET.with_name("T-002.eml")


def process(out, auto_approve=False):
    server = FakeServer(REVIEW_F04, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT))
    return process_ticket(read_ticket(TICKET), out, chat=server, auto_approve=auto_approve)


def resume(out, **decision):
    """Resume with a model server that has no answer left: any model call would raise."""
    server = FakeServer()
    state = resume_ticket("T-001", Decision(**decision), out, chat=server)
    assert server.requests == []
    return state


@pytest.fixture
def out_dir(tmp_path):
    return tmp_path / "base" / "run1" / "T-001"


def test_ticket_waits_for_the_assistant(tmp_path, out_dir):
    state = process(tmp_path)

    assert state["decision"] is None
    # What the Assistant reads is there, the final Draft is not
    assert (out_dir / "proposal.md").read_text().strip() == DRAFT["message"]
    assert (out_dir / "problems.json").exists()
    assert not (out_dir / "draft.md").exists() and not (out_dir / "decision.json").exists()


def test_approve(tmp_path, out_dir):
    process(tmp_path)
    costs = (tmp_path / "costs.csv").read_text()
    resume(tmp_path, action="approve")

    assert (out_dir / "draft.md").read_text().strip() == DRAFT["message"]
    assert json.loads((out_dir / "decision.json").read_text())["action"] == "approve"
    assert (tmp_path / "costs.csv").read_text() == costs
    # The Journal goes on where it stopped, and the pause did not run any step twice
    steps = [json.loads(line)["step"] for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    assert steps == ["read", "netiquette", "netiquette_review", "classify", "diagnose", "draft", "prepare", "validate", "write"]


def test_edit(tmp_path, out_dir):
    process(tmp_path)
    resume(tmp_path, action="edit", message="Regarde plutôt la borne de ta boucle.")

    assert (out_dir / "draft.md").read_text() == "Regarde plutôt la borne de ta boucle.\n"
    assert (out_dir / "proposal.md").read_text().strip() == DRAFT["message"]  # what the Agent proposed is kept


def test_reject(tmp_path, out_dir):
    process(tmp_path)
    resume(tmp_path, action="reject", comment="Mauvaise fonction")

    assert not (out_dir / "draft.md").exists()
    assert json.loads((out_dir / "decision.json").read_text())["comment"] == "Mauvaise fonction"
    assert "Brouillon rejeté : Mauvaise fonction" in (out_dir / "journal.md").read_text()


def test_auto_approve_is_not_taken_for_a_human(tmp_path, out_dir):
    process(tmp_path, auto_approve=True)

    assert (out_dir / "draft.md").exists()
    assert "automatique" in json.loads((out_dir / "decision.json").read_text())["comment"]


def test_saved_state_keeps_its_types(tmp_path, caplog):
    """A class missing from STATE_TYPES would come back as a dict, with only a warning."""
    before = process(tmp_path)
    after = resume_ticket("T-001", None, tmp_path)

    assert all(after[key] == before[key] for key in ("ticket", "review", "problems", "diagnostics", "draft"))
    assert "deserializ" not in caplog.text.lower()


def test_resume_from_another_folder(tmp_path):
    process(tmp_path / "old")
    (tmp_path / "old").rename(tmp_path / "new")
    resume(tmp_path / "new", action="approve")

    assert (tmp_path / "new" / "base" / "run1" / "T-001" / "draft.md").exists()
    assert not (tmp_path / "old").exists()


def test_rerun_removes_the_old_decision(tmp_path, out_dir):
    process(tmp_path)
    resume(tmp_path, action="approve")
    process(tmp_path)

    assert not (out_dir / "draft.md").exists() and not (out_dir / "decision.json").exists()


def test_only_a_pending_ticket_can_be_resumed(tmp_path, caplog):
    approve = Decision(action="approve")
    with pytest.raises(ValueError, match="aucun Ticket"):
        resume_ticket("T-404", approve, tmp_path)
    assert not (tmp_path / "base").exists()  # nothing created for an unknown Ticket

    process(tmp_path)
    resume(tmp_path, action="reject", comment="non")
    with pytest.raises(ValueError, match="n'attend pas"):
        resume_ticket("T-001", approve, tmp_path)
    assert "deserializ" not in caplog.text.lower()  # the saved Decision is in STATE_TYPES too

    process_ticket(read_ticket(REJECTED_TICKET), tmp_path, chat=FakeServer())
    with pytest.raises(ValueError, match="n'attend pas"):
        resume_ticket("T-002", approve, tmp_path)


def rows(path):
    """The (step name, state) pairs of a Markdown Journal."""
    cells = [line.split(" | ") for line in path.read_text().splitlines() if line.startswith("| ")][2:]
    return [(c[0].removeprefix("| "), c[1]) for c in cells]


def test_markdown_journal_shows_what_is_left(tmp_path, out_dir):
    process(tmp_path)
    assert rows(out_dir / "journal.md")[-3:] == [
        ("Préparation de la validation", "faite"), ("Validation par l'Assistant", "en cours"), ("Écriture finale", "à faire"),
    ]
    resume(tmp_path, action="approve")
    states = dict(rows(out_dir / "journal.md"))
    # The base variant has no plan, no tool, no memory and no critique
    for name in ("Planification", "Exécution du plan", "Exécution dans la sandbox", "Recherche de cas validés", "Critique du Brouillon"):
        assert states.pop(name) == "non nécessaire"
    assert set(states.values()) == {"faite"}

    process_ticket(read_ticket(REJECTED_TICKET), tmp_path, chat=FakeServer())
    assert [name for name, _ in rows(out_dir.with_name("T-002") / "journal.md")] == [
        "Lecture du Ticket", "Nétiquette, règles formelles", "Rejet nétiquette",
    ]


def test_markdown_journal_shows_a_skipped_step(tmp_path, out_dir):
    notation = {"summary": "Barème", "category": "notation", "failed_test": None, "format_only": False}
    server = FakeServer(REVIEW_F04, json.dumps({"problems": [notation]}))
    process_ticket(read_ticket(TICKET), tmp_path, chat=server)

    assert ("Diagnostic", "non nécessaire") in rows(out_dir / "journal.md")


def test_review_command(tmp_path, out_dir, capsys):
    process(tmp_path)
    review = ["review", "T-001", "--out", str(tmp_path)]

    # Without a decision: the validation screen, and the Ticket still waits
    main(review)
    screen = capsys.readouterr().out
    assert "PARTIEL" not in screen
    assert "my_strrev, ligne 18" in screen and DRAFT["message"] in screen and "F04" in screen

    # Refused decisions leave the Ticket pending
    empty = tmp_path / "empty.md"
    empty.write_text("\n")
    for wrong in (["--reject", " "], ["--edit", str(empty)], ["--edit", str(tmp_path / "missing.md")]):
        with pytest.raises(SystemExit) as stop:
            main(review + wrong)
        assert stop.value.code not in (0, None)

    answer = tmp_path / "answer.md"
    answer.write_text("Relis ta boucle.")
    main(review + ["--edit", str(answer)])
    assert (out_dir / "draft.md").read_text() == "Relis ta boucle.\n"


def test_assistant_sees_where_to_take_over(tmp_path, out_dir, capsys):
    """The Diagnostic is there but no attempt wrote the Draft: the screen and the Journal say so."""
    answers = [REVIEW_F04, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), *["not json"] * MAX_ATTEMPTS]
    process_ticket(read_ticket(TICKET), tmp_path, chat=FakeServer(*answers))
    main(["review", "T-001", "--out", str(tmp_path)])

    assert "RÉSULTAT PARTIEL, à reprendre à la main : rédaction du Brouillon\n" in capsys.readouterr().out
    assert ("Préparation de la validation", "faite, résultat partiel") in rows(out_dir / "journal.md")
