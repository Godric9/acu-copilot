"""Long-term memory: what a validated reply leaves behind."""

import json
from pathlib import Path

import pytest

from acu.memory import CASES, without_names
from acu.model import MAX_ATTEMPTS
from acu.process import open_memory, process_ticket, resume_ticket
from acu.schemas import Decision
from acu.ticket import read_ticket
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, TICKET, FakeServer
from test_reopening import REOPENED, SIDE_DIAGNOSTIC, SIDE_REPLY

MAILS = Path(__file__).parent.parent / "data" / "reouvertures"
FIRST = [REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]
HINT = "Que vaut l'indice au premier tour ?"


def cases(out):
    with open_memory(out) as store:
        return {item.key: item.value for item in store.search(CASES)}


# --- What is kept ------------------------------------------------------------


def decide(out, name, answers, *later, **decision):
    process_ticket(read_ticket(MAILS / f"{name}.eml"), out, chat=FakeServer(*answers))
    return resume_ticket(name, Decision(**decision), out, chat=FakeServer(*later))


def test_a_validated_reply_is_kept_without_the_student(tmp_path):
    decide(tmp_path, "T-001", FIRST, action="edit", message="Bonjour Xavier, que vaut j au premier tour ? (xavier.login)")
    assert cases(tmp_path) == {"T-001#1": {
        "ticket_id": "T-001", "exercise": "MY_STRREV", "function": "my_strrev", "error_type": DIAGNOSTIC["error_type"],
        "reply": "Bonjour [élève], que vaut j au premier tour ? ([élève])",
    }}  # fmt: skip
    assert "1 cas gardé(s) en mémoire" in (tmp_path / "base/run1/T-001/journal.jsonl").read_text()


@pytest.mark.parametrize("decision", [{"action": "reject", "comment": "mauvaise fonction"}, None])
def test_only_a_human_validation_feeds_the_memory(tmp_path, decision):
    if decision:
        decide(tmp_path, "T-001", FIRST, **decision)
    else:
        process_ticket(read_ticket(TICKET), tmp_path, chat=FakeServer(*FIRST), auto_approve=True)
        assert not (tmp_path / "memory.sqlite").exists()
    assert cases(tmp_path) == {}


def test_fixed_texts_are_not_kept(tmp_path):
    no_draft = [*FIRST[:3], *["not json"] * MAX_ATTEMPTS]
    decide(tmp_path, "T-001", no_draft, action="approve")
    assert cases(tmp_path) == {}
    decide(tmp_path, "T-001", no_draft, action="edit", message=HINT)  # written by the Assistant: worth keeping
    assert cases(tmp_path)["T-001#1"]["reply"] == HINT


def test_each_problem_has_its_own_case(tmp_path):
    decide(tmp_path, "T-001", FIRST, action="approve")
    later = [json.dumps(SIDE_DIAGNOSTIC), json.dumps(SIDE_REPLY)]
    state = decide(tmp_path, "T-001-R1", REOPENED, *later, action="treat_side")
    message = state["draft"].message.replace(SIDE_REPLY["message"], "Relis la fin de la copie.")
    resume_ticket("T-001-R1", Decision(action="edit", message=message), tmp_path, chat=FakeServer())
    # The part rewritten by the Assistant cannot be told apart from the rest of the message.
    assert sorted(cases(tmp_path)) == ["T-001#1", "T-001-R1#1"]


def test_names_are_whole_words():
    sender = "Anna Lopez <anna.lopez@epita.fr>"
    text = "Anna, la variable annale de ANNA.LOPEZ@epita.fr et de lopez."
    assert without_names(text, sender) == "[élève], la variable annale de [élève] et de [élève]."
    assert without_names("Rien à cacher.", "") == "Rien à cacher."
