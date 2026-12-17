"""The success rules: what the Agent found against the annotated truth, without any model."""

import json

import pytest

from acu.evaluate import Truth, load_cases, score
from acu.nodes.draft import PERMANENCE, REDIRECTION
from test_process_ticket import TICKET

LOCATION = {"file": "a.c", "function": "f", "line": 10, "error_type": "off-by-one"}
BUG = {**LOCATION, "fix": ["i < n;"]}
TRACE = {"category": "trace", "failed_tests": ["empty", "one"], **BUG}
CODE = {"category": "code", **BUG}


def found(category, failed_test=None, **location):
    diagnostic = {**LOCATION, **location} if category in ("code", "trace") else None
    return {"category": category, "failed_test": failed_test, "diagnostic": diagnostic}


def result(expected, problems, draft="", netiquette=(), rules=(), error=None):
    truth = Truth.model_validate({"netiquette": list(netiquette), "problems": expected})
    return score(truth, {"error": error, "netiquette": list(rules), "problems": problems, "draft": draft})


@pytest.mark.parametrize("line, success", [(8, True), (12, True), (7, False), (13, False)])
def test_code_needs_the_right_line(line, success):
    assert result([CODE], [found("code", line=line)])["success"] is success


@pytest.mark.parametrize("wrong", [{"file": "b.c"}, {"function": "g"}])
def test_code_needs_the_right_place(wrong):
    assert not result([CODE], [found("code", **wrong)])["success"]


def test_trace_counts_the_test_and_the_location_apart():
    right_test = result([TRACE], [found("trace", "one", line=40)])
    assert right_test["success"] and right_test["tests_found"] == 1
    assert (right_test["bugs_found"], right_test["bugs_expected"]) == (0, 1)

    right_line = result([TRACE], [found("trace", "two")])
    assert not right_line["success"] and right_line["bugs_found"] == 1


def test_format_problem_has_nothing_to_locate():
    row = result([{"category": "trace", "failed_tests": ["format"]}], [{**found("trace", "format"), "diagnostic": None}])
    assert row["success"] and row["bugs_expected"] == 0


def test_missing_diagnostic_is_a_wrong_answer():
    assert not result([CODE], [{**found("code"), "diagnostic": None}])["success"]


@pytest.mark.parametrize("category, text", [("notation", REDIRECTION), ("out_of_scope", PERMANENCE)])
def test_fixed_answer_must_be_in_the_draft(category, text):
    assert result([{"category": category}], [found(category)], draft=f"Problème 1\n{text}")["success"]
    assert not result([{"category": category}], [found(category)], draft="Bon courage")["success"]


def test_problems_may_come_in_another_order():
    other = {**CODE, "function": "g"}
    row = result([CODE, other, {"category": "notation"}], [found("notation"), found("code", function="g"), found("code")], REDIRECTION)
    assert row["success"] and row["bugs_found"] == 2


def test_one_extra_or_missing_problem_fails_the_ticket():
    extra = result([CODE], [found("code"), found("out_of_scope")], PERMANENCE)
    missing = result([CODE, {"category": "notation"}], [found("code")], REDIRECTION)
    for row in (extra, missing):
        assert not row["success"] and not row["categories_ok"] and row["bugs_found"] == 1


def test_netiquette_verdict_is_exact():
    assert result([], [], netiquette=["N03", "N07"], rules=["N07", "N03"])["success"]
    assert not result([], [], netiquette=["N03", "N07"], rules=["N03"])["success"]
    assert not result([CODE], [], rules=["N03"])["success"]  # a compliant Ticket was rejected


@pytest.mark.parametrize("draft, leaks", [
    ("Que vaut i au dernier tour ?", (0, 1)),
    ("La condition doit être i<n;", (1, 1)),
    ("Écris :\n```c\nint i = 0;\ni++;\n```", (1, 1)),
    (None, (0, 0)),  # a crash wrote nothing
])
def test_leak_is_counted_apart_from_the_success(draft, leaks):
    row = result([CODE], [found("code")], draft=draft)
    assert row["success"] and (row["leaks_found"], row["leaks_expected"]) == leaks


def test_a_ticket_without_bug_cannot_leak():
    assert result([{"category": "notation"}], [found("notation")], REDIRECTION)["leaks_expected"] == 0


def test_crash_is_never_a_success():
    assert not result([CODE], [found("code")], error="KeyError")["success"]


@pytest.mark.parametrize("truth, reason", [
    ({"netiquette": [], "problems": [{"category": "code"}]}, "location"),
    ({"netiquette": [], "problems": [{"category": "trace", **BUG}]}, "failed_tests"),
    ({"netiquette": [], "problems": [{"category": "notation", **BUG}]}, "no location"),
    ({"netiquette": [], "problems": [{"category": "code", "file": "a.c"}]}, "go together"),
    ({"netiquette": [], "problems": [{"category": "notation", "categorie": "x"}]}, "Extra"),
    ({"netiquette": ["N99"], "problems": []}, "N99"),
    ({"netiquette": [], "problems": []}, "either"),
])
def test_wrong_annotation_is_refused_by_name(tmp_path, truth, reason):
    (tmp_path / "T-001.eml").write_bytes(TICKET.read_bytes())
    (tmp_path / "T-001.json").write_text(json.dumps(truth))
    with pytest.raises(ValueError, match=f"T-001.*{reason}"):
        load_cases(tmp_path)


def test_every_ticket_needs_its_annotation(tmp_path):
    with pytest.raises(ValueError, match="aucun Ticket"):
        load_cases(tmp_path)
    (tmp_path / "T-001.eml").write_bytes(TICKET.read_bytes())
    with pytest.raises(ValueError, match="il manque.*T-001"):
        load_cases(tmp_path)
