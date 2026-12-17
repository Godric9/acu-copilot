"""Long-term memory: what a validated reply leaves behind, and what the "memory" variant does with it."""

import json
import shutil
from pathlib import Path

import pytest

from acu.campaign import fill_memory, run_campaign
from acu.cli import main
from acu.evaluate import load_cases
from acu.memory import CASES, MAX_CASES, exercise_of, keep_case, similar_cases, without_names
from acu.model import MAX_ATTEMPTS
from acu.process import open_memory, process_ticket, resume_ticket
from acu.schemas import Decision, Diagnostic
from acu.ticket import read_ticket
from acu.tools import ToolClient
from test_classification import classify, problem
from test_critique import LEAK, verdict
from test_investigate import ToolServer
from test_plan import plan
from test_process_ticket import CLASSIFY_TRACE, DIAGNOSTIC, DRAFT, REVIEW_OK, TICKET, FakeServer
from test_reopening import REOPENED, SIDE_DIAGNOSTIC, SIDE_REPLY
from test_tools import FakeSandbox

MAILS = Path(__file__).parent.parent / "data" / "reouvertures"
BUG = Diagnostic(**DIAGNOSTIC)
FIRST = [REVIEW_OK, CLASSIFY_TRACE, json.dumps(DIAGNOSTIC), json.dumps(DRAFT)]
PLANNED = [REVIEW_OK, CLASSIFY_TRACE, plan("diagnose"), json.dumps(DIAGNOSTIC)]
HINT = "Que vaut l'indice au premier tour ?"


def other_ticket(ticket_id="T-900", exercise="MY_STRREV"):
    return read_ticket(TICKET).model_copy(update={"id": ticket_id, "subject": f"[{exercise}][MOULINETTE] Un test échoue"})


def remember(out, ticket=None, diagnostic=BUG, reply=HINT):
    with open_memory(out) as store:
        keep_case(store, ticket or other_ticket(), 1, diagnostic, reply)


def cases(out):
    with open_memory(out) as store:
        return {item.key: item.value for item in store.search(CASES)}


def run(out, *answers, ticket=TICKET, variant="memory"):
    server = ToolServer(*answers)
    state = process_ticket(read_ticket(ticket), out, variant, chat=server, auto_approve=True, tools=ToolClient(FakeSandbox().server))
    assert server.answers == []
    events = [json.loads(line) for line in (state["out_dir"] / "journal.jsonl").read_text().splitlines()]
    return state, server, [e["summary"] for e in events if e["step"] == "recall"]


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


# --- What is found -----------------------------------------------------------


def found(out, ticket=TICKET, **bug):
    with open_memory(out) as store:
        return [c.ticket_id for c in similar_cases(store, read_ticket(ticket), BUG.model_copy(update=bug))]


def test_the_closest_cases_come_first(tmp_path):
    function = BUG.model_copy(update={"function": "autre"})
    remember(tmp_path, other_ticket("T-901", "MY_STRREV"), function)  # same exercise
    remember(tmp_path, other_ticket("T-902", "QUEUE"))  # same function
    remember(tmp_path, other_ticket("T-903", "QUEUE"), function)  # the newest
    remember(tmp_path, other_ticket("T-904"), BUG.model_copy(update={"error_type": "memory-leak"}))
    assert found(tmp_path) == ["T-901", "T-902"] and MAX_CASES == 2


def test_other_bugs_need_the_same_exercise(tmp_path):
    other = BUG.model_copy(update={"error_type": "other"})
    remember(tmp_path, other_ticket("T-901", "QUEUE"), other)
    assert found(tmp_path, error_type="other") == []
    remember(tmp_path, other_ticket("T-902"), other)
    assert found(tmp_path, error_type="other") == ["T-902"]


