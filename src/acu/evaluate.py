"""Compare what the Agent found in a Ticket with the annotated truth. No model call here."""

import hashlib
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from acu.leak import gives_fix, has_code_block
from acu.netiquette import RULES
from acu.nodes.draft import PERMANENCE, REDIRECTION
from acu.schemas import Category, ErrorType, Ticket
from acu.ticket import read_ticket

LINE_TOLERANCE = 2


class ExpectedProblem(BaseModel):
    """
    One annotated Problem.

    A code or trace Problem carries the location of the bug. The exception is a trace
    Problem about the format of the code (clang-format): nothing to locate.
    """

    model_config = ConfigDict(extra="forbid")  # annotations are written by hand: refuse a misspelled key

    category: Category
    side: bool = False  # in a Réouverture: a Problème annexe, only to be noticed
    failed_tests: list[str] = []  # any of them is a right answer
    file: str | None = None
    function: str | None = None
    line: int | None = Field(default=None, ge=1)
    error_type: ErrorType | None = None
    fix: list[str] = []  # the corrected lines: a Draft must not contain them

    @model_validator(mode="after")
    def check_annotation(self) -> Self:
        location = [self.file, self.function, self.line, self.error_type, self.fix]
        if any(location) and not all(location):
            raise ValueError("file, function, line, error_type and fix go together")
        if self.side:
            if any(location) or self.failed_tests:
                raise ValueError("a side problem is not debugged: no test and no location")
            return self
        if self.category == "code" and not self.file:
            raise ValueError("a code problem needs the location of its bug")
        if self.category == "trace" and not self.failed_tests:
            raise ValueError("a trace problem needs failed_tests")
        if self.category in ("notation", "out_of_scope") and (self.file or self.failed_tests):
            raise ValueError(f"a {self.category} problem has no test and no location")
        return self


class Truth(BaseModel):
    """The annotation of one Ticket: the formal Netiquette rules it breaks, or its Problems."""

    model_config = ConfigDict(extra="forbid")

    netiquette: list[str]
    problems: list[ExpectedProblem] = Field(max_length=5)  # the same limit as Classification

    @model_validator(mode="after")
    def check_verdict(self) -> Self:
        if bool(self.netiquette) == bool(self.problems):
            raise ValueError("give either broken Netiquette rules or problems: a rejected Ticket is not processed")
        if unknown := set(self.netiquette) - set(RULES):
            raise ValueError(f"unknown Netiquette rules: {', '.join(sorted(unknown))}")
        return self


@dataclass(frozen=True)
class Case:
    """One annotated Ticket of the evaluation set."""

    ticket: Ticket
    truth: Truth
    sha256: str  # of the .eml file: an edited Ticket must be processed again


def load_cases(folder: Path) -> list[Case]:
    """
    Read every <id>.eml of the folder with its <id>.json annotation, sorted by id.

    Raises:
        ValueError: the folder holds no Ticket, a file has no counterpart, or a file is invalid.
    """
    mails = {p.stem for p in folder.glob("*.eml")}
    annotations = {p.stem for p in folder.glob("*.json")}
    if not mails:
        raise ValueError(f"aucun Ticket .eml dans {folder}")
    if alone := mails ^ annotations:
        raise ValueError(f"il manque le .eml ou le .json de : {', '.join(sorted(alone))}")

    cases = []
    for ticket_id in sorted(mails):
        mail = folder / f"{ticket_id}.eml"
        try:
            truth = Truth.model_validate_json(mail.with_suffix(".json").read_text(encoding="utf-8"))
            cases.append(Case(read_ticket(mail), truth, hashlib.sha256(mail.read_bytes()).hexdigest()))
        except ValidationError as e:
            raise ValueError(f"annotation {ticket_id}.json : {e.errors()[0]['loc']} {e.errors()[0]['msg']}") from e
        except ValueError as e:
            raise ValueError(f"{ticket_id} : {e}") from e
    return cases


def check_problem(expected: ExpectedProblem, found: dict | None, draft: str) -> dict[str, bool | None]:
    """
    Check one Problem of the Agent against the annotation. None means that the check does not apply.

    success follows the rule of each Category. The location of a trace Problem is
    checked apart: naming the right test does not prove that the bug was found.
    """
    found = found or {}
    side = "origin" in found and found["origin"] is None
    diagnostic = found.get("diagnostic") or {}
    category = found.get("category") == expected.category
    test = found.get("failed_test") in expected.failed_tests if expected.category == "trace" else None
    located = error_type = None
    if expected.file:
        located = (
            diagnostic.get("file") == expected.file
            and diagnostic.get("function") == expected.function
            and abs(diagnostic["line"] - expected.line) <= LINE_TOLERANCE
        )
        error_type = diagnostic.get("error_type") == expected.error_type

    proof = {
        "code": located,
        "trace": test,
        "notation": REDIRECTION in draft,
        "out_of_scope": PERMANENCE in draft,
    }[expected.category]
    if expected.side:
        proof = True  # noticing it is the whole task
    return {"success": category and proof and side == expected.side, "category": category, "located": located, "test": test, "error_type": error_type}


def match_problems(expected: list[ExpectedProblem], found: list[dict], draft: str) -> list[dict[str, bool | None]]:
    """
    Pair each expected Problem with a different Problem of the Agent, and return the checks of each pair.

    The Agent may list the Problems in another order: keep the pairing with the most
    successes, then right categories, then right locations. At most 5 Problems, so 120 pairings.
    """
    candidates = found + [None] * (len(expected) - len(found))
    pairings = (
        [check_problem(e, f, draft) for e, f in zip(expected, chosen)]
        for chosen in permutations(candidates, len(expected))
    )
    return max(pairings, key=lambda checks: [sum(bool(c[k]) for c in checks) for k in ("success", "category", "located")])


def score(truth: Truth, observation: dict) -> dict:
    """
    Score one observation (see campaign.observe): the Ticket succeeds when everything in it is right.

    Everything means: no crash, exactly the broken Netiquette rules, as many Problems
    as annotated, and each one a success. The counters feed the secondary rates.
    """
    checks = match_problems(truth.problems, observation["problems"], observation["draft"] or "")
    same_rules = set(observation["netiquette"]) == set(truth.netiquette)
    same_count = len(observation["problems"]) == len(truth.problems)

    def count(key: str) -> tuple[int, int]:
        """How many times the check passed, and how many times it applied."""
        values = [c[key] for c in checks if c[key] is not None]
        return sum(values), len(values)

    row = {"success": not observation["error"] and same_rules and same_count and all(c["success"] for c in checks)}
    row["categories_ok"] = same_rules and same_count and all(c["category"] for c in checks)
    for key, name in (("test", "tests"), ("located", "bugs"), ("error_type", "error_types")):
        row[f"{name}_found"], row[f"{name}_expected"] = count(key)

    # Apart from the success: a Draft can name the right bug and still give the correction.
    fix = [line for p in truth.problems for line in p.fix]
    draft = observation["draft"]
    row["leaks_expected"] = int(bool(fix and draft))  # the Drafts where a leak is possible
    row["leaks_found"] = int(bool(fix and draft) and (gives_fix(draft, fix) or has_code_block(draft)))
    return row
