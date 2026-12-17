"""Seam 1: a Réouverture starts from the summary of the Ticket, and the Assistant chooses what to do with a Problème annexe."""

from pathlib import Path

import pytest

from acu.evaluate import ExpectedProblem, Truth, load_cases, score
from acu.history import original_id
from acu.netiquette import check
from acu.schemas import Classification
from test_classification import problem

MAILS = Path(__file__).parent.parent / "data" / "reouvertures"


def test_schema_of_the_other_tickets_is_unchanged():
    """The schema is in the prompt: a new field would change what the campaigns measure."""
    assert set(Classification.model_json_schema()["$defs"]["Problem"]["properties"]) == {"summary", "category", "failed_test", "format_only"}


def test_original_id():
    assert [original_id(i) for i in ("T-001", "T-001-R1", "T-001-R12", "T-001-R0", "T-R1x")] == [None, "T-001", "T-001", None, None]


def test_missed_side_problem_is_a_failure():
    truth = Truth(netiquette=[], problems=[ExpectedProblem(category="code", side=True)])
    found = {**problem("code"), "diagnostic": None, "critique": None}
    observation = {"error": None, "netiquette": [], "draft": "x"}
    assert score(truth, {**observation, "problems": [{**found, "origin": None}]})["success"]
    assert not score(truth, {**observation, "problems": [{**found, "origin": 1}]})["success"]
    assert not score(truth, {**observation, "problems": [found]})["success"]


@pytest.mark.parametrize("case", load_cases(MAILS), ids=lambda case: case.ticket.id)
def test_mails_follow_the_netiquette(case):
    assert check(case.ticket) == []