def test_a_ticket_never_finds_its_own_answers(tmp_path):
    remember(tmp_path, other_ticket("T-001"))
    remember(tmp_path, other_ticket("T-001-R1"))
    assert found(tmp_path) == [] and found(tmp_path, MAILS / "T-001-R1.eml") == []


def test_exercise_of_a_reply_or_of_a_bad_subject():
    assert exercise_of(read_ticket(MAILS / "T-001-R1.eml")) == "MY_STRREV"
    assert exercise_of(other_ticket().model_copy(update={"subject": "Aide"})) == ""


# --- What the Agent does with it ---------------------------------------------


def test_validated_cases_guide_the_draft_only(tmp_path):
    remember(tmp_path)
    state, server, recalled = run(tmp_path, *PLANNED, json.dumps(DRAFT), verdict())
    assert recalled == [f"problème 1, {DIAGNOSTIC['error_type']} : T-900 (même exercice)"]
    draft = server.requests[4]["messages"]
    assert HINT in draft[1]["content"] and "validées par un assistant" in draft[0]["content"]
    assert "T-900" not in json.dumps(draft)
    assert not any(HINT in json.dumps(r["messages"], ensure_ascii=False) for r in [*server.requests[:4], server.requests[5]])


def test_a_refused_draft_keeps_its_cases(tmp_path):
    remember(tmp_path)
    _, server, recalled = run(tmp_path, *PLANNED, LEAK, verdict(gives_fix=True), json.dumps(DRAFT), verdict())
    assert HINT in server.requests[6]["messages"][1]["content"] and len(recalled) == 1


def test_without_a_case_the_draft_is_the_one_of_the_planner(tmp_path):
    _, server, recalled = run(tmp_path, *PLANNED, json.dumps(DRAFT), verdict())
    _, planner, nothing = run(tmp_path, *PLANNED, json.dumps(DRAFT), verdict(), variant="planner")
    assert recalled == [f"problème 1, {DIAGNOSTIC['error_type']} : aucun cas validé"] and nothing == []
    assert [r["messages"] for r in server.requests] == [r["messages"] for r in planner.requests]


def test_nothing_to_recall_without_a_bug(tmp_path):
    *_, recalled = run(tmp_path, REVIEW_OK, classify(problem("notation")))
    assert recalled == ["aucun bug à comparer"]


# --- The campaign ------------------------------------------------------------


@pytest.fixture
def annotated(tmp_path):
    folder = tmp_path / "dev"
    folder.mkdir()
    for suffix in (".eml", ".json"):
        shutil.copy(MAILS / f"T-001{suffix}", folder)
    return folder


def test_a_campaign_needs_a_memory(tmp_path, annotated):
    with pytest.raises(ValueError, match="mémoire vide"):
        run_campaign(load_cases(annotated), tmp_path / "runs", "memory", 1, chat=FakeServer())


@pytest.mark.parametrize("reply, kept", [
    (DRAFT["message"], 1),
    ("Dans la boucle, que vaut j ?", 0),  # does not name the function of the Diagnostic
])
def test_fill_memory_with_the_good_replies(tmp_path, annotated, reply, kept):
    cases_, source, out = load_cases(annotated), tmp_path / "source", tmp_path / "runs"
    run_campaign(cases_, source, "base", 2, chat=FakeServer(*[*FIRST[:3], json.dumps({"message": reply})] * 2))
    assert fill_memory(cases_, source, out) == kept and len(cases(out)) == kept


def test_fill_memory_leaves_a_wrong_diagnostic_out(tmp_path, annotated, capsys):
    cases_, source = load_cases(annotated), tmp_path / "source"
    wrong = json.dumps({**DIAGNOSTIC, "line": 3})
    run_campaign(cases_, source, "base", 1, chat=FakeServer(*FIRST[:2], wrong, FIRST[3]))
    with pytest.raises(SystemExit, match="Aucune bonne réponse"):
        main(["fill-memory", str(annotated), "--source", str(source), "--out", str(tmp_path / "runs")])
